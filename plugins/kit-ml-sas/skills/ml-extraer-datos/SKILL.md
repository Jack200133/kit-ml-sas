---
name: ml-extraer-datos
description: "Escribe, revisa y corre los programas SAS que arman la base de un modelo, y la baja a Python validada. Úsala cuando haya que escribir SQL o pasos DATA para entrenar o predecir, traer programas de Enterprise Guide, extraer un corte nuevo, o cuando una extracción falle, traiga filas duplicadas o faltantes, o no cuadre con los números del negocio."
license: MIT
compatibility: "Necesita el comando mlsas (kit-ml-sas) y conexión con SAS; revisar programas no necesita conexión."
metadata:
  paso: "3"
---

# Extraer los datos

Al terminar existe `datos/crudo/<conjunto>/<corte>/base.parquet`, con una fila por caso y período, la llave comprobada y un total que coincide con uno que la persona ya conoce.

## 1. Dibuja la base antes de escribir SQL

Escribe en una lista: qué es una fila, sus columnas, de qué tabla sale cada una y **en qué momento se sabe**. Confírmala con la persona. Una columna que se conoce después del corte es el error más caro de todos: el modelo parece excelente y en la vida real no funciona.

- Consulta el catálogo por cada tabla: `mlsas catalogo ver VENTAS.FACTURAS`. Usa su corte, sus filtros y su forma de cruzar. Si dice que no tiene clave, agrúpala antes de unirla. Si una columna «PUEDE TRAER INFORMACIÓN DEL FUTURO», pregunta cuándo se conoce antes de usarla. Si no tiene ficha, pasa primero por `ml-catalogar-tablas`.
- La base lleva `datos.entidad` + `datos.fecha` + `datos.objetivo` y las columnas que ayuden a explicar. Los rezagos y promedios del propio objetivo los calcula el kit en pronóstico: no los hagas en SAS.

## 2. Escribe un programa por paso

En `sas/<conjunto>/`, con número: `01_ventas.sas`, `02_precios.sas`, `03_base.sas`. Cada uno crea una tabla y dice qué promete:

```sas
/* mlsas
descripcion: Unidades vendidas por semana, producto y bodega
crea: VENTAS_SEMANA
llave: SEMANA, PRODUCTO, BODEGA
filas_minimas: 100
fecha: SEMANA
*/
proc sql noremerge;
  create table &LIB..VENTAS_SEMANA as
  select intnx('week.2', f.FECHA_FACTURA, 0, 'b') as SEMANA format=date9.,
         f.PRODUCTO, f.BODEGA, sum(f.CANTIDAD) as UNIDADES
  from VENTAS.FACTURAS_DET as f
  where f.FECHA_FACTURA between &DESDE and &HASTA
    and f.ESTADO ne 'X'
  group by 1, 2, 3;
quit;
```

El kit pone las fechas (`&DESDE`, `&HASTA`, `&CORTE_FIN`…), la librería (`&LIB`) y, en un pronóstico, cuántos períodos vienen (`&HORIZONTE`); así el mismo corte se puede repetir dentro de un año. Lista completa y cuatro bases enteras de ejemplo: [references/programas.md](references/programas.md).

Antes de escribir cruces, promedios o fechas, lee [references/sql-seguro.md](references/sql-seguro.md): son los errores que SAS **no** marca como error. Si la persona ya tiene el proceso en Enterprise Guide, sigue [references/desde-eg.md](references/desde-eg.md).

## 3. Revisa sin tocar SAS

```text
mlsas extraer --solo-revisar
```

Comprueba sin conectarse que sólo se escriba en la librería de trabajo, que no haya fechas del sistema ni claves, y avisa de errores comunes. Corrige la causa. Sólo si algo es a propósito, explícalo en el programa: `/* mlsas-permitir: having_max los empates son válidos aquí */`.

## 4. Corre

```text
mlsas extraer --corte 2026-01
```

- La primera vez pregunta cuánto suele tardar algo parecido y a qué hora conviene. Si es pesado, prueba con poca historia (`sas.historia` bajo) y luego súbela.
- Si un paso falla, no se usa nada de él. Corrige y retoma con `--desde 2`.
- El mensaje dice qué regla se rompió (llave repetida, `remezcla`, `cartesiano`, la fuente no llega al corte). Arregla el programa; no quites la comprobación.
- Código 4: la fuente todavía no tiene ese corte. Se espera; no se rellena.

## 5. Comprueba que los números sean verdad

```text
mlsas datos validar
mlsas datos perfil
```

1. **Cuadra un total.** Pide a la persona una cifra de un reporte en el que confía («¿cuántas unidades se vendieron en enero?») y compárala con los totales por período que muestra `mlsas datos perfil`. Si no coincide, explica la diferencia antes de seguir. Es la prueba que más errores encuentra, y ninguna herramienta la hace sola.
2. Mira en el perfil: períodos con pocas filas, columnas vacías o constantes, casos que aparecen y desaparecen.
3. No imprimas filas para «ver cómo quedó». Con conteos y promedios alcanza, y las filas pueden tener datos de personas.

## 6. Los datos para predecir

En pronóstico se usa el mismo conjunto. En regresión y clasificación, si lo que se predice es otra población (los clientes de hoy, que aún no tienen resultado), define un segundo conjunto con `con_objetivo: false` y **las mismas columnas calculadas igual**: comparte los programas en vez de copiarlos a mano.

## Cierra

Anota en `docs/decisiones.md` qué filtros se aplicaron y con qué total cuadró. Agrega al catálogo las trampas que encontraste. Sigue con `ml-entrenar`.

## Delegar

Buscar tablas y probar programas trae mucho texto de bitácoras. Si tu programa permite subagentes, delega en `ml-datos-sas` (o `kit-ml-sas:ml-datos-sas`); si sólo hay subagentes genéricos, dale las instrucciones de [references/agente-ml-datos-sas.md](references/agente-ml-datos-sas.md); si no hay, hazlo tú. Pásale el dibujo de la base ya confirmado: el subagente no puede preguntarle a la persona.
