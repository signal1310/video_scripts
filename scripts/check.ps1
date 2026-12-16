param(
    [switch]$VerboseTests,
    [switch]$Force,
    [switch]$FailFast,
    [switch]$RerunFailed
)

$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
Push-Location $Root
try {
    $runnerArgs = @($Root)
    if ($VerboseTests) { $runnerArgs += "--verbose" }
    if ($Force) { $runnerArgs += "--force" }
    if ($FailFast) { $runnerArgs += "--fail-fast" }
    if ($RerunFailed) { $runnerArgs += "--rerun-failed" }

    & "$Root\.venv\Scripts\python.exe" "$Root\scripts\check_runner.py" @runnerArgs
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    # - Meta reminders never change the verification exit code
    try {
        & "$Root\.venv\Scripts\python.exe" "$Root\scripts\check_meta_reminders.py"
    } catch {
        # - Reminder failures are ignored
    }
    # - Reminder exit code must not leak into the verification result
    $global:LASTEXITCODE = 0

    Write-Host "ALL CHECKS PASSED." -ForegroundColor Green
} finally {
    Pop-Location
}
