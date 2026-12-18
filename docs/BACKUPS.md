# Backups

## Set up once
1. Choose a folder on a DIFFERENT drive or computer: put it in .env as BACKUP_DIR=
2. Choose a passphrase of 12+ characters: BACKUP_PASSPHRASE= in .env (or leave empty and type it when asked).
3. Store FIELD_ENCRYPTION_KEY, BIOMETRIC_KEY and the passphrase somewhere safe, apart from the backups.
   Without the two keys, ID numbers and face templates in a restored database are unreadable.
   Without the passphrase, the backup cannot be opened at all.

## Every day (Windows Task Scheduler, adapt the paths)
schtasks /Create /SC DAILY /ST 02:00 /TN "ERP backup" /TR "cmd /c cd /d C:\path\to\School_ERP_Enterprises && C:\path\to\env\Scripts\python.exe manage.py backup_data --keep 14"

## Check a backup
py manage.py verify_backup path\to\erp-backup-YYYYMMDD-HHMMSS.erpbackup

## Restore (practise this on a spare computer BEFORE you need it)
1. Install the same code version. Create a NEW empty database. Run: py manage.py migrate
   Do NOT run createsuperuser (the users come from the backup).
2. py manage.py restore_data path\to\file.erpbackup
3. Put the same FIELD_ENCRYPTION_KEY and BIOMETRIC_KEY in .env. Start the server and sign in.
To overwrite a database that has data: add --replace (a safety backup is made first).
Copy backups to a second place regularly (another drive, another building, or cloud storage).