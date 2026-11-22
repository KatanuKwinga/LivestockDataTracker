#Settings for the app, read from the .env file.
import os
import ssl

from dotenv import load_dotenv

# Reads .env and puts each NAME=value line into os.environ, as if it had been
# typed into the terminal. It must run before the Config class reads them.
load_dotenv()


def _engine_options(database_url):
    """Extra settings for SQLAlchemy's connection to the database."""
    # Supabase closes connections that sit idle, and a shaky network can cut
    # them. pool_pre_ping tests a saved connection with a tiny "SELECT 1"
    # before reusing it, and reconnects if it has died instead of failing.
    options = {"pool_pre_ping": True}

    # Encrypt the connection to Supabase so the password and data can't be
    # read on the way. pg8000 takes this as an "SSL context" object rather
    # than the ?sslmode=require text some other drivers read from the URL.
    # The local PostgreSQL in Docker doesn't use SSL, so docker-compose.yml
    # sets DATABASE_SSL=false for it.
    use_ssl = os.environ.get("DATABASE_SSL", "true").lower() == "true"
    if database_url and database_url.startswith("postgresql+pg8000") and use_ssl:
        ssl_context = ssl.create_default_context()
        # Encrypt, but don't check the server's certificate against a list of
        # trusted authorities: Supabase signs it with its own authority, which
        # Windows doesn't know. This matches what sslmode=require does.
        ssl_context.check_hostname = False
        ssl_context.verify_mode = ssl.CERT_NONE
        options["connect_args"] = {"ssl_context": ssl_context}

    return options


class Config:
    # Signs the login cookie (and, later, password-reset links). Anyone who
    # knew it could forge a login, so it lives only in .env.
    SECRET_KEY = os.environ.get("SECRET_KEY")

    # Where the database is: the Supabase address from .env.
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL")

    # An old Flask-SQLAlchemy feature that tracks every change in memory.
    # We don't use it and it costs memory, so it's switched off.
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    SQLALCHEMY_ENGINE_OPTIONS = _engine_options(SQLALCHEMY_DATABASE_URI)
        
    # HTTPS. In Docker, nginx sits in front of the app, handles the HTTPS and
    # passes plain requests on to Flask. docker-compose.yml then sets these two:
    #   TRUST_PROXY   believe the X-Forwarded-* headers that nginx adds, so Flask
    #                 knows the visitor really used https (needed for url_for and
    #                 for the CSRF check). Left off when the app is run directly,
    #                 because then anyone could fake those headers.
    #   COOKIE_SECURE only send the login cookie over https.
    TRUST_PROXY = os.environ.get("TRUST_PROXY", "false").lower() == "true"
    SESSION_COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "false").lower() == "true"
    SESSION_COOKIE_HTTPONLY = True      # JavaScript on the page can't read the cookie
    SESSION_COOKIE_SAMESITE = "Lax"     # not sent along with requests started by other sites
    REMEMBER_COOKIE_SECURE = SESSION_COOKIE_SECURE
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"

    
    # Live weather from Open-Meteo (app/weather.py). Tests switch it off so
    # they never need the internet.
    WEATHER_ENABLED = True

    # Outgoing email (password reset), sent through Gmail's SMTP server.
    # Real values come from .env. Port 587 + TLS = an encrypted connection.
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "smtp.gmail.com")
    MAIL_PORT = int(os.environ.get("MAIL_PORT", 587))
    MAIL_USE_TLS = os.environ.get("MAIL_USE_TLS", "true").lower() == "true"
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD")
    # The "From" address. Defaults to the Gmail account itself.
    MAIL_DEFAULT_SENDER = os.environ.get("MAIL_DEFAULT_SENDER", MAIL_USERNAME)