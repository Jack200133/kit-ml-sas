#Requires -Version 5.1
<#
.SYNOPSIS
    Corre "mlsas correr" con el Python del proyecto, guarda un registro y devuelve su código.

.DESCRIPTION
    Lo usa el Programador de tareas; también se puede correr a mano.

    Registros:  .mlsas\registros\corrida-FECHA.log
    Códigos:    los de mlsas (0, 1, 2, 3, 4) y 124 si pasó -LimiteMinutos.

.NOTES
    Sólo usa cmdlets, sin llamadas a .NET: así funciona en equipos con AppLocker o App Control,
    donde los scripts corren en modo de lenguaje restringido. Este archivo se guarda en UTF-8 con
    BOM porque Windows PowerShell 5.1 lee mal los acentos si no lo tiene.
#>
[CmdletBinding()]
param(
    [string] $Python = '{{python}}',
    # Wait-Process admite un máximo de 32767 segundos (546 minutos).
    [ValidateRange(1, 540)] [int] $LimiteMinutos = 240,
    [ValidateRange(1, 3650)] [int] $ConservarDias = 90,
    # La pone sólo el Programador de tareas (registrar-tarea.ps1): con ella, "mlsas estado"
    # distingue una corrida que salió sola de una prueba a mano.
    [switch] $Programada
)

Set-StrictMode -Version 3.0
$ErrorActionPreference = 'Stop'

$raiz = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$registros = Join-Path $raiz '.mlsas\registros'
$null = New-Item -ItemType Directory -Force -Path $registros
$log = Join-Path $registros ('corrida-{0}-{1}.log' -f (Get-Date -Format 'yyyyMMdd-HHmmss'), $PID)

function Write-Registro {
    param([string] $Texto)
    $linea = '{0} [ejecutar.ps1] {1}' -f (Get-Date -Format 's'), $Texto
    Add-Content -LiteralPath $log -Value $linea -Encoding UTF8
    Write-Information $linea -InformationAction Continue
}

if (-not (Split-Path -IsAbsolute $Python)) { $Python = Join-Path $raiz $Python }
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    Write-Registro "ERROR: no existe $Python. Vuelve a crear el entorno virtual."
    exit 2
}

# Sin esto, Python escribe en la página de códigos de Windows y el registro sale con acentos rotos.
$env:PYTHONUTF8 = '1'
$env:PYTHONUNBUFFERED = '1'

$salida = "$log.salida.tmp"
$errores = "$log.errores.tmp"

$orden = @('-m', 'mlsas', 'correr')
if ($Programada) { $orden += '--programada' }
Write-Registro "Inicio: $Python $orden (PowerShell $($PSVersionTable.PSVersion))"
$opciones = @{
    FilePath               = $Python
    ArgumentList           = $orden
    WorkingDirectory       = $raiz
    NoNewWindow            = $true
    PassThru               = $true
    RedirectStandardOutput = $salida
    RedirectStandardError  = $errores
}
try {
    $proceso = Start-Process @opciones
}
catch {
    Write-Registro "ERROR: Windows no dejó arrancar Python. $($_.Exception.Message)"
    exit 2
}
$null = $proceso.Handle # en 5.1, sin leer Handle a tiempo, ExitCode puede quedar vacío

# No se usa -Wait: esperaría también a los procesos hijos (Java) y sin límite.
Wait-Process -InputObject $proceso -Timeout ($LimiteMinutos * 60) -ErrorAction SilentlyContinue

if ($proceso.HasExited) {
    $codigo = $proceso.ExitCode
}
else {
    Write-Registro "ERROR: pasó el límite de $LimiteMinutos minutos; se detiene."
    if (Get-Command taskkill.exe -ErrorAction SilentlyContinue) {
        taskkill.exe /PID $proceso.Id /T /F | Out-Null # /T: también los hijos
    }
    else {
        Stop-Process -InputObject $proceso -Force
    }
    Wait-Process -InputObject $proceso -Timeout 30 -ErrorAction SilentlyContinue
    $codigo = 124
}

foreach ($parte in $errores, $salida) {
    if (Test-Path -LiteralPath $parte) {
        Get-Content -LiteralPath $parte -Encoding UTF8 | Add-Content -LiteralPath $log -Encoding UTF8
        Remove-Item -LiteralPath $parte -Force -ErrorAction SilentlyContinue
    }
}
Write-Registro "Fin con código $codigo. Registro: $log"

$viejos = (Get-Date).AddDays(-$ConservarDias)
Get-ChildItem -LiteralPath $registros -Filter 'corrida-*' -File |
    Where-Object { $_.LastWriteTime -lt $viejos } |
    Remove-Item -Force -ErrorAction SilentlyContinue

exit $codigo
