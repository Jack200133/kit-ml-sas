/* mlsas
descripcion: Horas y días de uso por cliente y mes, sumando sus dispositivos
crea: USO
llave: MES, ID_CLIENTE
filas_minimas: 1000
fecha: MES
*/
proc sql;
  create table &LIB..USO as
  select input(put(u.PERIODO * 100 + 1, 8.), yymmdd8.) as MES format=date9.,
         u.ID_CLIENTE,
         sum(u.HORAS) as HORAS,
         max(u.DIAS_ACTIVOS) as DIAS_ACTIVOS,
         count(*) as DISPOSITIVOS
  from DWH.USO_MES as u
  where u.PERIODO between &DESDE_AAAAMM and &HASTA_AAAAMM
  group by calculated MES, u.ID_CLIENTE;
quit;
