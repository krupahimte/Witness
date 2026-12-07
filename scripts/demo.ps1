# Witness one-command demo (Windows). Needs uv and git on PATH.
#   powershell -ExecutionPolicy Bypass -File scripts\demo.ps1 [-NoServe] [-Port 8765]
# No SIE calls and no credits. See scripts/demo.py for the steps.
param([switch]$NoServe, [int]$Port = 8765)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
uv sync
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$demoArgs = @("--port", "$Port")
if ($NoServe) { $demoArgs += "--no-serve" }
uv run python scripts/demo.py @demoArgs
exit $LASTEXITCODE
