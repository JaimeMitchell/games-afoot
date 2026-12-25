"""Recover multi-source documentary evidence for unresolved benchmark locations.

Reads games-afoot-repaired-evidence.json (or any JSON list of benchmark places),
runs evidence_recovery strictly on unresolved locations (retaining all 39/39),
runs fact_pipeline.build_verified_clues() across all locations, and writes both:
  - recovered evidence JSON
  - fact-pipeline validation report JSON
"""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import time

from app.services import evidence_recovery as er
from app.services import fact_pipeline as fp


def _load_records(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        for key in ("locations", "records", "places"):
            if isinstance(data.get(key), list):
                return [r for r in data[key] if isinstance(r, dict)]
        return []
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True, help="Path to games-afoot-repaired-evidence.json")
    parser.add_argument("--out-evidence", type=Path, default=Path.home() / "Desktop/games-afoot-recovered-evidence-v2.json")
    parser.add_argument("--out-report", type=Path, default=Path.home() / "Desktop/games-afoot-fact-pipeline-report-v2.json")
    parser.add_argument("--per-place-seconds", type=float, default=12.0)
    args = parser.parse_args()

    records = _load_records(args.input)
    nps_index = er.load_nps_index()

    recovered: list[dict] = []
    report_rows: list[dict] = []
    statuses = Counter()
    recovered_count = 0

    for item in records:
        place = {
            "name": item.get("name") or item.get("answer") or "",
            "site_location": item.get("site_location") or item.get("address") or "",
            "city": item.get("city") or "",
            "state": item.get("state") or "",
            "locality": item.get("locality") or "",
            "latitude": item.get("latitude"),
            "longitude": item.get("longitude"),
            "aliases": item.get("aliases") or [],
            "source_url": item.get("source_url") or item.get("url") or "",
            "website": item.get("website") or "",
            "theme": item.get("theme") or "",
            "passages": item.get("passages") or [],
            "evidence": item.get("evidence") or [],
            "documentary_evidence": item.get("documentary_evidence") or "",
            "overview": item.get("overview") or "",
            "summary": item.get("summary") or "",
        }
        initial = fp.build_verified_clues(place, theme=place["theme"])
        if initial["status"] != "complete_verified":
            place = er.recover_evidence_for_place(
                place,
                nps_index=nps_index,
                deadline=time.monotonic() + args.per_place_seconds,
            )
            if place.get("recovery_sources"):
                recovered_count += 1
        final = fp.build_verified_clues(place, theme=place["theme"])
        statuses[final["status"]] += 1
        recovered.append(place)
        report_rows.append({
            "name": final["name"],
            "theme": place["theme"],
            "status": final["status"],
            "location_retained": final["location_retained"],
            "eligible_fact_count": final["eligible_fact_count"],
            "recovery_sources": place.get("recovery_sources") or [],
            "clues": final["clues"],
            "final_nudge": final["final_nudge"],
            "validation_valid": final["validation"]["valid"],
        })

    args.out_evidence.parent.mkdir(parents=True, exist_ok=True)
    args.out_evidence.write_text(json.dumps(recovered, indent=2, ensure_ascii=False), encoding="utf-8")
    args.out_report.write_text(json.dumps({
        "total": len(report_rows),
        "retained": sum(1 for r in report_rows if r["location_retained"]),
        "places_with_new_sources": recovered_count,
        "status_distribution": dict(statuses),
        "records": report_rows,
    }, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"Total: {len(report_rows)} | Retained: {sum(1 for r in report_rows if r['location_retained'])}")
    print(f"Places enriched via multi-source recovery: {recovered_count}")
    print(f"Status distribution: {dict(statuses)}")
    print(f"Evidence saved: {args.out_evidence}")
    print(f"Report saved:   {args.out_report}")


if __name__ == "__main__":
    main()
