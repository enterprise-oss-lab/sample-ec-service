import os
from urllib.parse import quote

SECRET_KEY = os.environ["SUPERSET_SECRET_KEY"]
SQLALCHEMY_DATABASE_URI = (
    "postgresql+psycopg2://superset:"
    + quote(os.environ["SUPERSET_DB_PASSWORD"], safe="")
    + "@superset-db:5432/superset"
)
# The virtual dataset explicitly converts UTC into JST before temporal grouping.
BABEL_DEFAULT_LOCALE = "ja"
WTF_CSRF_ENABLED = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CACHE_CONFIG = {"CACHE_TYPE": "NullCache"}
DATA_CACHE_CONFIG = {"CACHE_TYPE": "NullCache"}
SQLLAB_TIMEOUT = 60
SUPERSET_WEBSERVER_TIMEOUT = 120

# Superset 5's default Trino grains cast to TIMESTAMP(3), which rounds
# 23:59:59.999999 into the next day/month. Preserve Gold's microseconds.
TIME_GRAIN_ADDON_EXPRESSIONS = {
    "trino": {
        "P1D": "date_trunc('day', CAST({col} AS TIMESTAMP(6)))",
        "P1M": "date_trunc('month', CAST({col} AS TIMESTAMP(6)))",
    }
}


# Local Compose UI only: log in as a real user so chart ownership/saving works.
def configure_local_login(app):
    from flask import abort, g
    from flask_login import current_user, login_user
    from superset.extensions import security_manager

    @app.before_request
    def local_admin_login():
        if not current_user.is_authenticated:
            admin = security_manager.find_user(username="admin")
            if admin is None or not login_user(admin):
                abort(503)
            g.user = admin


FLASK_APP_MUTATOR = configure_local_login
