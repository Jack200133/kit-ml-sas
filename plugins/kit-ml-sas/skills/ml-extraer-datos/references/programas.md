# Programas de extracción: macros y ejemplos

## Contenido

- [Encabezado](#encabezado)
- [Macros que pone el kit](#macros-que-pone-el-kit)
- [Ejemplo 1: base de un pronóstico semanal](#ejemplo-1-base-de-un-pronóstico-semanal)
- [Ejemplo 2: base mensual de clientes](#ejemplo-2-base-mensual-de-clientes)
- [Parámetros propios](#parámetros-propios)

## Encabezado

Un comentario que empieza con `mlsas`, al principio del archivo:

| Campo | Qué comprueba el kit |
|---|---|
| `descripcion` | nada; aparece en el manifiesto |
| `crea` (obligatorio) | que **esta** corrida haya creado la tabla; si son varias, separadas por coma |
| `llave` | que esas columnas no se repitan |
| `filas_minimas` | que haya por lo menos tantas filas (1 si no se dice) |
| `fecha` | que la columna llegue hasta el corte |
| `avisos_permitidos` | reglas de la bitácora que este paso acepta a propósito, por ejemplo `cartesiano` |

El último paso crea `BASE` (o la tabla que diga `sas.conjuntos.<nombre>.tabla`), que es la que se baja.

## Macros que pone el kit

Con corte 2026-01, frecuencia mensual e historia de 24:

| Macro | Valor | Para |
|---|---|---|
| `&LIB` | librería de trabajo | todas las tablas que creas: `&LIB..NOMBRE` |
| `&DESDE`, `&HASTA` | `'01FEB2024'd`, `'31JAN2026'd` | `FECHA between &DESDE and &HASTA` |
| `&DESDE_DT`, `&HASTA_DT` | `'01FEB2024:00:00:00'dt`, `'01FEB2026:00:00:00'dt` | columnas con hora: `>= &DESDE_DT and < &HASTA_DT` |
| `&DESDE_AAAAMM`, `&HASTA_AAAAMM` | `202402`, `202601` | períodos numéricos; si son texto, `"&HASTA_AAAAMM"` |
| `&CORTE_INI`, `&CORTE_FIN` | `'01JAN2026'd`, `'31JAN2026'd` | primer y último día del corte |
| `&CORTE` | `202601` | nombres de tabla: `DWH.CLIENTES_&CORTE` |

Las que son fechas ya traen comillas. No las encierres entre comillas ni las redefinas. `mlsas extraer --solo-revisar` termina con estos valores, listos para copiar y probar un programa en Enterprise Guide.

El SAS simulado del demo sólo entiende `PROC SQL`: los ejemplos con pasos `DATA` corren en SAS de verdad.

## Ejemplo 1: base de un pronóstico semanal

`sas/historia/01_ventas.sas` es el del `SKILL.md`: unidades por semana, producto y bodega. El segundo agrega las semanas que se van a pronosticar, porque ahí irán las promociones ya planificadas:

```sas
/* mlsas
descripcion: Ventas conocidas y las 4 semanas por pronosticar, todavía sin ventas
crea: SEMANAS
llave: SEMANA, PRODUCTO, BODEGA
filas_minimas: 100
fecha: SEMANA
avisos_permitidos: cartesiano
*/
/* El cartesiano es a propósito: cada producto y bodega se repite en cada semana futura. */
data WORK.FUTURAS;
  do i = 1 to 4;
    SEMANA = intnx('week.2', &CORTE_FIN, i, 'b');
    output;
  end;
  format SEMANA date9.;
  drop i;
run;

proc sql noremerge;
  create table &LIB..SEMANAS as
  select SEMANA, PRODUCTO, BODEGA, UNIDADES from &LIB..VENTAS_SEMANA
  union all
  select f.SEMANA, s.PRODUCTO, s.BODEGA, . as UNIDADES
  from WORK.FUTURAS as f,
       (select distinct PRODUCTO, BODEGA from &LIB..VENTAS_SEMANA) as s;
quit;
```

El tercero junta todo:

```sas
/* mlsas
descripcion: Base del pronóstico, con categoría del producto y semanas en promoción
crea: BASE
llave: SEMANA, PRODUCTO, BODEGA
filas_minimas: 100
fecha: SEMANA
*/
proc sql noremerge;
  /* una promoción por producto y semana, para no duplicar ventas en el cruce */
  create table WORK.PROMO as
  select PRODUCTO, SEMANA, max(1) as PROMOCION
  from VENTAS.PLAN_PROMOCIONES
  where SEMANA >= &DESDE
  group by PRODUCTO, SEMANA;

  create table &LIB..BASE as
  select s.SEMANA, s.PRODUCTO, s.BODEGA, s.UNIDADES,
         p.CATEGORIA, coalesce(m.PROMOCION, 0) as PROMOCION
  from &LIB..SEMANAS as s
  left join DWH.PRODUCTOS as p on p.PRODUCTO = s.PRODUCTO      /* un renglón por producto */
  left join WORK.PROMO as m on m.PRODUCTO = s.PRODUCTO and m.SEMANA = s.SEMANA;
quit;
```

- Las semanas futuras sólo hacen falta si hay columnas en `datos.conocidas_futuro` (aquí, `PROMOCION`). Sin ellas, sobra el segundo programa.
- En esas filas el objetivo va **vacío**, no en cero: un cero diría que no se vendió nada.
- Una semana pasada sin ventas no aparece, y está bien: `datos.rellenar: cero` la completa. Si una semana sin fila significa «no sabemos», usa `rellenar: nada`.

## Ejemplo 2: base mensual de clientes

Predice si un cliente cancela en los 3 meses siguientes. Lo importante es que cada renglón use sólo lo que se sabía al cierre de **ese** mes.

```sas
/* mlsas
descripcion: Un renglón por mes de la historia, con su último día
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
descripcion: Clientes activos al cierre de cada mes
crea: POBLACION
llave: ID_CLIENTE, MES
filas_minimas: 1000
fecha: MES
avisos_permitidos: cartesiano
*/
/* Cada contrato se repite por cada mes en que estuvo vigente: aquí el cartesiano es a propósito. */
proc sql noremerge;
  create table &LIB..POBLACION as
  select c.ID_CLIENTE, m.MES, m.FIN_MES, c.PLAN,
         intck('month', c.FECHA_ALTA, m.FIN_MES, 'c') as ANTIGUEDAD_MESES
  from &LIB..MESES as m, SERVICIO.CONTRATOS as c
  where c.FECHA_ALTA <= m.FIN_MES
    and (c.FECHA_BAJA is missing or c.FECHA_BAJA > m.FIN_MES);
quit;
```

```sas
/* mlsas
descripcion: Uso de los 3 meses anteriores y si canceló en los 3 siguientes
crea: BASE
llave: ID_CLIENTE, MES
filas_minimas: 1000
fecha: MES
*/
proc sql noremerge;
  create table WORK.USO as
  select p.ID_CLIENTE, p.MES, sum(u.MINUTOS) as MINUTOS_3M, count(u.FECHA) as DIAS_CON_USO_3M
  from &LIB..POBLACION as p
  left join SERVICIO.USO_DIARIO as u
    on u.ID_CLIENTE = p.ID_CLIENTE
   and u.FECHA > intnx('month', p.FIN_MES, -3, 'e')      /* después del cierre de hace 3 meses */
   and u.FECHA <= p.FIN_MES                              /* nunca después del cierre */
  group by p.ID_CLIENTE, p.MES;

  create table &LIB..BASE as
  select p.ID_CLIENTE, p.MES, p.PLAN, p.ANTIGUEDAD_MESES, u.MINUTOS_3M, u.DIAS_CON_USO_3M,
         case
           when intnx('month', p.FIN_MES, 3, 'e') > &HASTA then .     /* todavía no se sabe */
           when c.FECHA_BAJA is missing then 0
           when c.FECHA_BAJA <= intnx('month', p.FIN_MES, 3, 'e') then 1
           else 0
         end as CANCELO_3M
  from &LIB..POBLACION as p
  left join WORK.USO as u on u.ID_CLIENTE = p.ID_CLIENTE and u.MES = p.MES
  left join SERVICIO.CONTRATOS as c on c.ID_CLIENTE = p.ID_CLIENTE;
quit;
```

- El objetivo queda vacío en los meses recientes, y `datos.maduracion: 3` le dice al kit que no entrene con ellos.
- Si un cliente puede tener varios contratos, la llave se repite y el paso se detiene: hay que decidir antes cuál cuenta.
- `PLAN` sale del contrato como está hoy. Si el cliente pudo cambiar de plan, ese dato no es el que tenía entonces: busca la tabla histórica o déjalo fuera.

## Parámetros propios

Lo que cambie un resultado va en `proyecto.yaml`, no escondido en el programa:

```yaml
sas:
  parametros:
    BODEGA_TRASLADOS: "'B99'"       # con comillas simples adentro si es texto
    MINIMO_FACTURA: 1
```

En el programa: `and f.BODEGA ne &BODEGA_TRASLADOS`.
