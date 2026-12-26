"""Variables propias del proyecto: lo que ayuda a predecir y no viene listo de SAS.

Recibe la base completa (una fila por caso y período) y devuelve la misma tabla con más
columnas. No se agregan, quitan ni repiten filas. Los nombres de columnas llegan en minúsculas.

``contexto`` trae los nombres que dice proyecto.yaml: ``contexto.entidad`` (varios),
``contexto.fecha``, ``contexto.objetivo`` y ``contexto.frecuencia``.

Reglas de oro. «mlsas entrenar» las comprueba y se detiene si no se cumplen:

- Cada fila sólo puede usar lo que ya se sabía al terminar su período. Nada de ``shift(-1)``
  ni de promedios de toda la historia, porque incluyen el futuro.
- Nunca uses la columna objetivo: al predecir todavía no existe.
"""


def construir(df, contexto):
    # Ejemplo. Quita el # del comienzo y cambia los nombres por los de tu base.
    #
    # caso = df.sort_values(contexto.fecha).groupby(list(contexto.entidad))
    #
    # Uso de este mes frente a lo habitual de ese mismo cliente en los 6 meses anteriores:
    # habitual = caso["minutos"].transform(
    #     lambda s: s.shift(1).rolling(6, min_periods=3).mean()
    # )
    # df["cambio_uso"] = df["minutos"] / habitual.where(habitual > 0)
    #
    # Que falte un dato también dice algo:
    # df["sin_uso"] = df["minutos"].isna()
    return df
