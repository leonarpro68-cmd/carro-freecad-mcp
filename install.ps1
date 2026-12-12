# =====================================================================
#  carro-freecad-mcp  ·  instalador
#  Uso:  powershell -ExecutionPolicy Bypass -File .\install.ps1 [-NoPause]
# =====================================================================
param([switch]$NoPause)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Write-Host "==> carpeta del servidor: $root" -ForegroundColor Cyan

# ---------------------------------------------------------------------
# 1. Buscar un Python 3.10+ real
# ---------------------------------------------------------------------
function Resolve-Python {
    param([string]$Exe, [string[]]$Pre = @())
    try {
        if (-not (Get-Command $Exe -ErrorAction SilentlyContinue) -and -not (Test-Path $Exe)) {
            return $null
        }
        $ver = (& $Exe @Pre --version 2>&1 | Out-String).Trim()
    } catch { return $null }
    if ($ver -notmatch "Python 3\.(\d+)") { return $null }
    if ([int]$Matches[1] -lt 10) { return $null }
    try {
        $real = (& $Exe @Pre -c "import sys; print(sys.executable)" 2>&1 | Out-String).Trim()
    } catch { return $null }
    if ($real -and (Test-Path $real) -and $real -notmatch "WindowsApps") {
        return [pscustomobject]@{ Path = $real; Version = $ver }
    }
    return $null
}

function Find-Python {
    $cands = @(
        @{ Exe = "py";      Pre = @("-3.13") },
        @{ Exe = "py";      Pre = @("-3.12") },
        @{ Exe = "py";      Pre = @("-3.11") },
        @{ Exe = "py";      Pre = @("-3.10") },
        @{ Exe = "py";      Pre = @("-3")    },
        @{ Exe = "python";  Pre = @()        },
        @{ Exe = "python3"; Pre = @()        }
    )
    foreach ($c in $cands) {
        $r = Resolve-Python -Exe $c.Exe -Pre $c.Pre
        if ($r) { return $r }
    }
    # instalaciones que no estan en PATH
    $globs = @(
        "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe",
        "$env:ProgramFiles\Python3*\python.exe",
        "${env:ProgramFiles(x86)}\Python3*\python.exe",
        "C:\Python3*\python.exe"
    )
    foreach ($g in $globs) {
        $hits = Get-ChildItem $g -ErrorAction SilentlyContinue |
                Sort-Object FullName -Descending
        foreach ($h in $hits) {
            $r = Resolve-Python -Exe $h.FullName
            if ($r) { return $r }
        }
    }
    return $null
}

Write-Host "==> buscando Python 3.10+ ..." -ForegroundColor Cyan
$py = Find-Python

if (-not $py) {
    Write-Host "No encontre Python 3.10+ en este equipo." -ForegroundColor Yellow
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        $r = Read-Host "Lo instalo ahora con winget (Python 3.12, solo para tu usuario)? [s/N]"
        if ($r -match "^[sSyY]") {
            winget install -e --id Python.Python.3.12 --scope user `
                --accept-source-agreements --accept-package-agreements
            Write-Host "==> re-buscando Python ..." -ForegroundColor Cyan
            Start-Sleep -Seconds 3
            $py = Find-Python
        }
    } else {
        Write-Host "winget tampoco esta disponible." -ForegroundColor Yellow
    }
}

if (-not $py) {
    Write-Host ""
    Write-Host "Instala Python 3.12 a mano desde https://www.python.org/downloads/" -ForegroundColor Red
    Write-Host "IMPORTANTE: marca 'Add python.exe to PATH' en la primera pantalla." -ForegroundColor Red
    Write-Host "Despues volve a correr este script."
    if (-not $NoPause) { Read-Host "Enter para salir" }; exit 1
}
Write-Host "==> python: $($py.Version)  ->  $($py.Path)" -ForegroundColor Green

# ---------------------------------------------------------------------
# 2. venv (fuera de OneDrive para no sincronizar miles de archivos)
# ---------------------------------------------------------------------
$venvRoot = Join-Path $env:LOCALAPPDATA "carro-freecad-mcp"
$venv     = Join-Path $venvRoot ".venv"
$vpy      = Join-Path $venv "Scripts\python.exe"

if (-not (Test-Path $vpy)) {
    New-Item -ItemType Directory -Force -Path $venvRoot | Out-Null
    Write-Host "==> creando venv en $venv" -ForegroundColor Cyan
    & $py.Path -m venv $venv
}
if (-not (Test-Path $vpy)) {
    Write-Host "Fallo la creacion del venv." -ForegroundColor Red
    if (-not $NoPause) { Read-Host "Enter para salir" }; exit 1
}

Write-Host "==> instalando dependencias..." -ForegroundColor Cyan
& $vpy -m pip install --upgrade pip --quiet --disable-pip-version-check
& $vpy -m pip install --quiet --disable-pip-version-check -r (Join-Path $root "requirements.txt")
& $vpy -c "import mcp.server.fastmcp; print('deps OK')"
if ($LASTEXITCODE -ne 0) {
    Write-Host "Las dependencias no importan bien." -ForegroundColor Red
    if (-not $NoPause) { Read-Host "Enter para salir" }; exit 1
}

# ---------------------------------------------------------------------
# 3. Addon CarroMCP dentro de FreeCAD (arranca el puente al abrir FreeCAD)
# ---------------------------------------------------------------------
$fcRoot = Join-Path $env:APPDATA "FreeCAD"
$modDirs = @(Join-Path $fcRoot "Mod")                       # FreeCAD 0.21 / 1.0
Get-ChildItem $fcRoot -Directory -Filter "v*" -ErrorAction SilentlyContinue |
    ForEach-Object { $modDirs += (Join-Path $_.FullName "Mod") }   # FreeCAD 1.1+: v1-1\Mod
if (-not (Test-Path (Join-Path $fcRoot "v1-1"))) { $modDirs += (Join-Path $fcRoot "v1-1\Mod") }

$src = Join-Path $root "addon\CarroMCP"
foreach ($m in $modDirs) {
    $dst = Join-Path $m "CarroMCP"
    New-Item -ItemType Directory -Force -Path $dst | Out-Null
    Copy-Item (Join-Path $src "*") $dst -Recurse -Force
    Write-Host "==> addon copiado a $dst" -ForegroundColor Green
}

Write-Host ""
Write-Host "LISTO." -ForegroundColor Green
Write-Host "  interprete : $vpy"
Write-Host "  server     : $(Join-Path $root 'src\server.py')"
Write-Host ""
Write-Host "Ahora registra el MCP en tu IA (ver README):" -ForegroundColor Yellow
Write-Host "  Claude Desktop: Settings > Extensiones > Instalar extension sin empaquetar > esta carpeta"
Write-Host "  Claude Code   : claude mcp add carro-freecad --scope user -- `"$vpy`" `"$(Join-Path $root 'src\server.py')`""
Write-Host "Despues abre FreeCAD (en la Vista de informe sale 'Carro MCP: escuchando') y pedi: 'corre fc_status'."
Write-Host ""
if (-not $NoPause) { Read-Host "Enter para salir" }
