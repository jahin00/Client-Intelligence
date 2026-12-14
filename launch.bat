@echo off
rem Windows launcher for the desktop app. Requires Python 3.11+ and, on first run only, Node.js 20+.
rem Required packages must install. OCR is optional: if it cannot install, the app still runs.
cd /d "%~dp0"
set "PY=backend\.venv\Scripts\python.exe"

if not exist "%PY%" (
  echo Creating Python environment, first run only...
  py -3 -m venv backend\.venv
  if errorlevel 1 goto :fail_python
)

if not exist backend\.venv\deps-v2.ok (
  echo Installing required packages. This can take a few minutes...
  "%PY%" -m pip install -q --upgrade pip
  "%PY%" -m pip install -q -r backend\requirements.txt
  if errorlevel 1 goto :fail_deps
  type nul > backend\.venv\deps-v2.ok
)

if not exist backend\.venv\ocr-v1.ok (
  echo Installing optional OCR for scanned PDFs and images...
  "%PY%" -m pip install -q -r backend\requirements-ocr.txt
  if errorlevel 1 echo Note: OCR could not be installed on this Python version. The app will run without it.
  type nul > backend\.venv\ocr-v1.ok
)

if not exist backend\data mkdir backend\data

if not exist frontend\dist\cip-ui-v3.ok (
  echo Building the interface. This takes about a minute the first time...
  where npm >nul 2>nul
  if errorlevel 1 goto :fail_node
  pushd frontend
  call npm ci --no-audit --no-fund
  if errorlevel 1 goto :fail_build
  call npm run build
  if errorlevel 1 goto :fail_build
  popd
)

echo Starting Client Intelligence Platform. Keep this window open while you use the app.
"%PY%" backend\desktop.py
if errorlevel 1 goto :fail_run
exit /b 0

:fail_python
echo Python 3.11 or newer is required: https://www.python.org/downloads/
goto :end
:fail_deps
echo Package install failed. Read the messages above; they name the package that could not be installed.
goto :end
:fail_node
echo Node.js 20 or newer is required once, to build the interface: https://nodejs.org
goto :end
:fail_build
popd
echo Building the interface failed. Read the messages above.
goto :end
:fail_run
echo The app stopped with an error. Read the messages above. Details are also in backend\data\app.log.
:end
pause
exit /b 1
