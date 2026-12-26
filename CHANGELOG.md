# Cambios

Las versiones siguen [SemVer](https://semver.org/lang/es/): mientras empiece con 0, un cambio de la segunda cifra puede pedir ajustes en tu proyecto, y aquí se dice cuáles.

## 0.1.1 (26 de diciembre de 2026)

- Si tu `sascfg_personal.py` trae un `classpath` con los archivos de Java de otro saspy, la conexión ya no se queda colgada. Los del cifrado AES que tenías ahí se aprovechan.
- `mlsas diagnostico` abrevia tu carpeta personal, que en Windows lleva tu usuario. Así puedes compartir lo que dice.

## 0.1.0 (diciembre de 2026)

Primera versión.

- Comando `mlsas` con los ocho pasos: caso, repositorio, datos de SAS, entrenamiento, revisión, despliegue, monitoreo y reentrenamiento.
- Pronóstico de muchas series, regresión y clasificación, con validación en el tiempo y línea base obligatoria. Por mes, por semana o por día, con días cerrados, feriados y clientes que entran y salen.
- 11 skills y 5 subagentes para Claude Code, Codex y GitHub Copilot, de una sola fuente.
- Conexión con SAS 9.4 por IOM y por COM, y un SAS simulado para practicar. Lo hecho con datos inventados queda marcado y no pasa a producción.
- Lectura de proyectos de Enterprise Guide (`.egp`): qué hace cada tarea, qué crea y qué escribe fuera de WORK.
- Catálogo privado de tablas: escaneo, importación de Excel, CSV y Word, búsqueda y revisión de programas contra las fichas.
- Despliegue en PC, Docker, Posit Connect y GitHub Actions, con avisos por correo, Teams o Slack.

Falta probarla contra un servidor SAS real: la tabla «Qué se ha probado y qué no» del [README](README.md) dice cómo va cada parte.
