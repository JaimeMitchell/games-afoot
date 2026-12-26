"""Structured fact extraction, constrained clue composition, and independent validation.

Separates documentary evidence parsing from clue composition and semantic verification:
  1. Clean & segment documentary text (abbreviation-safe, wiki/NPS boilerplate stripped).
  2. Extract individually attributable structured facts with subject, relationship, year,
     temporal scope, current_feature_verified flag, attribution scope, and exact quote.
  3. Compose 3 progressively revealing, distinct clues (up to 40 words) + optional Final Nudge
     strictly from verified clue-eligible facts.
  4. Validate every clue independently against its cited fact and place metadata.
  5. Retry/rewrite only failing slots without ever dropping a location.

Stdlib-only so it runs cleanly in offline tests, serverless Workers/Flask, and CI.
"""

from __future__ import annotations

from difflib import SequenceMatcher
import re
import unicodedata

MAX_CLUE_WORDS = 40

_QUESTION_MARK = re.compile(r"[?？﹖؟⁇⁈⁉‽]")
_SOLUTION_LABEL = re.compile(r"\b(?:answer|solution)\s*(?:is\b|[:：=–—-])|^\s*A\s*:", re.I)


def unanswered_clue(text: str) -> str:
    """Keep a riddle through its first question mark, never the model's solution."""
    mark = _QUESTION_MARK.search(text)
    if mark:
        text = text[:mark.start()].rstrip() + "?"
    return "" if _SOLUTION_LABEL.search(text) else text


# --- Normalization & text segmentation ---

_ABBREVIATIONS = (
    "St", "Ave", "Blvd", "Rd", "Dr", "Ln", "Pl", "Ct", "Pkwy", "Hwy", "Sq",
    "Mr", "Mrs", "Ms", "Miss", "Dr", "Prof", "Rev", "Fr", "Sr", "Jr", "Hon",
    "Gov", "Sen", "Rep", "Gen", "Col", "Capt", "Sgt", "Lt", "Pres",
    "Inc", "Ltd", "Co", "Corp", "No", "Vol", "Ed", "Fig", "Dept", "Univ",
    "Jan", "Feb", "Mar", "Apr", "Jun", "Jul", "Aug", "Sep", "Sept", "Oct", "Nov", "Dec",
    "ca", "vs", "etc", "al", "cf", "approx", "est", "ft", "mi", "sq",
)

_ABBR_PATTERN = re.compile(
    r"\b(?:" + "|".join(re.escape(a) for a in sorted(set(_ABBREVIATIONS), key=len, reverse=True)) + r")\.",
    re.I,
)
_DOTTED_ABBR_PATTERN = re.compile(r"\b(?:[A-Za-z]\.){2,}")
_INITIAL_PATTERN = re.compile(r"\b([A-Z])\.\s+(?=[A-Z])")
_WIKI_HEADING = re.compile(r"(={2,})\s*([^=]+?)\s*\1")
_CITATION = re.compile(r"\[\s*(?:\d+|citation needed|note \d+|[a-z])\s*\]", re.I)
_YEAR_RE = re.compile(r"\b((?:1[5-9]|20)\d{2})s?\b")
_EXACT_YEAR_RE = re.compile(r"\b((?:1[5-9]|20)\d{2})\b")

_ADDRESS_RE = re.compile(
    r"\b\d{1,5}(?:\s*[-–]\s*\d{1,5})?\s+"
    r"(?:(?:NE|NW|SE|SW|N|S|E|W)\.?\s+)?"
    r"(?:\d+(?:st|nd|rd|th)|[A-Za-z][A-Za-z.'’-]*)"
    r"(?:\s+(?:\d+(?:st|nd|rd|th)|[A-Za-z][A-Za-z.'’-]*)){0,3}\s+"
    r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Drive|Dr|Lane|Ln|Place|Pl|Court|Ct|Parkway|Pkwy|Way|Square|Sq)\b\.?",
    re.I,
)

_BOILERPLATE_RE = re.compile(
    r"adapted from wikipedia|wikipedia contributors|creative commons|cc by-sa|"
    r"view full size image|jump to content|skip to (?:main content|primary navigation)|"
    r"access the .{0,100} national register|photo courtesy|image courtesy|"
    r"sign[- ]?up for (?:project )?updates|all rights reserved|copyright\s*[©\d]|"
    r"report an accessibility concern|cookie preferences|privacy policy|"
    r"add to cart|buy now|checkout|in stock|out of stock|free shipping|"
    r"subscribe now|sign up for our newsletter|learn more|click here|read more|"
    r"get your free linktree|member login|javascript to be enabled|"
    r"community survey is now live|volunteer opportunities|pub hours\s*&\s*menu|"
    r"merch is now live|registration closes|https?://|www\.",
    re.I,
)

_FIRST_PERSON_RE = re.compile(r"\b(?:we|our|ours|ourselves|we're|we’re|we've|we’ve|us|my|myself)\b", re.I)

_PROMO_RE = re.compile(
    r"\b(?:pinch ourselves|good fortune|world-class|undeniably magnetic|"
    r"something new,\s*bold|best places to live|no cover|21\+|"
    r"private dances|modern sound system|captivating bar staff|"
    r"come to .{0,50} for your next|we have it all|visit us|book now|"
    r"beacon of hope|standing proudly)\b",
    re.I,
)

_REGISTRY_ONLY_RE = re.compile(
    r"\b(?:added|listed|entered|placed|nominated|registered)\s+(?:to|on|in)\s+"
    r"(?:the\s+)?(?:national|state|local)\s+register\b|"
    r"\bnational register of historic places\b|"
    r"\bnrhp\b|\bcriterion\s+[a-d]\b|\barea of significance\b|"
    r"\bproperty name\b|\breference number\b|\bref\s*#\s*\d+\b|"
    r"\bmaintenance of records\b|\badministrative (?:form|record|metadata)\b",
    re.I,
)

_ARCHIVAL_FORM_HEADER_RE = re.compile(
    r"^\s*(?:NPS Form|OMB No\.|Section \d+|Paperwork Reduction|United States Department of the Interior|"
    r"National Park Service|See also|References|External links|Bibliography|Further reading|"
    r"Sources|Notes|Footnotes)\b",
    re.I,
)

_COMMON_SHORT_WORDS = {
    "a", "an", "as", "at", "by", "do", "go", "he", "if", "in", "is", "it",
    "me", "my", "no", "of", "on", "or", "so", "to", "up", "us", "we", "am", "pm",
    "st", "nd", "rd", "th", "dr", "mr", "ms", "jr", "sr", "vs", "co", "no",
}

# Sensitive factual nouns: if a clue contains one, its cited fact's quote must ground it.
_SENSITIVE_CLAIM_STEMS = {
    # Physical / architectural claims
    "brick": ("brick",),
    "marble": ("marble",),
    "granite": ("granite",),
    "limestone": ("limestone",),
    "sandstone": ("sandstone",),
    "concrete": ("concrete",),
    "adobe": ("adobe",),
    "stucco": ("stucco",),
    "terra-cotta": ("terra-cotta", "terracotta"),
    "cornice": ("cornice",),
    "pier": ("pier", "piers"),
    "pillar": ("pillar", "pillars"),
    "column": ("column", "columns"),
    "mosaic": ("mosaic", "mosaics"),
    "stained glass": ("stained glass", "stained-glass"),
    "window": ("window", "windows"),
    "awning": ("awning",),
    "gable": ("gable", "gabled"),
    "pediment": ("pediment",),
    "turret": ("turret", "turrets"),
    "spire": ("spire", "spires"),
    "sculpture": ("sculpture", "sculptures"),
    "statue": ("statue", "statues"),
    "mural": ("mural", "murals"),
    "plaque": ("plaque", "plaques"),
    "balcony": ("balcony", "balconies"),
    "porch": ("porch", "porches"),
    "dome": ("dome", "domed"),
    "arch": ("arch", "arches", "arched"),
    "tower": ("tower", "towers"),
    "neon": ("neon",),
    "ironwork": ("ironwork", "wrought iron", "cast iron"),
    "terracotta": ("terracotta", "terra-cotta"),
    "stone": ("stone", "stones", "stonework"),
    "trim": ("trim", "trimmed"),
    # Historical / exhibit / event / role claims prone to hallucination
    "glacier": ("glacier", "glaciers", "glacial"),
    "exhibit": ("exhibit", "exhibits", "exhibition", "exhibitions"),
    "jazz": ("jazz",),
    "blues": ("blues",),
    "opera": ("opera",),
    "symphony": ("symphony",),
    "newspaper": ("newspaper", "newspapers", "paper", "journal"),
    "published": ("publish", "published", "publishing", "publisher"),
    "convention": ("convention", "conventions"),
    "suffrage": ("suffrage", "suffragist", "suffragists"),
    "buried": ("buried", "burial", "interred", "grave", "graves", "tomb", "cemetery"),
    "mayor": ("mayor", "mayoral"),
    "fire station": ("fire station", "firehouse", "engine house"),
    "post office": ("post office", "postal"),
    "library": ("library",),
    "bank": ("bank", "banking"),
    "church": ("church", "chapel", "congregation", "parish"),
    "hospital": ("hospital", "infirmary"),
    "prison": ("prison", "jail"),
    "railroad": ("railroad", "railway", "depot", "train"),
    "school": ("school", "academy", "college", "university"),
    "hotel": ("hotel", "inn", "motel"),
    "theatre": ("theatre", "theater", "playhouse", "cinema"),
    "saloon": ("saloon", "tavern", "bar", "nightclub", "cocktail"),
    "bathhouse": ("bathhouse", "bathhouses"),
}

_FOUNDING_VERBS = re.compile(
    r"\b(?:founded|chartered|established|incorporated|organized|instituted|opened)\b", re.I
)
_CONSTRUCTION_VERBS = re.compile(
    r"\b(?:built|constructed|erected|completed|designed|remodeled|renovated|rebuilt)\b", re.I
)
_BURIAL_VERBS = re.compile(r"\b(?:buried|interred|laid to rest|entombed|grave of)\b", re.I)
_TERM_VERBS = re.compile(
    r"\b(?:served as|term as|elected|mayor from|mayor until|governor from|senator from|in office)\b", re.I
)
_FORMER_BUILDING_RE = re.compile(
    r"\b(?:original (?:building|structure|church|house|hall)|former (?:building|structure)|"
    r"replaced (?:by|in|the)|demolished|destroyed|burned down|razed|no longer stands|"
    r"torn down|later replaced|previous (?:building|structure))\b",
    re.I,
)
_PRESENT_OBSERVATION_RE = re.compile(
    r"\b(?:today,? (?:you can|visitors can|it (?:still )?(?:has|features|shows|displays))|"
    r"currently (?:has|features|displays|shows|stands|houses)|"
    r"still (?:has|features|displays|shows|boasts|retains)|"
    r"you can (?:still )?see|notice the intact)\b",
    re.I,
)
_DEPENDENT_OPENING_RE = re.compile(
    r"^(?:he|she|his|her|they|their|its|these|those|such|however|moreover|furthermore|"
    r"additionally|meanwhile|likewise|also|consequently|therefore|thus|nearby|there|here)\b",
    re.I,
)
_GENERIC_PRONOUN_START_RE = re.compile(r"^(?:it|this)\s+(?:was|is|had|became|also)\b", re.I)
_BAD_ENDING_RE = re.compile(
    r"(?:\b(?:Mr|Mrs|Ms|Dr|Prof|Rev|Sr|Jr)\.?|\b(?:and|or|of|the|with|from|to|by|which|who|a|an|for|in|on|at)|[,;:–—]|\.\.\.|…)\s*$",
    re.I,
)
_BAD_MASK_RE = re.compile(
    r"\b(?:under the name|named after|known as|called|named|nicknamed|in honor of|in memory of)\s+(?:the\s+)?it\b|"
    r"\b(?:owner|founder|architect|pastor|manager|home) of it\b|"
    r"\bthis\s+(\w+)\s+(?:established|housed|hosted|founded|served as the site of)\s+(?:this|the)\s+\1\b|"
    r"\bsite of this site\b|"
    r"\borganization a former tenant\b|"
    r"\bthe it\b|\ba it\b|,,|^\d{1,2},\s+\d{4}",
    re.I,
)
_INDOOR_INSTRUCTION_RE = re.compile(
    r"\b(?:look|peek|head|step|go|walk|check|find|notice|enter)\b[^.!?]*\b(?:inside|indoors)\b",
    re.I,
)


def normalize(value: str | None) -> str:
    """Case-insensitive, punctuation- and street-suffix-normalized string for matching."""
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = text.replace("&", " and ")
    text = text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    text = text.casefold()
    text = re.sub(r"(\d+)\s+(st|nd|rd|th)\b", r"\1\2", text)
    for long_form, short_form in (
        ("street", "st"), ("avenue", "ave"), ("road", "rd"), ("boulevard", "blvd"),
        ("drive", "dr"), ("lane", "ln"), ("place", "pl"), ("court", "ct"),
        ("parkway", "pkwy"), ("square", "sq"), ("theatre", "theater"),
    ):
        text = re.sub(rf"\b{long_form}\b", short_form, text)
    return " ".join(re.findall(r"[a-z0-9]+", text))


def clean_document_text(text: str | None) -> str:
    """Clean citations, excess whitespace, and control chars while keeping text intact."""
    if not isinstance(text, str):
        return ""
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\u00a0", " ")
    text = _CITATION.sub("", text)
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    return re.sub(r"[ \t]+", " ", text).strip()


def split_sentences_with_sections(text: str | None) -> list[tuple[str, str]]:
    """Split text into (section_name, sentence) tuples while protecting abbreviations."""
    if not isinstance(text, str) or not text.strip():
        return []
    text = unicodedata.normalize("NFKC", text)
    # Mark wiki headings as explicit section boundaries.
    chunks: list[tuple[str, str]] = []
    current_section = "overview"
    pos = 0
    for match in _WIKI_HEADING.finditer(text):
        before = text[pos:match.start()].strip()
        if before:
            chunks.append((current_section, before))
        heading = match.group(2).strip().casefold()
        current_section = heading
        pos = match.end()
    tail = text[pos:].strip()
    if tail:
        chunks.append((current_section, tail))

    results: list[tuple[str, str]] = []
    for section, chunk in chunks:
        if re.search(r"^(?:see also|references|external links|bibliography|further reading|sources|notes|footnotes)$", section):
            continue
        for line in re.split(r"\n+", chunk):
            line = clean_document_text(line)
            if not line or _ARCHIVAL_FORM_HEADER_RE.match(line):
                continue
            # Protect abbreviations, dotted acronyms, and initials from splitting.
            protected = _DOTTED_ABBR_PATTERN.sub(lambda m: m.group(0).replace(".", "\u2024"), line)
            protected = _ABBR_PATTERN.sub(lambda m: m.group(0).replace(".", "\u2024"), protected)
            protected = _INITIAL_PATTERN.sub(lambda m: m.group(1) + "\u2024 ", protected)
            protected = re.sub(r"\b(a|p)\.m\.", lambda m: m.group(0).replace(".", "\u2024"), protected, flags=re.I)
            for part in re.split(r"(?<=[.!?])\s+(?=[A-Z\"“'(\[])", protected):
                sent = part.replace("\u2024", ".").strip()
                sent = re.sub(r"^[\"“”']+\s*(?=[A-Z])", "", sent) if sent.count('"') == 1 or sent.count("“") != sent.count("”") else sent
                sent = sent.strip()
                if sent:
                    results.append((section, sent))
    return results


def infer_subject_type(place: dict) -> str:
    """Classify the place's real-world entity type without conflating districts and buildings."""
    name = (place.get("name") or "").casefold()
    tags = place.get("tags") or {}
    register = place.get("register") or {}
    feature = str(register.get("feature") or "").casefold()
    hint = f"{name} {feature} {place.get('subject_type') or ''}"

    if place.get("subject_type") in {
        "historic_district", "historic_building", "bank_institution", "church",
        "museum", "theatre", "bar_venue", "cemetery", "park", "residence",
        "fire_station", "post_office", "hotel", "site",
    }:
        return place["subject_type"]
    if "district" in name or "historic district" in hint:
        return "historic_district"
    if "cemetery" in name or "burial" in name or tags.get("landuse") == "cemetery":
        return "cemetery"
    if "bank" in name or "savings" in name:
        return "bank_institution"
    if any(w in name for w in ("church", "chapel", "cathedral", "synagogue", "mosque", "temple")):
        return "church"
    if "museum" in name or tags.get("tourism") == "museum":
        return "museum"
    if any(w in name for w in ("amphitheater", "amphitheatre")):
        return "site"
    if any(w in name for w in ("theatre", "theater", "playhouse", "cinema", "opera house")):
        return "theatre"
    if "fire station" in name or "firehouse" in name:
        return "fire_station"
    if "post office" in name:
        return "post_office"
    if any(w in name for w in ("park", "square", "garden", "plaza")) or tags.get("leisure") in ("park", "garden", "nature_reserve"):
        return "park"
    if any(w in name for w in ("house", "residence", "home", "mansion", "cottage")):
        return "residence"
    if any(w in name for w in ("bar", "tavern", "club", "lounge", "saloon", "pub")) or tags.get("amenity") in ("bar", "pub", "nightclub"):
        return "bar_venue"
    if any(w in name for w in ("hotel", "motel", "inn")):
        return "hotel"
    return "historic_building"


def _subject_noun(subject_type: str) -> str:
    return {
        "historic_district": "district",
        "historic_building": "building",
        "bank_institution": "bank",
        "church": "church",
        "museum": "museum",
        "theatre": "theater",
        "bar_venue": "venue",
        "cemetery": "cemetery",
        "park": "park",
        "residence": "house",
        "fire_station": "fire station",
        "post_office": "post office",
        "hotel": "hotel",
        "site": "site",
    }.get(subject_type, "site")


def concealed_terms(place: dict) -> list[str]:
    """Return official names, shortened forms, and aliases that clues must never reveal."""
    raw_names = [place.get("name") or ""]
    for alias in place.get("aliases") or []:
        if isinstance(alias, str) and alias.strip():
            raw_names.append(alias.strip())
    for key in ("alt_names", "former_names"):
        for alias in place.get(key) or []:
            if isinstance(alias, str) and alias.strip():
                raw_names.append(alias.strip())

    terms: set[str] = set()
    for raw in raw_names:
        cleaned = re.sub(r"\s*\([^)]*\)\s*", " ", raw).strip()
        for variant in re.split(r"\s*/\s*|\s+--\s*", cleaned):
            variant = variant.strip(" .,;:")
            if not variant:
                continue
            terms.add(variant)
            no_article = re.sub(r"^(?:the|former|old)\s+", "", variant, flags=re.I).strip()
            if no_article:
                terms.add(no_article)
            words = re.findall(r"[A-Za-z0-9]+", no_article)
            # Shortened venue forms (e.g., "Carver Theatre" -> "the Carver" handled via check).
            if len(words) >= 3:
                acronym = "".join(w[0] for w in words).upper()
                if len(acronym) >= 3 and acronym.casefold() not in _COMMON_SHORT_WORDS:
                    terms.add(acronym)
                # Strip generic venue trailing qualifier for multi-word names >= 3 words
                # e.g., "A.G. Example Motel" -> "Example Motel"
                if words[-1].casefold() in {"theatre", "theater", "motel", "hotel", "museum", "cinema", "club", "hall", "church", "bank", "house", "station"}:
                    if len(words[-2]) >= 4:
                        terms.add(f"{words[-2]} {words[-1]}")
    # Filter out generic single nouns so we don't reject ordinary words
    generic_singles = {
        "bank", "church", "house", "home", "hall", "club", "bar", "hotel", "motel",
        "museum", "theatre", "theater", "park", "square", "garden", "district",
        "building", "center", "centre", "station", "office", "cemetery", "site",
        "library", "school", "academy", "opera", "cinema", "lounge", "saloon",
    }
    filtered = []
    for t in terms:
        nt = normalize(t)
        if not nt or len(nt) < 2:
            continue
        if len(nt.split()) == 1 and nt in generic_singles:
            continue
        if len(nt.split()) == 1 and nt in _COMMON_SHORT_WORDS:
            continue
        filtered.append(t)
    return sorted(set(filtered), key=lambda s: (-len(s), s))


def _name_variants_regex(term: str) -> re.Pattern | None:
    norm = normalize(term)
    if not norm:
        return None
    words = norm.split()
    pattern = r"\b" + r"\s+".join(re.escape(w) for w in words) + r"\b"
    return re.compile(pattern, re.I)


def _short_venue_pattern(place: dict) -> re.Pattern | None:
    """Catch shortened references like 'the Carver' or 'the Hawaii' for '<Name> Theatre'."""
    name = re.sub(r"\s*\([^)]*\)$", "", place.get("name") or "").strip()
    words = re.findall(r"[A-Za-z0-9]+", name)
    if len(words) < 2:
        return None
    noun = words[-1].casefold()
    if noun in {"theatre", "theater", "motel", "hotel", "museum", "cinema", "club", "hall", "station"}:
        short = words[-2]
        if len(short) >= 4 and short.casefold() not in {"city", "first", "east", "west", "north", "south", "main", "state", "grand", "royal", "historic", "national", "memorial", "street"}:
            return re.compile(rf"\bthe\s+{re.escape(short)}\b", re.I)
    return None


def _exact_address_norm(place: dict) -> str:
    raw = place.get("site_location") or ""
    if not raw:
        return ""
    # Use just street segment before comma/city
    street = raw.split(",")[0].strip()
    return normalize(street)


def _street_number_and_name(place: dict) -> tuple[str, str]:
    raw = (place.get("site_location") or "").split(",")[0].strip()
    m = re.match(r"^(\d{1,5}(?:[-–]\d{1,5})?)\s+(.+)$", raw)
    if not m:
        return "", ""
    return normalize(m.group(1)), normalize(m.group(2))


def mask_place_names(text: str, place: dict) -> str:
    """Replace official destination name and aliases cleanly with a concrete noun."""
    subject_type = infer_subject_type(place)
    noun = _subject_noun(subject_type)
    result = text

    for term in concealed_terms(place):
        # Skip short 2-3 char uppercase acronyms unless exact uppercase match in text
        if term.isupper() and len(term) <= 4 and " " not in term:
            result = re.sub(rf"\b{re.escape(term)}\b", f"the {noun}", result)
            continue
        words = re.findall(r"[A-Za-z0-9'’]+", term)
        if not words:
            continue
        # Build regex matching '&'/'and', straight/curly apostrophes, and optional periods after abbreviations
        parts = []
        for w in words:
            w_cf = w.casefold()
            if w_cf == "and":
                parts.append(r"(?:and|&)")
            elif w_cf in ("theatre", "theater"):
                parts.append(r"(?:theatre|theater)")
            elif w_cf in ("co", "company"):
                parts.append(r"(?:co\.?|company)")
            elif w_cf in ("st", "saint"):
                parts.append(r"(?:st\.?|saint)")
            elif w_cf in ("dr", "ave", "blvd", "rd", "ln", "pl", "jr", "sr", "mr", "mrs", "ms", "prof", "rev"):
                parts.append(re.escape(w) + r"\.?")
            else:
                parts.append(re.sub(r"['’]", "['’]", re.escape(w)))
        sep = r"[\s,;:-]+"
        term_already_possessive = bool(re.search(r"['’]s$", term))
        pat = r"(?<!\w)(?:the\s+)?" + sep.join(parts) + (r"(?!\w)" if term_already_possessive else r"(?:'s|’s)?(?!\w)")
        # Track whether this term is likely a tenant/org/program name vs the main property name
        is_main_name = normalize(term) == normalize(re.sub(r"\s*\([^)]*\)\s*", " ", place.get("name") or ""))
        if is_main_name:
            repl_noun = noun
        elif re.search(r"\b(?:established|founded|created|served as the site of|site of)\b", result, re.I):
            repl_noun = "program"
        elif re.search(r"\b(?:housed|offices of|location of|home to|space for|hosted)\b", result, re.I):
            repl_noun = "tenant"
        else:
            repl_noun = noun

        def _repl(match: re.Match, r_noun: str = repl_noun, already_poss: bool = term_already_possessive) -> str:
            matched = match.group(0)
            possessive = "'s" if (not already_poss and matched.endswith(("'s", "’s"))) else ""
            # Avoid duplicating a leading determiner/possessive or redundant noun label
            before = result[:match.start()]
            at_start = match.start() == 0 or bool(re.search(r"[.!?]\s+$", before))
            if r_noun in ("tenant", "program") and re.search(r"\b(?:organization|program|center|centre|ministry|facility|event|show)\s+$", before, re.I):
                return ""
            if re.search(r"\b(?:this|that|the|a|an|his|her|their|its|our|my|your)\s+$", before, re.I):
                if r_noun == "tenant":
                    return f"former {r_noun}" + possessive
                if r_noun == "program":
                    return f"historic {r_noun}" + possessive
                return r_noun + possessive
            if r_noun == "tenant":
                label = "a former tenant"
            elif r_noun == "program":
                label = "a historic program"
            else:
                label = f"this {r_noun}"
            return (label.capitalize() if at_start else label) + possessive

        result = re.sub(pat, _repl, result, flags=re.I)

    # Also mask shortened venue forms like "the Carver"
    short_pat = _short_venue_pattern(place)
    if short_pat:
        result = short_pat.sub(lambda m: ("The " if m.start() == 0 else "the ") + noun, result)

    # Mask exact street address if embedded in an otherwise valuable sentence
    target_addr = _exact_address_norm(place)
    if target_addr:
        def _addr_repl(match: re.Match, noun: str = noun) -> str:
            if normalize(match.group(0)) == target_addr:
                return f"this {noun}"
            return match.group(0)
        result = _ADDRESS_RE.sub(_addr_repl, result)
        result = re.sub(rf"\b(?:at|on|located at)\s+this\s+{re.escape(noun)}\b", f"at this {noun}", result, flags=re.I)

    # Clean up awkward double determiners / empty trailing spaces introduced by substitution
    result = re.sub(rf"\bthis\s+{re.escape(noun)}\s+this\s+{re.escape(noun)}\b", f"this {noun}", result, flags=re.I)
    result = re.sub(r"\s+([,.;:!?])", r"\1", result)
    result = re.sub(r"\s{2,}", " ", result).strip()
    if result and result[0].islower():
        result = result[0].upper() + result[1:]
    return result


# --- Clause-level structured fact extraction ---

def _split_compound_clauses(sentence: str) -> list[str]:
    """Split safe 'and was/is/became/covered/housed' compounds so each fact stays atomic."""
    # Only split when the second clause introduces a distinct year or distinct predicate.
    if len(sentence.split()) < 14:
        return [sentence]
    parts = re.split(
        r"\s+and\s+(?=(?:was|were|is|became|opened|built|constructed|completed|designed|covers?|financed|hosted|housed|served)\b)",
        sentence,
    )
    if len(parts) <= 1:
        return [sentence]
    out = []
    # Capture subject prefix from first clause if safe
    first = parts[0].strip().rstrip(",;.")
    subject_match = re.match(
        r"^((?:The|This|It|A|An)\s+(?:[A-Za-z0-9&'’-]+\s+){0,5}?(?:bank|building|church|district|theatre|theater|museum|house|bar|club|hotel|motel|park|square|station|office|cemetery|structure|institution|hall))\b",
        first,
        re.I,
    )
    prefix = subject_match.group(1) if subject_match else ""
    if first:
        out.append(first + ".")
    for p in parts[1:]:
        p = p.strip().rstrip(",;.")
        if not p:
            continue
        if prefix and re.match(r"^(?:was|were|is|became|opened|built|constructed|completed|designed|covers?|financed|hosted|housed|served)\b", p, re.I):
            out.append(f"{prefix} {p}.")
        else:
            out.append(sentence)
            return [sentence]
    return out if len(out) >= 2 else [sentence]


def _classify_attribution(sentence: str, place: dict, subject_type: str, anchored: bool) -> tuple[str, str]:
    """Return (attribution_scope, reason) for a single sentence."""
    if _BOILERPLATE_RE.search(sentence):
        return "boilerplate", "administrative or website boilerplate"
    if _FIRST_PERSON_RE.search(sentence) and not re.search(r"create|establish|provide a home for", sentence, re.I):
        return "boilerplate", "first-person promotional copy"
    if _PROMO_RE.search(sentence):
        return "boilerplate", "promotional filler"

    norm_sent = normalize(sentence)
    target_addr = _exact_address_norm(place)
    target_num, target_street = _street_number_and_name(place)

    # Check for foreign street addresses (addresses explicitly different from target property)
    found_addrs = {normalize(m.group(0)) for m in _ADDRESS_RE.finditer(sentence)}
    if target_addr:
        foreign = {a for a in found_addrs if a != target_addr and not (target_num and target_street and target_num in a and target_street in a)}
        if foreign:
            return "foreign_property", "references a different street address"

    # Check pure registry/administrative sentences with no historical substance
    if _REGISTRY_ONLY_RE.search(sentence):
        has_rich_fact = bool(re.search(
            r"\b(?:founded|built|constructed|opened|financed|hosted|housed|served as|performed|protest|riots|sculptures|repurposed|artists'? colony|became a gay|legendary bartender|ally|bathhouses|congregation)\b",
            sentence,
            re.I,
        ))
        if not has_rich_fact:
            return "boilerplate", "registry metadata only"

    # Detect unrelated personal bio sentence (e.g. "Robinson was also general manager of The Emancipator newspaper.")
    if re.match(r"^[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2}\s+was\s+(?:also\s+)?(?:a|an|the)?\s*(?:general manager|editor|publisher|author|member|owner|president|doctor|lawyer|professor)\s+of\b", sentence):
        if not any(normalize(t) in norm_sent for t in concealed_terms(place)) and not re.search(r"\b(?:here|this (?:site|building|bank|church|house|theater|theatre|museum|park|cemetery)|at the|in the)\b", sentence, re.I):
            return "unrelated_person", "person's separate role not tied to the destination"
    if re.match(r"^[A-Z][a-z]+\s+was\s+also\b", sentence) and not re.search(r"\b(?:here|this|building|bank|church|house|theater|theatre|museum|park|cemetery|bar|venue|district)\b", sentence, re.I):
        return "unrelated_person", "unrelated biographical aside"

    # Direct property/district match check
    direct_name = any(
        _name_variants_regex(t) and _name_variants_regex(t).search(norm_sent)
        for t in concealed_terms(place)
    )
    direct_addr = bool(target_addr and target_addr in norm_sent)

    if subject_type == "historic_district":
        # Check if sentence describes an individual named sub-feature inside the district
        if re.match(r"^(?:The\s+)?[A-Z][A-Za-z0-9'&-]+(?:\s+[A-Z][A-Za-z0-9'&-]+){1,4}\s+(?:Park|Church|Building|Theatre|Theater|Hotel|Motel|Bank|Museum|House|Business District)\b", sentence):
            if not direct_name:
                return "sub_feature", "describes a specific sub-feature within the district"
        if direct_name or anchored or re.search(r"\b(?:the district|this district|the area|the neighborhood|this neighborhood)\b", sentence, re.I):
            return "district", "attributed to the historic district"
        return "boilerplate", "unanchored district context"

    if direct_name or direct_addr:
        return "property", "directly mentions destination name or address"

    if re.search(r"\b(?:the|this)\s+(?:bank|building|structure|church|congregation|museum|theatre|theater|venue|bar|club|hotel|motel|park|square|garden|house|residence|home|cemetery|fire station|post office|site|property|institution|facility)\b", sentence, re.I):
        if anchored:
            return "property", "attributed via anchored property noun"

    if _FORMER_BUILDING_RE.search(sentence):
        return "property", "describes a former or replaced building"

    if anchored:
        return "property", "anchored continuation passage"

    return "boilerplate", "unanchored passage"


def _classify_relationship_and_category(clause: str, section: str, subject_type: str, attribution_scope: str) -> tuple[str, str, str, bool]:
    """Return (subject, relationship, category, current_feature_verified)."""
    lower = clause.casefold()
    base_subject = _subject_noun(subject_type)

    if attribution_scope in ("boilerplate", "unrelated_person", "foreign_property"):
        return attribution_scope, attribution_scope, "registry_metadata" if attribution_scope == "boilerplate" else "historical", False

    # Former/replaced buildings must NEVER be treated as current architecture
    if _FORMER_BUILDING_RE.search(clause):
        return "former_building", "former_building", "architectural_history", False

    # Institutional founding vs building construction (critical separation!)
    has_building_word = bool(re.search(r"\b(?:building|structure|edifice|facade|story|stories|brick|marble|concrete|stone|classical revival|commercial style|cornice|piers|windows|entrance|gable|pediment)\b", lower))
    if subject_type == "bank_institution":
        subject = "bank_building" if has_building_word else "bank_institution"
    elif subject_type == "church":
        subject = "church_building" if has_building_word else "church_congregation"
    elif subject_type == "historic_district":
        subject = "district_sub_feature" if attribution_scope == "sub_feature" else "historic_district"
    else:
        subject = base_subject

    if _BURIAL_VERBS.search(clause):
        return subject, "buried_here", "historical", False
    if _TERM_VERBS.search(clause) and not _BURIAL_VERBS.search(clause):
        return subject, "served_as", "historical", False
    if re.search(r"\b(?:founded|chartered|incorporated|instituted)\b", lower):
        return (subject if "building" not in subject else base_subject), "founded", "institutional", False
    if re.search(r"\b(?:built|constructed|erected|completed)\b", lower):
        return subject if subject_type not in ("bank_institution", "church") else f"{base_subject}_building", "constructed", "architectural_history", False
    if re.search(r"\b(?:designed by|architect|style|story|stories|exterior|facade|brick|marble|concrete|limestone|granite|cornice|piers|gable|pediment|windows|sculptures?|mural|artwork)\b", lower) or "architecture" in section:
        return subject, "architectural_description", "architectural_history", False
    if re.search(r"\b(?:covers?\s+(?:a|an|\d)|acres?|blocks?|boundaries|six-block)\b", lower):
        return subject, "area_size", "spatial_district", False
    if re.search(r"\b(?:designated|established by the city)\b", lower):
        return subject, "district_designated", "historical", False
    if re.search(r"\b(?:financed|funded|loaned|supported)\b", lower):
        return subject, "financed", "cultural", False
    if re.search(r"\b(?:second largest|largest|first|oldest|only surviving|pioneering|legendary)\b", lower):
        return subject, "significance_rank", "cultural", False
    if re.search(r"\b(?:repurposed|converted|served (?:the city )?as|formerly|operated as|until the \d{4}s)\b", lower):
        return subject, "former_use", "historical", False
    if re.search(r"\b(?:housed|hosted|gathered|popular among|hotspot|protests?|riots?|events?)\b", lower):
        return subject, "hosted", "cultural", False
    if re.search(r"\b(?:opened)\b", lower):
        return subject, "opened", "historical", False
    if re.search(r"\b(?:lived|resided|home of|residence of)\b", lower):
        return subject, "lived_here", "historical", False
    if re.search(r"\b(?:worked|bartender|performed|organized|marched|led)\b", lower):
        return subject, "associated_activity", "cultural", False
    if attribution_scope == "sub_feature":
        return subject, "district_feature", "spatial_district", False
    return subject, "historical_fact", "historical", False


def _extract_clause_year(clause: str) -> int | None:
    years = _EXACT_YEAR_RE.findall(clause)
    if len(years) == 1:
        return int(years[0])
    return None


def _source_entries(place: dict) -> list[tuple[str, str]]:
    """Collect candidate (source_url, raw_text) pairs in priority order."""
    default_url = (
        place.get("source_url")
        or place.get("account_url")
        or place.get("heritage_url")
        or place.get("url")
        or ""
    )
    entries: list[tuple[str, str]] = []
    seen_texts: set[str] = set()

    def _add(url: str, text: str) -> None:
        if not isinstance(text, str) or not text.strip():
            return
        key = normalize(text)[:200]
        if key in seen_texts:
            return
        seen_texts.add(key)
        entries.append((url or default_url, text))

    # Structured evidence records take priority when present.
    for rec in place.get("historical_evidence") or []:
        if isinstance(rec, dict) and rec.get("scope") in (None, "property", "district"):
            _add(rec.get("source_url") or default_url, rec.get("passage") or "")

    # Pre-split passage dicts (e.g. portland-clue-input.jsonl format).
    for rec in place.get("passages") or []:
        if isinstance(rec, dict):
            _add(rec.get("source_url") or default_url, rec.get("text") or "")
        elif isinstance(rec, str):
            _add(default_url, rec)

    # Attributed evidence blocks.
    for block in place.get("attributed_evidence") or []:
        if isinstance(block, str):
            _add(default_url, block)

    # Documentary evidence / overview / summary.
    for field in ("documentary_evidence", "overview", "summary", "website_evidence", "description"):
        val = place.get(field)
        if isinstance(val, str):
            _add(default_url, val)

    # Evidence list from reference_clues.json style inputs.
    for ev in place.get("evidence") or []:
        if isinstance(ev, str):
            _add(default_url, ev)

    return entries


def extract_facts(place: dict, theme: str = "") -> list[dict]:
    """Extract structured, attributed, traceable facts from a place record."""
    subject_type = infer_subject_type(place)
    facts: list[dict] = []
    seen_quotes: set[str] = set()
    counter = 0

    anchored_by_source: dict[str, bool] = {}

    for source_url, raw_text in _source_entries(place):
        anchored = anchored_by_source.get(source_url, False)
        # Single-property structured inputs (e.g., passages list, evidence list, or reference items)
        # are already scoped to the destination unless a foreign address or unrelated person appears.
        is_direct_record = bool(
            place.get("passages") or place.get("attributed_evidence")
            or place.get("historical_evidence") or place.get("evidence")
            or place.get("overview") or place.get("summary")
        )
        for section, sentence in split_sentences_with_sections(raw_text):
            if _BOILERPLATE_RE.search(sentence):
                continue
            norm_s = normalize(sentence)
            if len(sentence.split()) < 6:
                continue
            if any(normalize(t) in norm_s for t in concealed_terms(place)) or (
                _exact_address_norm(place) and _exact_address_norm(place) in norm_s
            ):
                anchored = True
                anchored_by_source[source_url] = True
            elif is_direct_record and not _ADDRESS_RE.search(sentence):
                # Keep anchored if a direct property summary uses "The building" / "It"
                if re.search(r"\b(?:the|this)\s+(?:building|structure|bank|church|museum|district|bar|hotel|motel|park|square|house|site|theater|theatre|station|office|cemetery|library)\b", sentence, re.I):
                    anchored = True
                    anchored_by_source[source_url] = True

            # Determine sentence attribution BEFORE splitting compounds so foreign addresses reject cleanly
            attr_scope, attr_reason = _classify_attribution(sentence, place, subject_type, anchored)

            # Handle mixed registry + historical clauses carefully (e.g. Portland NRHP sentences)
            if _REGISTRY_ONLY_RE.search(sentence) and attr_scope in ("property", "district"):
                # Strip leading "Individually listed on the National Register... Criterion C," if historical clause follows
                cleaned = re.sub(
                    r"^(?:Individually\s+)?[Ll]isted on the National Register of Historic Places[^,]*,\s*",
                    "",
                    sentence,
                ).strip()
                cleaned = re.sub(
                    r"\bis also locally significant under Criterion [A-D] in the area of ([^.]+?)\s+as the location of\s+",
                    r"is historically significant in \1 as the location of ",
                    cleaned,
                    flags=re.I,
                )
                cleaned = re.sub(
                    r"\bmay also be significant under Criterion [A-D] for its association with\s+",
                    "is also associated with ",
                    cleaned,
                    flags=re.I,
                )
                if cleaned and cleaned != sentence and not _REGISTRY_ONLY_RE.search(cleaned):
                    if cleaned[0].islower():
                        cleaned = cleaned[0].upper() + cleaned[1:]
                    clauses = [cleaned]
                else:
                    clauses = [sentence]
            else:
                clauses = _split_compound_clauses(sentence) if attr_scope in ("property", "district") else [sentence]

            for clause in clauses:
                clause = clause.strip()
                qkey = normalize(clause)
                if not qkey or qkey in seen_quotes:
                    continue
                seen_quotes.add(qkey)

                # Re-check attribution on each atomic clause
                c_attr, c_reason = _classify_attribution(clause, place, subject_type, anchored)
                if c_attr == "property" and attr_scope == "sub_feature":
                    c_attr, c_reason = attr_scope, attr_reason
                if attr_scope in ("unrelated_person", "foreign_property", "boilerplate"):
                    c_attr, c_reason = attr_scope, attr_reason

                # Drop uninformative pure registry text from eligibility
                is_registry_only = bool(_REGISTRY_ONLY_RE.search(clause)) and not re.search(
                    r"\b(?:founded|built|constructed|opened|financed|hosted|housed|repurposed|served as|performed|protests?|riots?|sculptures?|historically significant)\b",
                    clause,
                    re.I,
                )
                subject, relationship, category, current_verified = _classify_relationship_and_category(
                    clause, section, subject_type, c_attr
                )
                if is_registry_only:
                    category = "registry_metadata"
                    relationship = "registry_metadata"

                eligible = (
                    c_attr in ("property", "district", "sub_feature")
                    and category != "registry_metadata"
                    and relationship not in ("unrelated_person", "foreign_property", "boilerplate", "former_building")
                    and 6 <= len(clause.split()) <= 65
                )

                counter += 1
                facts.append({
                    "id": f"F{counter:03d}",
                    "subject": subject,
                    "subject_type": subject_type,
                    "relationship": relationship,
                    "year": _extract_clause_year(clause),
                    "category": category,
                    "temporal_scope": "current_verified" if current_verified else "historical",
                    "current_feature_verified": current_verified,
                    "attribution_scope": c_attr,
                    "attribution_reason": c_reason,
                    "source_url": source_url,
                    "evidence_quote": sentence,
                    "clause": clause,
                    "clue_eligible": eligible,
                })

    return facts


# --- Constrained clue composition ---

def _theme_score(text: str, theme: str) -> int:
    if not theme:
        return 0
    lower = text.casefold()
    t = theme.casefold()
    # Match documentary community themes with the same criteria as discovery.
    # Standalone fixture tooling can still use the generic fallback below.
    try:
        from . import themes
    except ImportError:
        themes = None
    if themes is not None and themes.community_subjects(theme):
        return int(bool(themes.evidence({"name": "", "summary": text}, theme)))
    groups = {
        "black history": ("black", "african american", "african-american", "civil rights", "segregation", "black-owned", "black culture", "black lives matter", "juneteenth"),
        "women's history": ("women", "woman", "suffrage", "suffragist", "female", "lesbian", "sex work", "reproductive rights", "intersectional feminism"),
        "lgbtqi history": ("lgbt", "lgbtq", "lgbtq+", "gay", "lesbian", "queer", "transgender", "bathhouse", "drag", "leather", "bdsm", "kink", "bisexual", "intersex", "sex work", "sexual liberation"),
        "hidden history": ("history", "historic", "library", "repurposed", "former", "museum", "founded", "built", "opened", "first"),
        "architecture & design": ("architect", "architecture", "style", "story", "stories", "brick", "marble", "concrete", "cornice", "piers", "gable", "pediment", "revival", "commercial"),
        "art & culture": ("art", "artist", "sculpture", "mural", "theater", "theatre", "music", "bar", "entertainment", "museum"),
    }
    words = groups.get(t, tuple(w for w in re.findall(r"[a-z]+", t) if len(w) >= 4))
    return sum(1 for w in words if w in lower)


def _trim_to_word_limit(text: str, max_words: int = MAX_CLUE_WORDS) -> str:
    """Safely trim only redundant parentheticals/trailing clauses; never truncate mid-thought."""
    words = text.split()
    if len(words) <= max_words:
        return text
    # Remove parenthetical asides first
    shortened = re.sub(r"\s*\([^)]{5,80}\)", "", text).strip()
    shortened = re.sub(r"\s{2,}", " ", shortened)
    if len(shortened.split()) <= max_words and shortened.endswith((".", "!", "?")):
        return shortened
    # Try dropping leading/trailing subordinate clause at comma only if resulting sentence stays complete
    m = re.match(r"^([^;]{25,220});\s+", shortened)
    if m and 6 <= len(m.group(1).split()) <= max_words:
        candidate = m.group(1).rstrip(",;") + "."
        if _is_clean_sentence(candidate):
            return candidate
    m = re.match(r"^(.{35,230}?),\s+(?:including|which|such as|where|while|often|as well as|and could|and gained)\b", shortened, re.I)
    if m and 6 <= len(m.group(1).split()) <= max_words:
        candidate = m.group(1).rstrip(",;") + "."
        if _is_clean_sentence(candidate):
            return candidate
    # Drop a long leading participial modifier before comma (e.g. "Founded as ..., this house supported ...")
    m = re.match(r"^(?:Founded|Listed|Located|Built|Originally|Starting|Established|Operated|Designed|Created|Opened)\b[^,]{12,180},\s+((?:this|the|a|an)\s+.+)$", shortened, re.I)
    if m:
        candidate = m.group(1).strip()
        if candidate and candidate[0].islower():
            candidate = candidate[0].upper() + candidate[1:]
        if 6 <= len(candidate.split()) <= max_words and _is_clean_sentence(candidate):
            return candidate
    return text


def _is_clean_sentence(text: str) -> bool:
    s = (text or "").strip()
    if not s or not (6 <= len(s.split()) <= MAX_CLUE_WORDS):
        return False
    if not (s[0].isupper() or (s[0] in "\"“'" and len(s) > 1 and s[1].isupper())):
        return False
    if not s.endswith((".", "!", "?")):
        return False
    if _BAD_ENDING_RE.search(s):
        return False
    if s.count("(") != s.count(")"):
        return False
    if s.count("“") != s.count("”"):
        return False
    return True


def _reframe_temporal_history(text: str, fact: dict) -> str:
    """Ensure unverified architectural descriptions stay in historical/documented tense."""
    if fact.get("current_feature_verified"):
        return text
    if fact.get("category") != "architectural_history":
        return text
    # Convert present-tense architectural descriptions to documented historical tense.
    t = text
    t = re.sub(
        r"^((?:This|The)\s+(?:bank\s+|church\s+)?(?:building|structure|bank|church|museum|house|theater|theatre|fire station|post office|hotel|venue))\s+is\s+",
        r"\1 was documented as ",
        t,
        flags=re.I,
    )
    t = re.sub(r"^It is\s+", "Documented records describe it as ", t)
    t = re.sub(r"^It has\s+", "Its documented design featured ", t)
    t = re.sub(r"\band has\b", "and featured", t)
    t = re.sub(r"\bprovides the main entrance\b", "provided the main entrance", t)
    t = re.sub(r"\bis flanked by\b", "was flanked by", t)
    return t


def _de_pronoun_opening(text: str, fact: dict) -> str:
    """Replace vague leading 'It' with a concrete subject noun."""
    noun = _subject_noun(fact.get("subject_type") or "site")
    if fact.get("relationship") == "district_feature":
        return text
    # Keep "It" replaced with "This <noun>" at sentence start
    text = re.sub(r"^It\s+", f"This {noun} ", text)
    text = re.sub(r"^Its\s+", f"This {noun}'s ", text)
    # Fix awkward "This building's documented..." -> fine
    text = re.sub(rf"^This {re.escape(noun)} was documented as a\s+([^.]*?)\s+{re.escape(noun)}\b", rf"This \1 {noun} was documented", text, flags=re.I)
    return text


def _ensure_period(text: str) -> str:
    t = text.strip()
    if t and not t.endswith((".", "!", "?")):
        t += "."
    return t


def compose_clue_from_fact(fact: dict, place: dict, slot: int = 1) -> str:
    """Deterministically compose a single grounded clue from one verified structured fact."""
    clause = fact.get("clause") or fact.get("evidence_quote") or ""
    text = clean_document_text(clause)
    # Strip leading discourse markers that depend on prior context
    text = re.sub(r"^(?:During this time|At this time|Meanwhile|In addition|Also|Additionally|Furthermore),\s*", "", text, flags=re.I)
    if text and text[0].islower():
        text = text[0].upper() + text[1:]

    # Mask names/aliases/exact street address BEFORE checking grammar & length
    text = mask_place_names(text, place)
    # Convert unverified architectural present tense into documented design/history tense
    text = _reframe_temporal_history(text, fact)
    # Replace vague opening pronoun with concrete entity noun
    text = _de_pronoun_opening(text, fact)
    # Clean residual awkwardness
    text = re.sub(r"\s{2,}", " ", text).strip()
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    text = _ensure_period(text)
    text = _trim_to_word_limit(text)
    return text


def _fact_similarity(a: str, b: str) -> float:
    na = normalize(a)
    nb = normalize(b)
    if not na or not nb:
        return 0.0
    if SequenceMatcher(None, na, nb).ratio() > 0.78:
        return 1.0
    stop = {"this", "that", "with", "from", "were", "here", "site", "building", "their", "historic", "documented", "district", "venue", "bank", "church", "house", "museum", "theater", "park"}
    wa = {w for w in na.split() if len(w) >= 4 and w not in stop}
    wb = {w for w in nb.split() if len(w) >= 4 and w not in stop}
    if not wa or not wb:
        return 0.0
    overlap = len(wa & wb)
    return overlap / min(len(wa), len(wb))


def _compose_final_nudge(place: dict, facts: list[dict]) -> str | None:
    """Optional Final Nudge: direct non-leaking orientation using verified type/era/street block."""
    subject_type = infer_subject_type(place)
    noun = _subject_noun(subject_type)
    years = sorted({f["year"] for f in facts if f.get("clue_eligible") and f.get("year")})
    raw_loc = (place.get("site_location") or "").split(",")[0].strip()
    street_hint = ""
    if raw_loc:
        m = re.match(r"^(\d{3,5})(?:\s*[-–]\s*\d{1,5})?\s+(.+)$", raw_loc)
        if m:
            block = (int(m.group(1)) // 100) * 100
            street_name = m.group(2).strip()
            street_hint = f"near the {block} block of {street_name}"
        else:
            no_num = re.sub(r"^\d+[A-Za-z]?(?:[-–]\d+)?\s+", "", raw_loc).strip()
            if no_num:
                street_hint = f"along {no_num}"
    if years and street_hint:
        return f"Seek this {noun} connected to {years[0]} {street_hint}."
    if street_hint:
        return f"Seek this historic {noun} {street_hint}."
    if years:
        return f"Look closely for the historic {noun} linked to the year {years[0]}."
    return None


def compose_final_nudge_for_location(
    name: str,
    description: str = "",
    clues: list[str] | None = None,
) -> str | None:
    """Compute a safe, non-leaking optional Final Nudge from a stored Location record.

    Uses only the generic entity noun, earliest verified clue year, and (when present)
    a rounded 100-block street hint parsed from description metadata. Never reveals the
    official destination name or exact street number.
    """
    place = {"name": name or ""}
    # Detect optional "<address> · <story>" prefix emitted by _finish_place().
    desc = str(description or "").strip()
    if " · " in desc:
        head = desc.split(" · ", 1)[0].strip()
        if _ADDRESS_RE.search(head):
            place["site_location"] = head

    subject_type = infer_subject_type(place)
    noun = _subject_noun(subject_type)

    # Extract years strictly from already-validated clue strings.
    years: list[int] = []
    for clue in clues or []:
        if isinstance(clue, str):
            # A localized range such as [[m:1925]] is not a historical date.
            years.extend(int(y) for y in _EXACT_YEAR_RE.findall(re.sub(r"\[\[m:\d+\]\]", "", clue)))
    earliest = min(years) if years else None

    raw_loc = (place.get("site_location") or "").split(",")[0].strip()
    street_hint = ""
    if raw_loc:
        m = re.match(r"^(\d{3,5})(?:\s*[-–]\s*\d{1,5})?\s+(.+)$", raw_loc)
        if m:
            block = (int(m.group(1)) // 100) * 100
            street_name = m.group(2).strip()
            street_hint = f"near the {block} block of {street_name}"
        else:
            no_num = re.sub(r"^\d+[A-Za-z]?(?:[-–]\d+)?\s+", "", raw_loc).strip()
            if no_num:
                street_hint = f"along {no_num}"

    if earliest and street_hint:
        nudge = f"Seek this {noun} connected to {earliest} {street_hint}."
    elif street_hint:
        nudge = f"Seek this historic {noun} {street_hint}."
    elif earliest:
        nudge = f"Look closely for the historic {noun} linked to the year {earliest}."
    else:
        return None

    # Final leak check: never disclose official name or exact street address.
    norm_nudge = normalize(nudge)
    for term in concealed_terms(place):
        pat = _name_variants_regex(term)
        if pat and pat.search(norm_nudge):
            return None
    exact_addr = _exact_address_norm(place)
    if exact_addr and exact_addr in norm_nudge:
        return None
    return nudge


# --- Independent semantic & attribution validator ---

def _year_relationship_issues(clue: str, fact: dict) -> list[str]:
    """Catch date-to-relationship conflations like 'founded in 1913' or 'buried in 1885'."""
    issues: list[str] = []
    quote = fact.get("evidence_quote") or ""
    clue_years = _EXACT_YEAR_RE.findall(clue)
    quote_years = set(_EXACT_YEAR_RE.findall(quote))

    for year in clue_years:
        if year not in quote_years:
            issues.append(f"unsupported_year:{year}")
            continue
        # Extract tight local clause around the year to avoid cross-clause masking
        c_match = re.search(rf"[^.;,]{{0,35}}\b{year}\b[^.;,]{{0,35}}", clue)
        q_match = re.search(rf"(?:until|from|in|by|to)\s+(?:\d{{4}}\s+(?:to|and|-)\s+)?\b{year}\b", quote, re.I)
        c_win = c_match.group(0) if c_match else clue
        # Check the clause immediately preceding the year in the source quote
        q_clause = re.search(rf"([^.;,]{{0,55}}\b{year}\b)", quote)
        q_before = q_clause.group(1) if q_clause else quote
        q_full_match = re.search(rf"([^.;,]{{0,45}}\b{year}\b[^.;,]{{0,45}})", quote)
        q_win = q_full_match.group(1) if q_full_match else quote

        if _FOUNDING_VERBS.search(c_win) and _CONSTRUCTION_VERBS.search(q_win) and not _FOUNDING_VERBS.search(q_win):
            issues.append(f"year_relationship_mismatch:founding_vs_construction:{year}")
        if _CONSTRUCTION_VERBS.search(c_win) and _FOUNDING_VERBS.search(q_win) and not _CONSTRUCTION_VERBS.search(q_win):
            issues.append(f"year_relationship_mismatch:construction_vs_founding:{year}")
        if _BURIAL_VERBS.search(c_win):
            if _TERM_VERBS.search(q_before) and not _BURIAL_VERBS.search(q_before):
                issues.append(f"year_relationship_mismatch:burial_vs_term:{year}")
            elif q_match and _TERM_VERBS.search(q_win) and not re.search(rf"(?:buried|interred|laid to rest)\b[^.;,]{{0,25}}\b{year}\b", quote, re.I):
                issues.append(f"year_relationship_mismatch:burial_vs_term:{year}")
    return issues


def validate_clue(clue_text: str, fact: dict, place: dict) -> list[str]:
    """Independently validate one clue against its cited fact and place metadata.

    Returns a list of error codes (empty list == PASSED).
    """
    issues: list[str] = []
    if not isinstance(clue_text, str) or not clue_text.strip():
        return ["empty_clue"]

    text = clue_text.strip()
    if unanswered_clue(text) != text:
        issues.append("possible_answer")
    words = text.split()
    if len(words) < 6:
        issues.append("too_short")
    elif len(words) > MAX_CLUE_WORDS:
        issues.append("too_long")

    # Citation / wiki / boilerplate checks
    if _CITATION.search(text) or re.search(r"={2,}", text):
        issues.append("markup_artifact")
    if _BOILERPLATE_RE.search(text):
        issues.append("boilerplate_or_metadata")
    if _PROMO_RE.search(text):
        issues.append("promotional_copy")
    if _FIRST_PERSON_RE.search(text):
        issues.append("first_person_copy")
    if _REGISTRY_ONLY_RE.search(text):
        issues.append("registry_metadata")
    if _INDOOR_INSTRUCTION_RE.search(text):
        issues.append("requires_entering_building")

    # Grammar & completeness
    if not (text[0].isupper() or (text[0] in "\"“'" and len(text) > 1 and text[1].isupper())):
        issues.append("sentence_capitalization")
    if not text.endswith((".", "!", "?")):
        issues.append("missing_terminal_punctuation")
    if _BAD_ENDING_RE.search(text):
        issues.append("incomplete_sentence")
    if _BAD_MASK_RE.search(text):
        issues.append("malformed_masking")
    if text.count("(") != text.count(")") or text.count("“") != text.count("”"):
        issues.append("unbalanced_punctuation")
    if _DEPENDENT_OPENING_RE.search(text) or _GENERIC_PRONOUN_START_RE.search(text):
        issues.append("unanchored_pronoun_opening")
    if re.search(r"\bfrom those (?:police|protest|early|later)\b|\b(?:those|these)\s+(?:events|riots|years|meetings|shows)\b", text, re.I):
        issues.append("unanchored_demonstrative_reference")

    # Answer concealment (official name, aliases, acronyms, shortened venue form, exact address)
    norm_clue = normalize(text)
    for term in concealed_terms(place):
        if term.isupper() and len(term) <= 4 and " " not in term:
            if re.search(rf"\b{re.escape(term)}\b", text):
                issues.append(f"answer_disclosed:{term}")
        else:
            pat = _name_variants_regex(term)
            if pat and pat.search(norm_clue):
                issues.append(f"answer_disclosed:{term}")

    short_pat = _short_venue_pattern(place)
    if short_pat and short_pat.search(text):
        issues.append("alias_disclosed:short_name")

    target_addr = _exact_address_norm(place)
    if target_addr and target_addr in norm_clue:
        issues.append("address_disclosed")
    else:
        num, street = _street_number_and_name(place)
        if num and street and re.search(rf"\b{re.escape(num)}\s+{re.escape(street)}\b", norm_clue):
            issues.append("address_disclosed")

    # Attribution & scope integrity
    if not isinstance(fact, dict):
        issues.append("missing_fact")
        return sorted(set(issues))

    if fact.get("attribution_scope") in ("unrelated_person", "foreign_property", "boilerplate"):
        issues.append(f"attribution_error:{fact.get('attribution_scope')}")
    if fact.get("category") == "registry_metadata":
        issues.append("registry_metadata_fact")
    if fact.get("relationship") == "former_building" and _PRESENT_OBSERVATION_RE.search(text):
        issues.append("former_building_presented_as_current")
    if not fact.get("current_feature_verified") and _PRESENT_OBSERVATION_RE.search(text):
        issues.append("temporal_overclaim")

    # District vs single-building conflation check
    if infer_subject_type(place) == "historic_district":
        if re.search(r"\bthis (?:single )?(?:building|house|church|structure)\b", text, re.I):
            issues.append("district_building_conflation")

    # Year-to-relationship consistency
    issues.extend(_year_relationship_issues(text, fact))

    # Sensitive factual / physical / hallucination grounding check
    quote_lower = (fact.get("evidence_quote") or "").casefold()
    clue_lower = text.casefold()
    own_noun = _subject_noun(infer_subject_type(place)).casefold()
    for label, stems in _SENSITIVE_CLAIM_STEMS.items():
        # Allow the place's own generic entity noun introduced by safe masking (e.g. "this church")
        if label == own_noun or own_noun in stems:
            continue
        if any(re.search(rf"\b{re.escape(s)}\b", clue_lower) for s in stems):
            if not any(re.search(rf"\b{re.escape(s)}", quote_lower) for s in stems):
                issues.append(f"unsupported_claim:{label}")

    return sorted(set(issues))


def validate_clue_set(clue_records: list[dict], fact_map: dict[str, dict], place: dict) -> dict:
    """Validate a complete set of clues independently, including distinctness across clues."""
    results = []
    seen_texts: list[str] = []
    all_valid = True
    for idx, rec in enumerate(clue_records):
        text = rec.get("text") if isinstance(rec, dict) else rec
        fact_ids = rec.get("fact_ids") if isinstance(rec, dict) else []
        fact = fact_map.get(fact_ids[0]) if fact_ids else None
        issues = validate_clue(text, fact, place)
        if any(_fact_similarity(text, prev) >= 0.65 for prev in seen_texts):
            issues.append("duplicate_or_overlapping_fact")
        seen_texts.append(text or "")
        if issues:
            all_valid = False
        results.append({"slot": idx + 1, "text": text, "valid": not issues, "issues": sorted(set(issues))})
    return {
        "valid": all_valid and len(clue_records) == 3,
        "count": len(clue_records),
        "results": results,
    }


# --- Orchestration: select, compose, validate, targeted rewrite ---

def _rank_facts_for_slot(facts: list[dict], theme: str) -> list[dict]:
    eligible = [f for f in facts if f.get("clue_eligible")]

    def _key(f: dict) -> tuple:
        rel = f.get("relationship")
        cat = f.get("category")
        is_arch = cat == "architectural_history"
        is_sub = f.get("attribution_scope") == "sub_feature"
        has_year = f.get("year") is not None
        t_score = _theme_score(f.get("clause") or f.get("evidence_quote") or "", theme)
        # Prefer property/district-level rich facts before sub-features; reward themes & dates
        return (
            not is_sub,
            t_score,
            rel in ("significance_rank", "founded", "financed", "hosted", "former_use", "area_size", "district_designated"),
            has_year,
            is_arch,
            -len((f.get("clause") or "").split()),
        )

    return sorted(eligible, key=_key, reverse=True)


def build_verified_clues(place: dict, theme: str = "", used: set[str] | None = None, facts: list[dict] | None = None) -> dict:
    """End-to-end structured fact -> constrained composition -> independent validation.

    Never drops the location. Returns explicit status and traceability for every clue.
    """
    used = set(used or ())
    if facts is None:
        facts = extract_facts(place, theme=theme)
    fact_map = {f["id"]: f for f in facts}
    ranked = _rank_facts_for_slot(facts, theme)

    # Order architectural facts last (Clue 3) when enough non-architectural facts exist
    narrative = [f for f in ranked if f.get("category") != "architectural_history"]
    arch = [f for f in ranked if f.get("category") == "architectural_history"]

    slot_candidates = [
        narrative + arch,          # Clue 1: thematic / cultural discovery
        narrative + arch,          # Clue 2: distinctive historical story
        arch + narrative,          # Clue 3: documented architecture/observation (or 3rd historical fact)
    ]

    chosen_clues: list[dict] = []
    rejected_attempts: list[dict] = []
    used_fact_ids: set[str] = set()
    used_texts: list[str] = list(used)

    for slot_idx in range(3):
        picked = None
        for fact in slot_candidates[slot_idx]:
            if fact["id"] in used_fact_ids:
                continue
            candidate_text = compose_clue_from_fact(fact, place, slot=slot_idx + 1)
            issues = validate_clue(candidate_text, fact, place)
            if any(_fact_similarity(candidate_text, prev) >= 0.65 for prev in used_texts):
                issues.append("duplicate_or_overlapping_fact")
            if issues:
                rejected_attempts.append({
                    "slot": slot_idx + 1,
                    "fact_id": fact["id"],
                    "candidate": candidate_text,
                    "issues": sorted(set(issues)),
                })
                continue
            picked = {
                "slot": slot_idx + 1,
                "text": candidate_text,
                "fact_ids": [fact["id"]],
                "category": fact["category"],
                "relationship": fact["relationship"],
                "temporal_scope": fact["temporal_scope"],
                "current_feature_verified": fact["current_feature_verified"],
                "source_url": fact["source_url"],
                "evidence_quote": fact["evidence_quote"],
                "validation_issues": [],
            }
            used_fact_ids.add(fact["id"])
            used_texts.append(candidate_text)
            break
        if picked:
            chosen_clues.append(picked)

    # Sort so architectural observation always lands in slot 3 when present
    non_arch_clues = [c for c in chosen_clues if c["category"] != "architectural_history"]
    arch_clues = [c for c in chosen_clues if c["category"] == "architectural_history"]
    ordered_clues = non_arch_clues + arch_clues
    for idx, c in enumerate(ordered_clues, start=1):
        c["slot"] = idx

    validation = validate_clue_set(ordered_clues, fact_map, place)
    eligible_count = sum(1 for f in facts if f.get("clue_eligible"))
    if len(ordered_clues) == 3 and validation["valid"]:
        status = "complete_verified"
    elif ordered_clues:
        status = "partial_verified"
    elif eligible_count == 0:
        status = "needs_evidence"
    else:
        status = "needs_review"

    return {
        "name": place.get("name"),
        "subject_type": infer_subject_type(place),
        "status": status,
        "location_retained": True,
        "clues": [c["text"] for c in ordered_clues],
        "clue_records": ordered_clues,
        "final_nudge": _compose_final_nudge(place, facts),
        "facts": facts,
        "eligible_fact_count": eligible_count,
        "validation": validation,
        "rejected_attempts": rejected_attempts,
    }
