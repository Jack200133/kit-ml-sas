# Que corra solo

En todas partes corre el mismo comando, `mlsas correr`: extrae el último período cerrado, predice con el modelo aprobado, publica, monitorea y avisa. Lo que cambia es quién lo llama.

```text
mlsas desplegar pc          (o docker, posit, actions)
```

Revisa lo que lo haría fallar, escribe los archivos y dice los pasos que siguen. No registra tareas ni publica nada, y si lo repites respeta lo que hayas cambiado. O dile a tu agente: **«Programa la corrida de este modelo»**.

`mlsas desplegar pc` se ejecuta **en el equipo donde va a correr**: los archivos llevan sus rutas y por eso no van a git.

## Cuál elegir

La pregunta que decide es **desde dónde se llega a tu servidor SAS**. Si dudas, empieza por la PC: cambiar después es fácil.

| | PC | Docker | Posit Connect | GitHub Actions |
|---|---|---|---|---|
| **Te conviene si** | es tu primer modelo | hay un servidor interno con Docker | tu empresa ya lo usa | ya hay un runner dentro de tu red |
| **Necesita** | el equipo encendido | que el servidor llegue a SAS | Java en Connect; lo pone su administrador | repositorio privado |
| **Conexión con SAS** | `com` o `iom` | `iom` | `iom` | la del runner |
| **Horario** | lo activas tú, de lunes a viernes | el que ponga el servidor | el del modelo, en la página | de lunes a viernes; **se enciende solo** cuando los archivos llegan a la rama principal |
| **Dónde vive la clave** | `.env` o `authinfo` | un archivo en el servidor, que se monta al correr | variable cifrada del contenido | secreto del repositorio, o `authinfo` del runner |
| **Dónde quedan los datos** | en el proyecto | en un volumen o carpeta del servidor | **se borran al terminar**: publica en una tabla de SAS | en una carpeta fija del runner |
| **Guía** | [pc](../plugins/kit-ml-sas/skills/ml-desplegar/references/pc.md) | [docker](../plugins/kit-ml-sas/skills/ml-desplegar/references/docker.md) | [posit-connect](../plugins/kit-ml-sas/skills/ml-desplegar/references/posit-connect.md) | [github-actions](../plugins/kit-ml-sas/skills/ml-desplegar/references/github-actions.md) |

Se programa a diario aunque el modelo sea semanal o mensual: si el período ya se hizo, termina sin repetir; si la fuente no estaba lista, lo intenta al día siguiente. Connect es la excepción, porque no recuerda lo que ya corrió.

## Antes de encenderlo

- **Acuerda la hora.** Después de que estén listos los datos y antes de que alguien use el resultado. El kit propone las 06:37, sólo como punto de partida. En una PC con Windows, pregunta también si la sesión queda abierta a esa hora; sirve bloqueada.
- **Deja uno solo.** Puedes preparar varios, pero si corren dos, los dos publican en la misma tabla y cada aviso llega repetido.
- **Usa un modelo con tus datos.** El de la demo sirve para practicar el despliegue. Con tu SAS de verdad, `mlsas` se detiene hasta que apruebes uno entrenado con tus datos.

## Quién se entera si falla

- **En todos:** `mlsas correr` avisa por correo o a un canal de Teams o Slack si llenas `AVISO_CORREO` o `AVISO_WEBHOOK` donde va a correr.
- **Posit Connect** manda además su propio correo cuando falla, y cuando el modelo pide atención.
- **GitHub Actions** abre un *issue* cuando el modelo pide atención.
- **Nadie**, si el equipo está apagado o el programa no llega a arrancar. Acuerda con quien usa las predicciones que diga si un día no llegan.

Prueba el aviso antes de confiar en él: `mlsas diagnostico --aviso`, donde va a correr, manda un mensaje de prueba y dice por dónde salió.

## Qué no se ha probado

Todo se probó con el SAS simulado. Falta comprobar en un ambiente real:

- la conexión con un servidor SAS desde Docker, Connect o un runner;
- Docker Desktop en Windows;
- la tarea de Windows en un equipo administrado por una empresa, y con `-SinSesion`;
- publicar en un servidor de Posit Connect;
- los flujos de GitHub Actions con un runner propio;
- macOS con la tarea activa varios días.

La primera vez, sigue la guía paso a paso y no lo des por hecho hasta ver una corrida que nadie inició a mano. `mlsas estado`, en el equipo donde corre, dice cuándo fue la última.
