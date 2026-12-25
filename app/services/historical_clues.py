"""Evidence-ranked historical clue candidates."""

import re
from .historical_evidence import normalize, sentences
from .historical_attribution import audit_clue

HISTORICAL = re.compile(
    r"\b(?:opened|founded|established|constructed|"
    r"built|operated|occupied|hosted|housed|"
    r"organized|performed|resided|served|"
    r"consulted|advanced|became|moved|"
    r"designated|community|activism|"
    r"liberation|rights|history)\b", re.I
)

CONTEXT = re.compile(
    r"\b(?:this lack of|as part of the project|"
    r"one standout example|though many historic|"
    r"expected to be|plans to|was also featured|"
    r"likely eligible|intends to recognize)\b",
    re.I
)

DEPENDENT = re.compile(
    r"^(?:this|these|those|such|it|they|"
    r"as the need|over the years)\b", re.I
)

def aliases(place):
    names = [
        place.get("name", ""),
        *place.get("aliases", [])
    ]

    result = set()

    for name in names:
        name = re.sub(
            r"^former\s+", "", name, flags=re.I
        ).strip()

        if not name:
            continue

        result.add(name)

        words = re.findall(r"[A-Za-z]+", name)
        if len(words) >= 3:
            result.add("".join(w[0] for w in words))

    return sorted(result, key=len, reverse=True)


def candidate_sentences(place):
    names = aliases(place)
    address = normalize(place.get("site_location"))
    candidates = []

    for block in place.get("attributed_evidence", []):
        for sentence in sentences(block):
            sentence = sentence.strip()
            text = normalize(sentence)
            words = sentence.split()

            if not 8 <= len(words) <= 55:
                continue

            if CONTEXT.search(sentence):
                continue

            if DEPENDENT.search(sentence):
                continue

            if not HISTORICAL.search(sentence):
                continue

            if address and address in text:
                continue

            if any(
                f" {normalize(name)} " in f" {text} "
                for name in names
            ):
                continue

            if audit_clue(place, sentence):
                continue

            score = (
                3 * bool(re.search(r"\b(?:18|19|20)\d{2}\b", sentence))
                + 2 * len(HISTORICAL.findall(sentence))
            )

            candidates.append({
                "text": sentence,
                "source_url": place.get("url"),
                "source_passage": block,
                "score": score,
            })

    return sorted(
        candidates,
        key=lambda item: -item["score"]
    )


def select(place, count=3):
    selected = []
    seen = set()

    for item in candidate_sentences(place):
        key = normalize(item["text"])

        if key in seen:
            continue

        seen.add(key)
        selected.append(item)

        if len(selected) == count:
            break

    return selected
