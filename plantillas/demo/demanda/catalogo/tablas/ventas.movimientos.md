---
type: Tabla SAS
privado: true
tabla: VENTAS.MOVIMIENTOS
title: "Movimientos de venta"
description: "Cada venta y cada devolución, por día, producto y bodega. Incluye los movimientos anulados."
status: stable
dominio: ventas
sinonimos: [ventas diarias, facturación, movimientos]

grano: "un movimiento: una venta o una devolución de un producto en una bodega"
clave: [ID_MOVIMIENTO]
corte:
  columna: FECHA
  tipo: fecha_sas
  granularidad: dia
  representa: "día del movimiento"
filtros_siempre: ["ESTADO = 'A'"]
cruces:
  - {con: DWH.PRODUCTOS, por: "COD_PRODUCTO", cardinalidad: "n:1"}

actualizacion:
  frecuencia: diaria
  disponible: "todos los días antes de las 6:00, con los movimientos del día anterior"
  rezago_dias: 1
  reescribe_historia: "no"

sensibilidad:
  nivel: interno
  prohibidas: []
  cuidado: []
responsable: "equipo de datos comerciales"
verified: [{by: "human:demo", at: "2026-01-05"}]
---

# Cuál corte usar

Los días completos. Para una semana, espera a que cierre el domingo: el lunes ya está lista.

# Columnas importantes

- `UNIDADES` — siempre positivas, también en las devoluciones. El signo lo da `TIPO`.
- `TIPO` — V venta, D devolución.
- `ESTADO` — A vigente, X anulado. Los anulados no se borran.
- `PRECIO_UNITARIO` — lo que pagó el cliente, ya con descuento. Vacío en unas pocas ventas.

# Trampas

- Sumar `UNIDADES` sin mirar `TIPO` cuenta las devoluciones como ventas.
- Un producto que no se vendió en una semana no tiene filas: no aparece como cero.

# Ejemplo

```sas
proc sql;
  create table &LIB..VENTAS_MES as
  select put(FECHA, yymmn6.) as MES,
         sum(case when TIPO = 'D' then -UNIDADES else UNIDADES end) as UNIDADES
  from VENTAS.MOVIMIENTOS
  where FECHA between &DESDE and &HASTA and ESTADO = 'A'
  group by calculated MES;
quit;
```

# No usar para

- Existencias en bodega: aquí sólo hay movimientos de venta.
