"""Property-specific historical evidence records."""

import hashlib
import json

def evidence_record(place, passage, source_url, scope):
    if not isinstance(passage, str) or not passage.strip():
        raise ValueError("Missing documentary passage")

    if not place.get("public_id"):
        raise ValueError("Missing public property identity")

    if not source_url.startswith(("https://", "http://")):
        raise ValueError("Missing documentary source")

    if scope not in ("property", "organization", "review"):
        raise ValueError("Invalid evidence scope")

    record = {
        "property_id": place["public_id"],
        "property_address": place.get("site_location"),
        "source_url": source_url,
        "passage": passage.strip(),
        "scope": scope,
    }

    record["evidence_id"] = hashlib.sha256(
        json.dumps(
            record, sort_keys=True,
            ensure_ascii=False
        ).encode()
    ).hexdigest()

    return record


def merge_records(*collections):
    result = {}

    for collection in collections:
        for record in collection or []:
            if isinstance(record, dict) and record.get("evidence_id"):
                result[record["evidence_id"]] = record

    return list(result.values())


def property_passages(place):
    identity = place.get("public_id")
    if not identity:
        return []
    return list(dict.fromkeys(
        r["passage"].strip()
        for r in place.get("historical_evidence") or []
        if isinstance(r, dict)
        and r.get("property_id") == identity
        and r.get("scope") == "property"
        and isinstance(r.get("source_url"), str)
        and r["source_url"].startswith(("https://", "http://"))
        and isinstance(r.get("passage"), str)
        and r["passage"].strip()
    ))
