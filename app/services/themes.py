"""Shared subject matching for discovery, eligibility and ranking."""
from functools import lru_cache
import re
import unicodedata

# Alternate forms broaden discovery. Each requested subject must still match.
FORMS = {
    "women": "women woman female females feminism feminist feminists suffragist suffragists suffragette suffragettes suffrage",
    "men": "men man male males",
    "lgbt": "lgbt lgbtq lgbtqi lgbtqia queer gay gays lesbian lesbians bisexual bisexuals transgender intersex homophile",
    "lesbian": "lesbian lesbians dyke",
    "gay": "gay gays",
    "transgender": "transgender",
    "protest": "protest protests protesting protested protesters protestors demonstration demonstrations",
    "riot": "riot riots rioting",
    "march": "march marches marching marched",
    "minority": "minority minorities",
    "music": "music musical musician musicians",
    "art": "art arts artist artists artwork",
    "labor": "labor labour union unions worker workers",
}
# Avoid stripping short subjects, cultural terms, or types of places.
FILLER = set("a an the of in and for to history historic historical landmarks landmark sites site places spots locations hunt tour walk".split())


def tokens(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.findall(r"[^\W_]+", re.sub(r"['’]s\b", "", text))


@lru_cache(maxsize=256)
def groups(theme):
    subjects = []
    for word in tokens(theme):
        if word in FILLER:
            continue
        # Check for LGBT synonyms and unify
        if word in ("queer", "lgbt", "lgbtq", "lgbtqi", "lgbtqia"):
            word = "lgbt"
        # Check for Women synonyms and unify
        if word in ("woman", "women", "female", "females", "feminism", "feminist", "suffragist", "suffragette"):
            word = "women"

        forms = next((v.split() for k, v in FORMS.items() if k not in ("lgbt", "women") and word in v.split()), None)
        if word in FORMS:
            forms = FORMS[word].split()
        if not forms:
            root = word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word
            forms = [root, root + "s"]
        group = frozenset(forms)
        if group not in subjects:
            subjects.append(group)
    # Two expressly listed subjects can each supply stops. Unjoined
    # modifiers still qualify the same stop (e.g. Black women's history).
    if len(subjects) == 2 and ("&" in theme or {"and", "or"} & set(tokens(theme))):
        return (subjects[0] | subjects[1],)
    return tuple(subjects)


def terms(theme):
    return set().union(*groups(theme))


def discovery_terms(theme):
    # Related subjects can surface a record for review, never qualify it.
    words = terms(theme)
    requested = words.copy()
    for forms in FORMS.values():
        if requested.intersection(forms.split()):
            words.update(forms.split())
    return words


def retained_text(place):
    """Return unique historical text retained from public sources."""
    texts = []
    for source in place.get("evidence_sources") or []:
        if not isinstance(source, dict):
            continue
        for field in ("summary", "description", "overview",
                      "website_evidence"):
            value = source.get(field)
            if isinstance(value, str) and value.strip():
                value = value.strip()
                if value not in texts:
                    texts.append(value)
    return texts


def evidence(place, theme):
    """Count exact subject matches without treating addresses or access as history."""
    tags = place.get("tags") or {}
    title = re.sub(r"\b\w+ (street|avenue|road|lane|boulevard)\b", "", place["name"], flags=re.I)
    details = [place.get(k) or "" for k in ("kind", "description", "summary", "overview", "wikidata_description")]
    details.extend(retained_text(place))
    details.extend(place.get("categories") or [])
    details.extend(place.get("topics") or [])
    for k in ("historic", "heritage", "tourism", "leisure", "natural", "amenity", "artwork_type",
              "memorial", "building", "description", "inscription", "community_centre:for",
              "social_facility:for", "subject", "cuisine", "music"):
        if tags.get(k) and tags[k] != "no":
            details.append(tags[k])
    subjects = groups(theme)
    if theme.casefold() == "black history":
        # Avoid matching a color or surname in a title or description.
        subject = " ".join([title, *details])
        return int(bool(re.search(
            r"\b(?:african[ -]americans?|afro[ -](?:american|caribbean|latino)|blacks|"
            r"underground railroad|enslaved africans?|african slavery|black (?:history|people|women|men|community|communities|residents|families|"
            r"artists?|culture|leaders?|activists?|americans?|civil rights|freedom|feminists?|"
            r"panthers?|lives matter|heritage|church|soldiers?|musicians?|writers?))\b", subject, re.I)))
    # A historical performance label does not identify a performer as a woman.
    detail = re.sub(r"\bfemale impersonators?\b", "", " ".join(details), flags=re.I)
    descriptive = set(tokens(detail))
    named = set(tokens(title))
    strengths = []
    for group in subjects:
        dedicated = any(tags.get(term) in ("primary", "only", "yes") for term in group
                        if term not in ("female", "male"))
        if dedicated or group & descriptive:
            strengths.append(1)
        elif group & named:
            strengths.append(.75)
        else:
            return 0
    return sum(strengths) / len(strengths) if strengths else 0
