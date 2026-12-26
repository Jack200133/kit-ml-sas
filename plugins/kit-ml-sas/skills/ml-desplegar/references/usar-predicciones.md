# Usar las predicciones

## Contenido

- [Dónde quedan](#dónde-quedan)
- [Qué dice cada columna](#qué-dice-cada-columna)
- [Si piden la lista](#si-piden-la-lista)
- [Que la lista llegue cada mes](#que-la-lista-llegue-cada-mes)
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
2. **Sin modelo aprobado no hay lista.** Lo que salió de un candidato todavía no lo revisó nadie. Y si `mlsas estado` dice «Datos inventados», esos clientes no existen: es lo primero que hay que decir.
3. **Trae el código del caso, no el nombre ni el teléfono.** Escribe el cruce para que la persona lo corra en su Enterprise Guide, donde el resultado queda en su equipo:

   ```sas
   /* Los 50 con mayor predicción del último corte. La corre una persona en Enterprise Guide. */
   proc sql outobs=50;
     create table WORK.ELEGIDOS as
     select ID_CLIENTE, PREDICCION, CORTE
     from TRABAJO.PREDICCIONES
     where CORTE = (select max(CORTE) from TRABAJO.PREDICCIONES)
     order by PREDICCION desc, ID_CLIENTE;
   quit;

   proc sql;
     create table WORK.LISTA as
     select e.ID_CLIENTE, c.NOMBRE, c.TELEFONO, e.PREDICCION, e.CORTE
     from WORK.ELEGIDOS as e
     left join (select ID_CLIENTE, max(NOMBRE) as NOMBRE, max(TELEFONO) as TELEFONO
                from DWH.CLIENTES
                group by ID_CLIENTE) as c      /* una fila por cliente, aunque haya varias */
       on c.ID_CLIENTE = e.ID_CLIENTE
     order by e.PREDICCION desc, e.ID_CLIENTE;
   quit;
   ```

   Usa los nombres reales de `produccion.tabla_sas` y del catálogo. Primero elige y después cruza: al revés, un cliente repetido en el maestro le quita el lugar a otro. La bitácora avisa «terminated early due to OUTOBS»: es lo esperado. Si no se publica en SAS, el CSV se importa desde Enterprise Guide.
4. **Cuántos atender lo decide la persona.** El modelo ordena; no dice desde qué puntaje conviene llamar.

**Si preguntan a quiénes les va a bajar,** en un pronóstico no alcanza con ordenar por `PREDICCION`: compárala con el promedio de cada caso en sus últimos meses cerrados, contando los que tuvo en cero. Pregunta si ordenan por la diferencia en dinero o en porcentaje: con la primera salen los grandes que bajan un poco; con la segunda, los chicos que casi desaparecen.

## Que la lista llegue cada mes

La corrida programada deja las predicciones; el cruce con nombres lo programa la persona en su Enterprise Guide, con su cuenta:

1. Con `produccion.tabla_sas`, el programa de arriba siempre toma el último corte. Guárdalo en `sas/entrega/`, para que quede en git. No es de ningún conjunto: `mlsas extraer` no lo corre, y las reglas de `mlsas sas revisar` no son para él.
2. La persona lo pone en un proyecto de Enterprise Guide guardado en su equipo. En la tabla del resultado, clic derecho → Compartir → Exportar como paso del proyecto («Share → Export as a step in project»): así el Excel se rehace en cada corrida y queda en su equipo. Un `PROC EXPORT` lo escribiría en el servidor de SAS.
3. Ese proyecto se programa ahí mismo, con «Schedule project», que usa el Programador de tareas de Windows. Tiene que ser después de `mlsas correr`, con el equipo encendido y el proyecto cerrado.
4. El archivo va a una carpeta que sólo abra quien lo necesita, no a un correo: trae nombres y teléfonos.

Quien la recibe mira la columna `CORTE` antes de usarla: si la corrida de ese mes falló, la lista sale igual, con el mes anterior.

## Abrirlas en Excel

- Si todo sale en una sola columna, no lo abras con doble clic: usa Datos → De texto/CSV y elige la coma como separador.
- Con doble clic, Excel quita los ceros a la izquierda de los códigos (`00123` queda como `123`). En Datos → De texto/CSV, marca esa columna como texto.
- Cierra el archivo antes de la siguiente corrida: mientras Excel lo tiene abierto, no se puede reemplazar.
