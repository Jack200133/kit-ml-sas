"""Variables propias del proyecto. Comparan a cada cliente consigo mismo en los meses anteriores.

Regla de oro: cada fila usa sólo lo que ya se sabía al cerrar su mes, y nunca la columna
``cancela``. «mlsas entrenar» lo comprueba y se detiene si no se cumple.
"""


def construir(df, contexto):
    df = df.sort_values(["id_cliente", "mes"]).reset_index(drop=True)
    cliente = df["id_cliente"]

    # Uso de este mes contra su propio promedio de los 3 meses anteriores: 0.5 es la mitad.
    anteriores = df.groupby(cliente)["horas"].shift(1)
    normal = anteriores.groupby(cliente).rolling(3, min_periods=1).mean()
    df["uso_contra_lo_normal"] = df["horas"] / normal.reset_index(level=0, drop=True)

    # Reclamos acumulados en los últimos 3 meses.
    suma = df.groupby(cliente)["reclamos"].rolling(3, min_periods=1).sum()
    df["reclamos_3m"] = suma.reset_index(level=0, drop=True)

    # Si la cuota subió en alguno de los últimos 3 meses.
    subio = (df["cuota"] > df.groupby(cliente)["cuota"].shift(1)).astype(float)
    maximo = subio.groupby(cliente).rolling(3, min_periods=1).max()
    df["subio_cuota_3m"] = maximo.reset_index(level=0, drop=True)

    # Cuánto falta para cumplir otro año de contrato: es cuando muchos lo piensan otra vez.
    df["meses_para_aniversario"] = 11 - df["antiguedad_meses"] % 12

    # Lo que le cuesta cada hora de uso.
    df["cuota_por_hora"] = df["cuota"] / df["horas"].clip(lower=1)
    return df
