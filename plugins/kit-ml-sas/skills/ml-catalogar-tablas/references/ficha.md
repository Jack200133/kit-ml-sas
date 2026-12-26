# Cómo llenar una ficha

## Contenido

- [Las ocho preguntas](#las-ocho-preguntas)
- [Los campos que más importan](#los-campos-que-más-importan)
- [Lo que nadie ha confirmado](#lo-que-nadie-ha-confirmado)
- [Tipos de corte](#tipos-de-corte)
- [Ejemplo completo](#ejemplo-completo)
- [Errores al escribir el encabezado](#errores-al-escribir-el-encabezado)

## Las ocho preguntas

1. ¿Qué representa una fila? ¿Qué columnas, juntas, no se repiten? ¿O siempre se repiten? → `grano`, `clave` (si siempre se repiten, `clave: ninguna`)
2. ¿Qué columna dice de qué fecha es cada fila? ¿Cuál es el último corte completo y qué día queda listo? → `corte`, `actualizacion`
3. ¿Qué condición pones siempre, casi sin pensarlo? → `filtros_siempre`
4. ¿Con qué otras tablas la cruzas y por cuáles columnas? ¿Alguna duplica filas? → `cruces`
5. ¿Qué columna engaña: nombre raro, otra unidad, un código que significa «no sé»? → sección «Trampas»
6. ¿Se corrigen los meses anteriores? → `actualizacion.reescribe_historia`
7. ¿Qué columnas identifican a una persona o no se deben mostrar? → `sensibilidad`
8. ¿Para qué usa la gente esta tabla y no debería? ¿Cuál es la correcta? → sección «No usar para»

## Los campos que más importan

En este orden, porque es el orden en que evitan errores:

| Campo | Pregunta que contesta | Si falta |
|---|---|---|
| `grano` | «una fila por qué» | se suman cosas distintas |
| `clave` | qué columnas no se repiten juntas; si no hay, `clave: ninguna` | un cruce multiplica filas y nadie lo nota |
| `corte` | qué fecha es, y cómo se filtra | cero filas, o un mes a medias |
| `cruces` | con quién, por qué columnas y con qué `cardinalidad` | totales inflados |
| `filtros_siempre` | registros anulados, pruebas, traslados | números que no cuadran con los del negocio |
| `sensibilidad` | qué no se muestra | datos personales en una conversación |

`cardinalidad` se lee desde esta tabla hacia la otra: `n:1` es buscar un dato en un maestro (seguro); `1:n` y `n:n` multiplican filas, y entonces `antes` debe decir cómo resumir primero. También hace falta `antes` si la otra tabla tiene `clave: ninguna`.

En `por` van las columnas; si no se llaman igual, `COD = COD_PRODUCTO`. Si además hay que unir por fecha y cada tabla la guarda distinto, escribe `ID_CLIENTE y mes`, en minúsculas: el kit entiende «el mismo corte» y no busca una columna con ese nombre.

`reescribe_historia: si` es una advertencia para modelos: si los meses viejos se corrigen después, el modelo entrena con valores que en su momento nadie tenía.

## Lo que nadie ha confirmado

Empieza el valor con la marca: `grano: "SUPUESTO: una fila por visita"`. Donde sólo van nombres de columnas, ponla en un comentario: `clave: [NUM_DOC, LINEA]  # SUPUESTO`. También sirven PENDIENTE, PROVISIONAL y «por confirmar».

`mlsas catalogo validar` lista esos campos como «sin confirmar», y da error si la ficha dice `stable`. Al confirmar, borra la marca. Si PENDIENTE es un código de la tabla, escríbelo entre comillas invertidas.

## Tipos de corte

El filtro equivocado no da error: devuelve cero filas.

| `corte.tipo` | Cómo es la columna | Filtro para noviembre de 2026 |
|---|---|---|
| `fecha_sas` | número con formato `DATE9.` | `FECHA between '01NOV2026'd and '30NOV2026'd` |
| `fecha_hora_sas` | número con formato `DATETIME20.` | `FECHA >= '01NOV2026:00:00:00'dt and FECHA < '01DEC2026:00:00:00'dt` |
| `yyyymm_num` | número 202611 | `PERIODO = 202611` |
| `yyyymmdd_num` | número 20261130 | `PERIODO between 20261101 and 20261130` |
| `yyyymm_char` | texto `'202611'` | `PERIODO = '202611'` |
| `nombre_tabla` | una tabla por mes | `from DWH.CLIENTES_202611` |
| `sin_corte` | sólo existe el estado de hoy | ninguno |

- Una fecha que viene de Oracle llega a SAS como fecha **con hora**, aunque muestre sólo el día.
- `sin_corte` es peligroso para entrenar: cruzar el maestro de clientes de hoy con ventas de hace un año mezcla el futuro. Guarda una copia mensual desde ahora, o no uses esas columnas.

## Ejemplo completo

El archivo se llama como la tabla, en minúsculas: ésta es `catalogo/tablas/ventas.facturas_det.md`. `mlsas catalogo escanear` lo crea con las columnas y sin responder; si todavía no hay conexión, créalo tú con este formato, `status: draft` y la marca `SUPUESTO:` en lo que nadie haya confirmado.

````markdown
---
type: Tabla SAS
title: "Detalle de facturas"
description: "Una fila por producto facturado. Incluye anuladas; las devoluciones vienen con cantidad negativa."
status: stable
privado: true
dominio: ventas
sinonimos: [ventas, facturación, detalle de ventas]

tabla: VENTAS.FACTURAS_DET
grano: "un producto dentro de una factura"
clave: [NUM_FACTURA, LINEA]
corte:
  columna: FECHA_FACTURA
  tipo: fecha_sas
  granularidad: dia
  representa: "día en que se emitió la factura, no el de entrega"
actualizacion:
  frecuencia: diaria
  disponible: "todos los días a las 6:00, con lo del día anterior"
  rezago_dias: 1
  reescribe_historia: "no"
  historia_desde: 2021-01
filtros_siempre:
  - "ESTADO ne 'X'"
cruces:
  - {con: DWH.PRODUCTOS, por: "PRODUCTO", cardinalidad: "n:1"}
  - {con: VENTAS.PROMOCIONES, por: "PRODUCTO y fecha", cardinalidad: "n:n", antes: "dejar una promoción por producto y semana"}
sensibilidad:
  nivel: confidencial
  prohibidas: [NOMBRE_CLIENTE, NUM_DOCUMENTO]
  cuidado: [DESCUENTO]
responsable: "equipo de datos comerciales"
verified: [{by: "human:usuario", at: "2026-12-03"}]
stale_after: "2027-06-30"
---

# Cuál corte usar

La última semana completa. El domingo queda listo el lunes a las 6:00.

# Columnas importantes

- `CANTIDAD` — unidades sueltas, no cajas. Negativa si es devolución.
- `ESTADO` — A activa, X anulada, P pendiente de cobro (sí cuenta como venta).
- `BODEGA` — `B99` es la bodega de traslados internos: no es venta.

# Trampas

- `MONTO` trae impuesto desde enero de 2023; antes no. Usa `MONTO_NETO`.
- `CANTIDAD < 0` también incluye los datos faltantes, porque SAS los trata como menores que cualquier número. Agrega `and CANTIDAD is not missing`.

# Ejemplo

```sas
proc sql noremerge;
  select BODEGA, sum(CANTIDAD) as unidades
  from VENTAS.FACTURAS_DET
  where FECHA_FACTURA between &DESDE and &HASTA and ESTADO ne 'X' and BODEGA ne 'B99'
  group by BODEGA;
quit;
```

# No usar para

- Existencias: está en DWH.INVENTARIO_DIARIO.
````

## Errores al escribir el encabezado

El encabezado entre `---` es YAML. `mlsas catalogo validar` señala el renglón cuando algo está mal.

- Un filtro que empieza con comilla debe ir completo entre comillas dobles: `"'A' = ESTADO"`.
- Los códigos con ceros o que parecen palabras especiales van entre comillas: `"01"`, `"NO"`.
- Sangría con espacios, nunca con tabuladores.
