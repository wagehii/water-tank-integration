@echo off
REM ---------------------------------------------------------------------------
REM  Starts broker + twin + fake device in three windows, in the right order.
REM  Run this from the folder that contains esp32\ twin\ broker\ nodered\ tools\
REM  Node-RED is started separately (step 5 in README.md).
REM ---------------------------------------------------------------------------
setlocal
cd /d "%~dp0.."

echo [1/3] Starting the MQTT broker (Docker)...
pushd broker
docker compose up -d
popd
timeout /t 3 /nobreak >nul

echo [2/3] Starting the Python digital twin...
start "twin" cmd /k "cd /d %CD%\twin && python twin_service.py"
timeout /t 3 /nobreak >nul

echo [3/3] Starting the stand-in device (use Wokwi instead if you prefer)...
start "fake-esp32" cmd /k "cd /d %CD%\twin && python fake_esp32.py"

echo.
echo Broker, twin and device are running.
echo Now: node-red, import nodered\flows.json, deploy, open http://localhost:1880/ui
echo To stop everything: docker compose -f broker\docker-compose.yml down
endlocal
