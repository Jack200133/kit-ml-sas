# SQL de SAS que no engaña

SAS termina «sin errores» en casi todos estos casos. `mlsas extraer --solo-revisar` detecta varios por el texto del programa y la bitácora delata otros, pero ninguno reemplaza entenderlos.

## Contenido

- [Cruces](#cruces)
- [Totales y grupos](#totales-y-grupos)
- [Fechas y períodos](#fechas-y-períodos)
- [Datos faltantes](#datos-faltantes)
- [Cambios a mitad de la historia](#cambios-a-mitad-de-la-historia)
- [Información del futuro](#información-del-futuro)
- [Macros y comillas](#macros-y-comillas)
- [Que no tarde una eternidad](#que-no-tarde-una-eternidad)
- [Reglas de la bitácora](#reglas-de-la-bitácora)

## Cruces

- **Antes de cruzar, asegura que el lado que buscas tenga una fila por llave.** Si no, cada fila de la izquierda se repite y los totales crecen. Resume primero en una tabla aparte, y declara `llave:` en el encabezado para que el kit lo compruebe.
- **La condición de la tabla derecha va en el `ON`.** `LEFT JOIN … WHERE b.ESTADO = 'A'` elimina las filas sin pareja: ya no es un `LEFT JOIN`.
- **En SAS dos faltantes son iguales.** Si la llave viene vacía en ambas tablas, esas filas se cruzan todas con todas. Agrega `and a.LLAVE is not missing`.
- **Compara la llave completa.** `=:` y `substr` hacen que `A1` coincida con `A10`.
- **Tipos y largos iguales en ambos lados.** Una llave numérica contra una de texto necesita `put(x, z8.)` o `input(x, 8.)`; escríbelo tú, no dejes que SAS convierta.
- **Lista las columnas.** Con `T1.*, T2.*`, si ambas tienen `ESTADO`, SAS conserva la primera y sigue.

## Totales y grupos

- `GROUP BY` sin `SUM`, `COUNT` o `MAX` no agrupa: SAS lo convierte en `ORDER BY`.
- Toda columna del `SELECT` que no sea un resumen debe estar en el `GROUP BY`. Si falta una, SAS devuelve una fila por cada fila original con el total repetido. Usa `proc sql noremerge;` para que sea un error.
- `SELECT DISTINCT *` sobre movimientos borra compras iguales que sí ocurrieron. Si aparecen repetidos, busca el cruce que los creó.
- `COUNT(DISTINCT ID) … GROUP BY ID` siempre da 1. Para contar movimientos es `COUNT(*)`.
- `HAVING FECHA = MAX(FECHA)` deja varias filas si hay empates. Para una sola:

  ```sas
  proc sort data=WORK.HIST; by ID_CLIENTE descending FECHA descending NUM_REGISTRO; run;
  data &LIB..ULTIMO; set WORK.HIST; by ID_CLIENTE; if first.ID_CLIENTE; run;
  ```

- `SUM` ignora los faltantes, pero `a + b` da faltante si uno falta. Decide cuál quieres.

## Fechas y períodos

- **Nunca `TODAY()` ni `DATE()`.** El mismo corte debe dar lo mismo dentro de un año. Usa `&CORTE_FIN`, `&DESDE`, `&HASTA`.
- **Con fecha y hora, límite abierto arriba:** `FECHA >= &DESDE_DT and FECHA < &HASTA_DT`. Con `<= '31JAN2026:00:00:00'dt` se pierde casi todo el día 31.
- **No envuelvas la columna en una función** (`where year(FECHA) = 2026`, `where put(FECHA, yymmn6.) = '202601'`): obliga a leer la tabla entera. Compara la columna sola contra un rango.
- `intnx('month', X, 0, 'e')` es el último día del mes; `'b'`, el primero. `intnx('week.2', X, 0, 'b')` es el lunes de esa semana; `week` a secas empieza en domingo. Tiene que coincidir con `datos.inicio_semana`.
- `intck('year', A, B)` cuenta cambios de año, no años cumplidos. Para edad: `int(yrdif(NACIMIENTO, &CORTE_FIN, 'AGE'))`. Para meses completos: `intck('month', A, B, 'c')`.
- Una columna con sufijo `_12M` debe cubrir 12 meses de verdad. Cuenta los meses distintos y su mínimo y máximo.

## Datos faltantes

- **Un faltante es menor que cualquier número.** `where MORA < 30` incluye a quien no tiene dato. Agrega `and MORA is not missing`.
- No conviertas todo a cero. «No compró» y «no sabemos» son cosas distintas; el modelo puede usar el faltante. Donde el cero sea cierto, usa `coalesce(X, 0)` en esa columna y nada más.
- Códigos como `-999`, `9999` o `'NA'` son faltantes disfrazados: `case when X = -999 then . else X end`.

## Cambios a mitad de la historia

Una columna puede cambiar de unidad, de códigos o de definición, y SAS no lo nota. `mlsas datos perfil --columna DESCUENTO` muestra el salto. Corrige cada tramo por su fecha:

```sas
case when FECHA < &CAMBIO_DESCUENTO then DESCUENTO else DESCUENTO / 100 end as DESCUENTO
```

- La fecha va en `sas.parametros` (`CAMBIO_DESCUENTO: "'01MAR2026'd"`), con un comentario de quién la confirmó.
- No lo adivines por el valor (`when DESCUENTO > 1`): un descuento de medio por ciento quedaría mal.
- Compruébalo con otra columna que diga lo mismo, por ejemplo el monto descontado entre el monto bruto.

## Información del futuro

El error más caro. Pregunta por cada columna: **¿este valor ya existía, así, al cierre del corte?**

- Un maestro sin fecha (clientes, productos) dice cómo están **hoy**. Usarlo con ventas de hace un año mete el futuro en el pasado. Busca la tabla histórica, o quédate sólo con lo que no cambia.
- Si la tabla guarda desde y hasta cuándo valió cada registro, cruza con el que estaba vigente al cierre de cada mes, no con el último:

  ```sas
  left join DWH.CLIENTES_HIST as c
    on c.ID_CLIENTE = m.ID_CLIENTE
   and c.VIGENTE_DESDE <= intnx('month', m.MES, 0, 'e')
   and (c.VIGENTE_HASTA > intnx('month', m.MES, 0, 'e') or c.VIGENTE_HASTA is missing)
  ```

  Declara `llave:` en ese paso: si dos vigencias se enciman, la fila sale repetida y el kit se detiene. Pregunta si `VIGENTE_HASTA` es el último día que valió (entonces es `>=`) o el primero que ya no.
- El período de observación termina en el corte; el del objetivo empieza después. Nunca se tocan.
- Estados que se escriben después del hecho (`FECHA_BAJA`, `MOTIVO`, `MONTO_FINAL`) suelen decir la respuesta.
- Si la fuente corrige meses anteriores, lo que lees hoy no es lo que se veía entonces.

## Macros y comillas

- Entre comillas simples SAS no reemplaza `&X`. Las macros de fecha del kit ya son un valor completo: `FECHA <= &HASTA`, sin comillas.
- `like "%TEXTO%"` con comillas dobles llama a una macro. Usa simples: `like '%TEXTO%'`.
- `%let X = intnx('month', …)` guarda el texto, no el resultado. Es `%let X = %sysfunc(intnx(month, …));`.
- En un paso `DATA`, `<>` significa «el mayor de los dos». Usa `ne`.
- `data A; set A;` cambia la tabla cada vez que corre. Escribe en un nombre nuevo.

## Que no tarde una eternidad

1. Filtra por fecha y elige columnas **en la primera consulta** contra la tabla grande; lo demás, sobre el resultado.
2. Resume antes de cruzar, no después.
3. Si la fuente es Oracle, Teradata u otra base, una función propia de SAS en el `where` hace que SAS baje la tabla completa. Compara columnas con valores simples.
4. Un paso por tabla. Si el paso 4 falla, `--desde 4` no repite los tres anteriores.
5. Corre primero con 2 o 3 períodos de historia. Con ese tiempo se estima el total.

## Reglas de la bitácora

Detienen el paso: `group_by_descartado`, `remezcla`, `cartesiano`, `paso_detenido`, `tabla_incompleta`, `merge_muchos_a_muchos`, `macro_sin_resolver`, `variable_sin_inicializar`.

Sólo avisan: `columna_repetida`, `operacion_invalida`, `dato_invalido`, `conversion`, `duplicados_borrados`, `formato_faltante`.

Si una es a propósito, escríbelo en el encabezado (`avisos_permitidos: cartesiano`) con un comentario que diga por qué. Antes de aceptarla, comprueba el número de filas esperado.
