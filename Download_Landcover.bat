@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
set "PYTHONUTF8=1"

if not exist "Landcover_Map_To_Stacked_Bar.py" goto missing_files
if not exist "requirements.txt" goto missing_files
set "LANDCOVER_PY=py -3.12"
%LANDCOVER_PY% -c "import sys" >nul 2>nul
if not errorlevel 1 goto python_found
set "LANDCOVER_PY=python"
%LANDCOVER_PY% -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul
if errorlevel 1 goto python_missing

:python_found
echo Land Cover Animation Generator - 2025
echo Examples: Tanzania, Kenya, Uzbekistan, GBR, Africa
echo.
set "LANDCOVER_PROMPT_COUNTRY="
set /p "LANDCOVER_PROMPT_COUNTRY=Enter a country name or ISO code: "
if not defined LANDCOVER_PROMPT_COUNTRY goto no_country
choice /c GD /n /m "[G] Download and generate MP4   [D] Download data only: "
if errorlevel 3 goto failed
if not errorlevel 1 goto failed
set "LANDCOVER_MODE="
if errorlevel 2 set "LANDCOVER_MODE=--download-only"

%LANDCOVER_PY% -c "import numpy, PIL, scipy, rasterio, imageio_ffmpeg, arabic_reshaper, bidi" >nul 2>nul
if not errorlevel 1 goto run
echo Installing missing Python requirements...
%LANDCOVER_PY% -m pip install -r requirements.txt
if errorlevel 1 goto failed

:run
%LANDCOVER_PY% "Landcover_Map_To_Stacked_Bar.py" --country-from-env %LANDCOVER_MODE%
if errorlevel 1 goto failed
echo.
if defined LANDCOVER_MODE (echo Source data is in landcover-cache.) else (echo Your MP4 is in landcover-output.)
pause
popd
exit /b 0

:missing_files
echo Keep this batch file with the Python script and requirements.txt.
goto failed

:python_missing
echo Install Python 3.12 from https://www.python.org/downloads/ and enable Add Python to PATH.
goto failed

:no_country
echo Enter a country name or ISO code when prompted.

:failed
echo.
echo The launcher could not finish. Check the message above.
pause
popd
exit /b 1
