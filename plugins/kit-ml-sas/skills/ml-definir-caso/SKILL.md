---
name: ml-definir-caso
description: "Define qué va a predecir un modelo y cómo se sabrá si sirve: decisión, población, objetivo, horizonte, métrica, línea base, error aceptable y quién aprueba. Úsala al empezar cualquier modelo o pronóstico, cuando alguien diga «quiero predecir…» o «quiero un modelo de…», cuando falten datos en proyecto.yaml, o cuando se discuta qué métrica o qué error es aceptable. Va antes de buscar tablas o escribir código."
license: MIT
compatibility: "Necesita el comando mlsas (kit-ml-sas)."
metadata:
  paso: "1"
---

# Definir el caso y la métrica

Al terminar, `proyecto.yaml` dice qué se predice y con qué vara se mide, `mlsas caso` no marca errores y una persona confirmó el acuerdo. Todo lo que sigue (qué extraer, cómo validar, cuándo avisar) sale de ese archivo.

## 1. Conversa antes de escribir

Haz máximo tres preguntas por turno y propón una respuesta en cada una. En este orden, porque cada bloque depende del anterior:

1. **La decisión.** ¿Quién usa el número, cada cuánto y qué hace distinto según lo que diga? ¿Cómo lo resuelven hoy? ¿Qué sale más caro: quedarse corto o pasarse?
2. **Lo que se predice.** ¿Una predicción por cada qué (producto y bodega, cliente…)? ¿Con cuánta anticipación? ¿Cuándo se llega a saber el valor real?
3. **La vara.** ¿Cuánto se equivoca el método de hoy? ¿Desde qué error ya sirve? ¿Quién lo usa, quién lo mantiene y quién aprueba cambios?

Las preguntas completas, con ejemplos de respuestas y un `proyecto.yaml` lleno, están en [references/entrevista.md](references/entrevista.md).

## 2. Elige el tipo

| La pregunta es… | `caso.tipo` | Una fila de datos |
|---|---|---|
| ¿Cuánto habrá en los próximos períodos? (hay historia por período) | `pronostico` | cada caso en cada período |
| ¿Cuánto vale algo que todavía no se observa? | `regresion` | cada caso en cada corte |
| ¿Qué tan probable es que ocurra? | `clasificacion` | cada caso en cada corte, objetivo 0 o 1 |

Si aún no hay carpeta, créala ahora: `mlsas nuevo mi-proyecto --tipo pronostico` (detalles en `ml-preparar-proyecto`).

## 3. Escribe el acuerdo en `proyecto.yaml`

| Lo que dijo la persona | Dónde va |
|---|---|
| «el lunes pedimos para las próximas 4 semanas» | `datos.frecuencia: semanal`, `validacion.horizonte: 4` |
| «cancela en los tres meses siguientes» | `datos.maduracion: 3` (los cortes recientes aún no tienen respuesta) |
| «hoy repetimos lo de la semana pasada» | `linea_base.metodo: ultimo` |
| «hoy usamos el estimado de tal sistema» | `linea_base.metodo: columna` y `columna: ese_campo` |
| «con más de 30% de error no nos sirve» | `metrica.aceptable: 0.30` |
| «las promociones se saben con un mes de anticipación» | `datos.conocidas_futuro: [promocion]` |
| «edad y sexo no se pueden usar» | `datos.excluir: [edad, sexo]`, y también en `datos.sensibles` |

Los nombres de columnas van en minúsculas: así quedan al bajarlas de SAS. `sensibles` sólo evita que los reportes muestren la columna; lo que impide que el modelo la use es `excluir`.

Para la métrica: en pronóstico, `wape` y vigila el `sesgo`; en regresión, `mae` o `wape`; en clasificación, `auc` si importa ordenar y `brier` si el número se usa como probabilidad. Lee [references/metricas.md](references/metricas.md) antes de proponer otra cosa o de fijar los umbrales.

**El error aceptable se acuerda antes de ver el del modelo.** Si se fija después, siempre se cumple y ya no protege a nadie. Si nadie sabe cuánto falla el método de hoy, escribe una cifra provisional y márcala así en `docs/caso.md`.

Deja en `PENDIENTE` los textos que nadie te haya respondido, y vacíos los números y las listas; no los rellenes con suposiciones.

## 4. Di con franqueza cuándo no conviene

- Nadie haría algo distinto según el resultado: hace falta un reporte, no un modelo.
- Lo que se quiere predecir no queda registrado en ninguna parte.
- Hay poca historia: menos de dos años si el patrón se repite cada año, o menos de unos 200 casos de lo que se busca detectar.
- El resultado afecta a personas (crédito, empleo, salud, precios): pregunta quién en riesgos o cumplimiento debe revisarlo y con qué reglas, saca las columnas sensibles (`datos.excluir`) y llena `docs/ficha-modelo.md` desde ahora.

## 5. Cierra el acuerdo

1. Corre `mlsas caso`. Con código 2 falta algo: corrige lo que dice y repite.
2. Lee en voz de negocio el resumen que imprime y pide un sí explícito: «¿Esto es lo que necesitas?».
3. Escribe en `docs/caso.md` el acuerdo, la fecha y quién lo confirmó; guarda los dos archivos en git.
4. Sigue con `ml-preparar-proyecto` si falta el repositorio, o con `ml-conectar-sas`.
