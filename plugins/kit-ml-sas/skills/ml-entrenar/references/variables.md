# Variables en `src/variables.py`

## Contenido

- [Cómo funciona](#cómo-funciona)
- [La regla](#la-regla)
- [Qué ya hace el kit](#qué-ya-hace-el-kit)
- [Recetas](#recetas)
- [Qué no hacer](#qué-no-hacer)
- [Cuando el kit marca fuga](#cuando-el-kit-marca-fuga)

## Cómo funciona

```python
def construir(df, contexto):
    df["precio_relativo"] = df["precio"] / df["precio_lista"]
    return df
```

- Recibe la base completa y devuelve la misma tabla con más columnas. No puede agregar, quitar ni repetir filas, ni cambiar el objetivo: eso se corrige en SAS.
- `contexto` trae `entidad` (tupla), `fecha`, `objetivo` y `frecuencia`, para no escribir nombres fijos.
- Las columnas van en minúsculas y `datos.fecha` ya es una fecha al inicio del período.
- El modelo guarda una copia de este archivo. Editarlo después no cambia un modelo aprobado; hay que entrenar otra vez.

## La regla

Cada fila sólo puede usar lo que se sabía **en su propio período o antes**. En pandas:

```python
df = df.sort_values([*contexto.entidad, contexto.fecha])
grupo = df.groupby(list(contexto.entidad), observed=True)
```

- `grupo["x"].shift(1)` toma el período anterior de ese mismo caso.
- `grupo["x"].transform(lambda s: s.shift(1).rolling(3, min_periods=1).mean())` promedia los tres anteriores.
- `df["x"].mean()` usa toda la historia, también el futuro. No.

## Qué ya hace el kit

En **pronóstico** calcula, para cada serie: rezagos, promedios de corto, mediano y largo plazo, el mismo período del año anterior, variabilidad, proporción de ceros, antigüedad y calendario. No los repitas. Aporta lo que el kit no puede saber: precio, promoción, inventario agotado, clima, apertura de tiendas.

Lo que se conoce de antemano para las fechas futuras va en `datos.conocidas_futuro`, con sus filas en la base hasta el último período que se pronostica, y también las pasadas en que no se vendió. Lo demás se usa sólo hasta el corte.

En **regresión y clasificación** usa las columnas tal como llegan. Las variables son tuyas.

## Recetas

**Cambio contra su propia costumbre.** Suele decir más que el valor:

```python
habitual = grupo["minutos_3m"].transform(lambda s: s.shift(1).rolling(6, min_periods=3).mean())
df["cambio_uso"] = df["minutos_3m"] / habitual.where(habitual > 0)
```

**Proporciones** en vez de montos, cuando el tamaño del cliente domina todo:

```python
df["parte_en_promocion"] = df["compras_promocion"] / df["compras"].where(df["compras"] > 0)
```

**Tiempo desde algo.** La columna de origen debe venir ya calculada al corte desde SAS:

```python
df["meses_desde_reclamo"] = (df[contexto.fecha] - df["fecha_ultimo_reclamo"]).dt.days / 30.4
```

**Faltante con significado:**

```python
df["sin_datos_de_uso"] = df["minutos_3m"].isna()
```

**Contra su grupo, en el mismo período** (compara casos entre sí sin mirar el futuro):

```python
tipico = df.groupby([contexto.fecha, "categoria"], observed=True)["precio"].transform("median")
df["precio_vs_categoria"] = df["precio"] / tipico
```

## Qué no hacer

- Usar el objetivo del mismo período, ni algo que salga de él. En regresión y clasificación esa columna no existe al predecir.
- Codificar una categoría con el promedio del objetivo de toda la base. Es la fuga más común; el kit ya sabe tratar categorías.
- Rellenar faltantes con el promedio de toda la tabla. Déjalos vacíos: los candidatos los manejan.
- Meter identificadores (número de cliente) como variable. El modelo los memoriza.
- `merge` sin `validate="m:1"`.
- Leer archivos o bases dentro de `construir`: en producción no estarán. Tráelos por SAS.

## Cuando el kit marca fuga

`mlsas entrenar` recalcula tus variables borrando el futuro. Si una cambia, se detiene:

- «cambia cuando se borran los períodos posteriores»: falta un `shift`, o hay un promedio de toda la historia.
- «se calcula a partir del objetivo»: quítala.
- «está en conocidas_futuro, pero se calcula con datos que aún no existen»: sácala de esa lista.
- «ella sola tiene AUC 0.98» o «correlación 0.98» (aviso): averigua en qué momento se escribe ese dato en el sistema. Si es después de lo que quieres predecir, va en `datos.excluir`.

Estas pruebas no ven la fuga que ya viene de SAS: un maestro de clientes de hoy pegado a ventas del año pasado pasa sin aviso.
