@echo off
setlocal
cd /d "%~dp0"
if not exist "frontend\dist\index.html" (
  call npm --prefix frontend ci || goto problem
  call npm --prefix frontend run build || goto problem
)
if not exist ".venv\Scripts\python.exe" (
  py -3.12 -m venv .venv || goto problem
)
if not exist ".venv\resolve-groq-ready" (
  ".venv\Scripts\python.exe" -m pip install -r ai\requirements.txt || goto problem
  echo ready>".venv\resolve-groq-ready"
)
if not exist ai\.env copy ai\.env.example ai\.env >nul
echo Open http://127.0.0.1:8000 when startup completes.
echo Press Ctrl+C to stop the server.
cd ai
"..\.venv\Scripts\python.exe" -m uvicorn main:app --host 127.0.0.1 --port 8000
if errorlevel 1 goto problem
exit /b
:problem
echo Setup failed. Check the message above and see README.md for manual steps.
pause
exit /b 1
