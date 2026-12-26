# Elegir la métrica y los umbrales

## Contenido

- [Pronóstico](#pronóstico)
- [Regresión](#regresión)
- [Clasificación](#clasificación)
- [Línea base](#línea-base)
- [Umbrales](#umbrales)
- [Cuántos cortes](#cuántos-cortes)

## Pronóstico

| Métrica | Se lee así | Cuándo |
|---|---|---|
| `wape` | «de cada 100 unidades, fallamos 20» | la principal casi siempre; funciona aunque haya ceros |
| `sesgo` | positivo: pronostica de más; negativo: de menos | **siempre** junto al `wape` |
| `mae` | «fallamos 12 unidades en promedio» | todos los casos son de tamaño parecido |
| `rmse` | como `mae`, castiga más los errores grandes | un error grande es mucho peor que varios chicos |
| `mase` | menos de 1: mejor que repetir el pasado | comparar series de tamaños muy distintos |

- El modelo con menor `wape` suele pronosticar de menos, sobre todo en productos que se venden a ratos. Para comprar o reponer, eso termina en faltantes: mira el sesgo antes de celebrar.
- `mape` no se ofrece en pronóstico porque se vuelve infinito en los períodos sin venta.

## Regresión

| Métrica | Se lee así | Cuándo |
|---|---|---|
| `mae` | «fallamos 350 en promedio» | la principal si los valores son comparables |
| `wape` | error sobre el total | hay valores muy distintos y pesan más los grandes |
| `dentro_20` | «6 de cada 10 quedan a menos de 20%» | fácil de explicar al negocio |
| `r2` | parte de la variación que explica | secundaria, nunca sola |
| `mape` | error porcentual promedio | sólo si no hay valores cercanos a cero |
| `sesgo` | de más o de menos en total | siempre como secundaria |

Con valores muy desiguales (montos, ingresos), `modelo.transformacion: log1p` suele bajar el error típico y a la vez dejar los totales por debajo. El kit no lo compensa, pero muestra el sesgo: si los totales importan, mídelo sin transformación también. No admite objetivos negativos.

## Clasificación

| Métrica | Se lee así | Cuándo |
|---|---|---|
| `auc` (`gini` = 2 × `auc` − 1) | qué tan bien ordena; 0.5 es azar | se atiende primero a los de puntaje más alto |
| `ks` | separación máxima entre los dos grupos | costumbre en riesgo |
| `ap` | acierto cuando los positivos son raros | menos de 5% de positivos |
| `lift_10` | «en el 10% con mayor puntaje hay 3 veces más casos» | hay capacidad para atender sólo a algunos |
| `brier`, `logloss` | qué tan creíble es la probabilidad | el número se multiplica por un monto o un costo |

`accuracy` no se ofrece: si cancela el 3%, decir siempre «no cancela» acierta 97% y no sirve de nada.

## Línea base

Es lo que se haría sin modelo. La mejor es el método que usan hoy, si quedó guardado en alguna tabla.

| Tipo | `linea_base.metodo` | Qué hace |
|---|---|---|
| pronóstico | `ultimo` | repite el último período |
| | `media_movil` con `ventana` | promedio de los últimos períodos; difícil de vencer |
| | `estacional` con `periodo` | el mismo período del ciclo anterior (52 semanas, 12 meses) |
| regresión | `mediana`, `media` | el mismo valor para todos |
| clasificación | `tasa` | la proporción de siempre |
| todos | `columna` | la estimación o la regla que ya existe; donde venga vacía se usa el promedio |

`metrica.mejora_minima` (0.02 = 2%) es cuánto debe ganarle para que valga la pena mantener un modelo.

## Umbrales

- `aceptable`: desde aquí se puede usar. Se deduce de lo que cuesta equivocarse, no de lo que el modelo logra.
- Los porcentajes se escriben de 0 a 1 y con punto: `0.35`, no `35`, `35%` ni `0,35`. `mlsas caso` lo avisa.
- `alerta`: en producción, a partir de aquí se avisa y se piensa en reentrenar. Es igual o peor que `aceptable`; si están muy cerca habrá avisos por variaciones normales.

Una forma de llegar a la cifra con la persona:

1. «¿Cuánto falla el método de hoy?» Si no se sabe, el primer entrenamiento lo mide como línea base.
2. «¿Qué error te haría cambiar de método?» Propón un 10% a 15% menos que el actual como mínimo razonable.
3. «¿Qué error te haría dejar de usarlo?» Eso es la alerta.

Escribe las cifras y su razón en `docs/caso.md`. Si más adelante se cambian, que sea con otra conversación, no para que el modelo pase.

## Cuántos cortes

Un **corte** es un «como si estuviéramos en esa fecha»: se entrena con lo anterior y se evalúa con lo que vino después.

- `validacion.cortes`: para elegir entre candidatos. En pronóstico semanal, 8 o más si la historia alcanza; con 3 se detecta más o menos una de cada tres mejoras reales de 5%, y con 8 casi todas.
- En pronóstico mensual importa también **cuáles** meses se midieron: diciembre no se parece a octubre. `mlsas entrenar` avisa si ningún corte midió un mes como el que sigue, y a cuánto subir `validacion.cortes` para medirlo.
- `validacion.prueba`: el examen final. No se usa para decidir nada, así que dice la verdad una sola vez.
- `esquema`: `origen_movil` en pronóstico; `fuera_de_tiempo` en regresión y clasificación; `por_entidad` sólo si hay un único corte y no queda otra opción.
