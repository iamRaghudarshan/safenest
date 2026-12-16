@echo off
REM Secrets for the THROWAWAY screenshot instance, generated on first use and
REM kept beside its database in %TEMP%\safenest-demo -- never in the repo.
REM demo_env.bat and mkdemo.bat both call this, so they always agree.
set "_DEMO_DIR=%TEMP%\safenest-demo"
set "_DEMO_KEYS=%_DEMO_DIR%\secrets.bat"
if not exist "%_DEMO_DIR%" mkdir "%_DEMO_DIR%"
if not exist "%_DEMO_KEYS%" (
  "D:\AI PRO\finmate-react\backend\venv\Scripts\python.exe" -I -c "import secrets,sys; open(sys.argv[1],'w').write('@echo off\nset JWT_SECRET=%%s\nset VAULT_KEY_HEX=%%s\nset MEDIA_SECRET=%%s\n' %% (secrets.token_urlsafe(48), secrets.token_hex(32), secrets.token_urlsafe(48)))" "%_DEMO_KEYS%"
)
call "%_DEMO_KEYS%"
set "_DEMO_DIR="
set "_DEMO_KEYS="
