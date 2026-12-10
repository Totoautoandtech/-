@echo off
REM ============================================================
REM  Vesper - lancement local Windows (de A a Z)
REM  Usage : double-clic sur run.bat  (ou: run.bat)
REM ============================================================
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ^>^> [1/6] Verification de Python...
where python >nul 2>&1 && (set PY=python) || (where py >nul 2>&1 && (set PY=py) || (
  echo X  Python introuvable. Installe Python 3.11+ : https://www.python.org/downloads/
  exit /b 1
))
%PY% --version

echo ^>^> [2/6] Verification de FFmpeg...
where ffmpeg >nul 2>&1 && (echo   OK - ffmpeg present) || (
  echo X  FFmpeg introuvable.
  echo   Installe-le : https://www.gyan.dev/ffmpeg/builds/  (ou choco install ffmpeg)
  exit /b 1
)

echo ^>^> [3/6] Creation / activation du venv .venv...
if not exist ".venv\Scripts\python.exe" (
  %PY% -m venv .venv
)
call ".venv\Scripts\activate.bat"
python -m pip install --quiet --upgrade pip
python -c "import fastapi, uvicorn" 2>nul || pip install --quiet -r requirements.txt
echo   OK

echo ^>^> [4/6] Chargement de la config .env...
if not exist ".env" (
  echo X  .env absent. Copie .env.example en .env et remplis les cles.
  exit /b 1
)
for /f "usebackq tokens=1,* delims==" %%A in (".env") do (
  set "KEY=%%A"
  if not "!KEY:~0,1!"=="#" if not "!KEY!"=="" (
    set "VAL=%%B"
    REM enlever espaces et quotes
    set "VAL=!VAL: =!"
    if not "!VAL:~0,1!"=="\"" set "VAL=!VAL:\"=!"
    set "!KEY!=!VAL!"
  )
)
if "%GEMINI_API_KEYS%"=="" echo   X  GEMINI_API_KEYS vide.
if "%PEXELS_API_KEY%"=="" echo   X  PEXELS_API_KEY vide.
if "%TIKWM_API_KEY%"=="" echo   X  TIKWM_API_KEY vide.
if "%GEMINI_API_KEYS%"=="" (echo X  Remplis .env puis relance. & exit /b 1)
echo   OK

echo ^>^> [5/6] Creation des dossiers...
if not exist "videos" mkdir videos
if not exist "travail" mkdir travail
echo   OK

echo ^>^> [6/6] Lancement du serveur...
echo   -^>  Ouvre http://localhost:%PORT% dans ton navigateur.
echo   -^>  Arrête avec Ctrl+C (ou ferme la fenêtre).
python -m uvicorn app:app --host 0.0.0.0 --port %PORT%
endlocal
