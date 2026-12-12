# Fast iteration on the race Pi: sync source straight into the running containers,
# instead of the ~2h multi-platform image build that deploy.ps1 does.
#
#   ./deploy/pi-dev.ps1 -Setup                   # once: sync everything, install the overlay, recreate
#   ./deploy/pi-dev.ps1 lapdata                  # sync lapdata, restart it
#   ./deploy/pi-dev.ps1 react,api                # react: build here, copy the bundle (no restart needed)
#   ./deploy/pi-dev.ps1 lapdata -Force           # restart even though a race is under way
#   ./deploy/pi-dev.ps1 -Off                     # remove the overlay: back to the images' own code
#
# How: deploy/compose.pi-dev.yaml becomes /opt/lapcounter/compose.override.yaml, which
# bind-mounts /opt/lapcounter/src/<service> over each image's code folder. The images
# still supply Python, its packages and nginx, so a requirements.txt or Dockerfile change
# still needs deploy.ps1. Syncs the working tree as it is (tracked and new files, not
# ignored ones), committed or not.
#
# ⚠️ Restarting lapdata, ble or gpio mid-race pauses the race (lapdata recovers it as
# Paused; ble holds power at 0), so those are refused while one is under way unless -Force.
# api, dbwriter and react are safe: race state lives in lapdata, and dbwriter's laps are
# queued by the broker while it restarts.

[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('api', 'lapdata', 'ble', 'dbwriter', 'gpio', 'react')]
    [string[]]$Services,

    [switch]$Setup,
    [switch]$Off,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'

$PI   = 'greg@192.168.8.3'
$ROOT = '/opt/lapcounter'
$REPO = Split-Path $PSScriptRoot -Parent
$SSH  = @('-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8')

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Ok($msg)   { Write-Host "    OK  $msg" -ForegroundColor Green }

function Invoke-Pi([string]$cmd) {
    # Remote commands go over as LF text; CRLF from a here-string breaks bash.
    $out = ssh @SSH $PI ("set -o pipefail; " + ($cmd -replace "`r", ''))
    if ($LASTEXITCODE -ne 0) { throw "Command failed on the Pi (exit $LASTEXITCODE):`n$out" }
    $out
}

# Repo folders synced per service, and the containers to restart afterwards.
$Plan = [ordered]@{
    api      = @{ dirs = @('api/app', 'database/migrations'); restart = @('api') }
    lapdata  = @{ dirs = @('lapdata');  restart = @('lapdata') }
    ble      = @{ dirs = @('ble');      restart = @('ble') }
    dbwriter = @{ dirs = @('dbwriter'); restart = @('dbwriter') }
    gpio     = @{ dirs = @('gpio');     restart = @('gpio-1', 'gpio-2') }
    react    = @{ dirs = @();           restart = @() }
}
$RaceCritical = @('lapdata', 'ble', 'gpio-1', 'gpio-2')

# ---------------------------------------------------------------- off
if ($Off) {
    Step 'Removing the dev overlay'
    Invoke-Pi "cd $ROOT && rm -f compose.override.yaml && docker compose up -d 2>&1 | tail -5"
    Ok 'containers recreated on their images (src/ left in place, unused)'
    return
}

if ($Setup) { $Services = @($Plan.Keys | ForEach-Object { "$_" }) }
if (-not $Services) { throw 'Name the services to sync (e.g. lapdata,react), or use -Setup / -Off.' }

ssh @SSH $PI 'true' 2>$null
if ($LASTEXITCODE -ne 0) { throw "Cannot reach the Pi at $PI (on the Scalextric WiFi?)." }

# ---------------------------------------------------------------- race guard
$toRestart = @($Services | ForEach-Object { $Plan[$_].restart } | Where-Object { $_ })
if (-not $Force -and ($toRestart | Where-Object { $RaceCritical -contains $_ })) {
    $state = ssh @SSH $PI "docker exec mosquitto mosquitto_sub -t race_state -C 1 -W 3 2>/dev/null" |
             ConvertFrom-Json -ErrorAction SilentlyContinue
    if ($state -and $state.state -in @('ArmedForStart', 'Running', 'Yellow', 'SafetyCar', 'Paused')) {
        throw "Race $($state.race_id) is $($state.state): restarting $($toRestart -join ', ') would pause it. " +
              'End it first, or pass -Force.'
    }
}

# ---------------------------------------------------------------- stage
$stage = Join-Path $env:TEMP 'lapcounter-pi-dev'
Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory $stage | Out-Null

$remoteDirs = @()
foreach ($svc in $Services) {
    foreach ($dir in $Plan[$svc].dirs) {
        Step "Staging $dir"
        $files = git -C $REPO ls-files -co --exclude-standard -- $dir |
                 Where-Object { $_ -notmatch '^api/app/media/' }
        foreach ($f in $files) {
            $src = Join-Path $REPO $f
            if (-not (Test-Path $src -PathType Leaf)) { continue }   # deleted, not yet committed
            $dst = Join-Path $stage $f
            New-Item -ItemType Directory (Split-Path $dst) -Force | Out-Null
            Copy-Item $src $dst
        }
        $remoteDirs += $dir
        Ok "$(@($files).Count) files"
    }
}

if ($Services -contains 'react') {
    Step 'Building react'
    # In a node container, like react/Dockerfile.prod, so it doesn't depend on (or touch)
    # this machine's react/node_modules: ~/.npmrc has os=linux, which leaves those without
    # the Windows rollup binary. The container's node_modules lives in its own volume and
    # is reinstalled only when package-lock.json changes. Same build args as
    # react/build-and-push-react.ps1.
    docker info *>$null
    if ($LASTEXITCODE -ne 0) { throw 'Docker Desktop is not running (needed to build react).' }
    $out = Join-Path $stage 'react-dist'
    New-Item -ItemType Directory $out | Out-Null
    $build = 'cd /src && h=$(sha1sum package-lock.json | cut -c1-40) && ' +
             'if [ "$(cat /nm/.lock-hash 2>/dev/null)" != "$h" ]; then ' +
             'rm -rf /nm/* && cp package.json package-lock.json /nm/ && (cd /nm && npm ci --no-audit --no-fund --loglevel=error) && echo $h > /nm/.lock-hash; fi && ' +
             'rm -rf /work && mkdir /work && cp -r index.html vite.config.js package.json public src /work/ && ' +
             'ln -s /nm/node_modules /work/node_modules && cd /work && npx vite build --outDir /out --emptyOutDir 2>&1 | tail -3'
    docker run --rm -v "$(Join-Path $REPO 'react'):/src:ro" -v lapcounter-pi-dev-react-nm:/nm -v "${out}:/out" `
        -e VITE_CAR_MEDIA_FOLDER=media/cars -e VITE_ADMIN_PIN=1234 node:20-alpine sh -c $build
    if ($LASTEXITCODE -ne 0) { throw 'react build failed' }
    $remoteDirs += 'react-dist'
    Ok 'bundle built'
}

# ---------------------------------------------------------------- copy
Step 'Copying to the Pi'
$tar = Join-Path $env:TEMP 'lapcounter-pi-dev.tar'
tar -cf $tar -C $stage .
if ($LASTEXITCODE -ne 0) { throw 'tar failed' }
scp -q @SSH $tar "${PI}:/tmp/lapcounter-pi-dev.tar"
if ($LASTEXITCODE -ne 0) { throw 'scp failed' }

# Empty each folder rather than deleting it: a container's bind mount holds on to the
# folder itself, so a recreated one would leave the container on the deleted copy. api's
# media/ is kept, since the car_images volume is mounted inside it.
$clean = ($remoteDirs | ForEach-Object {
    "mkdir -p src/$_ && find src/$_ -mindepth 1 -maxdepth 1 ! -name media -exec rm -rf {} +"
}) -join ' && '
Invoke-Pi "cd $ROOT && $clean && tar -xf /tmp/lapcounter-pi-dev.tar -C src && rm /tmp/lapcounter-pi-dev.tar" | Out-Null
Ok "synced: $($remoteDirs -join ', ')"

# ---------------------------------------------------------------- apply
if ($Setup) {
    Step 'Installing the overlay and recreating the containers'
    scp -q @SSH (Join-Path $PSScriptRoot 'compose.pi-dev.yaml') "${PI}:$ROOT/compose.override.yaml"
    if ($LASTEXITCODE -ne 0) { throw 'scp of the overlay failed' }
    # No --profile: the stopped gpio containers stay stopped.
    Invoke-Pi "cd $ROOT && docker compose up -d 2>&1 | tail -12"
    Ok 'overlay active'
    $targets = @('ble')
} else {
    if ($Services -contains 'api') {
        Step 'Applying any new migrations'
        Invoke-Pi 'docker start -a migrate 2>&1 | tail -3'
    }
    # Only restart what is running: gpio is normally stopped while ble is the Layer 1.
    $running = @(Invoke-Pi "docker ps --format '{{.Names}}'")
    $targets = @($toRestart | Where-Object { $running -contains $_ })
    $others  = @($targets | Where-Object { $_ -ne 'ble' })
    if ($others) {
        Step "Restarting $($others -join ', ')"
        Invoke-Pi "docker restart $($others -join ' ')" | Out-Null
        Ok 'restarted'
    }
}

# BlueZ, not the container, owns the powerbase link, so it outlives a stopped ble, and a
# connected powerbase doesn't advertise: the new ble would never find it. Free it between
# stop and start. Matches by name, so no other Bluetooth device is touched.
if ($targets -contains 'ble') {
    Step 'Restarting ble (freeing the powerbase link first)'
    Invoke-Pi ('docker stop ble >/dev/null && ' +
               'for d in $(bluetoothctl devices Connected | grep -i scalextric | cut -d" " -f2); do ' +
               'timeout 8 bluetoothctl disconnect $d >/dev/null && echo "freed $d"; done; ' +
               'docker start ble >/dev/null')
    Ok 'ble restarted: it reconnects within ~15s'
}

Step 'Status'
Invoke-Pi "docker ps --format '{{.Names}}  {{.Status}}' | sort"
if ($Services -contains 'react') { Write-Host "`n    react: reload the page in the browser." }
