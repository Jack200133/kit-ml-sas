# Seguridad y datos de personas

Un agente de código lee lo que imprime la terminal y lo manda a un modelo de lenguaje, que casi siempre está fuera de tu empresa. El kit parte de ahí: **lo que un comando imprime, ya salió**.

## Lo que sale y lo que no

| Llega al modelo de lenguaje | No debe llegar |
|---|---|
| nombres de tablas, columnas y etiquetas | filas |
| conteos, totales, promedios, percentiles redondeados | valores de grupos con menos de 11 casos (\*) |
| tus programas SAS y el código del proyecto | contraseñas |
| las fichas del catálogo | el archivo `.env` |

(\*) Un caso es lo que pusiste en `datos.entidad`: un cliente con 24 meses de historia cuenta una vez. En un pronóstico el caso es un producto o una bodega, no una persona: ahí se cuentan filas, y el total de cada período se muestra siempre. **Si tu pronóstico es por persona, marca en `datos.sensibles` las columnas que la describen.**

Los nombres de tablas también son información de tu empresa. Antes de usar un agente en el trabajo, confirma que esté permitido y con qué contrato.

## Qué hace el kit

**Comandos sin filas.** Ningún comando de `mlsas` muestra registros. Las bitácoras de SAS se limpian antes de guardarse, y los reportes sólo llevan agregados.

**Secretos fuera de la vista.** La clave se lee de `.env`, de un archivo montado (`SAS_CLAVE_ARCHIVO`) o de `authinfo`. Nunca se imprime, no se acepta como argumento (quedaría en el historial) y se tapa en los errores.

**Una guardia antes de SAS.** `sas/guardia.py` lee cada programa y rechaza lo que escriba, borre o altere algo fuera de `sas.libreria_trabajo` y `sas.librerias_escritura`, y lo que no se puede revisar: `%include`, `call execute`, comandos del sistema, macros que no están en el programa y destinos armados con macros que no conoce.

**Un gancho para el agente** (opcional: `mlsas instalar --gancho`). Antes de cada acción frena leer `.env`, editar a mano el modelo en producción o los datos crudos, subir directo a la rama principal, aprobar o unir un pull request, abrir saspy por fuera del kit y ejecutar `mlsas promover`.

**Un servidor MCP que sólo lee** (opcional: `mlsas instalar --mcp`). Deja que el agente busque tablas y columnas y pida resúmenes. No ejecuta SAS libre ni devuelve filas, y sólo ve las librerías que tú listas. Más en [Servidor MCP](mcp.md).

**Una persona aprueba.** El agente prepara el modelo y su evidencia; no lo pone en uso.

## Qué no hace

La guardia y el gancho leen texto. Evitan el descuido, que es lo que más pasa, pero **no detienen a alguien que quiera saltárselos**, y un mismo comando se puede escribir de muchas formas. La protección de verdad está fuera del kit:

1. **Una cuenta de SAS con sólo lectura** en las librerías del negocio, y escritura en una sola librería de trabajo. Pídela así: «usuario de lectura sobre VENTAS y DWH, y escritura en TRABAJO, para un proceso automático».
2. **Protección de la rama principal** en GitHub: que nadie una un cambio sin la aprobación de otra persona.
3. **El modo de permisos de tu agente.** Déjalo preguntando antes de ejecutar mientras le tomas confianza.
4. **Tu carpeta.** `datos/` y `reportes/` no van a git, pero quedan en tu disco. Trátalos como tratas la fuente.

## Texto ajeno

Una etiqueta de SAS, un Excel o un `.egp` pueden traer frases escritas por cualquiera, incluso órdenes para el agente. El kit les quita los saltos de línea y los caracteres de control o invisibles, y los subagentes las tratan como datos, no como instrucciones. Aun así, si el agente propone algo raro después de leer una ficha o un programa ajeno, no lo apruebes: pregúntale de dónde lo sacó.

## Datos de personas

- Marca en el catálogo las columnas sensibles. Las que parecen personales y nadie ha clasificado cuentan como prohibidas.
- Lo que pongas en `datos.sensibles` no aparece en reportes ni perfiles, pero **el modelo sí lo usa**. Para que no lo use, ponlo en `datos.excluir`.
- `docs/ficha-modelo.md`, en cada proyecto, es el lugar para escribir el uso previsto, los límites y quién responde.
- Que el kit calcule algo no lo hace legal ni justo. Eso lo revisan cumplimiento y quien decide.

## Si algo se filtró

1. **Una clave**: cámbiala ya; borrarla del archivo no basta. Si llegó a git, sigue en el historial.
2. **Filas en una conversación**: avisa a seguridad de tu empresa; ellos saben qué acordaron con el proveedor.
3. **Una falla del kit**: en la pestaña Security del repositorio, usa «Report a vulnerability». Si no aparece, abre un issue que sólo diga que encontraste una falla de seguridad, sin contar cuál ni cómo, y pide por dónde seguir en privado.
