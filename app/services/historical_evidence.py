"""Property-specific historical evidence preparation."""

import re
import unicodedata

ADDRESS = re.compile(
    r"\b\d{1,5}\s+"
    r"(?:(?:NE|NW|SE|SW|N|S|E|W)\.?\s+)?"
    r"(?:[\w.'’-]+\s+){1,6}"
    r"(?:Street|St|Avenue|Ave|Road|Rd|"
    r"Boulevard|Blvd|Drive|Dr|Lane|Ln|Place|Pl)\b",
    re.I
)

BOILERPLATE = re.compile(
    r"view full size image|jump to content|"
    r"access the .{0,100} national register listing|"
    r"photo courtesy|sign.up for project updates|"
    r"copyright|report an accessibility concern",
    re.I
)

def normalize(value):
    value = unicodedata.normalize("NFKC", value or "")
    value = value.casefold()
    value = re.sub(
        r"(\d+)\s+(st|nd|rd|th)\b", r"\1\2", value
    )
    for long, short in (
        ("street", "st"), ("avenue", "ave"),
        ("road", "rd"), ("boulevard", "blvd"),
        ("drive", "dr"), ("lane", "ln"),
        ("place", "pl"),
    ):
        value = re.sub(r"\b"+long+r"\b", short, value)
    return " ".join(re.findall(r"\w+", value))

def sentences(text):
    text = re.sub(r"\[\s*\d+\s*\]", "", text)
    text = re.sub(r"\s+([,.;:])", r"\1", text)
    text = re.sub(r"\s+", " ", text).strip()

    # Protect common abbreviations during sentence splitting.
    text = re.sub(
        r"\b(?:St|Ave|Rd|Dr|Mr|Mrs|Ms|Sr|Jr)\.",
        lambda m: m.group().replace(".", "\u2024"),
        text
    )

    return [
        s.replace("\u2024", ".").strip()
        for s in re.split(r"(?<=[.!?])\s+", text)
    ]

def prepare(place):
    raw = place.get("documentary_evidence") or ""
    address = normalize(place.get("site_location"))
    name = normalize(place.get("name"))

    names = [name] + [
        normalize(a) for a in place.get("aliases", [])
        if isinstance(a, str)
    ]
    names = [n for n in names if len(n.split()) >= 2]

    accepted = []
    review = []
    anchored = False

    for sentence in sentences(raw):
        normalized = normalize(sentence)

        addresses = {
            normalize(m.group())
            for m in ADDRESS.finditer(sentence)
        }

        foreign = addresses - {address}
        direct = (
            bool(address and address in normalized)
            or any(n in normalized for n in names)
        )

        if foreign:
            anchored = False
            review.append({
                "text": sentence,
                "reason": "other address requires attribution"
            })
            continue

        if BOILERPLATE.search(sentence):
            review.append({
                "text": sentence,
                "reason": "page furniture or navigation"
            })
            continue

        if direct:
            anchored = True

        if (
            not anchored
            or len(sentence.split()) < 7
            or not sentence[:1].isupper()
            or not sentence.endswith((".", "!", "?"))
        ):
            review.append({
                "text": sentence,
                "reason": "incomplete or unanchored passage"
            })
            continue

        accepted.append(sentence)

    return {
        "raw_documentary_evidence": raw,
        "property_evidence": accepted,
        "review_passages": review,
    }

def clue_issues(place, clue):
    issues = []
    text = normalize(clue)
    address = normalize(place.get("site_location"))

    if address and address in text:
        issues.append("destination address disclosed")

    if BOILERPLATE.search(clue):
        issues.append("page furniture")

    if not clue[:1].isupper():
        issues.append("incomplete sentence")

    if re.search(r"\[\s*\d+\s*\]", clue):
        issues.append("citation artifact")

    return issues
