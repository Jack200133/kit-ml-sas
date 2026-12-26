---
name: ml-revisar-registrar
description: "Revisa un modelo candidato con ojos independientes (fuga de datos, validación, sesgo, datos de personas), lo compara con el que está en producción, lo anota en MLflow y prepara el pull request para que una persona lo apruebe. Úsala cuando haya un modelo entrenado, antes de ponerlo en producción, al revisar el PR de un modelo, o si preguntan si un modelo es confiable, cómo registrarlo o cómo volver al anterior."
license: MIT
compatibility: "Necesita el comando mlsas (kit-ml-sas) y git. MLflow y GitHub CLI son opcionales."
metadata:
  paso: "5"
---

# Revisar, registrar y proponer

Al terminar hay un pull request (o una carpeta de evidencia, si no usan GitHub) que una persona puede aprobar o rechazar en diez minutos, y una versión anotada en el registro.

**Quién aprueba es una persona, nunca el agente.** Unir el PR pone el modelo en producción. No ejecutes `mlsas promover`, no unas el PR, y no edites `modelos/campeon.yaml` ni `modelos/campeon/`: si la aprobación la puede dar quien construyó el modelo, no protege de nada. La persona lo hace con su cuenta o en su terminal.

## 1. Junta la evidencia

```text
mlsas modelos
mlsas comparar VERSION
mlsas datos validar
```

`comparar` mide el candidato y el modelo en producción con los mismos datos, y recomienda cambiar (código 3) o mantener (código 0). Si todavía no hay modelo en producción, la comparación es contra la línea base y ya está en el reporte de entrenamiento.

Pide más certeza mientras más candidatos compitieron (90% con uno, 95% con dos): el mejor de varios siempre parece un poco mejor de lo que es. No repitas entrenamientos hasta que diga «cambiar»: cada intento extra es otra oportunidad de ganar por azar, y el comando no puede contarlos.

Si dice que no se pueden comparar (cambió la llave, falta una columna, otra versión de scikit-learn), lee el motivo. Si no tiene arreglo, la persona decide con el reporte de entrenamiento y `proponer` le pide escribir por qué.

Si el reporte de entrenamiento avisa que el modelo usa datos sensibles, dilo en la propuesta: aceptarlo es parte de lo que se aprueba.

## 2. Pide una revisión independiente

Quien construye un modelo ve lo que espera ver. Que lo revise otro contexto, con las rutas y **sin tu opinión**:

1. Si existe el subagente `ml-revisor` (o `kit-ml-sas:ml-revisor`), lánzalo.
2. Si puedes lanzar un subagente genérico, dale como instrucciones el contenido de [references/agente-ml-revisor.md](references/agente-ml-revisor.md).
3. Si no hay subagentes, aplica tú esa lista, punto por punto, y di en el reporte que no hubo revisión independiente.

Pásale: `proyecto.yaml`, `sas/`, `src/variables.py`, `reportes/entrenamiento/VERSION/`, `reportes/comparacion/VERSION/`, `docs/decisiones.md`.

Corrige lo que encuentre y vuelve a entrenar si cambia el modelo. Lo que decidas no corregir, ponlo en el PR con el motivo: quien aprueba tiene que saberlo.

## 3. Anota la versión

```text
mlsas registrar VERSION
```

Guarda en MLflow parámetros, métricas, reporte y modelo. Es opcional y repetirlo no duplica nada. Para instalarlo, usar un servidor compartido o entender los alias: [references/mlflow.md](references/mlflow.md).

## 4. Prepara la propuesta

```text
mlsas proponer VERSION --motivo "baja el error de 27% a 18% y no empeora en productos nuevos" --pr
```

Crea la rama `modelo/VERSION` con el cambio, la sube y abre el pull request con la evidencia. No toca la carpeta de trabajo ni lo que haya sin guardar. Sin `--pr` deja la rama en tu equipo y el texto en `.mlsas/propuestas/VERSION.md`.

- Subir la rama la comparte con el equipo: confirma con la persona la primera vez.
- Si el candidato no cumple lo acordado, o la comparación recomienda mantener, el comando exige un motivo. Ese motivo es de la persona, no lo inventes.

Después entrega el enlace con un resumen corto: qué mejora, cuánto, dónde sigue fallando y qué hallazgos quedaron abiertos.

## Sin GitHub

La persona, no tú, corre en su terminal:

```text
mlsas promover VERSION --aprobado-por "Nombre Apellido"
```

Queda escrito quién aprobó, cuándo y por qué en `modelos/historial.md`.

## Después de aprobar

- `git pull`, y luego `mlsas registrar` sin versión: marca en MLflow el modelo aprobado como `champion`.
- Si es el primero, sigue con `ml-desplegar`. Si ya había uno, la siguiente corrida usa el nuevo sin tocar nada más.

## Volver al modelo anterior

Con GitHub, la persona abre el PR que lo cambió y usa **Revert**. Sin GitHub, corre `mlsas promover --regresar --aprobado-por "…" --motivo "…"`. Es rápido y no se pierde nada: ante un problema en producción, primero se regresa y después se investiga.
