/* mlsas
descripcion: La base del modelo, con ventas, precio y promociones (también las ya planeadas)
crea: BASE
llave: SEMANA, COD_PRODUCTO, COD_BODEGA
filas_minimas: 1000
fecha: SEMANA
*/
proc sql;
  create table &LIB..BASE as
  select g.SEMANA,
         g.COD_PRODUCTO,
         g.COD_BODEGA,
         p.CATEGORIA,
         /* Después del corte queda vacío: es justo lo que hay que pronosticar. */
         case when g.SEMANA <= &HASTA then coalesce(v.UNIDADES, 0) else . end as UNIDADES,
         v.PRECIO,
         p.PRECIO_LISTA,
         coalesce(d.DESCUENTO, 0) as DESCUENTO,
         g.SEMANA_DE_PAGO
  from &LIB..MALLA as g
  left join &LIB..VENTAS_SEMANA as v
    on g.SEMANA = v.SEMANA
   and g.COD_PRODUCTO = v.COD_PRODUCTO
   and g.COD_BODEGA = v.COD_BODEGA
  left join DWH.PRODUCTOS as p
    on g.COD_PRODUCTO = p.COD_PRODUCTO
  left join VENTAS.PROMOCIONES as d
    on g.COD_PRODUCTO = d.COD_PRODUCTO
   and g.SEMANA = d.SEMANA
   and d.ESTADO = 'A';               /* las promociones canceladas no cuentan */
quit;
