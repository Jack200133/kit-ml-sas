---
name: ml-reentrenar
description: "Reentrena un modelo en producción cuando su error pasó el umbral, compara la versión nueva con la actual sobre los mismos datos y prepara la propuesta para que una persona decida. Úsala cuando el monitoreo recomiende reentrenar, el error suba, cambie el negocio o los datos, toque el reentrenamiento programado, o alguien pida «actualizar el modelo»."
license: MIT
compatibility: "Necesita el comando mlsas (kit-ml-sas), un modelo aprobado y datos recientes."
metadata:
  paso: "8"
---

# Reentrenar con aprobación

Al terminar hay una comparación justa entre el modelo actual y uno nuevo, y una decisión tomada por una persona: cambiar o quedarse.

## 1. Primero descarta que el problema sean los datos

Reentrenar con datos dañados enseña el daño al modelo, y encima apaga la alarma. Antes, revisa `reportes/monitoreo/<corte>/` y contesta:

- ¿Llegaron todas las filas? ¿Alguna columna vino vacía o cambió de unidad?
- ¿Cambió la definición de algo en la fuente (un código nuevo, un producto renombrado, un filtro)?
- ¿Fue un período especial, que no se repite?

Si la respuesta es sí, se arregla la extracción (`ml-extraer-datos`) o se espera al siguiente corte. **No reentrenes**, y explica por qué. Los casos están en la skill `ml-monitorear`.

## 2. Reentrena

```text
mlsas reentrenar
```

Usa la misma receta de `proyecto.yaml` y `src/variables.py` con los datos nuevos, y mide el candidato y el modelo actual en los mismos períodos. No cambia nada en producción.

- Código 3: conviene cambiar.
- Código 0: conviene mantener el actual. Es un resultado normal: por azar, un modelo nuevo a veces sale un poco mejor y al mes siguiente un poco peor, y cambiar por cambiar sólo agrega riesgo.
- Código 2 o 4: faltan datos o todavía no maduran. No lo fuerces.

Para evaluar sólo períodos que ninguno vio, hace falta historia suficiente. Justo después de aprobar un modelo todavía no la hay: se comparan las recetas y, si no cambiaste nada, dirá que son la misma. Si el comando avisa que hubo pocos cortes, dilo junto con el resultado.

## 3. Si el nuevo tampoco cumple

Más datos con la misma receta no arreglan un cambio del negocio. Vuelve a `ml-entrenar`: quizá falta una variable (una promoción nueva, otro canal), quizá conviene entrenar sólo con historia reciente. Y si la línea base ya le gana a los dos, dilo: usar la línea base mientras tanto es mejor que un modelo que falla.

## 4. Presenta la decisión

Un párrafo, con números del reporte y su ruta:

> El modelo actual pasó de 19% a 31% de error en las últimas cuatro semanas, sobre todo en la categoría bebidas. Reentrenado con datos hasta el 5 de enero baja a 21%, y gana en 7 de 8 períodos. En productos nuevos empeora de 33% a 36%. Recomiendo cambiar. Reporte: `reportes/comparacion/20260112-081500/reporte.html`.

Incluye siempre qué empeora. Luego:

```text
mlsas proponer VERSION --motivo "..." --pr
```

La persona decide en el pull request. No ejecutes `mlsas promover` ni unas el PR, aunque el resultado sea claro: el que propone no aprueba.

## 5. Déjalo escrito

En `docs/decisiones.md`: fecha, qué disparó el reentrenamiento, causa encontrada, resultado y quién decidió, **también cuando se decide no cambiar**. Dentro de seis meses es lo único que explica por qué el modelo es el que es.

Después de aprobar, el monitoreo sigue solo con el modelo nuevo. Revisa el primer reporte (`ml-monitorear`): si algo sale mal, se regresa al anterior y se investiga con calma.

## Cada cuánto

Que lo decida el monitoreo, no el calendario. Si el negocio exige una fecha fija, que sea para **evaluar** un candidato, no para cambiarlo. Reentrenar automáticamente está bien; aprobar automáticamente, no.

Si hay subagentes, `ml-modelador` puede hacer el paso 3 ([references/agente-ml-modelador.md](references/agente-ml-modelador.md)).
