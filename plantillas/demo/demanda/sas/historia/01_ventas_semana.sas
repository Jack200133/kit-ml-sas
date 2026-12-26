/* mlsas
descripcion: Unidades netas (ventas menos devoluciones) por semana, producto y bodega
crea: VENTAS_SEMANA
llave: SEMANA, COD_PRODUCTO, COD_BODEGA
filas_minimas: 1000
fecha: SEMANA
*/
proc sql;
  create table &LIB..VENTAS_SEMANA as
  select intnx('week.2', m.FECHA, 0, 'b') as SEMANA format=date9. label='Lunes de la semana',
         m.COD_PRODUCTO,
         m.COD_BODEGA,
         sum(case when m.TIPO = 'D' then -m.UNIDADES else m.UNIDADES end) as UNIDADES,
         avg(case when m.TIPO = 'V' then m.PRECIO_UNITARIO else . end) as PRECIO
  from VENTAS.MOVIMIENTOS as m
  where m.FECHA between &DESDE and &HASTA
    and m.ESTADO = 'A'               /* los anulados siguen en la tabla */
  group by calculated SEMANA, m.COD_PRODUCTO, m.COD_BODEGA;
quit;
