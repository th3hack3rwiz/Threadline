# One-click launcher: prepares everything Threadline needs, then starts the dashboard + API.
#   Double-click "Start Threadline.cmd", or:
#   powershell -ExecutionPolicy Bypass -File scripts\start.ps1 [-Port 8000] [-NoBrowser] [-SkipAI] [-CreateShortcut] [-Lan]
#   -Lan: also reachable from phones/tablets on the same Wi-Fi (adds a firewall rule once, asks for admin).
#
# Steps: first-time setup -> Python deps / dashboard build if stale -> Ollama (tray app) + embedding model -> checks
#        (memory, keys) -> server -> browser. Nothing large is downloaded without asking.
param([int]$Port = 0, [switch]$NoBrowser, [switch]$SkipAI, [switch]$CreateShortcut, [switch]$Lan)
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:Path = (Join-Path $root '.tools\node') + ';' + [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')
$Host.UI.RawUI.WindowTitle = "Threadline"

function Step($n, $msg) { Write-Host "[$n] $msg" -ForegroundColor Cyan }
function Ok($msg)   { Write-Host "    ok    $msg" -ForegroundColor Green }
function Warn($msg) { Write-Host "    warn  $msg" -ForegroundColor Yellow }
function Fail($msg) { Write-Host "    error $msg" -ForegroundColor Red; exit 1 }

if ($CreateShortcut) {
    $lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) "Threadline.lnk"
    $s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
    $s.TargetPath = Join-Path $root "Start Threadline.cmd"
    $s.WorkingDirectory = $root
    $s.IconLocation = "$env:SystemRoot\System32\shell32.dll,13"
    $s.Save()
    $lnk2 = Join-Path ([Environment]::GetFolderPath('Desktop')) "Threadline (phone access).lnk"
    $s2 = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk2)
    $s2.TargetPath = Join-Path $root "Start Threadline.cmd"
    $s2.Arguments = "-Lan"
    $s2.WorkingDirectory = $root
    $s2.IconLocation = "$env:SystemRoot\System32\shell32.dll,13"
    $s2.Save()
    Write-Host "Desktop shortcuts created: $lnk, $lnk2" -ForegroundColor Green
    exit 0
}

# ---------------------------------------------------------------- port / already running
if ($Port -eq 0) {
    $line = Select-String -Path .env -Pattern '^API_PORT=(\d+)' -ErrorAction SilentlyContinue
    $Port = if ($line) { [int]$line.Matches[0].Groups[1].Value } else { 8000 }
}
$url = "http://localhost:$Port"
# Checks use 127.0.0.1: on Windows "localhost" tries IPv6 first and every request then waits ~2 s
$probe = "http://127.0.0.1:$Port"
try {
    $page = Invoke-WebRequest "$probe/" -UseBasicParsing -TimeoutSec 5
    if ($page.Content -notmatch "Threadline") { throw "not Threadline" }
    Write-Host "Threadline is already running at $url - opening it." -ForegroundColor Green
    if (-not $NoBrowser) { Start-Process $url }
    exit 0
} catch {
    if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
        Fail "Port $Port is used by another program. Close it or start with -Port 8010."
    }
}

# ---------------------------------------------------------------- 1. application
Step 1 "Application"
if (-not (Test-Path .venv) -or -not (Test-Path web\dist\index.html)) {
    Warn "first run - running setup (Python environment + dashboard build)"
    & cmd /c (Join-Path $root "Install Threadline.cmd") --yes --skip-ai
    if ($LASTEXITCODE) { Fail "setup failed (see above)" }
}
# Python packages: re-sync when uv.lock / pyproject.toml changed since the last sync
$marker = ".venv\.threadline-synced"
$lockTime = @((Get-Item uv.lock).LastWriteTime, (Get-Item pyproject.toml).LastWriteTime) | Sort-Object | Select-Object -Last 1
if (-not (Test-Path $marker) -or (Get-Item $marker).LastWriteTime -lt $lockTime) {
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        Write-Host "    syncing Python packages..."
        uv sync --quiet
        if ($LASTEXITCODE) { Fail "uv sync failed" }
        New-Item -ItemType File -Force $marker | Out-Null
    } else { Warn "uv not found - Python packages not re-synced (winget install astral-sh.uv)" }
}
Ok "Python environment"
# Dashboard: rebuild when any source file is newer than the build
$built = (Get-Item web\dist\index.html).LastWriteTime
$newest = Get-ChildItem web\src, web\index.html, web\package.json, web\vite.config.* -Recurse -File -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime | Select-Object -Last 1
if ($newest -and $newest.LastWriteTime -gt $built) {
    if (Get-Command npm -ErrorAction SilentlyContinue) {
        Write-Host "    dashboard sources changed ($($newest.Name)) - rebuilding..."
        npm --prefix web run build --silent | Out-Null
        if ($LASTEXITCODE) { Warn "dashboard build failed - starting with the previous build" } else { Ok "dashboard rebuilt" }
    } else { Warn "Node.js not found - dashboard not rebuilt (winget install OpenJS.NodeJS.LTS)" }
} else { Ok "dashboard build up to date" }

# ---------------------------------------------------------------- 2. local AI
Step 2 "Embedding model (Ollama)"
$ollamaUrl = "http://127.0.0.1:11434"
$ou = Select-String -Path .env -Pattern '^OLLAMA_URL=(\S+)' -ErrorAction SilentlyContinue
if ($ou) { $ollamaUrl = $ou.Matches[0].Groups[1].Value.TrimEnd('/') -replace '://(localhost|host\.docker\.internal)', '://127.0.0.1' }
function OllamaUp { try { Invoke-RestMethod "$ollamaUrl/api/version" -TimeoutSec 3 | Out-Null; $true } catch { $false } }

if ($SkipAI) { Warn "skipped (-SkipAI): TF-IDF similarity instead of embeddings" }
else {
    $models = [Environment]::GetEnvironmentVariable('OLLAMA_MODELS','User')
    if (-not $models) { $models = [Environment]::GetEnvironmentVariable('OLLAMA_MODELS','Machine') }
    if ($models -and -not (Test-Path $models)) {
        Warn "model folder $models is not available - connect the external drive, then restart this launcher"
    }
    if (-not (OllamaUp)) {
        # The tray app runs Ollama independently of this window (a server started from a console dies with it)
        $tray = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama app.exe"
        if (Test-Path $tray) { Start-Process $tray }
        elseif (Get-Command ollama -ErrorAction SilentlyContinue) { Start-Process ollama -ArgumentList serve -WindowStyle Hidden }
        else { Warn "Ollama is not installed (https://ollama.com) - TF-IDF similarity is used instead of embeddings" }
        Write-Host "    starting Ollama..." -NoNewline
        $sw = [Diagnostics.Stopwatch]::StartNew()
        while (-not (OllamaUp) -and $sw.Elapsed.TotalSeconds -lt 45) { Start-Sleep -Milliseconds 750; Write-Host "." -NoNewline }
        Write-Host (" {0:N0} s" -f $sw.Elapsed.TotalSeconds)
    }
    if (OllamaUp) {
        Ok "Ollama running"
        $have = @((Invoke-RestMethod "$ollamaUrl/api/tags" -TimeoutSec 10).models | ForEach-Object { $_.name })
        foreach ($m in @("bge-m3")) {
            if ($have | Where-Object { $_ -eq $m -or $_ -eq "${m}:latest" }) { Ok "model $m"; continue }
            Warn "model $m is missing"
            $ans = Read-Host "    Download $m now? (~1.2 GB) [y/N]"
            if ($ans -match '^[yY]') { ollama pull $m } else { Warn "continuing without $m" }
        }
    } elseif (-not $SkipAI) { Warn "Ollama did not start - TF-IDF similarity is used instead of embeddings" }
}

# ---------------------------------------------------------------- 3. machine checks
Step 3 "Machine"
$os = Get-CimInstance Win32_OperatingSystem
$freeCommit = [math]::Round($os.FreeVirtualMemory / 1MB, 1)
if ($freeCommit -lt 3) {
    Warn "only $freeCommit GB free memory (large analyses need ~3 GB). Close these before analysing:"
    Get-Process | Group-Object Name | ForEach-Object {
        [pscustomobject]@{ App = $_.Name; GB = [math]::Round((($_.Group | Measure-Object PagedMemorySize64 -Sum).Sum) / 1GB, 1) } } |
        Where-Object { $_.GB -ge 0.5 -and $_.App -notmatch '^(Memory Compression|System|svchost|MsMpEng|dwm|explorer|python|llama-server|ollama.*)$' } |
        Sort-Object GB -Descending | Select-Object -First 5 | ForEach-Object { Write-Host "            $($_.App)  $($_.GB) GB" -ForegroundColor Yellow }
} else { Ok "$freeCommit GB free memory" }
if (Test-Path .env) {
    $envText = Get-Content .env -Raw
    foreach ($k in @("YOUTUBE_API_KEY", "TELEGRAM_API_ID", "FACTCHECK_API_KEY", "NVIDIA_API_KEY")) {
        if ($envText -match "(?m)^$k=\S+") { Ok "$k set" } else { Warn "$k not set in .env (that feature is unavailable)" }
    }
} else { Warn ".env missing - live collection unavailable (demo mode works)" }

# ---------------------------------------------------------------- 4. server + browser
Step 4 "Threadline"
if (-not $NoBrowser) {
    Start-Job -ScriptBlock { param($u, $p) for ($i = 0; $i -lt 60; $i++) { try { Invoke-WebRequest "$p/" -UseBasicParsing -TimeoutSec 3 | Out-Null; Start-Process $u; break } catch { Start-Sleep 1 } } } -ArgumentList $url, $probe | Out-Null
}
$bindHost = "127.0.0.1"
if ($Lan) {
    # Phones on the same Wi-Fi: listen on all interfaces, allow the port from the local subnet only (any profile,
    # because home Wi-Fi is often marked "Public"). The rule is created once, through a UAC prompt.
    $bindHost = "0.0.0.0"
    $ruleName = "Threadline (LAN) port $Port"
    if (-not (Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue)) {
        Warn "adding Windows Firewall rule '$ruleName' (local network only) - approve the admin prompt"
        $cmd = "New-NetFirewallRule -DisplayName '$ruleName' -Direction Inbound -Protocol TCP -LocalPort $Port -RemoteAddress LocalSubnet -Profile Any -Action Allow | Out-Null"
        try { Start-Process powershell.exe -Verb RunAs -Wait -WindowStyle Hidden -ArgumentList "-NoProfile", "-Command", $cmd } catch { Warn "firewall rule not added (prompt declined) - phones will not connect" }
    }
    $ips = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object {
        $_.PrefixOrigin -in @('Dhcp', 'Manual') -and $_.IPAddress -notmatch '^(127\.|169\.254\.)' -and $_.InterfaceAlias -notmatch 'vEthernet|VMware|VirtualBox|WSL|Loopback' }
    foreach ($ip in $ips) { Write-Host "    phone / tablet on the same Wi-Fi: http://$($ip.IPAddress):$Port   ($($ip.InterfaceAlias))" -ForegroundColor Green }
    Warn "no login on Threadline: anyone on this network can open it while this window is open"
}
Write-Host "    running at $url - keep this window open; close it or press Ctrl+C to stop." -ForegroundColor Green
& .\.venv\Scripts\python.exe -m socmint.cli serve --host $bindHost --port $Port
