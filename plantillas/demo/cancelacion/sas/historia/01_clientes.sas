/* mlsas
descripcion: Clientes activos al cierre de cada mes, y en qué mes canceló cada uno
crea: BAJAS, CLIENTES
llave: MES, ID_CLIENTE
filas_minimas: 1000
fecha: MES
*/
proc sql;
  create table &LIB..BAJAS as
  select c.ID_CLIENTE,
         intnx('month', c.FECHA_CORTE, 0, 'b') as MES_BAJA format=date9.
  from DWH.CLIENTES_MES as c
  where c.FECHA_CORTE between &DESDE and &HASTA
    and c.ESTADO = 'C';

  /* Todo sale de la foto de ese mes: el plan y la cuota que tenía entonces, no los de hoy. */
  create table &LIB..CLIENTES as
  select intnx('month', c.FECHA_CORTE, 0, 'b') as MES format=date9. label='Primer día del mes',
         c.ID_CLIENTE,
         c.PLAN,
         c.CANAL_ALTA,
         c.CUOTA,
         intck('month', c.FECHA_ALTA, c.FECHA_CORTE) as ANTIGUEDAD_MESES
  from DWH.CLIENTES_MES as c
  where c.FECHA_CORTE between &DESDE and &HASTA
    and c.ESTADO = 'A';
quit;
