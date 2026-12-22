@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if exist "%LocalAppData%\Programs\Python\Python313\python.exe" (
  "%LocalAppData%\Programs\Python\Python313\python.exe" -I -B -X utf8 setup_pair.py install
) else (
  where.exe py.exe >nul 2>nul
  if errorlevel 1 (
    python.exe -I -B -X utf8 setup_pair.py install
  ) else (
    py.exe -3 -I -B -X utf8 setup_pair.py install
  )
)
set "rc=%errorlevel%"
pause
exit /b %rc%
