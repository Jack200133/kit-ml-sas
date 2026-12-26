# Problemas al conectar con SAS

Busca aquí el texto del error. `mlsas diagnostico` ya traduce la mayoría; esta tabla sirve cuando el mensaje viene de otro programa o hace falta más contexto. Con `SAS_METODO=cfg`, lo que aquí es `SAS_HOST`, `SAS_PUERTO`, `SAS_JAVA` y `SAS_APPSERVER` se cambia en el `sascfg_personal.py` de la persona: `iomhost`, `iomport`, `java` y `appserver`.

| Lo que se ve | Causa | Qué hacer |
|---|---|---|
| `No server is available at that port on that machine` | servidor o puerto equivocado, o sin VPN | conecta la VPN; confirma `SAS_HOST`; el puerto es el del Workspace Server (8591), no 8561 ni 8581 |
| `The machine name is not valid` | la red no conoce ese servidor: falta la VPN o el nombre está mal | conecta la VPN; confirma `SAS_HOST` |
| `The user ID or password is incorrect`, `0x8007052E` | clave mal escrita o vencida; cuenta sin permiso; varios servidores en el puerto | **no reintentes**: prueba la clave en Enterprise Guide. Si ahí funciona, falta `DOMINIO\` en el usuario o, con `iom`, `SAS_APPSERVER` |
| `0x80070532` | la clave venció | cámbiala como siempre y actualiza `.env` o `_authinfo` |
| `0x80070005`, `access denied` | la cuenta no puede abrir sesiones | pide permiso para el Workspace Server |
| `No SAS process attached. SAS process has terminated unexpectedly` | mensaje genérico de saspy | la causa real sale antes; vuelve a correr `mlsas diagnostico` y lee el primer error |
| `Attempted to run program`, `No such file or directory` | no encuentra Java | pon la ruta completa de `java.exe` en `SAS_JAVA` |
| `None of the requested encryption algorithms are supported`, `encryption key exchange` | el servidor cifra con AES y faltan tres archivos que saspy no trae | copia `sas.rutil.jar`, `sas.rutil.nls.jar` y `sastpj.rutil.jar` desde SASHome (carpeta `SASVersionedJarRepository`) a `saspy/java/iomclient` dentro del entorno de Python. Se pierden al reinstalar saspy. Con `cfg`, si `sascfg_personal.py` está en la carpeta del saspy de siempre, el kit los toma de ahí |
| `name 'dynamic' is not defined`, `No module named 'win32com'` | falta pywin32 | `python -m pip install pywin32` |
| `Class not registered`, `Invalid class string` | no están los componentes COM de SAS | faltan Enterprise Guide o SAS Integration Technologies Client; usa `SAS_METODO=iom` |
| `could not create a tunnel` | una variable de entorno interfiere | borra `SAS_IOM_PROXYLIST` |
| `security package could not be found` | inicio de sesión integrado de Windows sin `sspiauth.dll` | usa usuario y clave |
| se queda esperando y termina con código 4 | el servidor aceptó la conexión y no contestó, o Java murió | reintenta más tarde; si pasa siempre, sube `SAS_LIMITE_ABRIR` y avisa al administrador |
| funciona en EG y no aquí | EG usa otro servidor o la sesión integrada de Windows | compara el servidor con el `%put` de [datos-de-conexion.md](datos-de-conexion.md) |
| acentos o ñ dañados | la sesión usa otra codificación | mira la codificación que muestra `mlsas diagnostico` y ajusta `SAS_ENCODING` |
| `el carácter … no existe en la codificación de SAS` | el programa tiene comillas curvas, flechas o emojis | cámbialos por texto simple; pasa al pegar desde Word |
| `Insufficient space in file WORK` | se llenó el disco temporal | filtra antes por fecha y divide en pasos |
| `lock is not available` | otra sesión tiene abierta la tabla | cierra la tabla en Enterprise Guide |
