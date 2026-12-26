#Requires -Version 5.1
<#
.SYNOPSIS
    Crea o actualiza la tarea de Windows que corre el modelo de lunes a viernes.

.DESCRIPTION
    Corre todos los días hábiles aunque el modelo sea semanal o mensual: "mlsas correr" sabe si
    ya hizo el corte, y si la fuente no estaba lista lo intenta al día siguiente.

    Por defecto corre sólo con tu sesión de Windows abierta (sirve bloqueada) y no guarda ninguna
    contraseña. Con -SinSesion corre aunque nadie haya entrado. En ese caso:
    - Windows guarda tu contraseña; si la cambias, ejecuta otra vez este archivo.
    - La cuenta necesita el derecho "Iniciar sesión como proceso por lotes".
    - Comprueba después que SAS responda así: con -SinSesion no ve unidades como Z:.

    Usa la cuenta que tiene la clave de SAS. No uses SYSTEM.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File despliegue\pc\registrar-tarea.ps1 -Hora 06:37

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File despliegue\pc\registrar-tarea.ps1 -SoloXml tarea.xml

    No registra nada: escribe el archivo para revisarlo o enviarlo a sistemas.
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidatePattern('^[\w .-]{1,100}$')] [string] $Nombre = '{{nombre}}',
    [ValidatePattern('^([01]\d|2[0-3]):[0-5]\d$')] [string] $Hora = '06:37',
    [ValidateRange(1, 9)] [int] $LimiteHoras = 5,
    [switch] $SinSesion,
    # Despierta el equipo si está suspendido (no lo enciende si está apagado).
    [switch] $Despertar,
    [string] $Usuario = "$env:USERDOMAIN\$env:USERNAME",
    [string] $SoloXml = ''
)

Set-StrictMode -Version 3.0
$ErrorActionPreference = 'Stop'

$raiz = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)

function ConvertTo-TextoXml {
    param([string] $Texto)
    $Texto -replace '&', '&amp;' -replace '<', '&lt;' -replace '>', '&gt;' -replace '"', '&quot;'
}

$programa = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
# El límite de ejecutar.ps1 vence antes que el de la tarea: sólo él detiene también a Java.
$argumentos = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass ' +
    "-File `"$PSScriptRoot\ejecutar.ps1`" -LimiteMinutos $($LimiteHoras * 60 - 15) -Programada"
$sesion = if ($SinSesion) { 'Password' } else { 'InteractiveToken' }
# Desde mañana: con la fecha de hoy y StartWhenAvailable arrancaría enseguida.
$inicio = '{0}T{1}:00' -f (Get-Date).AddDays(1).ToString('yyyy-MM-dd'), $Hora

$xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Lee de SAS, predice, monitorea y avisa. Carpeta: $(ConvertTo-TextoXml $raiz)</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>$inicio</StartBoundary>
      <ScheduleByWeek><WeeksInterval>1</WeeksInterval><DaysOfWeek><Monday /><Tuesday /><Wednesday /><Thursday /><Friday /></DaysOfWeek></ScheduleByWeek>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Autor">
      <UserId>$(ConvertTo-TextoXml $Usuario)</UserId>
      <LogonType>$sesion</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
    <WakeToRun>$("$Despertar".ToLower())</WakeToRun>
    <ExecutionTimeLimit>PT${LimiteHoras}H</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Autor">
    <Exec>
      <Command>$(ConvertTo-TextoXml $programa)</Command>
      <Arguments>$(ConvertTo-TextoXml $argumentos)</Arguments>
      <WorkingDirectory>$(ConvertTo-TextoXml $raiz)</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@

if ($SoloXml) {
    # UTF-16 con BOM, como declara el encabezado.
    Set-Content -LiteralPath $SoloXml -Value $xml -Encoding Unicode
    Write-Information "Escrito: $SoloXml. No se registró nada." -InformationAction Continue
    return
}

$tarea = @{ TaskName = $Nombre; TaskPath = '\mlsas\'; Xml = $xml; Force = $true }
if ($SinSesion) {
    $credencial = Get-Credential -UserName $Usuario -Message 'Tu contraseña de Windows (no el PIN)'
    $tarea.User = $Usuario
    $tarea.Password = $credencial.GetNetworkCredential().Password
}
if ($PSCmdlet.ShouldProcess("\mlsas\$Nombre", 'Registrar tarea programada')) {
    $null = Register-ScheduledTask @tarea
    Get-ScheduledTask -TaskPath '\mlsas\' -TaskName $Nombre | Get-ScheduledTaskInfo |
        Select-Object TaskName, NextRunTime
}
