[CmdletBinding(DefaultParameterSetName="Backup")]
param(
  [Parameter(Mandatory, ParameterSetName="Restore")][string]$Restore,
  [Parameter(Mandatory, ParameterSetName="Verify")][string]$Verify,
  [string]$DataDir,
  [string]$WorkspaceDir,
  [string]$OutputDir
)
$ErrorActionPreference = "Stop"
$Python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python)) { throw "Run start-local.bat first to install dependencies." }
$Options = @("-m", "app.maintenance")
foreach ($Pair in @{"--restore"=$Restore; "--verify"=$Verify; "--data"=$DataDir; "--workspace"=$WorkspaceDir; "--output"=$OutputDir}.GetEnumerator()) {
  if ($Pair.Value) {
    $Options += @($Pair.Key, $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Pair.Value))
  }
}
Push-Location -LiteralPath $PSScriptRoot
try {
  & $Python @Options
  if ($LASTEXITCODE -ne 0) { throw "Operation failed. See details above." }
} finally { Pop-Location }
