# Starts the local GPU face server on http://127.0.0.1:8001 (used by Django's GPU AI Attendance page)
Set-Location $PSScriptRoot
& "$PSScriptRoot\venv\Scripts\python.exe" -m uvicorn app:app --host 127.0.0.1 --port 8001
