# Programar que un agente explique el reporte

Es opcional. El monitoreo ya lo hace `mlsas correr`; esto agrega una explicación en palabras.

## Contenido

- [Reglas para cualquier programa](#reglas-para-cualquier-programa)
- [La instrucción](#la-instrucción)
- [Claude Code](#claude-code)
- [Codex](#codex)
- [GitHub Copilot](#github-copilot)
- [En GitHub Actions](#en-github-actions)

## Reglas para cualquier programa

- **Sólo lectura.** Que pueda leer archivos y escribir un único resumen. Sin `mlsas promover`, `proponer` ni `reentrenar`, sin git.
- **En la misma computadora donde quedan los reportes**, o en un lugar que sí los reciba. Los agentes en la nube no llegan a un SAS de red interna, y no les hace falta: sólo leen el reporte.
- **Un rato después de la corrida.** Si `mlsas correr` está programado a las 7:00, la explicación a las 8:30.
- **Lo que lee el agente viaja al proveedor del modelo.** Los reportes traen conteos y promedios, no filas; confirma que tu empresa lo permite.

## La instrucción

```text
Usa la skill ml-monitorear. Lee el reporte más reciente de reportes/monitoreo/ y, si hubo un error,
reportes/corridas/. Escribe reportes/monitoreo/explicacion.md con: estado, causa probable, qué hacer
y la ruta del reporte. Máximo 12 líneas. No ejecutes reentrenar, proponer ni promover. Si el reporte
no es de este período, dilo y termina.
```

## Claude Code

- **Aplicación de escritorio**: crea una tarea programada (Scheduled tasks), elige la carpeta del proyecto y pega la instrucción. Corre en tu equipo, así que ve los reportes; necesita la aplicación abierta y el equipo encendido.
- **Terminal con el Programador de tareas o cron**:

  ```text
  claude -p "…la instrucción…" --permission-mode dontAsk --allowedTools "Read,Glob,Grep,Write(reportes/monitoreo/explicacion.md)" --max-turns 20
  ```

  No agregues `--bare`: apaga las protecciones del kit.
- `/loop` sólo vive mientras la sesión está abierta. Sirve para una mañana, no para cada lunes.
- Las tareas en la nube trabajan sobre una copia del repositorio: no ven `reportes/`, que no se sube.

## Codex

- Las tareas programadas están en la aplicación (escritorio o web), no en la terminal. Las locales necesitan el equipo encendido y la aplicación abierta.
- Con el Programador de tareas o cron:

  ```text
  codex exec --sandbox read-only -c 'approval_policy="never"' -o reportes/monitoreo/explicacion.md "…la instrucción…"
  ```

  `-o` guarda la respuesta final: en la instrucción pide «responde con la explicación» en vez de «escribe el archivo». Dentro de un guion, cierra la entrada con `< NUL` (Windows) o `< /dev/null`, porque si no se queda esperando.

## GitHub Copilot

- `/every` funciona sólo con la sesión abierta.
- Con el Programador de tareas o cron:

  ```text
  copilot -p "…la instrucción…" -s --no-ask-user --allow-tool=write --deny-tool=shell
  ```

  Revisa que el archivo exista al terminar: aunque se le nieguen permisos, sale con código 0.

## En GitHub Actions

Sólo si la corrida también está ahí y dejó el reporte como artefacto. Agrega al flujo un paso que use `anthropics/claude-code-action@v1`, `openai/codex-action@v1` o `copilot -p`, con permiso `contents: read` y la clave guardada en los secretos del repositorio. En la acción de Claude agrega `--permission-mode dontAsk`; sin eso, la lista de herramientas permitidas no es estricta.
