# Programas de extracción: macros y ejemplos

## Contenido

- [Encabezado](#encabezado)
- [Macros que pone el kit](#macros-que-pone-el-kit)
- [Ejemplo 1: base de un pronóstico semanal](#ejemplo-1-base-de-un-pronóstico-semanal)
- [Ejemplo 2: base mensual de clientes](#ejemplo-2-base-mensual-de-clientes)
- [Ejemplo 3: pronóstico de clientes que entran y salen](#ejemplo-3-pronóstico-de-clientes-que-entran-y-salen)
- [Ejemplo 4: pronóstico diario con feriados](#ejemplo-4-pronóstico-diario-con-feriados)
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
| `&HORIZONTE` | `3` | sólo en pronóstico, el de `validacion.horizonte`: hasta dónde traer lo que ya se sabe de los períodos que vienen |

Las que son fechas ya traen comillas. No las encierres entre comillas ni las redefinas. `mlsas extraer --solo-revisar` termina con estos valores, listos para copiar y probar un programa en Enterprise Guide.

El SAS simulado del demo sólo entiende `PROC SQL`: los ejemplos con pasos `DATA` corren en SAS de verdad.

## Ejemplo 1: base de un pronóstico semanal

`sas/historia/01_ventas.sas` es el del `SKILL.md`: unidades por semana, producto y bodega. El segundo arma todas las semanas de cada uno, con ventas o sin ellas, y las que se van a pronosticar, porque ahí irán las promociones ya planificadas:

```sas
/* mlsas
descripcion: Una fila por producto, bodega y semana, desde su primera venta hasta la última por pronosticar
crea: SEMANAS
llave: SEMANA, PRODUCTO, BODEGA
filas_minimas: 100
fecha: SEMANA
avisos_permitidos: cartesiano
*/
/* El cartesiano es a propósito: cada producto y bodega se repite en cada semana. */
data WORK.CALENDARIO;
  do i = 0 to intck('week.2', &DESDE, &CORTE_FIN) + &HORIZONTE;
    SEMANA = intnx('week.2', &DESDE, i, 'b');
    output;
  end;
  format SEMANA date9.;
  drop i;
run;

proc sql noremerge;
  create table WORK.SERIES as
  select PRODUCTO, BODEGA, min(SEMANA) as PRIMERA format=date9.
  from &LIB..VENTAS_SEMANA
  group by PRODUCTO, BODEGA;

  create table &LIB..SEMANAS as
  select c.SEMANA, s.PRODUCTO, s.BODEGA, v.UNIDADES
  from WORK.SERIES as s
  inner join WORK.CALENDARIO as c on c.SEMANA >= s.PRIMERA
  left join &LIB..VENTAS_SEMANA as v
    on v.SEMANA = c.SEMANA and v.PRODUCTO = s.PRODUCTO and v.BODEGA = s.BODEGA;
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

- El segundo programa sólo hace falta si hay columnas en `datos.conocidas_futuro` (aquí, `PROMOCION`). Trae también las semanas pasadas sin ventas: sin esas filas no se sabría si el producto estaba en promoción y aun así no se vendió.
- En las semanas sin ventas y en las que vienen, el objetivo va **vacío**, no en cero. `datos.rellenar: cero` completa las pasadas, y así una carga que no llegó no se confunde con venta cero.
- Si en una semana no vende nadie, y lo normal son 10 casos o más, se toma como cierre o carga que falta, no como cero, y se avisa. Si cierran cada año en las mismas semanas, sí se aprende, desde la segunda vez. Para no esperar, agrega una columna `CIERRE` (1 o 0) y ponla en `conocidas_futuro`.
- Si una semana sin fila significa «no sabemos», usa `rellenar: nada`. En ese caso sólo se pronostica a quien traiga su fila en el corte, aunque venga con el objetivo vacío.
- Si hay productos que se descontinúan, `datos.vigencia` los saca de la lista (ejemplo 3).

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

## Ejemplo 3: pronóstico de clientes que entran y salen

Con productos suele bastar `rellenar: cero`. Con clientes, tiendas o cuentas que un día se van, no: quien se fue hace un año seguiría en la lista. La base sigue siendo una consulta sencilla; quién sigue contando se dice en `proyecto.yaml`.

```sas
/* mlsas
descripcion: Compra de cada cliente por mes; un mes sin facturas no trae fila
crea: BASE
llave: ID_CLIENTE, MES
filas_minimas: 1000
fecha: MES
*/
proc sql noremerge;
  create table &LIB..BASE as
  select ID_CLIENTE, intnx('month', FECHA, 0, 'b') as MES format=date9., sum(MONTO) as COMPRA
  from VENTAS.FACTURAS
  where FECHA between &DESDE and &HASTA
    and ESTADO ne 'X'
  group by 1, 2;
quit;
```

```yaml
datos:
  entidad: [id_cliente]
  fecha: mes
  objetivo: compra
  rellenar: cero       # un mes sin facturas es un mes sin compra
  vigencia: 3          # se pronostica a quien compró en los últimos 3 meses, contando el del corte
```

- Cuántos meses son es del negocio: pregúntalo y escríbelo también en `caso.poblacion`.
- No agregues los meses sin compra en SAS. El kit pone el cero al medir, y así quien dejó de comprar cuenta en el error: si sólo se midiera a quienes siguieron, saldría mejor de lo que es.
- Cualquier valor distinto de cero es movimiento, también una devolución. Si no debe contar, déjala fuera en el programa.
- Quien nunca ha comprado no aparece: un pronóstico necesita historia.
- Si agregas un dato que también ocurre en meses sin compra (visitas, reclamos), esos meses sí necesitan su fila, con `COMPRA` vacía: arma la lista de clientes y meses como en el ejemplo 1 y pega ahí las dos tablas. Sin la fila se pierde el dato justo cuando más dice. No cambia a quién se pronostica: `vigencia` sólo mira la compra.

## Ejemplo 4: pronóstico diario con feriados

`sas/historia/01_ventas.sas` es como el del `SKILL.md`, pero por día: deja `VENTAS_DIA`, con `f.FECHA_FACTURA as FECHA`. El segundo arma todos los días de cada producto y bodega con la tabla del calendario, que también dice cuáles son feriados:

```sas
/* mlsas
descripcion: Una fila por producto, bodega y día, desde su primera venta hasta el último por pronosticar
crea: DIAS
llave: FECHA, PRODUCTO, BODEGA
filas_minimas: 100
fecha: FECHA
avisos_permitidos: cartesiano
*/
/* El cartesiano es a propósito: cada producto y bodega se repite en cada día. */
proc sql noremerge;
  create table &LIB..SERIES as
  select PRODUCTO, BODEGA, min(FECHA) as PRIMERA format=date9.
  from &LIB..VENTAS_DIA
  group by PRODUCTO, BODEGA;

  create table &LIB..DIAS as
  select c.FECHA, s.PRODUCTO, s.BODEGA,
         case when c.ES_FERIADO = 'S' then 1 else 0 end as FERIADO
  from &LIB..SERIES as s
  inner join DWH.CALENDARIO as c on c.FECHA >= s.PRIMERA
  where c.FECHA between &DESDE and &CORTE_FIN + &HORIZONTE;
quit;
```

El tercero abre cada promoción en sus días y pega las ventas:

```sas
/* mlsas
descripcion: Base del pronóstico diario, con feriados y descuentos planificados
crea: BASE
llave: FECHA, PRODUCTO, BODEGA
filas_minimas: 100
fecha: FECHA
avisos_permitidos: cartesiano
*/
/* El cartesiano es a propósito: cada promoción se repite en cada día, de DESDE a HASTA. */
proc sql noremerge;
  /* si dos promociones se enciman, queda el descuento mayor: una fila por producto y día */
  create table &LIB..PROMO_DIA as
  select c.FECHA, p.PRODUCTO, max(p.DESCUENTO) as DESCUENTO
  from VENTAS.PROMOCIONES as p
  inner join DWH.CALENDARIO as c on c.FECHA between p.DESDE and p.HASTA
  where c.FECHA between &DESDE and &CORTE_FIN + &HORIZONTE
  group by c.FECHA, p.PRODUCTO;

  create table &LIB..BASE as
  select d.FECHA, d.PRODUCTO, d.BODEGA, v.UNIDADES, d.FERIADO,
         coalesce(m.DESCUENTO, 0) as DESCUENTO
  from &LIB..DIAS as d
  left join &LIB..VENTAS_DIA as v
    on v.FECHA = d.FECHA and v.PRODUCTO = d.PRODUCTO and v.BODEGA = d.BODEGA
  left join &LIB..PROMO_DIA as m on m.FECHA = d.FECHA and m.PRODUCTO = d.PRODUCTO;
quit;
```

En `proyecto.yaml`:

```yaml
datos:
  entidad: [producto, bodega]
  fecha: fecha
  frecuencia: diaria
  objetivo: unidades
  rellenar: cero                           # un día sin ventas es cero, no un dato perdido
  conocidas_futuro: [feriado, descuento]
```

- **El día en que siempre se cierra** sale en cero exacto, y la corrida del día siguiente lo toma como cerrado y sigue. Necesita `rellenar: cero`; con `nada`, el modelo no sabe que ese día se cierra y le pone un número.
- **Los feriados que vienen** también salen en cero si `FERIADO` los marca y en los anteriores no vendió nadie. Hacen falta dos o más en la historia. El modelo no los confunde con el mismo día de la semana siguiente.
- **Sin esa columna,** el modelo les pone un número como a cualquier día, y la corrida de la mañana siguiente termina en «todavía no» (código 4): un feriado se ve igual que una carga que no llegó. La próxima sigue sola. Si hace falta ese mismo día: `mlsas correr --corte` con el último que sí trae datos.
- **Sin tabla de calendario,** arma los días como en el ejemplo 1, con `'day'` en vez de `'week.2'`, y pide la lista de feriados a quien la lleve.
- **Si no corre todos los días,** el horizonte cubre los días sin corrida. De lunes a viernes, la del viernes pronostica por lo menos hasta el lunes.

## Parámetros propios

Lo que cambie un resultado va en `proyecto.yaml`, no escondido en el programa:

```yaml
sas:
  parametros:
    BODEGA_TRASLADOS: "'B99'"       # con comillas simples adentro si es texto
    MINIMO_FACTURA: 1
```

En el programa: `and f.BODEGA ne &BODEGA_TRASLADOS`.
