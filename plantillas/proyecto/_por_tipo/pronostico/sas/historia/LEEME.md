# Aquí van los programas SAS

Todavía no hay ninguno. Esta carpeta es para los programas que arman la tabla del modelo, numerados
en el orden en que corren: `01_ventas.sas`, `02_precios.sas`, `03_base.sas`. El último crea la
tabla `BASE`, que es la que se baja a Python.

Con `mlsas extraer --solo-revisar` se revisan sin conectarse a SAS; con `mlsas extraer` se corren.

## Un ejemplo completo

Es sólo un modelo a seguir: cambia las tablas, las columnas y los filtros por los tuyos y guárdalo
aquí como `01_base.sas`.

```sas
/* mlsas
descripcion: Unidades vendidas por semana, producto y bodega
crea: BASE
llave: SEMANA, PRODUCTO, BODEGA
filas_minimas: 100
fecha: SEMANA
*/
proc sql noremerge;
  create table &LIB..BASE as
  select intnx('week.2', f.FECHA_FACTURA, 0, 'b') as SEMANA format=date9.,
         f.PRODUCTO,
         f.BODEGA,
         sum(f.CANTIDAD) as UNIDADES
  from VENTAS.FACTURAS as f
  where f.FECHA_FACTURA between &DESDE and &HASTA
    and f.ESTADO ne 'X'
  group by 1, 2, 3;
quit;
```

- La base lleva una fila por serie y período. Las ventas anteriores y los promedios los calcula el
  kit: no hacen falta aquí.
- Si hay algo que ya se sabe del futuro, como las promociones, la base trae también las filas de los
  períodos por pronosticar, con el objetivo **vacío** (no en cero).

## El comentario del comienzo

Es obligatorio. El kit lo lee y comprueba lo que promete antes de seguir con el paso siguiente.

| Campo | Qué comprueba |
|---|---|
| `descripcion` | nada; sirve para entender el paso |
| `crea` (obligatorio) | que este programa haya creado esa tabla |
| `llave` | que esas columnas no se repitan |
| `filas_minimas` | que haya por lo menos tantas filas |
| `fecha` | que los datos lleguen hasta el corte |

## Lo que el kit define por ti

Así el mismo programa sirve para cualquier fecha. Por eso no se usa `today()` ni se escriben fechas
fijas.

| Escribe | Para |
|---|---|
| `&LIB..NOMBRE` | cada tabla que creas; en otras librerías sólo se puede leer |
| `between &DESDE and &HASTA` | una columna de fecha, con toda la historia que se pide |
| `>= &DESDE_DT and < &HASTA_DT` | una columna de fecha con hora |
| `&DESDE_AAAAMM`, `&HASTA_AAAAMM` | períodos guardados como número, por ejemplo 202601 |
| `&CORTE_INI`, `&CORTE_FIN` | primer y último día del período que se está corriendo |
| `&CORTE` | nombres de tabla que llevan la fecha |
| `&HORIZONTE` | cuántos períodos se pronostican, para traer también lo que ya se sabe de ellos |

Las fechas ya traen sus comillas: no les agregues otras. También llega como macro lo que escribas en
`sas.parametros` de `proyecto.yaml`.

¿Los programas ya existen en Enterprise Guide? `mlsas egp RUTA.egp` los saca a `sas/referencia/`,
para usarlos de guía.
