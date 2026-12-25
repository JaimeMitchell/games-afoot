"""Attribute documentary passages to physical properties."""

import re
from .historical_evidence import (
    normalize, ADDRESS, BOILERPLATE, clue_issues
)

def attributed_blocks(place, related):
    address = normalize(place.get("site_location"))
    foreign_addresses = {
        normalize(p.get("site_location"))
        for p in related
        if p.get("public_id") != place.get("public_id")
    } - {address, ""}

    accepted = []
    review = []

    for match in place.get("structured_matches", []):
        text = match["text"]
        normalized = normalize(text)

        if BOILERPLATE.search(text) or len(text.split()) < 15:
            continue

        if any(a in normalized for a in foreign_addresses):
            review.append({
                "text": text,
                "reason": "multiple property identities"
            })
            continue

        if foreign_addresses and not match["address_match"]:
            review.append({
                "text": text,
                "reason": "requires physical-property attribution"
            })
            continue

        if not (
            match["address_match"]
            or match["name_match"]
            or match["heading_match"]
        ):
            continue

        accepted.append(text)

    return accepted, review


def mask_address(text, place):
    address = normalize(place.get("site_location"))

    def replace(match):
        if normalize(match.group()) == address:
            return "this property"
        return match.group()

    return ADDRESS.sub(replace, text)


def audit_clue(place, clue):
    issues = clue_issues(place, clue)
    normalized = normalize(clue)

    names = [
        place.get("name", ""),
        *place.get("aliases", [])
    ]

    for name in names:
        name = normalize(name).removeprefix("former ")

        if name and f" {name} " in f" {normalized} ":
            issues.append("answer disclosed")

    return sorted(set(issues))
