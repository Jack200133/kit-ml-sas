# De dónde salen los datos de conexión

## Contenido

- [Servidor y puerto](#servidor-y-puerto)
- [Qué método toca](#qué-método-toca)
- [Java para IOM](#java-para-iom)
- [Guardar la clave en authinfo](#guardar-la-clave-en-authinfo)
- [Varios servidores](#varios-servidores)
- [Ya tengo un sascfg_personal.py](#ya-tengo-un-sascfg_personalpy)
- [Qué pedir a tecnología](#qué-pedir-a-tecnología)

## Servidor y puerto

Enterprise Guide ya sabe a qué servidor se conecta. La persona abre un programa nuevo en EG, conectado como siempre, y corre:

```sas
%put NOTE: SERVIDOR=&SYSTCPIPHOSTNAME. VERSION=&SYSVLONG. CODIFICACION=%sysfunc(getoption(encoding));
```

El registro muestra el nombre de la máquina: ese es `SAS_HOST`. El puerto casi siempre es **8591**, el del Workspace Server. No sirven el 8561 (metadatos) ni el 8581 (object spawner).

Para probar otro puerto sin tocar `.env`, defínelo en la terminal, que gana sobre el archivo, y corre `mlsas diagnostico` ahí mismo: `$env:SAS_PUERTO = "8591"` en PowerShell, `set "SAS_PUERTO=8591"` en cmd, `export SAS_PUERTO=8591` en bash.

Si con 8591 no responde, el administrador de SAS puede confirmar el puerto en SAS Management Console, o con `proc iomoperate`. Ese programa lleva la clave escrita: que no se guarde en el proyecto.

## Qué método toca

`com` e `iom` llegan al mismo servidor y piden lo mismo (servidor, puerto, usuario, clave). Cambia el camino:

- **`com`** usa los componentes de Windows que instala Enterprise Guide. No necesita Java. Sólo existe en Windows.
- **`iom`** usa Java. Funciona en cualquier sistema y es lo que hace falta en Docker, Posit Connect o un servidor Linux.

En una computadora con Enterprise Guide pueden servir los dos. Prueba `mlsas diagnostico` con cada uno (`SAS_METODO=com`, luego `SAS_METODO=iom`) y deja escrito en `docs/decisiones.md` cuál quedó.

## Java para IOM

Enterprise Guide y otros productos de SAS suelen traer su propio Java. En Windows, búscalo así:

```powershell
Get-ChildItem "C:\Program Files\SASHome" -Recurse -Filter java.exe -ErrorAction SilentlyContinue | Select-Object FullName
```

Pon la ruta completa en `SAS_JAVA`, por ejemplo `C:\Program Files\SASHome\SASPrivateJavaRuntimeEnvironment\9.4\jre\bin\java.exe`. Si no hay ninguno, sirve cualquier Java 8 o más nuevo.

## Guardar la clave en authinfo

Es mejor que `.env` en la computadora de una persona: la clave queda en su carpeta de usuario, lejos del proyecto.

1. La persona crea con el Bloc de notas el archivo `_authinfo` (sin extensión) en `%USERPROFILE%`; en macOS o Linux, `~/.authinfo`.
2. Una sola línea, en minúsculas las palabras fijas:

   ```text
   default user DOMINIO\usuario password LaClave
   ```

3. En `.env` pone `SAS_AUTHKEY=default` y deja vacíos `SAS_USUARIO` y `SAS_CLAVE`.
4. Lo protege. En Windows, desde el símbolo del sistema (cmd):

   ```bat
   icacls "%USERPROFILE%\_authinfo" /inheritance:r /grant "%USERNAME%":F
   ```

   En macOS o Linux: `chmod 600 ~/.authinfo`.

Trampas del formato: la clave va sin comillas y, si tiene acentos, el archivo se guarda en UTF-8. Si Windows le agregó `.txt` al nombre, no se encuentra: activa «Extensiones de nombre de archivo» en el Explorador para verlo.

## Varios servidores

Si el puerto atiende a varios servidores lógicos, SAS responde que el usuario o la clave no sirven aunque estén bien. Con `iom`, indica cuál en `SAS_APPSERVER`, por ejemplo `SASApp - Workspace Server`.

## Ya tengo un sascfg_personal.py

Si ya le funciona `saspy.SASsession(cfgname="...")` en otro proyecto, no lo rehagas. Es el camino más corto en ese equipo:

```text
SAS_METODO=cfg
SAS_CFGFILE=C:\ruta\sascfg_personal.py
SAS_CFGNAME=nombre_de_la_configuracion
```

- El Python donde ya funciona dice dónde está, si se le pregunta en la carpeta donde se usa: `python -c "import saspy; print(saspy.SAScfg)"`. `sascfg.py`, sin `_personal`, es el ejemplo de saspy.
- Si saspy pide usuario y clave al conectar, aquí nadie contesta: la persona los escribe en `SAS_USUARIO` y `SAS_CLAVE`, o usa authinfo con `SAS_AUTHKEY`. Si el archivo trae los dos, se usan ésos y no los de `.env`: una clave nueva se cambia ahí.
- Si tiene la clave escrita, sugiere moverla a `_authinfo`. No abras el archivo para comprobarlo: pregunta.
- Sólo sirve en ese equipo. Para Docker, Posit Connect o el de otra persona, llena `SAS_HOST` y usa `iom`.

## Qué pedir a tecnología

Texto para copiar y ajustar:

> Necesito leer datos de SAS 9.4 desde Python con saspy (paquete oficial de SAS Institute), con mi usuario. Pido: (1) confirmar el servidor y el puerto del Workspace Server; (2) permitir la conexión TCP desde mi equipo a ese puerto; (3) para la corrida programada, una cuenta de servicio con permiso de **sólo lectura** en las librerías [LISTA] y de escritura únicamente en [LIBRERÍA DE TRABAJO]. No se instala nada en el servidor.
