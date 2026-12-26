# Que corra solo

En todas partes corre el mismo comando, `mlsas correr`: extrae el último período cerrado, predice con el modelo aprobado, publica, monitorea y avisa. Lo que cambia es quién lo llama.

```text
mlsas desplegar pc          (o docker, posit, actions)
```

Revisa lo que lo haría fallar, escribe los archivos y dice los pasos que siguen. No registra tareas ni publica nada, y si lo repites respeta lo que hayas cambiado. O dile a tu agente: **«Programa la corrida de este modelo»**.

## Cuál elegir

La pregunta que decide es **desde dónde se llega a tu servidor SAS**. Si dudas, empieza por la PC: cambiar después es fácil.

| | PC | Docker | Posit Connect | GitHub Actions |
|---|---|---|---|---|
| **Te conviene si** | es tu primer modelo | hay un servidor interno con Docker | tu empresa ya lo usa | ya hay un runner dentro de tu red |
| **Necesita** | el equipo encendido | que el servidor llegue a SAS | Java en Connect; lo pone su administrador | repositorio privado |
| **Conexión con SAS** | `com` o `iom` | `iom` | `iom` | la del runner |
| **Horario** | lunes a viernes, 06:37 | el que ponga el servidor | el del modelo, en la página | lunes a viernes, 06:37 |
| **Dónde vive la clave** | `.env` o `authinfo` | un archivo en el servidor, que se monta al correr | variable cifrada del contenido | secreto del repositorio, o `authinfo` del runner |
| **Dónde quedan los datos** | en el proyecto | en un volumen o carpeta del servidor | **se borran al terminar**: publica en una tabla de SAS | en una carpeta fija del runner |
| **Guía** | [pc](../plugins/kit-ml-sas/skills/ml-desplegar/references/pc.md) | [docker](../plugins/kit-ml-sas/skills/ml-desplegar/references/docker.md) | [posit-connect](../plugins/kit-ml-sas/skills/ml-desplegar/references/posit-connect.md) | [github-actions](../plugins/kit-ml-sas/skills/ml-desplegar/references/github-actions.md) |

Se programa a diario aunque el modelo sea semanal o mensual: si el período ya se hizo, termina sin repetir; si la fuente no estaba lista, lo intenta al día siguiente. Connect es la excepción, porque no recuerda lo que ya corrió.

## Quién se entera si falla

- **En todos:** `mlsas correr` avisa por correo o a un canal de Teams o Slack si llenas `AVISO_CORREO` o `AVISO_WEBHOOK` donde va a correr.
- **Posit Connect** manda además su propio correo cuando falla, y cuando el modelo pide atención.
- **GitHub Actions** abre un *issue* cuando el modelo pide atención.
- **Nadie**, si el equipo está apagado o el programa no llega a arrancar. Acuerda con quien usa las predicciones que diga si un día no llegan.

Prueba el aviso antes de confiar en él.

## Qué no se ha probado

Todo se probó con el SAS simulado. Falta comprobar en un ambiente real:

- la conexión con un servidor SAS desde Docker, Connect o un runner;
- la tarea de Windows en un equipo administrado por una empresa, y con `-SinSesion`;
- publicar en un servidor de Posit Connect;
- los flujos de GitHub Actions con un runner propio;
- macOS con la tarea activa varios días.

La primera vez, sigue la guía paso a paso y no lo des por hecho hasta ver una corrida que nadie inició a mano.
