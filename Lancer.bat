@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem A .venv copied from another PC points to a missing Python: rebuild it.
".venv\Scripts\python.exe" -c "" >nul 2>&1
if errorlevel 1 (
  echo Preparation de Releve, une seule fois sur ce PC...
  py -3.12 -m venv --clear .venv
  if errorlevel 1 (
    echo.
    echo Python 3.12 est introuvable. Installe-le avec cette commande, puis relance ce fichier :
    echo   winget install -e --id Python.Python.3.12
    pause
    exit /b 1
  )
)
fc /b ".venv\ready" requirements.txt >nul 2>&1
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt && ".venv\Scripts\python.exe" -c "import app, pyaudiowpatch, sherpa_onnx, pypdf"
  if errorlevel 1 (
    echo Installation incomplete. Reessaie apres avoir verifie ta connexion.
    pause
    exit /b 1
  )
  copy /y requirements.txt ".venv\ready" >nul
)
start "" ".venv\Scripts\pythonw.exe" app.py
