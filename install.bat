@echo off
echo === Installing FFmpeg (shared) ===
winget install --id Gyan.FFmpeg.Shared -e --source winget --accept-source-agreements --accept-package-agreements

echo.
echo === Installing Node.js LTS (22+ needed by HyperFrames) ===
winget install --id OpenJS.NodeJS.LTS -e --source winget --accept-source-agreements --accept-package-agreements

echo.
echo === Installing Python packages ===
py -m pip install opencv-python scenedetect[opencv] faster-whisper

echo.
echo === Motion graphics tools (free, open source) ===
call npx -y givemotion install
call npx -y givemotion skill .
call npx -y hyperframes skills

echo.
echo === Checking setup ===
call npx -y givemotion doctor
py engine/config.py init

echo.
echo === Done. Restart your terminal so ffmpeg and node are on PATH. ===
pause
