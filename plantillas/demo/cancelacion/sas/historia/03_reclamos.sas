/* mlsas
descripcion: Reclamos por cliente y mes
crea: RECLAMOS_MES
llave: MES, ID_CLIENTE
fecha: MES
*/
proc sql;
  create table &LIB..RECLAMOS_MES as
  select intnx('month', datepart(r.FECHA_HORA), 0, 'b') as MES format=date9.,
         r.ID_CLIENTE,
         count(*) as RECLAMOS,
         sum(case when r.MOTIVO = 'COBRO' then 1 else 0 end) as RECLAMOS_COBRO
  from VENTAS.RECLAMOS as r
  where r.FECHA_HORA >= &DESDE_DT
    and r.FECHA_HORA < &HASTA_DT       /* menor que: es el primer segundo del mes siguiente */
  group by calculated MES, r.ID_CLIENTE;
quit;
