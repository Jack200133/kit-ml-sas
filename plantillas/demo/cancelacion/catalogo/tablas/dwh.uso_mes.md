---
type: Tabla SAS
privado: true
tabla: DWH.USO_MES
title: "Uso mensual del servicio"
description: "Horas y días de uso de cada cliente por mes, en una fila por dispositivo."
status: stable
dominio: clientes
sinonimos: [consumo, actividad, horas de uso]

grano: "un cliente en un mes y un tipo de dispositivo"
clave: [PERIODO, ID_CLIENTE, DISPOSITIVO]
corte:
  columna: PERIODO
  tipo: yyyymm_num
  granularidad: mes
  representa: "mes de uso"
filtros_siempre: []
cruces:
  - {con: DWH.CLIENTES_MES, por: "ID_CLIENTE y mes", cardinalidad: "n:1"}

actualizacion:
  frecuencia: mensual
  disponible: "el día 1 por la noche, con el mes que cerró"
  rezago_dias: 1
  reescribe_historia: "no"

sensibilidad:
  nivel: interno
  prohibidas: []
  cuidado: [ID_CLIENTE]
responsable: "equipo de datos de clientes"
verified: [{by: "human:demo", at: "2026-01-05"}]
---

# Cuál corte usar

El último mes cerrado: `PERIODO` es un número como 202601, no una fecha.

# Columnas importantes

- `HORAS` — horas de uso en el mes con ese dispositivo.
- `DIAS_ACTIVOS` — días con algún uso, de 0 a 28.
- `DISPOSITIVO` — MOVIL o WEB.

# Trampas

- Cruzarla sin sumar primero duplica a quien usa dos dispositivos.
- Sumar `DIAS_ACTIVOS` cuenta dos veces los días en que se usaron ambos: toma el máximo.
- Que falte un cliente no siempre es que no usó: a veces falló el registro.

# Ejemplo

```sas
proc sql;
  create table &LIB..USO_CLIENTE as
  select PERIODO, ID_CLIENTE, sum(HORAS) as HORAS
  from DWH.USO_MES
  where PERIODO between &DESDE_AAAAMM and &HASTA_AAAAMM
  group by PERIODO, ID_CLIENTE;
quit;
```

# No usar para

- Saber a qué hora o qué día se usó: sólo trae el total del mes.
