@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "check="
if /i "%~1"=="--check" set "check=--check"
"%~dp0windows_setup.bat" train %check%
