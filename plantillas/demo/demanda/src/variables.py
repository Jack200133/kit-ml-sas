"""Variables propias del proyecto. El kit ya calcula ventas recientes, promedios y temporada.

Regla de oro: cada fila usa sólo lo que ya se sabía al terminar su semana. Por eso no hay
``shift(-1)`` ni promedios de toda la serie. «mlsas entrenar» lo comprueba y se detiene si no.
"""

SERIE = ["cod_producto", "cod_bodega"]


def construir(df, contexto):
    df = df.sort_values([*SERIE, "semana"]).reset_index(drop=True)

    # Qué tan barato se vendió de verdad, comparado con la lista de precios.
    df["precio_relativo"] = df["precio"] / df["precio_lista"]

    # Cuánto movió toda la categoría en la bodega esa semana: ayuda a los productos nuevos.
    categoria = df.groupby(["semana", "cod_bodega", "categoria"])["unidades"]
    df["ventas_categoria"] = categoria.transform("sum", min_count=1)

    # Semanas desde la última promoción, hasta 12. Después de una, la gente aún tiene producto.
    posicion = df.groupby(SERIE).cumcount()
    ultima = posicion.where(df["descuento"] > 0).groupby([df[c] for c in SERIE]).ffill()
    df["semanas_sin_promocion"] = (posicion - ultima).clip(upper=12).fillna(12)

    # Venta normal: el promedio de las últimas 8 semanas, sin contar las que tuvieron promoción.
    normales = df["unidades"].where(df["descuento"] == 0)
    promedio = normales.groupby([df[c] for c in SERIE]).rolling(8, min_periods=2).mean()
    df["venta_normal"] = promedio.reset_index(level=[0, 1], drop=True)
    return df
