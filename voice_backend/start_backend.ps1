# start_backend.ps1
# Run this from voice_verse/voice_backend to start Redis + the FastAPI backend

$RedisExe = "$env:TEMP\redis\redis-server.exe"

# Start Redis if not already running
$redisProc = Get-Process -Name "redis-server" -ErrorAction SilentlyContinue
if ($redisProc) {
    Write-Host "[Redis] Already running (PID $($redisProc.Id))" -ForegroundColor Green
} else {
    if (Test-Path $RedisExe) {
        Start-Process -FilePath $RedisExe -WindowStyle Minimized
        Start-Sleep -Seconds 2
        Write-Host "[Redis] Started." -ForegroundColor Green
    } else {
        Write-Host "[Redis] WARNING: redis-server.exe not found at $RedisExe" -ForegroundColor Yellow
        Write-Host "        Context memory will be disabled (app still works)." -ForegroundColor Yellow
    }
}

# Start FastAPI backend
Write-Host "[Backend] Starting uvicorn..." -ForegroundColor Cyan
.\venv313\Scripts\uvicorn app:app --host 0.0.0.0 --port 8000
