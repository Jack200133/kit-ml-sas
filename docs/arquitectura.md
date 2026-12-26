# Cómo está hecho

Para quien va a cambiar el kit o quiere saber en qué confía.

## Tres capas

```mermaid
flowchart TB
  A["Agente: Claude Code, Codex o Copilot"] -->|lee| S["Skills y subagentes<br/>qué hacer, qué preguntar"]
  A -->|ejecuta| M["mlsas<br/>hace el trabajo, siempre igual"]
  P["Persona"] -->|decide y aprueba| A
  P -->|también puede usarlo sola| M
  M -->|programas revisados| SAS[("SAS 9.4")]
  M <-->|lee y escribe| R["Proyecto en git<br/>proyecto.yaml · sas/ · src/ · catalogo/ · modelos/"]
```

- **`mlsas`** tiene toda la lógica que debe dar el mismo resultado dos veces: extraer, medir, comparar, publicar. Funciona sin ningún agente, y es lo único que se programa para correr solo.
- **Las skills** tienen el criterio: qué preguntar, cómo leer un resultado, cuándo detenerse. No repiten lógica; llaman a `mlsas`.
- **El proyecto** guarda el estado en archivos. Ninguna conversación es la memoria del proyecto: `mlsas estado` lo reconstruye leyendo la carpeta, y por eso se puede empezar con un agente y seguir con otro.

Las skills se escriben una vez. Los tres agentes leen el mismo formato (`SKILL.md`); los subagentes no, así que `herramientas/generar.py` los traduce desde `agentes/`.

## Una corrida

```text
corte ya cerrado → extraer → validar → predecir → publicar → monitorear → avisar
```

`mlsas correr` toma un candado, busca el último período cerrado y, si ese corte ya se hizo con el mismo modelo, termina. Por eso se programa todos los días hábiles aunque el modelo sea semanal o mensual: el día que la fuente se atrasa sale con el código 4 y al siguiente vuelve a intentar.

Si algo falla a la mitad, la salida anterior queda intacta: cada archivo se escribe aparte y se cambia de nombre al final.

| Código | Qué pasó | Quien lo programa debe |
|---|---|---|
| 0 | terminó, o no había nada que hacer | nada |
| 1 | falló un programa SAS, los datos no son válidos o hubo un error inesperado | leer `reportes/corridas/<corte>/resumen.md` |
| 2 | configuración, clave, permiso o aprobación por corregir | avisar; reintentar no sirve |
| 3 | terminó y el monitoreo pide atención | avisar |
| 4 | todavía no: la fuente no llega al corte, SAS no responde u otra corrida está en marcha | reintentar después |

## Decisiones, y por qué

**El modelo en producción vive en git.** `modelos/campeon/` y `modelos/campeon.yaml`, con su huella SHA-256. Aprobar un modelo es unir un pull request: queda quién, cuándo, con qué evidencia, y volver atrás es `git revert`. MLflow es un registro que ayuda a buscar; si se borra, no se pierde qué está en uso.

**La extracción es SQL en archivos, no código que lo arma.** `sas/<conjunto>/NN_nombre.sas` se puede abrir en Enterprise Guide y lo entiende quien sabe SAS. Los programas no usan `today()`: reciben el corte en macros (`&CORTE`, `&DESDE`, `&HASTA`), así que se puede rehacer cualquier mes pasado.

**saspy corre en un proceso aparte que se puede matar.** saspy se queda esperando para siempre en varios casos (un servidor que acepta la conexión y no contesta, Java que muere), y un hilo de Python no se puede interrumpir. El proceso hijo (`sas/trabajador.py`) recibe un pedido por renglón y tiene límite de tiempo.

**Se valida en el tiempo.** Cada candidato se entrena con lo que se sabía en una fecha y se mide después de ella, varias veces. Los últimos cortes se apartan y se miran una sola vez, al final. Mezclar las fechas al azar daría un error bonito y falso.

**La línea base es obligatoria.** Repetir la temporada pasada, un promedio móvil, la tasa promedio o la estimación que ya usan, medida en los mismos casos que el modelo. Un modelo que no le gana no es «apto», por bueno que se vea su error.

**Cambiar de modelo pide pruebas.** La diferencia se revisa entre cortes y entre mezclas de los mismos clientes o productos, y cuenta la revisión más exigente. Entre dos modelos iguales, uno siempre sale «mejor» por azar; sin esta regla se cambiaría la mitad de las veces.

**Una alerta tiene en cuenta el azar.** La medida de cambio en los datos de entrada (PSI) sube sola cuando hay pocos casos. El límite se ajusta al tamaño para que una alerta quiera decir algo.

**Una alerta no siempre pide reentrenar.** Si falló un solo período, o también cambiaron los datos de entrada, el reporte pide revisar los datos. Reentrenar con una carga a medias le enseña el error al modelo.

**Lo inventado queda marcado.** Un modelo entrenado con el SAS simulado no se puede aprobar ni correr con el de verdad, y uno de verdad no corre con datos inventados.

**Un feriado no es una venta en cero.** Si en un período no se movió nadie y lo normal son 10 casos o más, se toma como cierre o como carga que falta: se avisa, no se mide y no sirve de historia. Contado como cero, el modelo lo repetiría una semana después. Si una columna de `datos.conocidas_futuro` lo anuncia, como `FERIADO`, sí se aprende y se mide, y los que vienen se entregan en cero si en los anteriores nadie se movió. Lo mismo el día de la semana en que siempre se cierra.

**El objetivo madura.** «Va a cancelar en los próximos 2 meses» no se sabe hasta que pasan 2 meses. `datos.maduracion` lo declara, y ni el entrenamiento ni el monitoreo usan lo que todavía no se podía saber.

**El modelo guarda su código.** Junto al modelo se guarda la copia de `src/variables.py` con la que se entrenó. Cambiar ese archivo no altera lo que ya está en producción.

## Mapa del código

| Módulos de `src/mlsas/` | Qué hacen |
|---|---|
| `config`, `periodos`, `estado` | `proyecto.yaml`, semanas y meses, y en qué paso va el proyecto |
| `sas/` | la sesión (`sesion`, `conexion`, `trabajador`, `directa`, `simulador`) y la revisión de programas (`guardia`, `consejos`, `bitacora`) |
| `catalogo/` | fichas de tablas: escanear, importar, buscar, y comparar un programa con ellas |
| `extraccion`, `datos`, `variables` | de SAS a Parquet, con su manifiesto, y de ahí a las variables del modelo |
| `validacion`, `pronostico`, `tabular`, `estimadores`, `metricas`, `entrenamiento` | cortes, candidatos y medición |
| `modelo`, `campeon`, `comparacion`, `promocion`, `registro` | guardar, comparar, proponer, aprobar y anotar en MLflow |
| `prediccion`, `monitoreo`, `reentrenamiento`, `correr`, `notificar`, `candado` | la operación |
| `reportes`, `graficos`, `salida` | lo que ve la gente: un HTML sin recursos externos, texto y JSON |
| `instalador`, `gancho`, `servidor_mcp` | la relación con los agentes |
| `proyecto_nuevo`, `demo`, `despliegue`, `empaque` | lo que genera archivos |

## Lo que deja a propósito fuera

- **Afinar cientos de combinaciones.** Prueba pocos candidatos con ajustes sensatos. Con pocos cortes, buscar más encuentra suerte, no mejores modelos.
- **Aprendizaje profundo, imágenes, texto.** El kit es para tablas y series de tiempo.
- **Predicciones en línea.** Todo es por lotes: una corrida, un corte, un archivo o una tabla.
- **SAS Viya.** Está pensado para SAS 9.4. saspy también se conecta a Viya, pero aquí no se ha probado.
