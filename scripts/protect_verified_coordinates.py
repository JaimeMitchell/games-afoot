from sqlalchemy import text
from dotenv import load_dotenv
from app import create_app

load_dotenv(".env")

with create_app().app_context():
    from app.models.source import CatalogPlace, db

    table = db.engine.dialect.identifier_preparer.format_table(
        CatalogPlace.__table__
    )

    with db.engine.begin() as conn:
        assert conn.dialect.name == "postgresql"

        conn.execute(text("""
            CREATE OR REPLACE FUNCTION
                preserve_verified_place_coordinates()
            RETURNS trigger
            LANGUAGE plpgsql
            AS $$
            BEGIN
                IF jsonb_typeof(
                    OLD.data::jsonb->'geographic_verification'
                ) = 'object'
                THEN
                    NEW.latitude := OLD.latitude;
                    NEW.longitude := OLD.longitude;

                    NEW.data :=
                        COALESCE(NEW.data::jsonb, '{}'::jsonb)
                        || jsonb_build_object(
                            'latitude', OLD.latitude,
                            'longitude', OLD.longitude,
                            'geographic_verification',
                            OLD.data::jsonb->'geographic_verification',
                            'coordinate_history',
                            COALESCE(
                                OLD.data::jsonb->'coordinate_history',
                                '[]'::jsonb
                            )
                        );
                END IF;

                RETURN NEW;
            END;
            $$;
        """))

        conn.execute(text(f"""
            DROP TRIGGER IF EXISTS
                protect_verified_coordinates ON {table}
        """))

        conn.execute(text(f"""
            CREATE TRIGGER protect_verified_coordinates
            BEFORE UPDATE ON {table}
            FOR EACH ROW
            EXECUTE FUNCTION
                preserve_verified_place_coordinates()
        """))

        print("PASS: Database protection installed")

    with db.engine.connect() as conn:
        transaction = conn.begin()

        try:
            rows = conn.execute(text(f"""
                SELECT id, latitude, longitude, data
                FROM {table}
                WHERE jsonb_typeof(
                    data::jsonb->'geographic_verification'
                ) = 'object'
                FOR UPDATE
            """)).mappings().all()

            assert rows, "No verified records found"

            for row in rows:
                conn.execute(text(f"""
                    UPDATE {table}
                    SET latitude = 0,
                        longitude = 0,
                        data = data::jsonb
                            - 'geographic_verification'
                            - 'coordinate_history'
                    WHERE id = :id
                """), {"id": row["id"]})

                result = conn.execute(text(f"""
                    SELECT latitude, longitude, data
                    FROM {table}
                    WHERE id = :id
                """), {"id": row["id"]}).mappings().one()

                assert result["latitude"] == row["latitude"]
                assert result["longitude"] == row["longitude"]
                assert (
                    result["data"]["geographic_verification"]
                    == row["data"]["geographic_verification"]
                )
                assert (
                    result["data"].get("coordinate_history")
                    == row["data"].get("coordinate_history")
                )

                print("PASS: Stale update blocked:", row["id"])

        finally:
            transaction.rollback()

        print("PASS: All test writes rolled back")

print("PASS: Verified coordinate protection active")
