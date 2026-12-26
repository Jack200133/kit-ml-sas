# Conectar con SAS

Si entras a SAS con Enterprise Guide 8, tu usuario y tu clave, ya tienes casi todo. El kit usa **saspy**, el paquete de Python de SAS Institute, y abre una sesión igual a la que abre Enterprise Guide: en el mismo servidor y con tus mismos permisos. No se instala nada en el servidor.

Con el kit ya puesto en tu entorno ([Instalación](instalacion.md)):

```text
mlsas diagnostico --sin-sesion      revisa tu computadora y la red, sin entrar a SAS
mlsas diagnostico                   además abre una sesión y prueba una tabla pequeña
```

Si dice que falta saspy: `python -m pip install "saspy>=5.110"`.

Cada renglón del diagnóstico dice qué pasa y qué hacer. No muestra tu clave, tu usuario ni el servidor. La segunda orden crea y borra una tabla de dos filas en tu librería de trabajo (`WORK` si no has elegido otra).

## Si ya usas saspy

Si en otro proyecto ya te funciona `saspy.SASsession(cfgname="...")`, no configures nada nuevo. En `.env`:

```text
SAS_METODO=cfg
SAS_CFGFILE=C:\ruta\sascfg_personal.py
SAS_CFGNAME=el_nombre_que_ya_usas
```

- **¿Dónde está ese archivo?** Pregúntaselo al Python donde ya te funciona, en la carpeta donde lo usas: `python -c "import saspy; print(saspy.SAScfg)"`. Si contesta `sascfg.py`, sin `_personal`, es el ejemplo de saspy y no el tuyo: prueba en otra carpeta.
- **¿Te pide usuario y clave al conectar?** El kit no pregunta por el teclado: escríbelos en `SAS_USUARIO` y `SAS_CLAVE`, o usa [authinfo](#mejor-la-clave-fuera-del-proyecto). Si tu archivo ya trae los dos, se usan ésos y no los de `.env`.
- **Vale para tu equipo.** Para Docker, Posit Connect o el equipo de otra persona, usa `SAS_HOST` y lo que sigue.

Con eso, `mlsas diagnostico` ya puede abrir la sesión y puedes saltar a [Problemas comunes](#problemas-comunes).

## Servidor y puerto

Enterprise Guide ya los conoce. Abre un programa nuevo, conectado como siempre, y corre:

```sas
%put NOTE: SERVIDOR=&SYSTCPIPHOSTNAME. VERSION=&SYSVLONG.;
```

El nombre que sale en el registro es `SAS_HOST`. El puerto casi siempre es **8591**, el del Workspace Server. No sirven el 8561 ni el 8581, que son de otros servicios: con ellos el diagnóstico sale con código 2, porque repetir no ayuda. Si 8591 no responde, pregúntale al administrador de SAS.

Para probar otro puerto sin tocar `.env`, defínelo en la terminal, que gana sobre el archivo:

```text
$env:SAS_PUERTO = "8591"      en PowerShell; se quita con  Remove-Item Env:SAS_PUERTO
set "SAS_PUERTO=8591"         en cmd; se quita con  set SAS_PUERTO=
export SAS_PUERTO=8591        en bash; se quita con  unset SAS_PUERTO
```

Después corre `mlsas diagnostico` en esa misma ventana. Cuando encuentres el que sirve, escríbelo en `.env`.

## Dos caminos: `com` e `iom`

Llegan al mismo servidor y piden lo mismo. Cambia lo que necesita tu equipo:

| | `com` | `iom` |
|---|---|---|
| Usa | los componentes que instala Enterprise Guide | Java 8 o más nuevo |
| Funciona en | Windows | Windows, macOS, Linux, Docker |
| Te toca si | trabajas en tu PC con Enterprise Guide | no tienes Enterprise Guide, o el modelo va a correr en un servidor |

Con `SAS_METODO=auto` el kit elige `com` si está instalado y, si no, `iom`. Si `com` falla por usuario o clave, no prueba el otro: dos intentos malos acercan el bloqueo de la cuenta.

En Windows, el kit también busca el Java que a veces trae SAS. Si no lo encuentra, escribe en `SAS_JAVA` la ruta completa de `java.exe`.

## Llenar `.env`

Copia `.env.example` con el nombre `.env`, en la carpeta del proyecto, y llénalo tú, con tu editor. No le des la clave al agente.

```text
SAS_METODO=auto
SAS_HOST=servidor.ejemplo
SAS_PUERTO=8591
SAS_USUARIO=DOMINIO\usuario
SAS_CLAVE=
```

`.env` no va a git; el diagnóstico lo comprueba.

### Mejor: la clave fuera del proyecto

En tu computadora conviene usar el archivo `authinfo`, que vive en tu carpeta de usuario:

1. Con el Bloc de notas crea `%USERPROFILE%\_authinfo`, sin `.txt` al final (en macOS o Linux, `~/.authinfo`). Lleva una línea:

   ```text
   default user DOMINIO\usuario password LaClave
   ```

2. En `.env` pon `SAS_AUTHKEY=default` y deja vacíos `SAS_USUARIO` y `SAS_CLAVE`.
3. Para que sólo tú lo leas, corre en el símbolo del sistema (cmd):

   ```bat
   icacls "%USERPROFILE%\_authinfo" /inheritance:r /grant "%USERNAME%":F
   ```

Cuando cambies tu clave de SAS, cámbiala también ahí.

## Problemas comunes

Con `SAS_METODO=cfg`, `SAS_HOST`, `SAS_PUERTO`, `SAS_JAVA` y `SAS_APPSERVER` no se leen: cambia `iomhost`, `iomport`, `java` y `appserver` en tu `sascfg_personal.py`.

| Lo que dice | Qué suele ser |
|---|---|
| No se llega al servidor | falta la VPN, o el servidor o el puerto están mal |
| SAS rechazó el usuario o la clave | clave vencida o mal escrita, falta `DOMINIO\`, o hay varios servidores en el puerto (con `iom`, dilo en `SAS_APPSERVER`). **No repitas el intento**: prueba la clave en Enterprise Guide |
| No encuentro Java 8 o más nuevo | instala Java o llena `SAS_JAVA` |
| No están instalados los componentes COM | falta Enterprise Guide en ese equipo; usa `SAS_METODO=iom` |
| El servidor cifra con AES | hay que copiar tres archivos de SAS a la carpeta de saspy; el mensaje dice cuáles y dónde |
| SAS no contestó en 120 segundos | el servidor aceptó la conexión y se quedó callado; intenta más tarde |
| el carácter … no existe en la codificación de SAS | el programa trae comillas curvas, flechas o emojis; cámbialos por texto simple |
| La librería no está asignada | Enterprise Guide puede asignarla con un paso propio; pide que se asigne sola al entrar, o agrega su `LIBNAME` |

## Si tecnología quiere revisar

- **Qué se conecta:** Python desde tu equipo, por TCP, al puerto del Workspace Server (8591). Es la única conexión con SAS.
- **Qué programas:** `python.exe` y, con `iom`, `java.exe`. Nada en el servidor.
- **Qué hace en SAS:** consultas en tu sesión, tablas en `WORK` y en la librería de trabajo que elijas, y archivos de texto temporales dentro de `WORK`, que se borran al terminar.
- **Qué queda en tu equipo:** los datos extraídos, en la carpeta `datos/` del proyecto.

### Pide una cuenta de sólo lectura

El kit revisa cada programa y no envía los que escriben fuera de lo permitido, pero esa revisión evita descuidos, no todo. Lo que de verdad protege las tablas del negocio es que la cuenta no pueda modificarlas. Para la corrida programada pide:

> Una cuenta de servicio para SAS 9.4 con permiso de **sólo lectura** en las librerías [LISTA] y de escritura únicamente en [LIBRERÍA DE TRABAJO], con acceso al Workspace Server.

El diagnóstico dice qué librerías marca SAS como de sólo lectura. De las demás no puede asegurar nada, porque la única forma de saberlo sería intentar escribir, y no lo hace.

## Qué se ha probado y qué no

Este código se probó con el saspy de verdad (5.110), pero **contra servidores simulados, no contra un SAS real**. Falta confirmar en una instalación real:

- la conexión por `com`, que además nunca se ha corrido en Windows;
- la conexión por `iom` más allá del primer contacto, y con el Java que trae SAS;
- que SAS escriba y lea los archivos temporales con el formato esperado;
- la velocidad con millones de filas;
- el corte de una sesión colgada en Windows. El servidor puede seguir un rato con el paso que estaba corriendo.

Por eso `mlsas diagnostico` manda una tabla con acentos, fechas y vacíos, la lee de vuelta y compara. Si dice que «volvió distinta», no extraigas datos y repórtalo. La primera vez, compara también un total del kit con el mismo total en Enterprise Guide.

Con `iom`, si la red se corta a la mitad de un paso, el puente de saspy puede reconectarse y enviar el mismo programa otra vez. Escribe pasos que se puedan repetir: `create table`, no `insert into`.
