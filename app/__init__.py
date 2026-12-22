import os
from flask import Flask
from flask_cors import CORS
from .routes.game_routes import api_bp, bp, geocode_bp
from .db import db, migrate
from .models import location
from .models import hunt
from .models import progress, source


def create_app(test_config=None):
    app = Flask(__name__)

    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    # Serverless functions often wake up to connections the database has already closed.
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {"pool_pre_ping": True, "pool_recycle": 280}
    database_url = os.environ.get("DATABASE_URL")
    if database_url and database_url.startswith("postgres://"):
        database_url = database_url.replace("postgres://", "postgresql://", 1)
    if database_url and database_url.startswith("postgresql://"):
        database_url = database_url.replace(
            "postgresql://", "postgresql+psycopg2://", 1
        )

    app.config['SQLALCHEMY_DATABASE_URI'] = database_url
    if test_config:
        app.config.update(test_config)
    CORS(app)

    app.config.setdefault("USE_BUNDLED_CATALOG", True)
    if database_url and database_url.startswith("postgresql+psycopg2://") and not test_config:
        app.config["SQLALCHEMY_ENGINE_OPTIONS"].update(
            pool_size=3, max_overflow=2, pool_timeout=4, connect_args={"connect_timeout": 5}
        )
    db.init_app(app)
    migrate.init_app(app, db)

    app.register_blueprint(bp)
    app.register_blueprint(api_bp)
    app.register_blueprint(geocode_bp)

    return app
