@echo off
rem ASCII for legacy cmd.exe. Prefer the newest supported stable Python.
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
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONUTF8=1"
set "PYTHONNOUSERSITE=1"
set "check="
if /i "%~2"=="--check" set "check=--check"
set "verify=import sys,sysconfig; sys.exit(0 if sysconfig.get_platform()=='win-amd64' and sys.version_info.releaselevel=='final' and not sysconfig.get_config_var('Py_GIL_DISABLED') and sys.version_info[:2]=="
for %%V in (15 14 13 12) do (
    py -3.%%V -I -c "%verify%(3,%%V) else 1)" >nul 2>&1 && (
        set "host=py -3.%%V"
        goto start
    )
    python -I -c "%verify%(3,%%V) else 1)" >nul 2>&1 && (
        set "host=python"
        goto start
    )
)
echo Install standard Python 3.15 x64 for Windows, with the Python launcher or PATH.
echo https://www.python.org/downloads/
goto failed

:start
%host% -I -X utf8 -u setup_stepdraft.py "%mode%" %check%
if not "%errorlevel%"=="0" goto failed
if "%mode%"=="train" if /i not "%~2"=="--check" pause
popd
exit /b 0

:failed
echo StepDraft did not finish. Check the messages above and the Windows guide.
if /i not "%~2"=="--check" pause
popd
exit /b 1
