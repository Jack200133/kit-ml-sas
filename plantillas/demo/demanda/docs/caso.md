# Caso: cuánto venderá cada producto en cada bodega

> Proyecto de práctica con datos inventados. Sirve de ejemplo de cómo queda esta hoja una vez llena.

## La decisión

Cada lunes, Compras decide cuánto pedir y a qué bodega enviarlo. El pedido tarda dos semanas en
llegar y se vende en las dos siguientes: por eso hace falta saber las **próximas 4 semanas**.

Si el pronóstico queda corto, se pierde la venta. Si queda largo, el producto se queda en bodega.

## Qué se predice

| | |
|---|---|
| Objetivo | Unidades vendidas menos devueltas, por semana (de lunes a domingo) |
| Una fila es | Un producto en una bodega durante una semana |
| Cuándo se predice | El lunes, con las ventas hasta el domingo anterior |
| Hasta dónde | 4 semanas |

## Con qué se compara

Hoy se pide «lo mismo que se vendió esa semana del año pasado». Ésa es la línea base: si el modelo
no la supera, no vale la pena.

La medida es el **WAPE**: la suma de los errores dividida entre la venta total. Un WAPE de 0.20
significa que, por cada 100 unidades vendidas, el pronóstico se equivocó en 20. Compras acepta
hasta 0.24; desde 0.30 hay que avisar.

## Lo que hay que saber de los datos

- Los movimientos anulados siguen en la tabla: siempre se filtra `ESTADO = 'A'`.
- Una devolución viene con unidades positivas y `TIPO = 'D'`: se resta.
- Una semana sin ventas no aparece en la fuente. El paso 02 la agrega con cero.
- Las promociones se aprueban con ocho semanas de anticipación, así que se conocen a futuro.
- Cada año entra al menos un producto nuevo, sin historia del año anterior.

## Fuera de este caso

- Qué hacer cuando no había existencias: aquí se predice la venta, no la demanda perdida.
- El precio futuro: se usa el descuento planeado, no el precio exacto.
