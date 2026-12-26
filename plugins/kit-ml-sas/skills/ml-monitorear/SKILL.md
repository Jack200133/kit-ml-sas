---
name: ml-monitorear
description: "Vigila un modelo en producción: compara lo que predijo con lo que pasó, detecta datos de entrada extraños (drift), explica las alertas y dice qué hacer. Úsala para leer el reporte semanal o mensual, cuando llegue una alerta o falle la corrida programada, si preguntan «¿el modelo sigue sirviendo?», o para programar una tarea del agente que explique cada reporte."
license: MIT
compatibility: "Necesita el comando mlsas (kit-ml-sas) y un modelo en producción."
metadata:
  paso: "7"
---

# Monitorear el modelo

Al terminar, la persona sabe tres cosas: si el modelo sigue acertando, si cambió lo que entra, y qué conviene hacer. Con su causa, no sólo con la alerta.

## Quién hace qué

- **El comando programado** (`mlsas correr`) mide y avisa. Corre aunque no haya ningún agente, y por eso se puede confiar en él.
- **Tú** lees el reporte, buscas la causa y la explicas. No recalcules las métricas por tu cuenta ni las cites de memoria.
- **Una persona** decide si se reentrena o se cambia el modelo.

## 1. Abre el último reporte

```text
mlsas estado
```

Dice cuál fue la última corrida y su reporte. Lee `reportes/monitoreo/<corte>/resumen.md`; si hace falta detalle, `monitoreo.json`. Si no hay reporte de este período:

```text
mlsas monitorear --corte 2026-01-05
```

Usa los datos ya extraídos y no cambia nada. Código 3 significa que hay alertas; no es una falla.

Si lo que falló fue la corrida misma, mira `reportes/corridas/`: dice en qué paso se detuvo y qué hacer. Código 4 es «la fuente todavía no está lista»: el horario ya reintenta solo.

## 2. Encuentra la causa, en este orden

El reporte trae una recomendación. Compruébala:

1. **¿Son los datos?** Es lo más frecuente. Una columna vacía, filas que faltan, un código nuevo, otra unidad. `mlsas datos perfil --columna DESCUENTO` la muestra período por período: ahí se ve desde cuándo cambió. Se arregla en la extracción; reentrenar aquí empeora todo. Los pasos: [references/alertas.md](references/alertas.md#si-eran-los-datos).
2. **¿Fue algo pasajero?** Un feriado, un paro, una promoción que nadie avisó. Se anota y se espera otro período.
3. **¿Cambió el mundo?** El error sube varios períodos seguidos, los datos están bien y hay una razón de negocio. Ahora sí: `ml-reentrenar`.
4. **¿Pasó algo con el uso?** El modelo acierta igual, pero alguien cambió cómo se usa el resultado. Habla con el dueño del proceso.

Qué significa cada alerta, qué mirar y qué hacer: [references/alertas.md](references/alertas.md).

- **Un solo período malo no es una tendencia.** Con un período fuera del límite se investiga; con dos o tres seguidos se actúa.
- **Entradas distintas con error normal no obligan a nada.** Se vigila: a veces el error sube después, cuando llegan los resultados reales.
- Si la línea base le gana al modelo dos períodos seguidos, dilo primero, aunque el error siga bajo el límite. Significa que hoy el modelo no aporta.

## 3. Explícalo corto

> **Semana del 5 de enero: atención.** El error subió de 19% a 31% y pasó el límite (25%). Casi todo viene de la bodega Norte, donde faltan las ventas del jueves y viernes: la tabla no terminó de cargar. El modelo no tiene problema. **Qué hacer:** repetir la corrida cuando la fuente esté completa (`mlsas correr --corte 2026-01-05 --forzar`). Reporte: `reportes/monitoreo/2026-01-05/reporte.html`.

Qué pasó, por qué, qué hacer y de dónde salió. Si no encontraste la causa, dilo y propón qué revisar. Una explicación inventada es peor que ninguna.

Agrega a `docs/decisiones.md` lo que explique el pasado: feriados, cierres, cambios en la fuente.

## 4. Que el agente lo explique cada semana

Se puede programar una tarea para que un agente lea el reporte nuevo y escriba la explicación. Las opciones de Claude Code, Codex y Copilot, con sus límites y los permisos mínimos, están en [references/tarea-del-agente.md](references/tarea-del-agente.md).

Esa tarea **sólo lee**: no reentrena, no propone y no aprueba.

## Si no hay corrida programada

Sin corrida automática no hay monitoreo, sólo buenas intenciones. Pasa por `ml-desplegar`.

Una tarea programada que se apagó no avisa a nadie. `mlsas estado` lo nota en el paso 6: dice qué corte ya debería estar y falta.
