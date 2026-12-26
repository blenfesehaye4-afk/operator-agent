@echo off
rem Starts the agent, or starts it AGAIN after the computer went off: the same command, the same settings, the same data.
rem The settings stand in %LOCALAPPDATA%\operator-agent\settings.env (FRIDAY_RUNBOOK.md, "Without a tunnel"). Close the window to stop it.
cd /d "%~dp0.."
".venv\Scripts\python.exe" -m operator_endpoint.keep --settings "%LOCALAPPDATA%\operator-agent\settings.env" >> "%LOCALAPPDATA%\operator-agent\log.txt" 2>&1
