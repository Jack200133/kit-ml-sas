---
name: ml-desplegar
description: "Pone a correr sola la predicción periódica de un modelo aprobado: en una PC con el Programador de tareas, en Docker, en Posit Connect o en GitHub Actions. Extrae de SAS, predice, publica, monitorea y avisa. Úsala cuando pidan automatizar, programar, «que corra cada semana» o «llevar a producción», y cuando una corrida programada no arranque, falle o no avise."
license: MIT
compatibility: "Necesita el comando mlsas (kit-ml-sas), un modelo aprobado y conexión con SAS desde donde vaya a correr."
metadata:
  paso: "6"
---

# Desplegar la corrida

Al terminar, `mlsas correr` se ejecuta solo, una corrida real ya funcionó **sin que nadie estuviera presente**, y se sabe a quién le llega el aviso cuando algo falla.

## Qué corre

Un solo comando, igual en todas partes:

```text
mlsas correr
```

Extrae el corte más reciente ya cerrado, predice con el modelo aprobado, publica, monitorea y avisa. Si ese corte ya se hizo, no lo repite. Por eso se programa **todos los días hábiles** aunque el modelo sea semanal: si un día la fuente no está lista, el siguiente lo intenta otra vez. La excepción es Posit Connect, que no recuerda lo ya hecho.

| Código | Significa |
|---|---|
| 0 | listo, o no había nada que hacer |
| 2 | hay algo que corregir; repetir no sirve |
| 3 | terminó, y el monitoreo pide atención |
| 4 | la fuente todavía no está lista; se reintenta en la próxima |
| 1 | error inesperado |
| 124 | pasó el límite de tiempo (lo agrega el guion de la PC) |

## 1. Elige dónde

La pregunta que decide casi todo: **¿desde dónde se llega al servidor SAS?** Suele ser sólo desde la red de la empresa.

| Destino | Conviene si | Ten en cuenta |
|---|---|---|
| **PC** | es el primer despliegue, o el modelo lo usa un equipo pequeño | el equipo tiene que estar encendido; sirve COM o IOM |
| **Docker** | hay un servidor interno con Docker | sólo IOM con Java |
| **Posit Connect** | la empresa ya lo tiene | nada queda en disco entre corridas; sólo IOM; el horario es el del modelo |
| **GitHub Actions** | ya tienen un runner dentro de la red | los runners de GitHub no llegan a un SAS interno |

Si dudan, empiecen por la PC: en una hora está corriendo y enseña qué falta. Cambiar después es fácil, porque el comando es el mismo.

Si piden varios, prepara los que quieran, pero **deja programado uno solo**. Con dos, cada corte se publica y se avisa dos veces, y cuando algo falle nadie sabrá cuál mirar.

## 2. Antes de programar nada

1. `mlsas estado`: el paso 5 debe estar hecho. Sin modelo aprobado no hay qué desplegar. Si arriba dice «Datos inventados» y esto no es una práctica, dilo ya: pregunta si el proyecto real está en otra carpeta. Si no existe, hay que crearlo y extraer, entrenar y aprobar con el SAS de verdad; uno de práctica no se convierte.
2. `mlsas correr --sin-publicar --sin-avisar` a mano y en este equipo. Si aquí no funciona, programado tampoco. No escribe en SAS, pero con `produccion.publicar_csv: true` sí reemplaza el CSV de ese corte.
3. Acuerda con la persona **dónde se publica** (`produccion.tabla_sas`, un CSV o ambos) y quién lo lee. Una predicción que nadie abre no sirve. Cómo se lee: [references/usar-predicciones.md](references/usar-predicciones.md).
4. Pregunta **el horario**: a qué hora están listos los datos en SAS, a qué hora se usa el resultado y, en una PC, si a esa hora la sesión queda abierta o el equipo se bloquea o se apaga. Cambia cómo se registra la tarea.
5. La cuenta de SAS para la corrida: ideal una de servicio, con lectura en las fuentes y escritura sólo en la librería de trabajo. Con la cuenta de una persona, todo se detiene cuando cambia su clave.

## 3. Genera los archivos

```text
mlsas desplegar pc        (o docker, posit, actions)
```

Revisa lo que impediría que funcione, escribe los archivos en `despliegue/<destino>/` y dice los pasos que siguen. Si `src/variables.py` usa otro paquete, va en el `requirements.txt` del proyecto, no en los archivos de `despliegue/`.

- **PC:** el comando se ejecuta en el equipo donde va a correr, porque los archivos llevan sus rutas y no van a git. Si no estás en ese equipo, no lo generes; deja el comando.
- **Actions:** léele a la persona la línea del horario. Si este equipo está en UTC y ella no, corrige `cron` antes de subir. El horario se enciende solo cuando los archivos llegan a la rama principal.
- **Posit Connect:** pregunta quién publica. Si es otra persona, pásale `despliegue/posit/publicar/` completa.

Sigue la guía del destino:

- [references/pc.md](references/pc.md)
- [references/docker.md](references/docker.md)
- [references/posit-connect.md](references/posit-connect.md)
- [references/github-actions.md](references/github-actions.md)

La clave la guarda la persona donde diga la guía. Nunca va en un archivo del repositorio, en la imagen de Docker ni en este chat.

**Publicar en un servidor compartido, registrar una tarea, subir la imagen o subir los archivos de Actions son pasos que la persona confirma antes.** Di exactamente qué se va a crear y dónde.

## 4. Configura quién se entera

En `.env` o en las variables del destino: `AVISO_CORREO` y los datos del correo (`SMTP_*`), o `AVISO_WEBHOOK` para Teams o Slack. Pruébalo donde va a correr:

```text
mlsas diagnostico --aviso
```

Manda un mensaje de prueba, sin abrir SAS, y dice por dónde salió. Le llega a todos los de `AVISO_CORREO`: que la persona les avise antes y confirme que llegó.

Que falle en silencio es lo peor que puede pasar: durante semanas todos usan un número viejo sin saberlo.

## 5. Comprueba que corre solo

No des por terminado el paso con una corrida a mano. Al día siguiente:

```text
mlsas estado
```

El paso 6 sólo queda hecho cuando hubo una corrida que arrancó sola; una a mano no cuenta, y `estado` lo dice. No uses `--programada` a mano: esa marca la pone el programador. Comprueba también la fecha de lo publicado: que el archivo o la tabla traigan ese corte.

## 6. Deja instrucciones

En `docs/ficha-modelo.md`: dónde corre, a qué hora, con qué cuenta, dónde se ven los registros, a quién avisa y cómo se detiene. Alguien tendrá que resolverlo cuando tú no estés.

## Si piden la lista

«Dame los clientes con más riesgo» se contesta con la ruta del archivo o el nombre de la tabla, no con filas en la conversación. Qué dice cada columna, cómo cruzarlo con nombres y cómo dejarlo listo cada mes: [references/usar-predicciones.md](references/usar-predicciones.md).

## Cambiar el modelo después

No se despliega otra vez. Cuando una persona aprueba el pull request, la siguiente corrida toma el modelo nuevo; en una PC o un servidor hace falta que el proyecto se actualice (`git pull`), y en Posit Connect o Docker, repetir `mlsas desplegar` y publicar o construir de nuevo. La guía de cada destino dice cómo.

**Si el modelo nuevo da problemas**, la persona regresa al anterior (skill `ml-revisar-registrar`) y después se investiga.

Sigue con `ml-monitorear`.

## Delegar

Si hay subagentes, `ml-operaciones` (o `kit-ml-sas:ml-operaciones`) puede preparar los archivos e investigar por qué falló una corrida; con subagentes genéricos, dale [references/agente-ml-operaciones.md](references/agente-ml-operaciones.md). Los pasos que la persona confirma, hazlos tú en la conversación principal.
