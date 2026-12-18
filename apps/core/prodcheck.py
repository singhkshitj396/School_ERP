import time
from pathlib import Path

from django.conf import settings
from django.core import checks

OK, WARN, FAIL = "OK", "WARN", "FAIL"
DEV_KEY = "dev-only-insecure-key-change-me"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]", ""}


def run_checks(include_django=True):
    """Returns a list of (id, level, text). Reads settings only; changes nothing."""
    out = []

    def add(check_id, level, text):
        out.append((check_id, level, text))

    add("debug", FAIL if settings.DEBUG else OK,
        "DEBUG is on. Set DEBUG=0 in .env." if settings.DEBUG else "DEBUG is off.")
    key = settings.SECRET_KEY
    weak = key == DEV_KEY or len(key) < 40
    add("secret_key", FAIL if weak else OK,
        "SECRET_KEY is the development key or shorter than 40 characters." if weak else "SECRET_KEY looks strong.")
    hosts = [h for h in settings.ALLOWED_HOSTS]
    bad_hosts = "*" in hosts or not hosts or all(h in LOCAL_HOSTS for h in hosts)
    add("hosts", FAIL if bad_hosts else OK,
        "ALLOWED_HOSTS must list your real domain(s), not '*' or only localhost."
        if bad_hosts else f"ALLOWED_HOSTS: {', '.join(hosts)}")
    add("field_key", OK if getattr(settings, "FIELD_ENCRYPTION_KEY", "") else FAIL,
        "FIELD_ENCRYPTION_KEY is set." if getattr(settings, "FIELD_ENCRYPTION_KEY", "")
        else "FIELD_ENCRYPTION_KEY is empty. ID numbers cannot be stored safely.")
    add("biometric_key", OK if getattr(settings, "BIOMETRIC_KEY", "") else WARN,
        "BIOMETRIC_KEY is set." if getattr(settings, "BIOMETRIC_KEY", "")
        else "BIOMETRIC_KEY is empty. Face enrolment will not work.")
    cookies = settings.SESSION_COOKIE_SECURE and settings.CSRF_COOKIE_SECURE
    add("https", OK if cookies else FAIL,
        "Session and CSRF cookies are HTTPS-only." if cookies
        else "SESSION_COOKIE_SECURE and CSRF_COOKIE_SECURE must be on (needs HTTPS).")
    add("ssl_redirect", OK if settings.SECURE_SSL_REDIRECT else WARN,
        "HTTP is redirected to HTTPS." if settings.SECURE_SSL_REDIRECT
        else "SECURE_SSL_REDIRECT is off. Make sure your web server redirects HTTP to HTTPS.")
    hsts = settings.SECURE_HSTS_SECONDS >= 31536000
    add("hsts", OK if hsts else WARN,
        "HSTS is on for a year or more." if hsts else "SECURE_HSTS_SECONDS is below one year.")
    backend = settings.EMAIL_BACKEND.lower()
    bad_mail = any(word in backend for word in ("console", "dummy", "locmem", "filebased"))
    add("email", FAIL if bad_mail else OK,
        "EMAIL_BACKEND does not send real email. OTP codes and notices will not arrive."
        if bad_mail else "Email backend sends real email.")
    add("rate_limit", OK if getattr(settings, "RATE_LIMIT_ENABLED", False) else FAIL,
        "Rate limiting is on." if getattr(settings, "RATE_LIMIT_ENABLED", False)
        else "Rate limiting is off.")
    engine = settings.DATABASES["default"]["ENGINE"]
    if engine.endswith("sqlite3"):
        add("database", WARN, "SQLite is meant for development. Use MySQL for the live school.")
    elif engine.endswith("mysql") and settings.DATABASES["default"].get("OPTIONS", {}).get("charset") != "utf8mb4":
        add("database", WARN, "MySQL should use charset utf8mb4 (Hindi names, emoji).")
    else:
        add("database", OK, f"Database engine: {engine.rsplit('.', 1)[-1]}.")
    base = getattr(settings, "PUBLIC_BASE_URL", "")
    add("public_url", OK if base.startswith("https://") else WARN,
        f"PUBLIC_BASE_URL is {base}." if base.startswith("https://")
        else "PUBLIC_BASE_URL is not an https address. ID-card QR codes need a public https address.")
    cache_backend = settings.CACHES["default"]["BACKEND"]
    if "locmem" in cache_backend:
        add("cache", WARN, "The cache is per-process, so rate limits are not shared between workers.")
    elif "filebased" in cache_backend:
        folder = Path(settings.CACHES["default"]["LOCATION"])
        try:
            folder.mkdir(parents=True, exist_ok=True)
            probe = folder / ".write-test"
            probe.write_text("x")
            probe.unlink()
            add("cache", OK, f"Cache folder is writable: {folder}")
        except OSError:
            add("cache", FAIL, f"The cache folder is not writable: {folder}")
    else:
        add("cache", OK, f"Cache backend: {cache_backend}")
    backups = sorted(Path(getattr(settings, "BACKUP_DIR", "")).glob("erp-backup-*")) \
        if getattr(settings, "BACKUP_DIR", "") and Path(settings.BACKUP_DIR).is_dir() else []
    if not backups:
        add("backup", WARN, "No backup found. Schedule backup_data (see docs/BACKUP.md).")
    elif time.time() - backups[-1].stat().st_mtime > 48 * 3600:
        add("backup", WARN, f"The newest backup ({backups[-1].name}) is older than 48 hours.")
    else:
        add("backup", OK, f"Recent backup: {backups[-1].name}")
    if include_django:
        for message in checks.run_checks(include_deployment_checks=True):
            level = FAIL if message.level >= checks.ERROR else WARN
            add(f"django.{message.id}", level, f"Django check {message.id}: {message.msg}")
    return out