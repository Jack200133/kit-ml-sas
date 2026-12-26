# Leer los resultados

## Contenido

- [Si es demasiado bueno](#si-es-demasiado-bueno)
- [Si no le gana a la línea base](#si-no-le-gana-a-la-línea-base)
- [Si gana, pero no alcanza lo aceptable](#si-gana-pero-no-alcanza-lo-aceptable)
- [Sesgo](#sesgo)
- [Diferencias entre cortes](#diferencias-entre-cortes)
- [Dónde falla](#dónde-falla)
- [Lo que pronostica](#lo-que-pronostica)
- [Clasificación](#clasificación)
- [Cómo contarlo](#cómo-contarlo)
- [Si no alcanza la memoria](#si-no-alcanza-la-memoria)

## Si es demasiado bueno

Referencia: un AUC mayor de 0.90, un R² mayor de 0.90 o un pronóstico con error de 3% en datos reales casi siempre es fuga.

1. Mira la variable más importante. ¿Se conoce **antes** de lo que se predice?
2. Quítala con `datos.excluir` y vuelve a entrenar. Si el resultado se derrumba, era ella.
3. Busca datos que se escriben después del hecho: fechas de baja, estados finales, montos liquidados.
4. Comprueba que un mismo cliente no esté en entrenamiento y prueba con meses que se traslapan; `datos.maduracion` evita eso cuando el objetivo tarda en conocerse.

## Si no le gana a la línea base

Antes de cambiar el modelo:

1. ¿La línea base es muy buena? En ventas estables, repetir el año anterior es difícil de superar. Puede ser la respuesta correcta.
2. ¿Hay suficiente historia? Menos de dos años no enseña estacionalidad.
3. ¿Hay algo nuevo que el modelo pueda saber y la línea base no (precio, promoción, evento)? Si no, no tiene cómo ganar.
4. ¿El nivel es demasiado fino? Un producto que vende 2 por semana en una bodega es casi azar. Prueba por producto y región.

## Si gana, pero no alcanza lo aceptable

Son dos conversaciones distintas. Con la persona: ¿el error aceptable salió de una necesidad o de un deseo? ¿Sirve de todos modos porque es mejor que lo de hoy? Que decida y quede escrito en `docs/decisiones.md`. No bajes la exigencia tú, ni la cambies después de ver el resultado sin decirlo.

## Sesgo

Es el error con signo: −8% significa que en total se predice 8% de menos.

- En un pronóstico para comprar o producir, un sesgo constante se acumula cada semana; el WAPE no lo delata.
- Con `log1p` es normal que salga negativo. Compara contra `ninguna`.
- Un sesgo que crece con el horizonte suele ser una tendencia que el modelo no sigue.

## Diferencias entre cortes

Mira el error de cada corte, no sólo el promedio: el resumen dice en cuántos le gana a la línea base, y el reporte los trae uno por uno en «Cómo se midió». Un corte muy malo suele ser un período especial (feriado, cierre, cambio de sistema). Averigua qué pasó: si se va a repetir, agrégalo como variable; si no, anótalo. No borres el corte para que el promedio mejore.

## Dónde falla

- **Por tamaño**: el error en porcentaje siempre es mayor en los pequeños. Importa si suma mucho dinero.
- **Por horizonte**: es normal que crezca. Si el último ya no le gana a la línea base, reduce el horizonte prometido.
- **Casos nuevos**: sin historia, el modelo adivina. Considera una regla simple para ellos y dilo.
- El reporte agrupa por lo que se **predijo**, no por el valor real. Agrupar por el valor real siempre hace parecer que el modelo subestima los altos, aunque sea perfecto.

## Lo que pronostica

En pronóstico, el reporte y el resumen traen el total de los períodos que vienen, al lado de los últimos reales y de lo que diría la línea base. El error mide el pasado; esto deja ver si lo que sigue tiene sentido:

- ¿El feriado o la temporada que viene sale como los anteriores?
- ¿Continúa el nivel de las últimas semanas, o da un salto que nadie espera?
- Los días en que nunca abre nadie salen en cero: los domingos si siempre se cierra, y los que marca una columna de `datos.conocidas_futuro` si las otras veces tampoco hubo movimiento.

Son los totales de un candidato: sirven para decidir si se aprueba. La lista de cada caso sale después, con `mlsas predecir`.

## Clasificación

- **AUC** mide si ordena bien; no dice si las probabilidades son ciertas. Si se van a usar como probabilidad (calcular dinero esperado), mira la calibración.
- Con pocos positivos (menos de 5%), mira `ap` y `lift_10`: de los que el modelo pone primero, ¿cuántos eran?
- No equilibres las clases con pesos ni duplicando filas: el orden casi no mejora y las probabilidades dejan de ser reales.
- El punto de corte lo decide el negocio: a cuántos se puede llamar, y cuánto cuesta equivocarse para cada lado.

## Cómo contarlo

> El modelo falla 18 de cada 100 unidades; la forma actual falla 27. La mejora se mantiene en los 8 períodos probados. Falla más en productos nuevos (34 de cada 100). Predice 1% de menos en total. Reporte: `reportes/entrenamiento/20260112-081500/reporte.html`.

Error, comparación con lo de hoy, estabilidad, punto débil y de dónde salió.

## Si no alcanza la memoria

Se nota porque `mlsas` lo dice o, en Linux y Docker, porque el proceso termina de golpe con «Killed» o el código 137. Como referencia, 2.6 millones de filas con 38 columnas usan unos 6 GB y entrenan en 6 minutos con 4 núcleos. En este orden:

1. Quita del último programa SAS las columnas que no se usan: identificadores repetidos, textos libres, fechas sueltas.
2. Baja `sas.historia`. Los períodos más viejos son los que menos enseñan; en un pronóstico deja al menos dos años.
3. Entrena con una parte de los **casos completos**, elegida en SAS: `where mod(CLIENTE, 5) = 0` se queda con uno de cada cinco clientes y todos sus períodos (si es texto, `where substr(CLIENTE, length(CLIENTE)) in ('0', '5')`). No saques filas sueltas, porque se rompen las variables que miran al pasado. Escribe el filtro en `docs/decisiones.md` y no lo pongas en el conjunto para predecir.

No cambies los cortes de validación para que quepa: con menos cortes ocupa lo mismo.
