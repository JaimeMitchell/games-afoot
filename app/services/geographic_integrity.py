import logging

LOG = logging.getLogger(__name__)


def apply_verified_coordinates(records, verified):
    output = []

    for record in records:
        item = dict(record)
        correction = verified.get(item.get("public_id"))

        if correction:
            item.update(
                latitude=correction["latitude"],
                longitude=correction["longitude"],
                geographic_verification=correction[
                    "geographic_verification"
                ]
            )
            item.pop("distance", None)

        output.append(item)

    return output


def reconcile_results(results):
    from flask import has_app_context
    from sqlalchemy import select
    from sqlalchemy.exc import SQLAlchemyError
    from ..models.source import CatalogPlace, db

    if not has_app_context():
        return results

    identifiers = {
        p["public_id"]
        for rows in results.values()
        for p in (rows or [])
        if p.get("public_id")
    }

    if not identifiers:
        return results

    verified = {}
    table = CatalogPlace.__table__

    try:
        with db.engine.connect() as conn:
            if conn.dialect.name != "postgresql":
                return results

            rows = conn.execute(
                select(
                    table.c.id,
                    table.c.latitude,
                    table.c.longitude,
                    table.c.data
                ).where(table.c.id.in_(identifiers))
            ).mappings()

            for row in rows:
                evidence = (row["data"] or {}).get(
                    "geographic_verification"
                )

                if isinstance(evidence, dict) and evidence:
                    verified[row["id"]] = {
                        "latitude": row["latitude"],
                        "longitude": row["longitude"],
                        "geographic_verification": evidence
                    }

    except SQLAlchemyError as exc:
        LOG.warning(
            "Coordinate reconciliation unavailable: %s",
            type(exc).__name__
        )
        return results

    LOG.info(
        "Verified coordinate reconciliation: %d identities",
        len(verified)
    )

    return {
        source: apply_verified_coordinates(rows or [], verified)
        if rows is not None else None
        for source, rows in results.items()
    }
