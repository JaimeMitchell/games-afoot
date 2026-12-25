"""Evaluate the structured fact pipeline against local archival & reference fixtures.

Also supports evaluating ~/Downloads/games-afoot-repaired-evidence.json if present.
Writes a JSON report to data/fact_pipeline_report.json (or --out path).
"""

from __future__ import annotations

import argparse
from collections import Counter
import importlib.util
import json
from pathlib import Path


def _load_fact_pipeline():
    try:
        from app.services import fact_pipeline as fp
        return fp
    except ModuleNotFoundError:
        path = Path(__file__).resolve().parent.parent / "app" / "services" / "fact_pipeline.py"
        spec = importlib.util.spec_from_file_location("fact_pipeline", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod


def _evaluate_items(fp, items: list[dict], default_theme: str = "") -> dict:
    statuses = Counter()
    total_emitted = 0
    valid_emitted = 0
    records = []
    for item in items:
        place = {
            "name": item.get("name") or item.get("answer") or "",
            "site_location": item.get("site_location") or item.get("address") or "",
            "aliases": item.get("aliases") or [],
            "source_url": item.get("source_url") or item.get("url") or "",
            "subject_type": item.get("subject_type"),
            "passages": item.get("passages"),
            "historical_evidence": item.get("historical_evidence"),
            "attributed_evidence": item.get("attributed_evidence"),
            "documentary_evidence": item.get("documentary_evidence"),
            "overview": item.get("overview"),
            "summary": item.get("summary"),
            "evidence": item.get("evidence"),
        }
        theme = item.get("theme") or default_theme
        res = fp.build_verified_clues(place, theme=theme)
        statuses[res["status"]] += 1
        for r in res["validation"]["results"]:
            total_emitted += 1
            if r["valid"]:
                valid_emitted += 1
        records.append({
            "name": res["name"],
            "theme": theme,
            "subject_type": res["subject_type"],
            "status": res["status"],
            "location_retained": res["location_retained"],
            "eligible_fact_count": res["eligible_fact_count"],
            "clues": res["clues"],
            "final_nudge": res["final_nudge"],
            "validation_valid": res["validation"]["valid"],
            "clue_records": [
                {
                    "slot": c["slot"],
                    "text": c["text"],
                    "fact_ids": c["fact_ids"],
                    "category": c["category"],
                    "relationship": c["relationship"],
                    "current_feature_verified": c["current_feature_verified"],
                    "source_url": c["source_url"],
                }
                for c in res["clue_records"]
            ],
            "rejected_attempts": res["rejected_attempts"][:6],
        })
    return {
        "total": len(records),
        "retained": sum(1 for r in records if r["location_retained"]),
        "status_distribution": dict(statuses),
        "total_emitted_clues": total_emitted,
        "valid_emitted_clues": valid_emitted,
        "invalid_emitted_clues": total_emitted - valid_emitted,
        "records": records,
    }


def _load_repaired_evidence(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data.get("locations") or data.get("records") or data.get("places") or data if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict)]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repaired-evidence", type=Path, default=None, help="Optional path to games-afoot-repaired-evidence.json")
    parser.add_argument("--out", type=Path, default=Path("data/fact_pipeline_report.json"))
    args = parser.parse_args()

    fp = _load_fact_pipeline()
    root = Path(__file__).resolve().parent.parent
    report: dict = {}

    refs_path = root / "tests" / "fixtures" / "reference_clues.json"
    if refs_path.exists():
        refs = json.loads(refs_path.read_text(encoding="utf-8"))
        ref_items = [
            {
                "name": row["name"],
                "theme": row["theme"],
                "evidence": [e for c in row["clues"] for e in c["evidence"]],
            }
            for row in refs
        ]
        report["reference_fixtures"] = _evaluate_items(fp, ref_items)

    portland_path = root / "data" / "historical_collections" / "portland" / "portland-clue-input.jsonl"
    if portland_path.exists():
        portland_items = [json.loads(line) for line in portland_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        report["portland_78_archives"] = _evaluate_items(fp, portland_items, default_theme="LGBTQI History")

    if args.repaired_evidence and args.repaired_evidence.exists():
        rep_items = _load_repaired_evidence(args.repaired_evidence)
        report["repaired_evidence_benchmark"] = _evaluate_items(fp, rep_items)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    for section, summary in report.items():
        print(
            f"{section}: total={summary['total']} retained={summary['retained']} "
            f"statuses={summary['status_distribution']} "
            f"clues_valid={summary['valid_emitted_clues']}/{summary['total_emitted_clues']}"
        )
    print(f"Report written: {args.out}")


if __name__ == "__main__":
    main()
