# MLflow: el registro de modelos

## Contenido

- [Para qué sirve aquí](#para-qué-sirve-aquí)
- [En una sola computadora](#en-una-sola-computadora)
- [Con un servidor del equipo](#con-un-servidor-del-equipo)
- [Alias](#alias)
- [Problemas comunes](#problemas-comunes)

## Para qué sirve aquí

Qué modelo está en producción lo dice **git** (`modelos/campeon.yaml`), porque ahí queda la aprobación. MLflow es el historial consultable: compara corridas, guarda reportes y deja que otros sistemas encuentren el modelo. Si no lo necesitan, el proyecto funciona igual sin él.

## En una sola computadora

Instálalo una vez, en el mismo entorno que el kit:

```text
python -m pip install "mlflow>=3.9,<4"
```

`mlsas registrar` crea la base en `.mlsas/mlflow/`. Para ver la página:

```text
mlflow ui --backend-store-uri sqlite:///.mlsas/mlflow/mlflow.db
```

y se abre `http://127.0.0.1:5000`. Esa base guarda rutas de esta computadora: no se copia, no va a git y no se pone en una carpeta de red ni de OneDrive, porque se daña.

## Con un servidor del equipo

En `.env`:

```text
MLFLOW_TRACKING_URI=https://mlflow.miempresa.com
MLFLOW_TRACKING_USERNAME=...
MLFLOW_TRACKING_PASSWORD=...
```

La persona escribe esos valores en su editor. El nombre del experimento y del modelo salen de `registro` en `proyecto.yaml`.

Lo que se envía: parámetros, métricas, el reporte y el modelo. No se envían datos ni predicciones por fila. El reporte puede mencionar nombres de categorías; si son delicados, revísenlo antes de usar un servidor compartido.

## Alias

| Alias | Qué señala |
|---|---|
| `champion` | el modelo aprobado |
| `challenger` | el último candidato anotado |
| `previous` | el que estaba antes |

Un sistema externo puede cargar `models:/NOMBRE@champion`. Cambia sólo cuando alguien corre `mlsas registrar` después de aprobar.

## Problemas comunes

- `Falta el paquete 'mlflow'`: instálalo con la orden de arriba, o está activado otro entorno.
- `MLflow no aceptó el registro` a los pocos segundos: el servidor está apagado o la dirección está mal.
- `RESOURCE_DOES_NOT_EXIST` o error 403: el usuario no puede escribir en ese experimento; pide permiso.
- El aprobado no aparece como `champion`: falta `git pull` y `mlsas registrar` sin versión.
- El modelo no carga en otro equipo: instala las versiones de `requisitos.txt` que lo acompaña.
