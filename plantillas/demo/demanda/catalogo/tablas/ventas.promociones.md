---
type: Tabla SAS
privado: true
tabla: VENTAS.PROMOCIONES
title: "Calendario de promociones"
description: "Descuento planeado de cada producto por semana, incluidas las próximas ocho semanas."
status: stable
dominio: ventas
sinonimos: [descuentos, ofertas, calendario comercial]

grano: "un producto por semana con promoción"
clave: [SEMANA, COD_PRODUCTO]
corte:
  columna: SEMANA
  tipo: fecha_sas
  granularidad: semana
  representa: "lunes de la semana"
filtros_siempre: ["ESTADO = 'A'"]
cruces:
  - {con: DWH.PRODUCTOS, por: "COD_PRODUCTO", cardinalidad: "n:1"}

actualizacion:
  frecuencia: semanal
  disponible: "los viernes, con ocho semanas de anticipación"
  rezago_dias: 0
  reescribe_historia: "no"

sensibilidad:
  nivel: interno
  prohibidas: []
  cuidado: []
responsable: "equipo comercial"
verified: [{by: "human:demo", at: "2026-01-05"}]
---

# Cuál corte usar

Trae semanas futuras a propósito: son las promociones ya aprobadas.

# Columnas importantes

- `DESCUENTO` — fracción del precio de lista: 0.15 es 15%.
- `ESTADO` — A aprobada, C cancelada. Las canceladas se quedan en la tabla.

# Trampas

- Una semana sin fila significa sin promoción. En un LEFT JOIN usa `coalesce(DESCUENTO, 0)`.
- El filtro `ESTADO = 'A'` va en el ON y no en el WHERE, o se pierden las semanas sin promoción.

# Ejemplo

```sas
proc sql;
  create table &LIB..PROMO as
  select SEMANA, COD_PRODUCTO, DESCUENTO
  from VENTAS.PROMOCIONES
  where ESTADO = 'A' and SEMANA >= &DESDE;
quit;
```

# No usar para

- Saber cuánto se descontó en realidad: para eso está `PRECIO_UNITARIO` en VENTAS.MOVIMIENTOS.
