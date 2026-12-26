---
type: Tabla SAS
privado: true
tabla: DWH.CLIENTES_MES
title: "Clientes al cierre de cada mes"
description: "Foto mensual de cada cliente: plan, cuota y estado como estaban ese mes."
status: stable
dominio: clientes
sinonimos: [suscriptores, cartera de clientes, foto mensual]

grano: "un cliente en un mes"
clave: [FECHA_CORTE, ID_CLIENTE]
corte:
  columna: FECHA_CORTE
  tipo: fecha_sas
  granularidad: mes
  representa: "último día del mes"
filtros_siempre: []
cruces:
  - {con: DWH.USO_MES, por: "ID_CLIENTE y mes", cardinalidad: "1:n", antes: "sumar los dispositivos de cada cliente"}
  - {con: VENTAS.RECLAMOS, por: "ID_CLIENTE y mes", cardinalidad: "1:n", antes: "contar los reclamos por cliente y mes"}

actualizacion:
  frecuencia: mensual
  disponible: "el día 1 por la noche, con el mes que cerró"
  rezago_dias: 1
  reescribe_historia: "no"

sensibilidad:
  nivel: confidencial
  prohibidas: [CORREO]
  cuidado: [ID_CLIENTE]
responsable: "equipo de datos de clientes"
verified: [{by: "human:demo", at: "2026-01-05"}]
---

# Cuál corte usar

El último mes cerrado. Como guarda la historia, sirve para saber cómo estaba un cliente entonces.

# Columnas importantes

- `ESTADO` — A activo, C canceló ese mes. Al mes siguiente ya no aparece.
- `CUOTA` — cuota mensual en moneda local, con los aumentos ya aplicados.
- `CANAL_ALTA` — WEB, TIENDA, TELEFONO o REFERIDO. Vacía en algunos clientes antiguos.

# Trampas

- Quien canceló sigue en la foto del mes en que se fue. Para contar activos: `ESTADO = 'A'`.
- `FECHA_CORTE` es el último día del mes; otras tablas usan el primero o un número como 202601.

# Ejemplo

```sas
proc sql;
  create table &LIB..ACTIVOS as
  select FECHA_CORTE, PLAN, count(*) as CLIENTES
  from DWH.CLIENTES_MES
  where FECHA_CORTE between &DESDE and &HASTA and ESTADO = 'A'
  group by FECHA_CORTE, PLAN;
quit;
```

# No usar para

- Saber por qué canceló un cliente: aquí sólo está cuándo.
