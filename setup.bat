@echo off
cd /d %~dp0
if not exist venv ( python -m venv venv )
call venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements\base.txt
if not exist .env ( copy .env.example .env )
python manage.py makemigrations tenants accounts audit academics students attendance exams fees communication biometrics hr
python manage.py migrate
python manage.py check
echo Setup complete. Run: python manage.py seed_demo   then start.bat
pause