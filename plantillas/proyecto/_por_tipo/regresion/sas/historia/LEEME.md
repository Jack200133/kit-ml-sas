# Aquí van los programas SAS

Todavía no hay ninguno. Esta carpeta es para los programas que arman la tabla del modelo, numerados
en el orden en que corren: `01_meses.sas`, `02_clientes.sas`, `03_base.sas`. El último crea la
tabla `BASE`, que es la que se baja a Python.

Con `mlsas extraer --solo-revisar` se revisan sin conectarse a SAS; con `mlsas extraer` se corren.

## Un ejemplo completo

Son dos pasos y sólo un modelo a seguir: cambia las tablas, las columnas y los filtros por los tuyos
y guárdalos aquí como `01_meses.sas` y `02_base.sas`.

```sas
/* mlsas
descripcion: Un renglón por mes de la historia, con su primer y su último día
crea: MESES
llave: MES
*/
data &LIB..MESES;
  format MES FIN_MES date9.;
  MES = &DESDE;
  do while (MES <= &CORTE_INI);
    FIN_MES = intnx('month', MES, 0, 'e');
    output;
    MES = intnx('month', MES, 1, 'b');
  end;
run;
```

```sas
/* mlsas
descripcion: Clientes activos al cierre de cada mes, y cuánto gastaron en los 3 siguientes
crea: BASE
llave: ID_CLIENTE, MES
filas_minimas: 100
fecha: MES
avisos_permitidos: cartesiano
*/
/* El cartesiano es a propósito: cada contrato se repite en cada mes en que estuvo vigente. */
proc sql noremerge;
  create table &LIB..BASE as
  select c.ID_CLIENTE,
         m.MES,
         intck('month', c.FECHA_ALTA, m.FIN_MES, 'c') as ANTIGUEDAD_MESES,
         case
           when intnx('month', m.FIN_MES, 3, 'e') > &HASTA then .      /* todavía no se sabe */
           else coalesce(sum(f.MONTO), 0)
         end as GASTO_3M
  from &LIB..MESES as m
  inner join SERVICIO.CONTRATOS as c
    on c.FECHA_ALTA <= m.FIN_MES
   and (c.FECHA_BAJA is missing or c.FECHA_BAJA > m.FIN_MES)
  left join SERVICIO.FACTURAS as f
    on f.ID_CLIENTE = c.ID_CLIENTE
   and f.FECHA > m.FIN_MES                                  /* lo que gastó después del cierre */
   and f.FECHA <= intnx('month', m.FIN_MES, 3, 'e')
  group by c.ID_CLIENTE, m.MES, m.FIN_MES, c.FECHA_ALTA;
quit;
```

- Cada fila usa sólo lo que se sabía al cierre de **su** mes. Es lo más importante: un dato de hoy
  pegado a un mes pasado hace que el modelo parezca excelente y no sirva.
- En los meses recientes el objetivo queda **vacío**, porque todavía no se conoce. En
  `proyecto.yaml` va entonces `maduracion: 3`.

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

Las fechas ya traen sus comillas: no les agregues otras. También llega como macro lo que escribas en
`sas.parametros` de `proyecto.yaml`.

¿Los programas ya existen en Enterprise Guide? `mlsas egp RUTA.egp` los saca a `sas/referencia/`,
para usarlos de guía.
