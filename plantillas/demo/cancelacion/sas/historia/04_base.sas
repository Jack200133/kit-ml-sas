/* mlsas
descripcion: La base del modelo, con lo que se sabía al cierre de cada mes y si después canceló
crea: BASE
llave: MES, ID_CLIENTE
filas_minimas: 1000
fecha: MES
*/
proc sql;
  create table &LIB..BASE as
  select c.MES,
         c.ID_CLIENTE,
         c.PLAN,
         c.CANAL_ALTA,
         c.CUOTA,
         c.ANTIGUEDAD_MESES,
         /* Sin registro de uso queda vacío: no se sabe si no usó o si falló la carga. */
         u.HORAS,
         u.DIAS_ACTIVOS,
         u.DISPOSITIVOS,
         /* Sin reclamos sí es cero. */
         coalesce(r.RECLAMOS, 0) as RECLAMOS,
         coalesce(r.RECLAMOS_COBRO, 0) as RECLAMOS_COBRO,
         case
           when intnx('month', c.MES, &MESES_OBJETIVO) > &CORTE_INI then .  /* aún no se sabe */
           when b.MES_BAJA is missing then 0
           when b.MES_BAJA <= intnx('month', c.MES, &MESES_OBJETIVO) then 1
           else 0
         end as CANCELA
  from &LIB..CLIENTES as c
  left join &LIB..USO as u
    on c.ID_CLIENTE = u.ID_CLIENTE
   and c.MES = u.MES
  left join &LIB..RECLAMOS_MES as r
    on c.ID_CLIENTE = r.ID_CLIENTE
   and c.MES = r.MES
  left join &LIB..BAJAS as b
    on c.ID_CLIENTE = b.ID_CLIENTE;
quit;
