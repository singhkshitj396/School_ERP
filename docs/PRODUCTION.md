# Going live: checklist

## Server
- Use MySQL (utf8mb4), not SQLite. Set in .env: DB_ENGINE=mysql, DB_NAME, DB_USER, DB_PASSWORD, DB_HOST.
  pip install mysqlclient, then: py manage.py migrate
- Run the app with a real server, not runserver. On Windows: pip install waitress, then
  waitress-serve --listen=127.0.0.1:8000 config.wsgi:application
- Put a web server in front for HTTPS (IIS, nginx or Caddy). It must also serve /static/ (run: py manage.py collectstatic)
  and /media/ (school logos). Private files are served only by the app, never directly.
- If the web server terminates HTTPS and forwards to the app, set in .env: BEHIND_PROXY=1 and TRUSTED_PROXY_COUNT=1.
  Your proxy must overwrite X-Forwarded-For (not append to a client-supplied one) and set X-Forwarded-Proto.

## .env
DEBUG=0, a long random SECRET_KEY, ALLOWED_HOSTS=your.domain, FIELD_ENCRYPTION_KEY, BIOMETRIC_KEY, PUBLIC_BASE_URL=https://your.domain,
real EMAIL_* settings, SMS_* settings, RAZORPAY keys if used, BACKUP_DIR (another drive), BACKUP_PASSPHRASE.
Optional: ADMIN_URL=some-secret-path/  (the admin panel moves there).

## Before opening to users
1. py manage.py check_production      (fix every FAIL, read every WARN)
2. py manage.py check --deploy
3. Run the test suite on MySQL once: set DB_ENGINE=mysql (and a user that may create the test database), then
   py manage.py test apps
4. Do one backup and one restore drill (docs/BACKUP.md).
5. Schedule: backup_data (daily) and run_transport_reminders (every 5 minutes).
6. Monitor https://your.domain/healthz/ (returns {"status":"ok"}).

## Logs
logs/erp.log (rotating). Rate-limit blocks appear as warnings. Look at it after launch week.