---
name: ml-entrenar
description: "Entrena y compara modelos de machine learning sobre datos tabulares o series de tiempo: explora la base, crea variables sin fuga, prueba candidatos contra una línea base con cortes en el tiempo (backtesting) e interpreta el resultado. Úsala para pronosticar, predecir o clasificar con datos ya extraídos, para mejorar un modelo, agregar variables, o entender por qué falla o por qué el resultado parece demasiado bueno."
license: MIT
compatibility: "Necesita el comando mlsas (kit-ml-sas) y una base ya extraída."
metadata:
  paso: "4"
---

# Entrenar y comparar

Al terminar hay un candidato con reporte que dice, con datos que el modelo nunca vio, si le gana a la línea base y por cuánto. **Que gane la línea base también es un resultado**: ahorra mantener un modelo que no aporta.

## 1. Mira la base antes de modelar

```text
mlsas datos perfil
```

Busca lo que cambia una decisión: períodos incompletos, columnas casi vacías o constantes, valores imposibles, cuántos casos tienen historia corta y, en clasificación, qué proporción es positiva. Escribe tres o cuatro hallazgos en `docs/decisiones.md`.

Trabaja con conteos y resúmenes. No imprimas filas: pueden identificar a personas y no ayudan a decidir.

## 2. Primer entrenamiento, sin variables nuevas

```text
mlsas entrenar
```

Compara los candidatos de `modelo.candidatos` con la línea base en cada corte de validación, elige uno y lo mide **una vez** en los cortes de prueba. Deja `reportes/entrenamiento/<version>/reporte.html` y el candidato en `modelos/candidatos/<version>`.

Tarda segundos o varios minutos, según cuántos casos y períodos haya; un pronóstico diario es de los lentos. Si tu programa corta los comandos largos, córrelo en segundo plano: interrumpido no guarda nada. Con millones de filas también importa la memoria; si no alcanza, sigue [estos pasos](references/leer-resultados.md#si-no-alcanza-la-memoria).

Código 0: cumple lo acordado. Código 3: funciona, pero no alcanza el error aceptable o no le gana a la línea base. No es una falla del programa.

El kit ya calcula por su cuenta, en pronóstico, rezagos, promedios móviles, estacionalidad y calendario. Este primer resultado es el punto de comparación de todo lo que sigue.

## 3. Lee el resultado en este orden

1. ¿Le gana a la línea base? ¿En todos los cortes o sólo en uno? El resumen dice en cuántos, y el reporte trae cada corte en «Cómo se midió».
2. ¿Cumple el error aceptable?
3. ¿El **sesgo** es cercano a cero? Un error bajo con sesgo de −8% deja sin producto todas las semanas.
4. ¿Dónde falla más? El reporte lo separa por horizonte, tamaño y categoría.
5. ¿Es demasiado bueno? Trátalo como error hasta demostrar lo contrario.
6. En pronóstico, ¿tienen sentido los totales de «Lo que pronostica»? Léelos con la persona: ella sabe cómo son esas fechas.

Cómo interpretar cada caso: [references/leer-resultados.md](references/leer-resultados.md).

## 4. Mejora, un cambio a la vez

De lo que más suele servir a lo que menos:

1. **Datos mejores.** Otra tabla con información nueva, más historia, un filtro que faltaba. Vuelve a `ml-extraer-datos`.
2. **Variables con sentido de negocio** en `src/variables.py`. Cómo hacerlo sin mirar el futuro, con ejemplos: [references/variables.md](references/variables.md).
3. **Transformación** (`log1p`) si los montos son muy desiguales; vigila el sesgo.
4. **Parámetros del modelo**, al final. Rara vez cambian la decisión.

Después de cada cambio: `mlsas entrenar`, y un renglón en `docs/decisiones.md` con qué se cambió, el error en **validación** antes y después, y si se queda.

- **Decide con validación, no con prueba.** Si eliges mirando la prueba, deja de ser una prueba: el número será optimista y la realidad lo desmentirá.
- **Una mejora pequeña en pocos cortes es ruido.** Con 3 cortes no se distingue una mejora de 5%. Sube `validacion.cortes` a 8 si hay historia.
- **Detente cuando deje de moverse.** Tres cambios seguidos sin mejora clara significan que el límite está en los datos, no en el modelo. Dilo.

## 5. Antes de decir que está listo

- El último `mlsas entrenar` terminó en 0 y fue con la configuración que se queda. Si probaste un cambio y lo quitaste, propón la versión de antes del cambio o entrena otra vez: se propone el candidato tal como se entrenó, no lo que hoy dicen los archivos.
- Cada columna usada existe el día en que se va a predecir.
- Puedes explicar en dos frases por qué las variables más importantes tienen sentido para el negocio. Si una no lo tiene, investígala.
- `docs/decisiones.md` cuenta qué se probó y qué se descartó.

Muestra a la persona el resumen con la ruta del reporte: error, línea base, sesgo y dónde falla. Los números salen del reporte, no de tu memoria. Sigue con `ml-revisar-registrar`; un candidato no llega a producción sin que una persona lo apruebe.

## Delegar

Si tu programa permite subagentes, usa `ml-explorador` para el paso 1 y `ml-modelador` para el paso 4 (o con prefijo: `kit-ml-sas:ml-explorador`). Si sólo hay subagentes genéricos, dales las instrucciones de [references/agente-ml-explorador.md](references/agente-ml-explorador.md) o [references/agente-ml-modelador.md](references/agente-ml-modelador.md). Si no hay, hazlo tú. Pásales rutas, no contenido, y no lances dos modeladores a la vez sobre el mismo proyecto: se pisan `src/variables.py`.
