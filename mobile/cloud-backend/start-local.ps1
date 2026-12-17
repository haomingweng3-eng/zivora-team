param(
  [int]$Port = 18870,
  [switch]$HeadedBrowser,
  [switch]$Remote,
  [switch]$CheckOnly
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Python = ".\.venv\Scripts\python.exe"
$NeedInstall = -not (Test-Path -LiteralPath $Python)
if ($NeedInstall) {
  Write-Host "[1/2] Creating Python venv..." -ForegroundColor Cyan
  python -m venv --system-site-packages .venv
  if ($LASTEXITCODE -ne 0) { throw "Python venv creation failed" }
} else {
  & $Python -c "from importlib.util import find_spec; import sys; sys.exit(int(any(find_spec(m) is None for m in ('cryptography','win32security','bs4','tzdata','edge_tts','lameenc','mcp','pypdfium2'))))"
  $NeedInstall = $LASTEXITCODE -ne 0
}
if ($NeedInstall) {
  & $Python -m pip install -q -r requirements.txt
  if ($LASTEXITCODE -ne 0) { throw "Backend dependencies could not be installed" }
}

# Only restart a process started by this checkout.
$OldPids = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique
& $Python -c "from app.diagnostics import startup_summary; startup_summary()"
if ($LASTEXITCODE -ne 0) { throw "Preflight failed. Review Python dependencies and mcp_servers.json." }
if (-not $OldPids) { Write-Host "[Check] Port $Port free" }
$Verified = @()
foreach ($OldPid in $OldPids) {
  $Process = Get-Process -Id $OldPid -ErrorAction Stop
  $Started = $Process.StartTime
  $Owner = Get-CimInstance Win32_Process -Filter "ProcessId=$OldPid" -ErrorAction Stop
  $Expected = '-m\s+uvicorn\s+app\.main:app\s+--app-dir\s+"?' + [regex]::Escape($Root) + '"?\s+--host 0\.0\.0\.0 --port ' + $Port + '(\s|$)'
  if ($Owner.Name -ne "python.exe" -or $Owner.CommandLine -notmatch $Expected -or $Process.HasExited -or $Process.StartTime -ne $Started) {
    throw "Port $Port is in use by PID $OldPid. Cannot verify this project's backend. No process stopped."
  }
  Write-Host "[Check] Port $Port belongs to this backend (PID $OldPid)"
  $Verified += $Process
}
if ($CheckOnly) { return }
foreach ($Process in $Verified) {
  if (-not $Process.HasExited) { Stop-Process -InputObject $Process -Force -ErrorAction Stop }
}
if ($OldPids) { Start-Sleep -Milliseconds 600 }

$env:GROKBOT_HOST = "0.0.0.0"
$env:GROKBOT_PORT = "$Port"
if ($HeadedBrowser) {
  $env:GROKBOT_BROWSER_HEADLESS = "false"
} else {
  $env:GROKBOT_BROWSER_HEADLESS = "true"
}
if ($Remote) {
  $env:GROKBOT_AUTO_TUNNEL = "true"
} else {
  $env:GROKBOT_AUTO_TUNNEL = "false"
}

$Candidates = Get-NetIPAddress -AddressFamily IPv4 | Where-Object {
  $_.IPAddress -notmatch "^127\.|^169\.254\.|^198\.18\.|^192\.168\.56\." -and
  $_.InterfaceAlias -notmatch "Loopback|vEthernet|VMware|VMnet|VirtualBox|WSL|Meta|Clash|Mihomo"
}
$TailscaleIp = ($Candidates | Where-Object { $_.InterfaceAlias -match "Tailscale" -or $_.IPAddress -match "^100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\." } | Select-Object -First 1 -ExpandProperty IPAddress)
$LanCandidates = $Candidates | Where-Object { $_.InterfaceAlias -notmatch "Tailscale|ZeroTier" -and $_.IPAddress -notmatch "^100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\." } | Sort-Object @{ Expression = { if ($_.InterfaceAlias -match "WLAN|Wi-Fi|WiFi") { 0 } elseif ($_.PrefixOrigin -eq "Dhcp") { 1 } else { 2 } } }
$LanIp = ($LanCandidates | Select-Object -First 1 -ExpandProperty IPAddress)

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  Grok Bot V4 Cloud Computer (MCP + browser-use + DSH)" -ForegroundColor Green
Write-Host "  Local URL     : http://127.0.0.1:$Port" -ForegroundColor White
if ($LanIp) {
  Write-Host "  Wi-Fi URL     : http://$LanIp`:$Port  (same Wi-Fi)" -ForegroundColor Yellow
}
if ($TailscaleIp) {
  Write-Host "  Tailscale P2P : http://$TailscaleIp`:$Port  (5G WireGuard P2P!)" -ForegroundColor Cyan
}
if ($Remote) {
  Write-Host "  5G Tunnel     : Starting Cloudflare HTTPS tunnel + security token..." -ForegroundColor Magenta
}
Write-Host "============================================================" -ForegroundColor Green
Write-Host ""

& $Python -m uvicorn app.main:app --app-dir "$Root" --host 0.0.0.0 --port $Port --no-access-log
