# El catálogo: qué significa cada tabla SAS

Un programa puede estar bien escrito y dar un número equivocado: se usó la tabla que no era, una llave que duplica filas o faltó el filtro que «todos saben». El catálogo guarda ese conocimiento para que lo lea cualquier persona, y también el agente antes de escribir una consulta.

Cada tabla tiene una **ficha**: un archivo de texto que dice qué es una fila, qué columnas no se repiten, cómo se filtra la fecha, con qué se cruza y qué no se puede mostrar. La escriben personas. Lo que SAS ya sabe (columnas, tipos, etiquetas) se guarda aparte y se actualiza solo: escanear de nuevo nunca cambia una ficha.

## Tres formas de llenarlo

Empieza por las tablas de tu caso, casi siempre entre tres y ocho.

**1. Escanear la librería.** Necesita conexión con SAS. Lee nombres, tipos y etiquetas; no abre filas.

```text
mlsas catalogo escanear VENTAS
mlsas catalogo escanear VENTAS --tabla "FACTURAS*"     sólo algunas
mlsas catalogo escanear VENTAS --codigos               también los formatos de PROC FORMAT
```

Las tablas mensuales (`CLIENTES_202610`, `CLIENTES_202611`, `CLIENTES_202612`) se juntan en una sola ficha: `CLIENTES_{AAAAMM}`.

**2. Importar lo que ya tienes**, en Excel (.xlsx), CSV o Word (.docx). Conviene escanear antes: así el kit reconoce los nombres de tus tablas y columnas dentro del archivo.

```text
mlsas catalogo importar diccionario.xlsx               enseña qué entendió; no guarda nada
mlsas catalogo importar diccionario.xlsx --confirmar   si está bien, lo guarda
mlsas catalogo importar diccionario.xlsx --mapeo "significado=Explicación del negocio"
```

Las observaciones y comentarios también se guardan. Salen en `mlsas catalogo ver TABLA`, en «LO QUE ADVIERTE EL DICCIONARIO». Si el comando dice «Sin usar», mira esos títulos: para guardar uno, repite con `--mapeo "notas=Título de la columna"`.

Cuando salga una versión nueva del mismo archivo, repite el comando: ya sabe leerlo. Un PDF se abre con Word y se guarda como .docx.

**3. La entrevista.** Pídele al agente «ayúdame a documentar la tabla VENTAS.FACTURAS». Te hará ocho preguntas, con una propuesta para cada una, y escribirá la ficha como borrador. Sólo una persona la marca como revisada (`status: stable`). También puedes llenarla tú: `mlsas catalogo ver VENTAS.FACTURAS` termina con lo que falta.

## Usarlo

| Quiero | Comando |
|---|---|
| Saber qué tabla tiene algo | `mlsas catalogo buscar "ventas por bodega"` |
| Leer todo sobre una tabla | `mlsas catalogo ver VENTAS.FACTURAS` |
| Ver sus columnas | `mlsas catalogo columnas VENTAS.FACTURAS precio` |
| Saber qué significa un código | `mlsas catalogo codigos ESTADO` |
| Comprobar en SAS la llave y los vacíos | `mlsas catalogo perfil VENTAS.FACTURAS --corte 2026-11-30` |
| Encontrar lo que falta o se contradice | `mlsas catalogo validar` |
| Ver la lista completa por tema | `mlsas catalogo indice` |

Con el catálogo lleno, `mlsas extraer` compara cada programa con las fichas antes de enviarlo a SAS. Se detiene si usa una columna prohibida. Avisa si la tabla no tiene ficha, si falta el filtro de fecha o si un `<` incluye datos faltantes. Es una ayuda y no una cerradura: no ve los nombres que arma una macro. Lo que de verdad protege es que tu cuenta de SAS no tenga permiso sobre esas columnas.

## Dónde guardarlo

- **En el proyecto**, en la carpeta `catalogo/`. Es lo normal. Sirve si el repositorio es privado.
- **En un repositorio privado del equipo**, si varios proyectos usan las mismas tablas. Créalo con `mlsas catalogo iniciar --carpeta RUTA`, y en cada proyecto agrega la ruta en `proyecto.yaml`:

  ```yaml
  catalogo:
    carpetas: ["../catalogo-datos"]
  ```

  También puedes ponerla en la variable `MLSAS_CATALOGO`. Si hay varias carpetas se leen todas, y manda la primera: `proyecto.yaml`, la variable y al final `catalogo/`. El kit escribe siempre en la primera que exista.

## Qué se comparte y qué no

- **El catálogo es privado.** Nombra tus tablas y cuenta cómo trabaja la empresa. No lo pongas en un repositorio público ni en una copia pública de este kit.
- **El agente lo lee**, así que lo que escribas llega al modelo de lenguaje que uses. No pongas nombres, documentos, teléfonos ni cuentas, ni siquiera de ejemplo.
- **El perfil guarda agregados**, nunca filas: los grupos de menos de 11 casos se ocultan y los montos se redondean.
- **Columnas personales**: las que parecen serlo por su nombre quedan prohibidas hasta que alguien las clasifique en `sensibilidad`. La lista de nombres no reconoce abreviaturas raras: revísala.

Antes de publicar una carpeta, corre desde tu proyecto:

```text
mlsas catalogo fugas ../lo-que-voy-a-publicar
```

Busca fichas, diccionarios y los nombres de tus tablas y columnas. No revisa la historia de git: lo que se guardó y luego se borró sigue ahí.

## Más detalle

Qué va en cada campo de la ficha, con un ejemplo completo: [cómo llenar una ficha](../plugins/kit-ml-sas/skills/ml-catalogar-tablas/references/ficha.md).
