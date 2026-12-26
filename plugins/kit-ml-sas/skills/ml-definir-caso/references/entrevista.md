# Entrevista para definir el caso

Usa esta lista como mapa, no como formulario: salta lo que la persona ya dijo y confirma lo que supones. Las columnas y tablas exactas se buscan después; aquí basta con el nombre de negocio.

## Bloque 1. La decisión

| Pregunta | Para qué sirve | Respuesta que ayuda |
|---|---|---|
| ¿Qué decisión se toma con este número y quién la toma? | `caso.decision`, `duenos.negocio` | «Compras decide cuántas cajas pedir por bodega» |
| ¿Cada cuánto se decide? | `datos.frecuencia` | «Todos los lunes antes de las 10» |
| ¿Cómo lo resuelven hoy? | `linea_base` | «Repetimos la semana pasada y ajustamos a ojo» |
| Si el número falla, ¿qué pasa? ¿Es peor quedarse corto o pasarse? | métrica, y vigilar el sesgo | «Si falta producto perdemos la venta; si sobra, se vence» |
| ¿Qué se haría distinto con un valor alto que con uno bajo? | saber si vale la pena | «Pedimos más, o hacemos promoción» |

## Bloque 2. Lo que se predice

| Pregunta | Para qué sirve | Respuesta que ayuda |
|---|---|---|
| ¿Una predicción por cada qué? | `datos.entidad` | «Por producto y bodega» |
| ¿Cuál es exactamente el valor? ¿En qué unidad? | `datos.objetivo`, `datos.unidad` | «Unidades vendidas, sin devoluciones» |
| ¿Con cuánta anticipación lo necesitas? | `validacion.horizonte` | «Cuatro semanas, porque el proveedor tarda tres» |
| ¿Cuándo se llega a saber el valor real? | `datos.maduracion` | «Al cerrar la semana» / «tres meses después» |
| ¿Cuándo quedan listos los datos del último período? | `produccion.espera_dias` | «El martes en la mañana» |
| ¿Quién queda fuera? | `caso.poblacion` | «Productos descontinuados y bodegas de tránsito» |
| ¿Los casos se van, como un cliente que deja de comprar? ¿Cuándo dejan de contar? | `caso.poblacion` y, en un pronóstico, `datos.vigencia` | «Activo es quien compró en los últimos 3 meses» |
| ¿Qué se sabe de antemano del futuro? | `datos.conocidas_futuro` | «El plan de promociones y los feriados» |
| Si es por día: ¿qué días no se abre? ¿Corre también el fin de semana? | `validacion.horizonte`, columna de feriados (skill `ml-extraer-datos`, ejemplo diario de `programas.md`) | «Cerramos domingos y feriados» |
| ¿Hay épocas o sucesos raros en la historia? | notas para entrenar | «En marzo la bodega norte estuvo cerrada» |

Cuidado con dos confusiones comunes:

- **Venta no es demanda.** Si el producto se agotó, la venta baja y el modelo aprende la escasez. Pregunta si se puede saber qué días no hubo existencias.
- **La fecha del hecho no es la fecha del registro.** Pregunta cuál manda.

## Bloque 3. La vara

| Pregunta | Para qué sirve |
|---|---|
| ¿Cuánto se equivoca hoy el método actual? ¿Alguien lo ha medido? | punto de partida |
| ¿Desde qué error ya te sirve? ¿Con cuál lo dejarías de usar? | `metrica.aceptable`, `metrica.alerta` |
| ¿Hay productos, zonas o clientes donde fallar es más grave? | en qué partir los reportes |
| ¿Quién mantiene esto cuando esté en uso? ¿Quién autoriza cambiar el modelo? | `duenos.tecnico`, `duenos.aprueba` |

Quien aprueba debería ser distinto de quien construye: es la única revisión que no se puede automatizar.

## Ejemplo lleno: pronóstico semanal

```yaml
caso:
  nombre: demanda-semanal
  tipo: pronostico
  descripcion: "Unidades que se venderán por producto y bodega en las próximas 4 semanas."
  decision: "Cuántas cajas pedir al proveedor cada lunes, por bodega."
  poblacion: "Productos activos en bodegas de venta. Sin descontinuados ni bodegas de tránsito."
  duenos:
    negocio: "Coordinación de compras"
    tecnico: "Analítica comercial"
    aprueba: "Jefatura de planeación"

datos:
  entidad: [producto, bodega]   # en minúsculas, aunque en SAS se vean en mayúsculas
  fecha: semana
  frecuencia: semanal
  objetivo: unidades
  unidad: unidades
  categoricas: [categoria, region]
  conocidas_futuro: [promocion]
  rellenar: cero            # una semana sin fila es una semana sin venta

sas:
  libreria_trabajo: TRABAJO
  librerias_lectura: [VENTAS, DWH]
  historia: 156             # tres años de semanas
  conjuntos:
    historia: {carpeta: sas/historia, tabla: BASE}

validacion:
  esquema: origen_movil
  horizonte: 4
  cortes: 8                 # con 3 casi nunca se distingue una mejora real de la suerte
  prueba: 1

metrica:
  principal: wape
  aceptable: 0.30
  alerta: 0.38
  secundarias: [sesgo, mase]

linea_base:
  metodo: media_movil
  ventana: 4
```

## Ejemplo lleno: clasificación mensual (sólo lo que cambia)

```yaml
caso:
  nombre: cancelacion-clientes
  tipo: clasificacion
  descripcion: "Clientes que cancelarán en los 3 meses siguientes."
  poblacion: "Clientes activos al cierre del mes, sin cuentas de empleados."
  decision: "A qué 500 clientes llama retención cada mes."

datos:
  entidad: [id_cliente]
  fecha: mes
  frecuencia: mensual
  objetivo: cancelo_3m       # 1 si canceló en los 3 meses siguientes
  maduracion: 3
  sensibles: [edad, sexo]    # los reportes no muestran su contenido
  excluir: [edad, sexo]      # y el modelo no las usa

sas:
  historia: 24               # meses

validacion:
  esquema: fuera_de_tiempo
  cortes: 3
  prueba: 1

metrica:
  principal: auc
  aceptable: 0.70
  alerta: 0.65
  secundarias: [lift_10, brier]

linea_base:
  metodo: columna
  columna: meses_sin_uso     # la regla de hoy: llamar a quien lleva más tiempo sin usar el servicio
```

La maduración importa: si hoy es junio y se predice «cancela en 3 meses», los clientes de abril todavía no tienen respuesta. Entrenar con ellos le enseñaría al modelo que casi nadie cancela.
