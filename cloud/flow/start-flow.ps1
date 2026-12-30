# Google Flow clips for your channels, without Vercel. Run it, leave the window open:
#
#   powershell -ExecutionPolicy Bypass -File start-flow.ps1
#
# It keeps the sign-ins you already have. First run: installs the GitHub tool, asks you to sign in to
# GitHub once, and updates flow-mcp. Every run: starts Flow's Chrome and flow-mcp, keeps the PC awake,
# downloads the latest worker and restarts it if it stops. Settings (optional, set before running):
#   $env:FLOW_RESOLUTION = "360p"      a third of the credits, softer picture (default 720p)
#   $env:FLOW_DAILY_CREDITS = "100"    never spend more than this a day

$ErrorActionPreference = "Continue" # npm, node and gh write notes to stderr; "Stop" would turn those into crashes
$Repo = "gyuv/youtube-ai-agent"
$Branch = "claude/epic-cannon-4u9o4s"
$FlowMcpCommit = "2a50166159796c7ef1eaf516f06e1656fa66d013" # the version this was built against
$FlowMcp = Join-Path $HOME "flow-mcp"
$FlowHome = Join-Path $HOME ".flow-mcp"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Worker = Join-Path $Here "flow-github.mjs"
try { Start-Transcript -Path (Join-Path $Here "start-flow.log") -Append | Out-Null } catch {}

function Say($text, $color = "Cyan") { Write-Host "[$(Get-Date -Format 'HH:mm:ss')] $text" -ForegroundColor $color }
function Stop-WithMessage($text) { Say $text "Red"; Read-Host "Press Enter to close"; exit 1 }
function Refresh-Path { $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User") }

# 1. Node 22+ and the GitHub tool
foreach ($tool in @(@("node", "OpenJS.NodeJS.LTS", "https://nodejs.org"), @("gh", "GitHub.cli", "https://cli.github.com"))) {
  if (Get-Command $tool[0] -ErrorAction SilentlyContinue) { continue }
  Say "Installing $($tool[0])..."
  winget install --id $tool[1] -e --accept-source-agreements --accept-package-agreements
  Refresh-Path
  if (-not (Get-Command $tool[0] -ErrorAction SilentlyContinue)) { Stop-WithMessage "Install $($tool[0]) from $($tool[2]), then run this again." }
}
if ([int]((node --version) -replace '^v(\d+).*', '$1') -lt 22) { Stop-WithMessage "Node is too old. Install the LTS version from https://nodejs.org, then run this again." }
gh auth status 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) {
  Say "Sign in to GitHub once: copy the code shown below into the browser window that opens." "Yellow"
  gh auth login --hostname github.com --git-protocol https --web --scopes "repo,workflow"
  gh auth status 2>&1 | Out-Null
  if ($LASTEXITCODE -ne 0) { Stop-WithMessage "GitHub sign-in didn't finish. Run this again." }
}

# 2. Keep the PC and screen awake: Chrome stops drawing the Flow page when the screen sleeps
try {
  Add-Type -Namespace Ytos -Name Power -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint flags);' -ErrorAction Stop
  [Ytos.Power]::SetThreadExecutionState([uint32]2147483651) | Out-Null
} catch { Say "Set Sleep to Never in Windows power settings." "Yellow" }

# 3. flow-mcp at the known version. The sign-in lives in .flow-mcp and is not touched
$Marker = Join-Path $FlowMcp ".ytos-version"
if (-not (Test-Path $Marker) -or (Get-Content $Marker -Raw).Trim() -ne $FlowMcpCommit) {
  Say "Updating flow-mcp (a few minutes, only when it changes)..."
  Get-NetTCPConnection -LocalPort 8787 -State Listen -ErrorAction SilentlyContinue | ForEach-Object {
    if ((Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName -eq "node") { Stop-Process -Id $_.OwningProcess -Force }
  }
  $zip = Join-Path $env:TEMP "flow-mcp.zip"; $out = Join-Path $env:TEMP "flow-mcp-new"
  Invoke-WebRequest "https://github.com/GTAI-1/flow-mcp/archive/$FlowMcpCommit.zip" -OutFile $zip -UseBasicParsing
  if (-not (Test-Path $zip)) { Stop-WithMessage "Couldn't download flow-mcp. Check the internet connection and run this again." }
  if (Test-Path $out) { Remove-Item $out -Recurse -Force }
  Expand-Archive $zip -DestinationPath $out -Force
  if (Test-Path $FlowMcp) { Rename-Item $FlowMcp "flow-mcp-old-$(Get-Date -Format 'yyyyMMdd-HHmmss')" -ErrorAction SilentlyContinue }
  if (Test-Path $FlowMcp) { Stop-WithMessage "Close every flow-mcp window, then run this again." }
  Move-Item (Join-Path $out "flow-mcp-$FlowMcpCommit") $FlowMcp
  Push-Location $FlowMcp; npm install --no-audit --no-fund; npm run build; Pop-Location
  if (-not (Test-Path (Join-Path $FlowMcp "dist\studio.js"))) { Stop-WithMessage "flow-mcp didn't build. Send the file start-flow.log to get it fixed." }
  Set-Content $Marker $FlowMcpCommit
}

function Test-Url($url) { try { $null = Invoke-RestMethod $url -TimeoutSec 3 -ErrorAction Stop; $true } catch { $false } }
function Start-Flow {
  if (-not (Test-Url "http://127.0.0.1:9333/json/version")) {
    $chrome = @("$env:ProgramFiles\Google\Chrome\Application\chrome.exe", "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe", "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $chrome) { Stop-WithMessage "Install Google Chrome, then run this again." }
    # these switches keep the page drawing while the window is covered or minimized
    Start-Process $chrome -ArgumentList "--user-data-dir=`"$(Join-Path $FlowHome 'chrome-profile')`"", "--remote-debugging-port=9333", "--no-first-run", "--no-default-browser-check",
      "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding", "--disable-background-timer-throttling", "https://flow.google.com" | Out-Null
    Say "Opened Flow's Chrome window. If it asks, sign in to Google there and open any Flow project. Leave it open." "Yellow"
    Start-Sleep 8
  }
  if (-not (Test-Url "http://127.0.0.1:8787/api/health")) {
    Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$FlowMcp'; npm run studio" -WindowStyle Minimized | Out-Null
    for ($i = 0; $i -lt 30 -and -not (Test-Url "http://127.0.0.1:8787/api/health"); $i++) { Start-Sleep 2 }
  }
}

# 4. Run the worker, always the latest version
while ($true) {
  Start-Flow
  try {
    Invoke-WebRequest "https://raw.githubusercontent.com/$Repo/$Branch/cloud/flow/flow-github.mjs" -OutFile "$Worker.new" -TimeoutSec 30 -UseBasicParsing -ErrorAction Stop
    if ((Get-Content "$Worker.new" -Raw) -match "Flow worker for") { Move-Item "$Worker.new" $Worker -Force }
  } catch { Say "Using the worker already on this PC (no download: $($_.Exception.Message))" "Yellow" }
  if (Test-Path $Worker) { Say "Working. Leave this window open; close it to stop." "Green"; node $Worker }
  Say "The worker stopped. Starting again in 60 seconds." "Yellow"
  Start-Sleep 60
}
