@echo off
rem Shared bootstrap for Windows x64. ASCII also works in legacy cmd.exe.
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
set "mode=%~1"
if "%mode%"=="draw" goto prepare
if "%mode%"=="pdm" goto prepare
if "%mode%"=="train" goto prepare
echo Run start_windows.bat, connect_pdm.bat or train_windows.bat.
popd
exit /b 2

:prepare
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONUTF8=1"
set "PYTHONNOUSERSITE=1"
set "PIP_DISABLE_PIP_VERSION_CHECK=1"
set "PIP_NO_INPUT=1"
set "OMP_NUM_THREADS=2"
set "OPENBLAS_NUM_THREADS=2"
set "MKL_NUM_THREADS=2"
set "venv=.venv\Scripts\python.exe"
set "verify=import sys,sysconfig; sys.exit(0 if sys.version_info[:2]==(3,12) and sysconfig.get_platform()=='win-amd64' else 1)"
if exist "%venv%" goto verify
py -3.12 -I -c "%verify%" >nul 2>&1
if not "%errorlevel%"=="0" goto try_path
py -3.12 -I -m venv .venv
if not "%errorlevel%"=="0" goto failed
goto verify

:try_path
python -I -c "%verify%" >nul 2>&1
if not "%errorlevel%"=="0" goto missing
python -I -m venv .venv
if not "%errorlevel%"=="0" goto failed

:verify
"%venv%" -I -c "%verify%"
if not "%errorlevel%"=="0" goto missing
echo StepDraft - Windows x64
"%venv%" -V
if not exist ".venv\cad-ready.txt" goto install
"%SystemRoot%\System32\fc.exe" /b "requirements.txt" ".venv\cad-ready.txt" >nul 2>&1
if not "%errorlevel%"=="0" goto install
goto ready

:install
echo Installing CAD packages. Internet or an approved package mirror is required.
"%venv%" -m pip install --only-binary=:all: -r requirements.txt
if not "%errorlevel%"=="0" goto failed
"%venv%" -c "import cadquery, ezdxf, pymupdf"
if not "%errorlevel%"=="0" goto failed
copy /y "requirements.txt" ".venv\cad-ready.txt" >nul
if not "%errorlevel%"=="0" goto failed

:ready
if not "%mode%"=="train" goto start
"%venv%" -I -c "import importlib.metadata as m, sys; sys.exit(0 if m.version('scikit-learn')=='1.8.0' else 1)" >nul 2>&1
if "%errorlevel%"=="0" goto start
echo Installing the optional classifier training packages.
"%venv%" -m pip install --only-binary=:all: -r requirements.txt "scikit-learn==1.8.0"
if not "%errorlevel%"=="0" goto failed

:start
if /i "%~2"=="--check" if not "%mode%"=="train" set "mode=--check"
"%venv%" -u mac_trial.py "%mode%"
if not "%errorlevel%"=="0" goto failed
if "%mode%"=="train" if /i not "%~2"=="--check" pause
popd
exit /b 0

:missing
echo Install 64-bit Python 3.12 for Windows x64 and enable the Python launcher or PATH.
echo If this folder was moved, extract a fresh copy and try again.

:failed
echo StepDraft did not finish. Check the messages above and the Windows guide.
if /i not "%~2"=="--check" pause
popd
exit /b 1
