"""Shared subject matching for discovery, eligibility and ranking."""
from functools import lru_cache
import re
import unicodedata

# Alternate forms broaden discovery. Each requested subject must still match.
FORMS = {
    "women": "women woman female females feminism feminisms feminist feminists suffragist suffragists suffragette suffragettes suffrage womanist womanism",
    "men": "men man male males",
    "lgbt": "lgbt lgbtq lgbtqi lgbtqia lgbtqia2s glbt queer gay gays lesbian lesbians bisexual bisexuals transgender intersex homophile transsexual transvestite dyke dykes bisexuality homosexuality lesbianism asexual pansexual nonbinary genderqueer genderfluid",
    "lesbian": "lesbian lesbians dyke dykes lesbianism",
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
_LGBT_LABELS = {"lgbt", "lgbtq", "lgbtqi", "lgbtqia", "lgbtqia2s", "glbt", "queer"}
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
        if word in _LGBT_LABELS:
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


# Documentary connections are intentionally distinct from search vocabulary.
# These are positive, contextual signals; age and current operating status are
# not thematic evidence requirements. Mere category proximity is never enough.
_SHARED_CULTURE = (
    r"\b(?:sex[- ]work(?:ers?|er[- ]led)?|sex[- ]workers?[’']? rights|"
    r"prostitutes?[’']? rights|sexual liberation|"
    r"reproductive (?:rights|justice|freedom)|intersectional feminis(?:m|ts?)|"
    r"women[’']?s[- ]rights|rights of women)\b"
)
_COMMUNITY_PATTERNS = {
    "women": re.compile(
        _SHARED_CULTURE + r"|\b(?:lesbians?|lesbianism|dykes? (?:march|history|culture|community|activism|nights?)|"
        r"wom[ae]n(?:[’']s)?[- ](?:suffrage|rights|liberation|history|voters|movement|equality)|"
        r"suffragists?|suffragettes?|equal rights amendment|riot grrrls?|metoo|me too movement|"
        r"(?:founded|organized|established|led) by women|abortion (?:rights|access|funds?)|"
        r"access to (?:safe |legal )?abortion|birth[- ]control|contraceptive access|"
        r"reproductive (?:health care|healthcare|autonomy)|"
        r"domestic violence advocacy|gender equality|women[’']s liberation)\b", re.I
    ),
    "lgbt": re.compile(
        _SHARED_CULTURE + r"|\b(?:gay liberation|same[- ]sex|non[- ]binary|"
        r"trans[- ](?:community|communities|culture|history|rights|people|women|men|youth|"
        r"artists?|activists?|organizers?|pride|visibility|liberation|led|owned|advocacy|health|"
        r"day of (?:remembrance|visibility))|"
        r"bdsm|(?:workshops?|panels?|discussions?) (?:on|about) kink|"
        r"(?:leather|s/m|kink)[- ](?:community|communities|culture|clubs?|bars?|"
        r"movement|scene|history|activism|pride|nights?|socials?|workshops?|meetups?|events?|"
        r"education|festivals?|gatherings?|contests?)|leathermen|leatherwomen|"
        r"drag (?:community|culture|performers?|balls?|shows?|history)|"
        r"homophile movement|aids activism|aids memorial)\b", re.I
    ),
    "black": re.compile(
        r"\b(?:african[ -]americans?|afro[ -]?(?:americans?|caribbean|latin[oaex]s?)|"
        r"african diaspora|afrofuturism|juneteenth|harlem renaissance|blacks|"
        r"naacp|historically black (?:colleges?|universit(?:y|ies)|institutions?|schools?|"
        r"neighborhoods?|districts?|towns?|communities|congregations?)|hbcus?|african methodist episcopal|"
        r"national association for the advancement of colored people|national urban league|"
        r"underground railroad|enslaved africans?|african slavery|"
        r"(?:american |u\.s\. )?civil rights movement|southern christian leadership conference|"
        r"racial segregation|racial equality|jim crow|racial integration|"
        r"black[- ](?:owned|led|operated|bank|business(?:es)?|citizens|history|people|women|men|"
        r"neighbors?|youth|children|educators?|teachers?|voters?|veterans?|workers?|"
        r"creators?|authors?|poets?|filmmakers?|performers?|designers?|chefs?|"
        r"activism|feminism|liberation|power movement|mutual aid|excellence|joy|"
        r"theat(?:er|re)|music|cultural|festivals?|entrepreneurship|wall street|"
        r"lesbians?|gays?|queer|trans|transgender|bisexuals?|abolitionists?|suffragists?|"
        r"suffragettes?|entrepreneurs?|organizers?|community|communities|residents|families|"
        r"artists?|artistry|arts|culture|leaders?|activists?|americans?|civil rights|freedom|feminists?|"
        r"panthers?|lives matter|heritage|church|soldiers?|musicians?|writers?|"
        r"creatives?|professionals?|students?|organisations?|organizations?|dance|film|hip[- ]hop|jazz))\b", re.I
    ),
}

# Eight bounded query families per community. Multi-term OR queries keep
# contemporary and intersectional topics in the first search, not at the tail
# of a long sequence that might exceed the generation deadline.
COMMUNITY_QUERY_GROUPS = {
    "women": (
        ("women's history", "women", "women's rights", "feminism", "intersectional feminism", "women's liberation", "suffrage", "reproductive rights", "lesbian", "sex worker"),
        ("women's suffrage", "suffragist", "equal rights amendment", "first-wave feminism", "second-wave feminism", "third-wave feminism", "fourth-wave feminism", "riot grrrl", "MeToo"),
        ("reproductive justice", "abortion rights", "reproductive freedom", "birth control", "women's health"),
        ("lesbian history", "dyke march", "lesbian community", "Black feminist"),
        ("sex worker rights", "sex workers", "sexual liberation", "sex work history"),
        ("YWCA", "women's club", "women's center", "women's shelter"),
        ("women-owned", "woman-owned", "women artists", "female physician", "women's labor"),
        ("intersectional feminism", "women's activism", "women's community", "womanist"),
    ),
    "lgbt": (
        ("LGBTQ", "LGBT", "queer", "lesbian", "gay", "bisexual", "transgender", "intersex", "kink", "BDSM", "leather community", "sexual liberation", "sex worker", "women's rights", "intersectional feminism"),
        ("gay bar", "queer nightlife", "drag", "ballroom culture", "gay club"),
        ("lesbian", "dyke march", "lesbian bar", "lesbian activism"),
        ("transgender", "trans rights", "intersex", "nonbinary", "bisexual", "genderqueer"),
        ("bathhouse", "leather culture", "BDSM", "kink", "sexual liberation"),
        ("sex worker rights", "sex workers", "intersectional feminism", "women's rights", "reproductive justice"),
        ("Pride", "queer community", "LGBT community center", "gay liberation"),
        ("AIDS memorial", "AIDS activism", "homophile", "queer arts", "queer cultural center"),
    ),
    "black": (
        ("African American", "Black history", "Black culture", "Black community", "Black-owned", "Black Lives Matter", "Black arts", "Black women", "Juneteenth", "NAACP", "Black-led", "Black artists"),
        ("Black history", "Underground Railroad", "abolitionist", "African diaspora"),
        ("civil rights", "NAACP", "Black freedom", "racial justice", "Black Lives Matter"),
        ("Black women", "Black feminism", "Black lesbian", "Black queer", "Black trans"),
        ("AME church", "Black church", "Black community center", "Black organization"),
        ("Black-owned", "Black-owned business", "Black entrepreneurs", "Black-led"),
        ("Black artists", "Black music", "Black theater", "Afrofuturism", "Black arts", "Black jazz", "Black hip-hop", "Black film"),
        ("Juneteenth", "historically Black college", "Black activism", "African American culture", "Black youth", "Black mutual aid"),
    ),
}


def community_subjects(theme):
    """Return broad communities relevant to discovery, not eligibility."""
    words = set(tokens(theme))
    result = []
    if words & set(FORMS["lgbt"].split()):
        result.append("lgbt")
    if words & {"black", "african", "afro"}:
        result.append("black")
    if words & set(FORMS["women"].split()):
        result.append("women")
    return result


def broad_community(theme):
    """A broad community/culture theme, not a narrower custom search."""
    words = set(tokens(theme)) - FILLER - {
        "culture", "cultural", "contemporary", "modern", "current", "heritage"
    }
    if words in ({"black"}, {"african", "american"}):
        return "black"
    if words and words <= set(FORMS["women"].split()):
        return "women"
    if words and words <= _LGBT_LABELS:
        return "lgbt"
    return None


def _community_for_group(group):
    if group == frozenset(FORMS["women"].split()):
        return "women"
    if group == frozenset(FORMS["lgbt"].split()):
        return "lgbt"
    if group == frozenset(("black", "blacks")):
        return "black"
    return None


def _contextual_text(value):
    value = unicodedata.normalize("NFKC", value).replace("_", " ").replace("‐", "-")
    value = re.sub(r"\bgay (?:street|avenue|road|lane|boulevard)\b", "", value, flags=re.I)
    value = re.sub(r"\b(?:van|von)[\s-]+dykes?\b", "", value, flags=re.I)
    return re.sub(r"\bfemale impersonators?\b", "", value, flags=re.I)


def _documented_parts(place):
    values = [place.get(k) for k in (
        "kind", "description", "summary", "overview", "wikidata_description",
        "documentary_evidence",
    )]
    values.extend(retained_text(place))
    values.extend(place.get("categories") or [])
    values.extend(place.get("topics") or [])
    tags = place.get("tags") or {}
    for k in ("historic", "heritage", "tourism", "leisure", "natural", "amenity",
              "artwork_type", "memorial", "building", "description", "inscription",
              "community_centre:for", "social_facility:for", "subject", "cuisine", "music"):
        if tags.get(k) and tags[k] != "no":
            values.append(tags[k])
    # Don't manufacture phrases such as "Black artists" across two fields.
    return _contextual_text(" | ".join(v for v in values if isinstance(v, str)))


def _community_strength(key, title, detail, tags):
    group = (frozenset(FORMS[key].split()) if key != "black"
             else frozenset())
    pattern = _COMMUNITY_PATTERNS[key]
    dedicated = any(tags.get(term) in ("primary", "only", "yes") for term in group
                    if term not in ("female", "male"))
    if key == "black":
        dedicated = any(tags.get(term) == "yes" for term in ("black_owned", "black_led"))
        dedicated |= any(str(tags.get(k, "")).casefold() == "black"
                         for k in ("community_centre:for", "social_facility:for", "subject"))
    if key == "women":
        dedicated |= any(tags.get(term) == "yes" for term in ("women_owned", "women_led"))
    if dedicated or pattern.search(detail) or group.intersection(tokens(detail)):
        return 1.0
    if pattern.search(title) or group.intersection(tokens(title)):
        return .75
    return 0.0


def documentary_community_match(place, theme):
    """For former mapped sites: require a documentary thematic connection, not a name alone."""
    community = broad_community(theme)
    if community is None:
        return False
    tags = place.get("tags") or {}
    detail = _contextual_text(" | ".join(
        v for v in [place.get("summary"), place.get("overview"), place.get("description"),
                    place.get("wikidata_description"),
                    place.get("documentary_evidence"), tags.get("description"),
                    tags.get("inscription"), *retained_text(place)]
        if isinstance(v, str)))
    return bool(_community_strength(community, "", detail, {}))


def describes_community(text):
    """Check a single public account with the same vocabulary as eligibility."""
    detail = _contextual_text(text)
    return any(_community_strength(subject, "", detail, {}) for subject in _COMMUNITY_PATTERNS)


def discovery_phrases(theme):
    """Bounded broad search terms; related terms only produce leads."""
    community = broad_community(theme)
    return COMMUNITY_QUERY_GROUPS[community][0] if community else ()


def map_discovery_patterns(theme):
    """POSIX-compatible patterns from normalized terms and specific phrases."""
    patterns = set(terms(theme))
    community = broad_community(theme)
    if community:
        for family in COMMUNITY_QUERY_GROUPS[community]:
            for phrase in family:
                words = tokens(phrase)
                if len(words) > 1:
                    if phrase.startswith("women's "):
                        words[0] = "women(['’]?s)?"
                    patterns.add("[-_ ’']+".join(words))
                elif words and words[0] in {
                    "juneteenth", "afrofuturism", "suffrage", "suffragist",
                    "feminist", "lesbian", "transgender", "intersex", "bisexual",
                    "queer", "dyke", "bdsm", "kink", "naacp", "womanist", "homophile", "metoo",
                }:
                    patterns.add(words[0])
    return sorted(patterns)


def retained_text(place):
    """Return unique historical text retained from public sources."""
    from .historical_records import property_passages
    texts = property_passages(place)
    for source in place.get("evidence_sources") or []:
        if not isinstance(source, dict):
            continue
        for field in ("summary", "description", "overview",
                      "documentary_evidence", "website_evidence"):
            if field == "website_evidence" and source.get("documentary_evidence"):
                continue  # A filtered account is available without the rest of the site's listings.
            value = source.get(field)
            if isinstance(value, str) and value.strip():
                value = value.strip()
                if value not in texts:
                    texts.append(value)
    return texts


def evidence(place, theme):
    """Evaluate each requested subject; an intersection must match every group."""
    tags = place.get("tags") or {}
    title = _contextual_text(re.sub(
        r"\b\w+ (street|avenue|road|lane|boulevard)\b", "",
        str(place.get("name") or ""), flags=re.I))
    detail = _documented_parts(place)
    community = broad_community(theme)
    if community:
        return _community_strength(community, title, detail, tags)

    strengths = []
    for group in groups(theme):
        key = _community_for_group(group)
        if key:
            strength = _community_strength(key, title, detail, tags)
        else:
            # Explicit "and/or" lists are represented as a union by groups().
            # Match complete community groups contextually, then other subjects.
            contextual = []
            remaining = set(group)
            for subject, members in (
                ("women", set(FORMS["women"].split())),
                ("lgbt", set(FORMS["lgbt"].split())),
                ("black", {"black", "blacks"}),
            ):
                if members <= remaining:
                    contextual.append(_community_strength(subject, title, detail, tags))
                    remaining -= members
            dedicated = any(tags.get(term) in ("primary", "only", "yes")
                            for term in remaining if term not in ("female", "male"))
            if dedicated or remaining.intersection(tokens(detail)):
                contextual.append(1.0)
            elif remaining.intersection(tokens(title)):
                contextual.append(.75)
            strength = max(contextual, default=0.0)
        if not strength:
            return 0.0
        strengths.append(strength)
    return sum(strengths) / len(strengths) if strengths else 0.0
