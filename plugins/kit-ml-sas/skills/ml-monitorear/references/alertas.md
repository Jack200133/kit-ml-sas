# Qué significa cada alerta

## Contenido

- [El error pasó el límite](#el-error-pasó-el-límite)
- [Si eran los datos](#si-eran-los-datos)
- [La línea base acertó más](#la-línea-base-acertó-más)
- [Una entrada cambió (PSI)](#una-entrada-cambió-psi)
- [Más faltantes](#más-faltantes)
- [Más o menos filas](#más-o-menos-filas)
- [Valores nuevos](#valores-nuevos)
- [Todavía no se puede evaluar](#todavía-no-se-puede-evaluar)
- [La corrida falló](#la-corrida-falló)
- [Alertas que suenan siempre](#alertas-que-suenan-siempre)

## El error pasó el límite

El promedio de los últimos `monitoreo.periodos_evaluacion` períodos superó `metrica.alerta`.

1. Mira el error período por período. ¿Subió de golpe o poco a poco? De golpe suele ser datos o un evento; poco a poco, el negocio que cambia.
2. ¿Dónde se concentra? Una bodega, una categoría o un tipo de cliente apuntan a una causa concreta.
3. ¿Hay también alertas de entrada en el mismo período? Empieza por ellas.
4. ¿La línea base también empeoró? Entonces el período fue difícil para cualquiera.

El reporte sólo recomienda reentrenar cuando fallan dos períodos o más y las entradas están normales. Si falló uno solo, o también hay alertas de entrada, pide revisar los datos primero: una carga a medias se ve igual que un modelo malo, y reentrenar con ella le enseña el error.

Si revisaste los datos, están bien y dura dos o más períodos: `ml-reentrenar`.

## Si eran los datos

1. **Desde cuándo.** `mlsas datos perfil --columna NOMBRE` muestra la columna período por período. Si los valores saltaron unas 100 o 1,000 veces, el reporte pregunta si cambió la unidad: suele ser un porcentaje que antes venía como fracción.
2. **Pregunta a quien conoce la tabla** qué cambió. Que el salto se vea no dice cuál de los dos valores es el correcto.
3. **Corrige el programa** en `sas/`, para los períodos de antes y los de después (skill `ml-extraer-datos`, «Cambios a mitad de la historia»), y anótalo en la ficha de la tabla.
4. **Repite ese corte sin escribir en SAS:** `mlsas correr --corte CORTE --forzar --sin-publicar --sin-avisar`, con el corte que sale en el reporte de la alerta. La alerta de entrada debe irse; si sigue, no era eso. El error puede quedar igual: mide lo que ya se entregó con el dato malo, y bajará en los próximos períodos. Con `produccion.publicar_csv: true`, el CSV de ese corte sí se reemplaza.
5. **Con el visto bueno de la persona,** `mlsas correr --corte CORTE --forzar` lo publica de nuevo. Repite también los cortes posteriores que salieron con el dato malo. Di cuáles fueron y a quién le llegaron.
6. **Lleva el arreglo a donde corre.** Va en una rama que otra persona revisa; cómo hacerlo, con GitHub o sin él, está en la skill `ml-preparar-proyecto`. Si la corrida programada usa otra copia del proyecto, volverá a fallar hasta que ahí también se actualice.

## La línea base acertó más

Repetir el último valor (o la regla que se eligió) dio mejor resultado. Una vez puede ser azar. Si se repite, propón usar la línea base mientras se reentrena.

## Una entrada cambió (PSI)

El PSI compara cómo se reparte una columna hoy con cómo se repartía al entrenar.

| PSI | Lectura |
|---|---|
| menos de 0.10 | igual |
| 0.10 a 0.25 | cambio leve; el kit no avisa |
| más de 0.25 | cambio claro |

Con pocas filas el PSI sube por azar; el kit lo descuenta: si el azar basta para explicar el cambio, el PSI sale 0. Pregunta en orden: ¿cambió la unidad o la definición? (`mlsas datos perfil --columna NOMBRE`), ¿entró o salió un grupo entero (una región, un producto)?, ¿es temporada? Un cambio en una variable poco importante para el modelo casi no afecta.

## Más faltantes

Una columna trae más vacíos que al entrenar (`monitoreo.faltantes_alerta`). Casi siempre es la fuente o un cruce que dejó de encontrar pareja. Compara con `mlsas datos perfil` del corte anterior, y revisa el programa SAS que la crea.

## Más o menos filas

El número de casos por período cambió más que `monitoreo.filas_alerta` (20% si no se dijo otra cosa). Menos filas: carga incompleta o un filtro nuevo. Más filas: un cruce que duplica (la llave lo detendría), o una población nueva.

## Valores nuevos

Aparecieron valores que el modelo nunca vio: un producto, un canal, un código. Los trata como «desconocido». Pocas filas: nada. Muchas: pregunta si es un cambio de códigos en la fuente (se corrige con una equivalencia en SAS) o algo realmente nuevo (hay que reentrenar cuando haya historia).

## Todavía no se puede evaluar

Es normal en las primeras corridas y cuando el resultado tarda en conocerse (`datos.maduracion`). Mientras tanto sólo se vigilan las entradas. Di cuándo habrá una primera medición.

## La corrida falló

| Código | Significa | Qué hacer |
|---|---|---|
| 1 | falló un programa SAS, los datos no son válidos o hubo un error inesperado | leer `reportes/corridas/<corte>/resumen.md` (en qué paso se detuvo y qué hacer) y el registro del programador de tareas |
| 2 | algo que corregir: clave, permiso, configuración o un modelo sin aprobar | corregir; repetir sin corregir no sirve y puede bloquear la cuenta |
| 3 | terminó, con alertas; al repetir ese corte ya sale 0 | este documento |
| 4 | la fuente o SAS no estaban listos | esperar el siguiente intento |
| 137 | en Linux o Docker, el sistema cerró el proceso: casi siempre por falta de memoria | darle más memoria o traer menos: columnas que no se usan, menos `sas.historia` |
| 124 | pasó el tiempo límite | `mlsas estado` dice en qué paso iba; ver si SAS estaba lento; si se repite, dividir los programas |

## Alertas que suenan siempre

Si la misma alerta aparece todas las semanas y nunca hay que hacer nada, la persona dejará de leerlas. Sube ese límite en `proyecto.yaml` y escribe por qué en `docs/decisiones.md`. No quites el límite del **error**: ese representa lo que se acordó con el negocio y sólo el dueño del proceso lo cambia.
