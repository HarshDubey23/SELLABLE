@echo off
setlocal
pushd "%~dp0..\.." || exit /b 2
set "report=%TEMP%\SELLABLE-%RANDOM%-%RANDOM%.html"
set "runner=python"
where py >nul 2>nul && set "runner=py -3"
%runner% -m mcp_server.server check examples/cart-check/current.csv examples/cart-check/cases.json --compare examples/cart-check/next.csv --html "%report%"
set "result=%errorlevel%"
popd
if "%result%"=="0" goto show
if "%result%"=="1" if exist "%report%" goto show
echo Could not create a report. Check Python 3.10+ and the input files.
pause
exit /b 2
:show
start "" "%report%"
exit /b %result%
