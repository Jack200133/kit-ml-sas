"""Variables propias del proyecto: lo que ayuda a predecir y el kit no puede saber solo.

Recibe la base completa (una fila por serie y período) y devuelve la misma tabla con más
columnas. No se agregan, quitan ni repiten filas. Los nombres de columnas llegan en minúsculas.

``contexto`` trae los nombres que dice proyecto.yaml: ``contexto.entidad`` (varios),
``contexto.fecha``, ``contexto.objetivo`` y ``contexto.frecuencia``.

Regla de oro: cada fila sólo puede usar lo que ya se sabía al terminar su período. Nada de
``shift(-1)`` ni de promedios de toda la historia, porque incluyen el futuro. «mlsas entrenar»
lo comprueba y se detiene si no se cumple.

El kit ya calcula ventas anteriores, promedios recientes, temporada y calendario: no los
repitas. Aporta precio, promociones, inventario, clima, aperturas...
"""


def construir(df, contexto):
    # Ejemplo. Quita el # del comienzo y cambia los nombres por los de tu base.
    #
    # serie = df.sort_values(contexto.fecha).groupby(list(contexto.entidad))
    #
    # Qué tan barato se vendió, comparado con la lista de precios:
    # df["precio_relativo"] = df["precio"] / df["precio_lista"]
    #
    # Cuánto cambió el precio frente al período anterior de esa misma serie:
    # df["cambio_precio"] = df["precio"] / serie["precio"].shift(1) - 1
    return df
