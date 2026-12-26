## Qué cambia y por qué



## Qué se probó

- [ ] `mlsas caso` sin errores
- [ ] `python -m pytest`
- [ ] Lo que **no** se probó está dicho aquí:

## Si cambia el modelo (`modelos/campeon`)

Unir este cambio pone el modelo en producción. Lo revisa alguien distinto de quien lo hizo.

- [ ] Le gana a la línea base y al modelo actual con datos que no vio al entrenar.
- [ ] El resultado tiene sentido para el negocio, no sólo en el promedio.
- [ ] Ninguna variable usa algo que todavía no se sabe al momento de predecir.
- [ ] Los grupos donde más falla son aceptables.
- [ ] `docs/ficha-modelo.md` está al día.

## Si cambia `proyecto.yaml`

- [ ] La métrica, el error aceptable y la alerta no se aflojaron para que un modelo cumpla.
