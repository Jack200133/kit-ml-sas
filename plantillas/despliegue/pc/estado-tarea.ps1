#Requires -Version 5.1
<#
.SYNOPSIS
    Dice cuándo corrió la tarea, qué significa su último resultado y cuándo vuelve a correr.
#>
[CmdletBinding()]
param([string] $Nombre = '{{nombre}}')

Set-StrictMode -Version 3.0
$ErrorActionPreference = 'Stop'

$significado = @{
    # Códigos de mlsas y de ejecutar.ps1
    '0'          = 'Todo bien: corrió, o ese corte ya estaba hecho.'
    '1'          = 'Error inesperado: lee el registro más reciente en .mlsas\registros.'
    '2'          = 'Hay que corregir configuración o credenciales; no se arregla repitiendo.'
    '3'          = 'Corrió bien y el modelo pide atención: lee el reporte de monitoreo.'
    '4'          = 'Todavía no: SAS no respondió o la fuente no está lista. Se intenta el próximo día.'
    '124'        = 'Pasó el límite de tiempo y se detuvo.'
    # Estados del Programador de tareas
    '267009'     = 'Está corriendo en este momento.'
    '267011'     = 'Todavía no ha corrido nunca.'
    '267014'     = 'Alguien, o el límite de tiempo de la tarea, la detuvo.'
    '2147942402' = 'No encuentra el programa: revisa si la carpeta del proyecto se movió.'
    '2147942405' = 'Acceso denegado.'
    '2147942667' = 'La carpeta del proyecto ya no existe: registra la tarea otra vez.'
    '2147943645' = 'La tarea exige una sesión abierta y no había ninguna.'
    '2147943726' = 'Usuario o contraseña incorrectos: si cambió tu clave, registra la tarea otra vez.'
    '2147943785' = 'La cuenta no tiene el derecho "Iniciar sesión como proceso por lotes"; pídelo a sistemas.'
    '2147946720' = 'Windows rechazó el inicio; por ejemplo, ya había otra corrida.'
    '3221225786' = 'Se cerró la ventana o la sesión mientras corría.'
}

$info = Get-ScheduledTask -TaskPath '\mlsas\' -TaskName $Nombre | Get-ScheduledTaskInfo
$codigo = "$($info.LastTaskResult)"
$texto = if ($significado.ContainsKey($codigo)) { $significado[$codigo] } else { 'Código no documentado aquí.' }
[pscustomobject]@{
    Tarea            = $Nombre
    UltimaCorrida    = $info.LastRunTime
    Resultado        = '{0} (0x{1:X})' -f $codigo, [uint32] $info.LastTaskResult
    Significado      = $texto
    ProximaCorrida   = $info.NextRunTime
    CorridasPerdidas = $info.NumberOfMissedRuns
}
