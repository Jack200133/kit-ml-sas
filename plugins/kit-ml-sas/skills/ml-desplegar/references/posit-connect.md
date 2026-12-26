# Correr en Posit Connect

Connect no programa comandos: programa **documentos**. `index.py` es un documento de Quarto que corre `mlsas correr`, muestra el resumen y el reporte de monitoreo, y manda correo si el modelo pide atención.

## Requisitos

- Cuenta con permiso para publicar.
- El servidor de Connect llega al servidor SAS (la red la abre sistemas).
- **Java en el servidor de Connect.** No viene incluido: lo instala su administrador. Pregúntalo antes que nada.
- Una versión de Python como la de tu PC, y Quarto, que Connect suele traer.
- `SAS_METODO=iom` probado desde la PC: `mlsas sas probar`.
- `produccion.tabla_sas` en `proyecto.yaml`. **Nada de lo que se escribe en disco sobrevive a la corrida**: sin tabla, las predicciones se pierden.

## Publicar la primera vez

Publicar crea contenido en un servidor compartido: la persona lo confirma antes.

```text
mlsas desplegar posit
uv tool install posit-cli
posit connect login https://TU-SERVIDOR
posit connect deploy manifest despliegue/posit/publicar/manifest.json --new --title "NOMBRE"
```

`despliegue/posit/publicar/` se arma de nuevo en cada `mlsas desplegar posit`, con sólo lo necesario: programas, configuración, modelo y el kit. **Publica siempre ese manifiesto y nunca la carpeta del proyecto**: subiría `.env` y los datos. Para cambiar el documento, edita `despliegue/posit/index.py` y repite.

**Si publica otra persona**, `git pull` no le da esa carpeta, porque no va a git. Pásale `despliegue/posit/publicar/` **completa**, no sólo el manifiesto, o que corra `mlsas desplegar posit` en su equipo con el proyecto al día. No lleva claves ni datos, pero sí el modelo y los programas SAS: que no salga de la empresa.

La primera corrida empieza al publicar y **falla, porque faltan las variables**. Es lo esperado. Copia el GUID que aparece en la dirección de la página.

## Variables

La persona las escribe en la página del contenido, **Settings > Vars**. Ahí quedan cifradas; la clave no pasa por la terminal ni por el chat.

| Variable | Valor |
|---|---|
| `SAS_METODO` | `iom` |
| `SAS_HOST`, `SAS_PUERTO`, `SAS_USUARIO`, `SAS_CLAVE` | los de la cuenta de servicio |
| `SAS_JAVA` | ruta completa de `java`, si no está en el PATH del servidor |
| `AVISO_WEBHOOK` | opcional: avisa también de las fallas en un canal |

`SAS_AUTHKEY` no sirve: ahí no hay carpeta personal.

Después, el botón **Refresh Report**. Debe terminar bien y mostrar el resumen.

## Horario

En **Settings > Schedule**, y sólo desde la página:

- **Frecuencia: la del modelo** (semanal o mensual), no diaria. Connect no recuerda lo que ya corrió, así que cada ejecución extrae y publica otra vez.
- **Día y hora: cuando la fuente ya esté lista, con margen.** Si no lo está, la corrida falla y Connect no reintenta. Suma `produccion.espera_dias` al cierre del período.
- **Zona horaria:** la tuya.
- **Envío de correo (*Send email*): activado.** Sin eso no sale ninguno. Con eso, sólo sale cuando el modelo pide atención.

En **Settings > Access**, agrega a quienes deben ver el reporte y recibir el correo.

## Siguientes veces

Cuando se aprueba otro modelo o cambia un programa:

```text
git pull
mlsas desplegar posit
posit connect deploy manifest despliegue/posit/publicar/manifest.json --guid GUID
```

Sin `--guid` puedes terminar con dos contenidos, cada uno con su horario. Publicar también ejecuta la corrida. Las variables se conservan; confirma en la página que el horario siga puesto.

## Cómo saber que corre

- La página del contenido muestra la fecha del último reporte y, en **Logs**, lo que imprimió. Connect guarda unos 30 días de historial.
- `mlsas estado` en tu PC **no** ve lo que corre en Connect.
- Si falla, Connect deja el reporte anterior y avisa por correo a quien publicó. Un reporte viejo no es buena señal: mira su fecha.

## Errores comunes

| Se ve | Pasa | Haz esto |
|---|---|---|
| `terminó con código 2` | falta una variable o la clave está mal | lee el mensaje de arriba en Logs. Si es la clave, **no repitas**: bloquea la cuenta |
| `terminó con código 4` | SAS no respondió o la fuente no estaba lista | revisa la red; si es la fuente, mueve el horario |
| no encuentra Java | el servidor no lo tiene o no está en el PATH | el administrador lo instala; `SAS_JAVA` con ruta completa |
| no hay una versión de Python compatible | Connect tiene otras | crea el entorno en tu PC con una que sí tenga, entrena y publica otra vez |
| falla al instalar paquetes | el servidor no sale a internet | el administrador indica el espejo interno (Posit Package Manager) |
| no llega el correo de alerta | falta *Send email*, o fue una corrida a mano | sólo se envía en las corridas programadas |

## Límites

En Connect no se puede practicar con el SAS simulado: la base de práctica no va en la carpeta que se publica.

El documento se probó con Quarto, con el SAS simulado y con una imitación del servidor. No se ha publicado en un Connect real: la primera vez, revisa cada paso con la persona.
