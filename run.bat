@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    uv sync
    if errorlevel 1 (
        pause
        exit /b 1
    )
)
powershell -NoProfile -WindowStyle Hidden -Command "$psi = New-Object System.Diagnostics.ProcessStartInfo; $psi.FileName = (Resolve-Path '.venv\Scripts\pythonw.exe').Path; $psi.Arguments = '-m music_toolbox.app'; $psi.WorkingDirectory = (Get-Location).Path; $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true; [System.Diagnostics.Process]::Start($psi) | Out-Null"
