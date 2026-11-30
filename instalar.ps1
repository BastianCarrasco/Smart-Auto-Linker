# Instalador – Smart Auto-Linker
# Crea un entorno virtual, instala las dependencias y prepara el archivo .env.
# Uso (PowerShell, desde esta carpeta):
#   powershell -ExecutionPolicy Bypass -File .\instalar.ps1

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "== Smart Auto-Linker: instalación ==" -ForegroundColor Cyan

$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) {
    Write-Host "No se encontró Python. Instala Python 3.11 o superior desde https://www.python.org" -ForegroundColor Red
    exit 1
}
python --version

if (-not (Test-Path ".venv")) {
    Write-Host "Creando entorno virtual .venv ..."
    python -m venv .venv
}

Write-Host "Instalando dependencias (puede tardar varios minutos) ..."
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Se creó .env a partir de .env.example. Edítalo y completa NEO4J_PASSWORD." -ForegroundColor Yellow
}

Write-Host ""
Write-Host "Instalación completa." -ForegroundColor Green
Write-Host "Siguientes pasos:"
Write-Host "  1. Edita .env (contraseña de Neo4j)"
Write-Host "  2. .\.venv\Scripts\Activate.ps1"
Write-Host "  3. python src\pipeline.py --migrate"
Write-Host "  4. python src\pipeline.py"
Write-Host "  5. python scripts\caso_ideal.py"
