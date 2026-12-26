---
type: Tabla SAS
privado: true
tabla: DWH.PRODUCTOS
title: "Maestro de productos"
description: "Una fila por producto con su categoría, precio de lista y fecha de alta."
status: stable
dominio: productos
sinonimos: [catálogo de productos, artículos, maestro]

grano: "un producto"
clave: [COD_PRODUCTO]
corte:
  tipo: sin_corte
cruces: []

actualizacion:
  frecuencia: eventual
  disponible: "el mismo día en que se crea el producto"
  rezago_dias: 0
  reescribe_historia: "si"

sensibilidad:
  nivel: interno
  prohibidas: []
  cuidado: []
responsable: "equipo de datos maestros"
verified: [{by: "human:demo", at: "2026-01-05"}]
---

# Cuál corte usar

No tiene historia: siempre muestra cómo está el producto hoy.

# Columnas importantes

- `CATEGORIA` — Bebidas, Galletas, Limpieza o Granos. Vacía si todavía no se clasifica.
- `PRECIO_LISTA` — precio sin descuento, en moneda local.
- `FECHA_ALTA` — primer día en que se pudo vender.

# Trampas

- Si cambian la categoría de un producto, cambia también para las semanas pasadas.

# Ejemplo

```sas
proc sql;
  create table &LIB..PRODUCTOS_CATEGORIA as
  select CATEGORIA, count(*) as PRODUCTOS
  from DWH.PRODUCTOS
  group by CATEGORIA;
quit;
```

# No usar para

- Precios de una fecha pasada: aquí sólo está el vigente.
