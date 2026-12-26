# Usar las predicciones

## Contenido

- [Dónde quedan](#dónde-quedan)
- [Qué dice cada columna](#qué-dice-cada-columna)
- [Si piden la lista](#si-piden-la-lista)
- [Abrirlas en Excel](#abrirlas-en-excel)

## Dónde quedan

Cada corrida deja una carpeta por corte, `datos/salida/<corte>/`:

| Archivo | Qué es |
|---|---|
| `predicciones.parquet` | la salida completa, para Python o Power BI |
| `predicciones.csv` | lo mismo para Excel; sólo si `produccion.publicar_csv: true` |
| `manifiesto.json` | qué modelo las hizo, con qué corte y cuántas filas |

Con `produccion.tabla_sas` también van a esa tabla de SAS, con todos los cortes juntos: cada corrida reemplaza sólo el suyo. Quien lea la tabla tiene que filtrar por `CORTE`.

Si faltaba el CSV, pon `publicar_csv: true` y corre `mlsas predecir`: usa los datos ya extraídos, sin conectarse a SAS.

## Qué dice cada columna

| Columna | Qué dice |
|---|---|
| `corte` | último período que el modelo conocía al predecir |
| las de `datos.entidad` | el caso: cliente, o producto y bodega |
| la de `datos.fecha`, `horizonte` | en pronóstico, el período que se pronostica y a cuántos del corte está |
| `prediccion` | la cantidad; en clasificación, la probabilidad de 0 a 1 |
| `bajo`, `alto` | rango en el que cayeron 8 de cada 10 casos al evaluar; no está en clasificación |
| `decil` | en clasificación, 1 es el 10% con mayor probabilidad |
| `modelo` | la versión que las hizo |

## Si piden la lista

«Dame los 50 clientes con más riesgo» es el uso normal del modelo, y se contesta con el archivo, no en la conversación:

1. **No la muestres**, ni «sólo unas cuantas filas». Son datos de personas, y lo que imprimes queda guardado fuera de la empresa. Di la ruta del archivo, de qué corte es y por qué columna ordenar.
2. **Sin modelo aprobado no hay lista.** Lo que salió de un candidato todavía no lo revisó nadie.
3. **Trae el código del caso, no el nombre ni el teléfono.** Escribe el cruce para que la persona lo corra en su Enterprise Guide, donde el resultado queda en su equipo:

   ```sas
   proc sql outobs=50;
     select p.ID_CLIENTE, c.NOMBRE, c.TELEFONO, p.PREDICCION
     from TRABAJO.PREDICCIONES as p
     left join DWH.CLIENTES as c on c.ID_CLIENTE = p.ID_CLIENTE
     where p.CORTE = '01JAN2026'd
     order by p.PREDICCION desc;
   quit;
   ```

   Usa los nombres reales de `produccion.tabla_sas` y del catálogo. Si no se publica en SAS, el CSV se importa desde Enterprise Guide.
4. **Cuántos atender lo decide la persona.** El modelo ordena; no dice desde qué puntaje conviene llamar.

## Abrirlas en Excel

- Si todo sale en una sola columna, no lo abras con doble clic: usa Datos → De texto/CSV y elige la coma como separador.
- Con doble clic, Excel quita los ceros a la izquierda de los códigos (`00123` queda como `123`). En Datos → De texto/CSV, marca esa columna como texto.
- Cierra el archivo antes de la siguiente corrida: mientras Excel lo tiene abierto, no se puede reemplazar.
