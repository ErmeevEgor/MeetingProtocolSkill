@echo off
cd /d "%~dp0"
if not exist runtime\python.exe powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; Invoke-WebRequest -UseBasicParsing https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip -OutFile runtime.zip; if((Get-FileHash runtime.zip).Hash -ne '4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3'){throw 'Checksum mismatch'}; Expand-Archive runtime.zip runtime -Force; Remove-Item runtime.zip"
if errorlevel 1 goto failed
if not exist ffmpeg.exe runtime\python.exe -X utf8 bootstrap.py
if errorlevel 1 goto failed
start "" "%~dp0runtime\pythonw.exe" -X utf8 "%~dp0background.py"
exit /b 0
:failed
pause
