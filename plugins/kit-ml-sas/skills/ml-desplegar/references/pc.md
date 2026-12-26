# Correr en una PC

La tarea del sistema llama a `despliegue/pc/ejecutar.ps1` (Windows) o `ejecutar.sh` (Linux, macOS). Ese guion corre `mlsas correr` con el Python del proyecto, pone un límite de tiempo, guarda un registro y devuelve el código de salida.

## Pregunta antes

1. **¿En qué equipo va a correr?** `mlsas desplegar pc` se ejecuta en ése, porque los archivos llevan sus rutas. Por eso `despliegue/pc/` no va a git: en otro equipo se genera otra vez. Ahí también hacen falta el proyecto, el kit y su propio `.env`.
2. **¿A qué hora están listos los datos, y a qué hora usan el resultado?** La corrida va en medio, con margen. 06:37, de lunes a viernes y en la hora de ese equipo, es sólo un punto de partida.
3. **¿La sesión de Windows queda abierta a esa hora?** Sirve bloqueada. Si la cierran, hace falta `-SinSesion`.
4. **¿Ya corre en otro equipo, en Docker, en Connect o en Actions?** Deja uno solo: dos publicarían lo mismo en la misma tabla.

## Requisitos

- `mlsas correr --sin-publicar --sin-avisar` ya funciona en este equipo y con esta cuenta.
- El equipo está encendido y con red a la hora de la corrida. Si estaba apagado, Windows y systemd la hacen al volver; una Mac, sólo si estaba dormida.
- El proyecto está en una carpeta local que no se va a mover. Ni unidad de red ni carpeta sincronizada (OneDrive).

La clave se queda en `.env` o en `authinfo`. La tarea no la guarda.

## Windows

```text
mlsas desplegar pc
powershell -ExecutionPolicy Bypass -File despliegue\pc\ejecutar.ps1
powershell -ExecutionPolicy Bypass -File despliegue\pc\registrar-tarea.ps1 -Hora 06:37
schtasks /Run /TN "mlsas\NOMBRE"
powershell -ExecutionPolicy Bypass -File despliegue\pc\estado-tarea.ps1
```

El tercero crea algo en el equipo: la persona lo confirma antes, con la hora que acordaron en `-Hora`. `NOMBRE` es el del proyecto; `mlsas desplegar` ya lo escribe.

**Empieza con la opción por defecto**: corre sólo con la sesión de Windows abierta (sirve bloqueada) y no guarda contraseñas. Opciones de `registrar-tarea.ps1`:

| Opción | Para qué |
|---|---|
| `-SinSesion` | corre aunque nadie haya entrado. Lo ejecuta la persona, porque Windows le pide su contraseña (no el PIN) |
| `-Despertar` | despierta el equipo si está suspendido; no lo enciende |
| `-LimiteHoras 8` | si la extracción tarda mucho; por defecto, 5 |
| `-SoloXml tarea.xml` | no registra nada; escribe la definición para que sistemas la revise |

Con `-SinSesion` no se ven unidades como `Z:`, y al cambiar la contraseña de Windows hay que registrar otra vez. Comprueba que `com` funcione así; si no, usa `SAS_METODO=iom`.

**Si la empresa no permite scripts `.ps1`**, la misma tarea sin el guion, y por lo tanto sin registro ni límite:

```text
schtasks /Create /TN "mlsas\NOMBRE" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 06:37 /TR "\"C:\ruta\.venv\Scripts\python.exe\" -m mlsas correr --programada --proyecto \"C:\ruta\""
```

Quitarla: `schtasks /Delete /TN "mlsas\NOMBRE"`.

## Linux

```text
bash despliegue/pc/ejecutar.sh; echo $?
mkdir -p ~/.config/systemd/user
cp despliegue/pc/mlsas-NOMBRE.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now mlsas-NOMBRE.timer
loginctl enable-linger
systemctl --user list-timers
```

Para otra hora, cambia `OnCalendar` en `despliegue/pc/mlsas-NOMBRE.timer` antes de copiarlo. `enable-linger` hace que corra aunque nadie haya entrado. Sin systemd, usa la línea de `despliegue/pc/crontab.ejemplo`; cron no recupera una corrida perdida. Quitarla: `systemctl --user disable --now mlsas-NOMBRE.timer`.

## macOS

```text
bash despliegue/pc/ejecutar.sh; echo $?
cp despliegue/pc/mlsas.NOMBRE.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/mlsas.NOMBRE.plist
launchctl kickstart gui/$(id -u)/mlsas.NOMBRE
```

Para otra hora, cambia `Hour` y `Minute` en los cinco días del `.plist` antes de copiarlo. Corre sólo con tu sesión abierta. macOS impide a las tareas leer Documentos, Escritorio y Descargas: pon el proyecto en otra carpeta. Quitarla: `launchctl bootout gui/$(id -u)/mlsas.NOMBRE`.

## Cómo saber que corre

- `mlsas estado`, en ese mismo equipo: el corte, el resultado y cuándo corrió sola. Lo sabe porque la tarea agrega `--programada`; a mano no la pongas.
- Iniciar la tarea sin esperar (`schtasks /Run`, `systemctl --user start` o `launchctl kickstart`) también cuenta como sola: prueba que la tarea arranca, no que la hora esté bien. Vuelve a mirar al día siguiente.
- `.mlsas/registros/`: un archivo por intento, aunque no hubiera nada que hacer. Se borran a los 90 días.
- En Windows, `estado-tarea.ps1` traduce el último código.

Además de los códigos de `mlsas`, aquí aparecen **124** (pasó el límite de tiempo) y **143** (alguien la detuvo; en Linux y macOS).

Si el proceso no llega a arrancar, el kit no puede avisar. Pídele a la persona que recibe las predicciones que diga si un día no llegan.

## Errores comunes

| Se ve | Pasa | Haz esto |
|---|---|---|
| código 2 y «no existe …python» | se borró o movió el entorno | créalo otra vez y repite `mlsas desplegar pc` |
| código 2 y «no dejó arrancar Python» | una regla de la empresa bloquea ese programa | que sistemas lo permita; en el registro está la ruta |
| a mano funciona y programada no | otra cuenta, otra red u otras variables | compara los dos registros; las variables van en `.env`, no en la sesión |
| `la ejecución de scripts está deshabilitada` | una regla de la empresa manda sobre `Bypass` | usa `schtasks` como arriba, o pide permiso para el guion |
| 0x8007052E en el resultado de la tarea | cambió la contraseña de Windows | registra la tarea otra vez |
| 0x80070569 | la cuenta no puede correr sin sesión | pide el derecho «Iniciar sesión como proceso por lotes» |
| nada ocurre a la hora | equipo apagado, suspendido o sin sesión | `-Despertar`, `-SinSesion` u otra hora |

## Cuando se aprueba otro modelo

`git pull` en este equipo. La tarea no cambia. Si el modelo se entrenó con otras versiones de los paquetes, `mlsas correr` lo dice: instala las de `modelos/campeon/requisitos.txt`.
