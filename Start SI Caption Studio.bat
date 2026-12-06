@echo off
:: Starts SI Caption Studio. You can also drag a video file onto this file.
set "PYW=%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"
if not exist "%PYW%" set "PYW=pythonw.exe"
start "" "%PYW%" "%~dp0SI Caption Studio.pyw" %*
