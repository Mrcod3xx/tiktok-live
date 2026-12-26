@echo off
setlocal EnableExtensions
title TikLive Stream Launcher

set "TIKLIVE_DIR=%~dp0"
if "%TIKLIVE_DIR:~-1%"=="\" set "TIKLIVE_DIR=%TIKLIVE_DIR:~0,-1%"
set "BRIDGE_DIR=%TIKLIVE_DIR%\bridge"
set "BUN_EXE=%USERPROFILE%\.bun\bin\bun.exe"

if not exist "%BUN_EXE%" (
  for /f "delims=" %%I in ('where bun 2^>nul') do set "BUN_EXE=%%I"
)

echo ========================================
echo   TikLive Stream Launcher
echo ========================================
echo.

net session >nul 2>&1
if %errorlevel%==0 (
  echo [OK] Running as Administrator
) else (
  echo [INFO] Running as standard user.
  echo        Tip: Right-click this file and choose "Run as administrator"
  echo        if taskkill, freeze input, or keys need to work on elevated games.
)
echo.

if not exist "%TIKLIVE_DIR%\packages\server\src\bin.ts" (
  echo [ERROR] Could not find tiklive server at: %TIKLIVE_DIR%
  pause
  exit /b 1
)
if not exist "%BRIDGE_DIR%\key_bridge.py" (
  echo [ERROR] Could not find key_bridge.py at: %BRIDGE_DIR%
  pause
  exit /b 1
)
if not exist "%BUN_EXE%" (
  echo [ERROR] Bun not found. Install Bun or check %USERPROFILE%\.bun\bin\bun.exe
  pause
  exit /b 1
)

rem --- Start local bridge (127.0.0.1:8787) if not already listening ---
netstat -ano | findstr /R /C:":8787 .*LISTENING" >nul 2>&1
if %errorlevel%==0 (
  echo [OK] Local bridge is already running on port 8787.
) else (
  echo [..] Starting local bridge on http://127.0.0.1:8787 ...
  start "tiklive key bridge (127.0.0.1:8787)" /D "%BRIDGE_DIR%" cmd /k "python key_bridge.py"
)

rem --- Start tiklive server (127.0.0.1:8080) if not already listening ---
netstat -ano | findstr /R /C:":8080 .*LISTENING" >nul 2>&1
if %errorlevel%==0 (
  echo [OK] tiklive server is already running on port 8080.
) else (
  if not exist "%TIKLIVE_DIR%\packages\client\dist\tiklive.js" (
    echo [..] Building tiklive client bundle first...
    pushd "%TIKLIVE_DIR%"
    "%BUN_EXE%" run --filter @tiklive/client build
    popd
  )
  echo [..] Starting tiklive server on http://127.0.0.1:8080 ...
  set "PATH=%USERPROFILE%\.bun\bin;%PATH%"
  start "tiklive server (127.0.0.1:8080)" /D "%TIKLIVE_DIR%" cmd /k "bun --conditions=@tiklive/source packages/server/src/bin.ts --static examples/overlays"
)

echo.
echo [..] Waiting for tiklive server to respond...
set /a TRIES=0
:wait_loop
set /a TRIES+=1
powershell -NoProfile -Command "try { $r = Invoke-WebRequest 'http://127.0.0.1:8080/api/health' -UseBasicParsing -TimeoutSec 1; exit 0 } catch { exit 1 }" >nul 2>&1
if %errorlevel%==0 goto ready
if %TRIES% GEQ 15 goto ready_timeout
timeout /t 1 /nobreak >nul
goto wait_loop

:ready
echo [OK] Both services are ready!
echo      Dashboard: http://127.0.0.1:8080/
echo      Actions:   http://127.0.0.1:8080/actions.html
echo.
start "" "http://127.0.0.1:8080/actions.html"
timeout /t 2 /nobreak >nul
exit /b 0

:ready_timeout
echo [WARN] Timed out waiting for port 8080. Check the tiklive server window for errors.
pause
exit /b 1
