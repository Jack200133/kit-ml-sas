/* mlsas
descripcion: Una fila por producto, bodega y semana, incluidas las semanas que se van a pronosticar
crea: SEMANAS, SERIES, MALLA
llave: SEMANA, COD_PRODUCTO, COD_BODEGA
fecha: SEMANA
avisos_permitidos: cartesiano
*/
proc sql;
  /* Las semanas que vienen salen de correr las últimas &HORIZONTE hacia adelante. */
  create table &LIB..SEMANAS as
  select SEMANA
  from &LIB..VENTAS_SEMANA
  union
  select intnx('week.2', SEMANA, &HORIZONTE) as SEMANA format=date9.
  from &LIB..VENTAS_SEMANA
  where SEMANA > intnx('week.2', &CORTE_INI, -&HORIZONTE);

  create table &LIB..SERIES as
  select COD_PRODUCTO, COD_BODEGA, min(SEMANA) as PRIMERA_SEMANA format=date9.
  from &LIB..VENTAS_SEMANA
  group by COD_PRODUCTO, COD_BODEGA;

  /* El producto cartesiano es a propósito: cada serie por cada semana. Así, una semana sin
     ventas aparece con cero en vez de faltar. */
  create table &LIB..MALLA as
  select w.SEMANA,
         s.COD_PRODUCTO,
         s.COD_BODEGA,
         /* 1 si la semana incluye el día 15 o el último del mes, que es cuando se paga. */
         case when day(w.SEMANA) between 9 and 15
                or month(w.SEMANA + 7) ne month(w.SEMANA) then 1
              else 0 end as SEMANA_DE_PAGO
  from &LIB..SERIES as s
  cross join &LIB..SEMANAS as w
  where w.SEMANA >= s.PRIMERA_SEMANA;
quit;
