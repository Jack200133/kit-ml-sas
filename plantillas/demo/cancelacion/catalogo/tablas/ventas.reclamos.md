---
type: Tabla SAS
privado: true
tabla: VENTAS.RECLAMOS
title: "Reclamos de clientes"
description: "Cada reclamo recibido, con fecha, hora y motivo."
status: stable
dominio: atencion
sinonimos: [quejas, casos, tickets]

grano: "un reclamo"
clave: [ID_RECLAMO]
corte:
  columna: FECHA_HORA
  tipo: fecha_hora_sas
  granularidad: dia
  representa: "momento en que se recibió"
filtros_siempre: []
cruces:
  - {con: DWH.CLIENTES_MES, por: "ID_CLIENTE y mes", cardinalidad: "n:1"}

actualizacion:
  frecuencia: diaria
  disponible: "en el momento"
  rezago_dias: 0
  reescribe_historia: "no"

sensibilidad:
  nivel: interno
  prohibidas: []
  cuidado: [ID_CLIENTE]
responsable: "equipo de atención al cliente"
verified: [{by: "human:demo", at: "2026-01-05"}]
---

# Cuál corte usar

Trae fecha **con hora**: el tope va con `< &HASTA_DT`, o se pierde el último día del mes.

# Columnas importantes

- `MOTIVO` — COBRO, CALIDAD o SOPORTE.

# Trampas

- Un cliente puede tener varios reclamos en un mes: cuéntalos antes de cruzar.
- Quien no reclamó no aparece. En ese caso sí es cero: `coalesce(RECLAMOS, 0)`.

# Ejemplo

```sas
proc sql;
  create table &LIB..RECLAMOS_MOTIVO as
  select MOTIVO, count(*) as RECLAMOS
  from VENTAS.RECLAMOS
  where FECHA_HORA >= &DESDE_DT and FECHA_HORA < &HASTA_DT
  group by MOTIVO;
quit;
```

# No usar para

- Medir satisfacción: la mayoría de los clientes molestos no reclama.
