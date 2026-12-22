from sqlalchemy.exc import SQLAlchemyError
from app import create_app
from app.db import db
from app.services.catalog import bundle_ready

app = create_app()


@app.get("/health")
def health():
    catalog = bundle_ready()
    try:
        with db.engine.connect() as connection:
            for table in ("hunt", "location", "progress", "source_cache", "provider_window"):
                connection.execute(db.select(db.metadata.tables[table]).limit(0))
        database = True
    except SQLAlchemyError:
        database = False
    return ({"catalog": catalog, "database": database},
            200 if catalog and database else 503, {"Cache-Control": "no-store"})


class ApiPrefixMiddleware:
    def __init__(self, application):
        self.application = application

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO", "")
        if path == "/api" or path.startswith("/api/"):
            environ["SCRIPT_NAME"] = environ.get("SCRIPT_NAME", "") + "/api"
            environ["PATH_INFO"] = path[4:] or "/"
        return self.application(environ, start_response)


app = ApiPrefixMiddleware(app)
