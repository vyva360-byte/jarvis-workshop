# Starts Jarvis hidden (if it is not already up). Add -Open to also open Chrome on it.
# -Startup (used by the Windows Startup shortcut) opens Chrome only if Settings > Server > open on startup is on.
param([switch]$Open, [switch]$Startup)
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$cfgPath = Join-Path $root 'config.json'
$cfg  = if (Test-Path $cfgPath) { Get-Content $cfgPath -Raw | ConvertFrom-Json } else { [pscustomobject]@{ port = 4733 } }
if (-not $cfg.port) { $cfg | Add-Member port 4733 -Force }
$url  = "http://127.0.0.1:$($cfg.port)/"
function Up { try { (Invoke-WebRequest "$($url)api/state" -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200 } catch { $false } }
if (-not (Up)) {
  $py = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
  if (-not $py) { $py = (Get-Command python.exe -ErrorAction Stop).Source }
  Start-Process -FilePath $py -ArgumentList 'server.py' -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput (Join-Path $root 'server.log') -RedirectStandardError (Join-Path $root 'server.err')
  1..30 | ForEach-Object { if (-not (Up)) { Start-Sleep -Milliseconds 500 } }
}
if ($Startup) { $o = $cfg.settings.server.open_on_startup; if ($null -eq $o -or $o) { $Open = $true } }
# Opens as an app: its own window and taskbar icon, no tabs or address bar. A separate Chrome profile keeps the mic/camera
# permissions and the installed app apart from normal browsing.
if ($Open) {
  $prof = Join-Path $env:LOCALAPPDATA 'JarvisApp'
  $chrome = @("$env:ProgramFiles\Google\Chrome\Application\chrome.exe", "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe", "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe", "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
  if (-not $chrome) { Start-Process $url; return }
  Start-Process $chrome -ArgumentList "--app=$url", "--user-data-dir=`"$prof`"", '--start-maximized', '--autoplay-policy=no-user-gesture-required', '--no-first-run', '--no-default-browser-check'
}
