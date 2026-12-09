@echo off
setlocal
cd /d "%~dp0"
set "WINE_PYTHON=%~dp0.venv\Scripts\python.exe"
if exist "%WINE_PYTHON%" (
    "%WINE_PYTHON%" -c "import streamlit" >nul 2>&1
    if not errorlevel 1 goto run
)
set "WINE_PYTHON=%USERPROFILE%\anaconda3\python.exe"
if not exist "%WINE_PYTHON%" set "WINE_PYTHON=python"
"%WINE_PYTHON%" -c "import streamlit" >nul 2>&1
if errorlevel 1 (
    echo A Python environment with Streamlit is needed.
    echo Install the packages directly with:
    echo "%WINE_PYTHON%" -m pip install "streamlit^>=1.42,^<2"
    pause
    exit /b 1
)
:run
if /i "%~1"=="--install-exports" goto install_exports
"%WINE_PYTHON%" -m streamlit run "%~dp0app.py" --server.address 127.0.0.1
if errorlevel 1 pause
exit /b

:install_exports
"%WINE_PYTHON%" -m pip install "openpyxl>=3.1,<4" "reportlab>=4,<5"
exit /b %errorlevel%

