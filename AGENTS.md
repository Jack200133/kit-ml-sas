# Trabajar en kit-ml-sas

Este repositorio es el kit, no un proyecto de modelo. Lo instala gente que sabe SAS y casi nada de Python; la mayoría en Windows.

## Mapa

| Carpeta | Qué es |
|---|---|
| `src/mlsas/` | el comando. `comandos/` sólo lee argumentos e imprime; la lógica está en los módulos |
| `plugins/kit-ml-sas/skills/` | las skills, fuente única para los tres agentes |
| `agentes/` | los subagentes. `herramientas/generar.py` escribe de aquí los de Claude, Codex y las referencias de las skills |
| `plantillas/` | lo que copian `mlsas nuevo`, `demo`, `desplegar` e `instalar` |
| `docs/` | para personas. No viaja con el paquete: las skills no deben depender de ella |

Cómo encajan las piezas y por qué: `docs/arquitectura.md`.

## Antes de dar algo por hecho

```bash
python -m pip install -e ".[dev]"
python -m pytest
ruff check src tests herramientas
python herramientas/generar.py --check
python herramientas/revisar.py
```

`MLSAS_HILOS=1` hace las pruebas más rápidas en equipos chicos. Lo que no se pudo probar (SAS real, Windows, un servidor de Posit Connect) se dice; no se da por bueno.

## Reglas

- **Español** en textos, comentarios, comandos y nombres. Trato de tú, frases cortas. Identificadores sin acentos ni ñ (`anio`, `tamano`).
- **Genérico.** Nada de empresas, servidores, librerías ni tablas reales, tampoco en pruebas o ejemplos. Los ejemplos son un distribuidor (ventas, productos, bodegas) y un servicio por suscripción.
- **Ningún comando imprime filas ni secretos.** Conteos, nombres de columnas y agregados; los grupos de menos de 11 casos se ocultan. Lo que se imprime puede llegar a un modelo de lenguaje.
- **Un error dice qué pasó y qué hacer** (`mlsas.errores`). Códigos: 0 bien, 1 error, 2 hay que corregir, 3 atención, 4 todavía no.
- **Windows primero**: `pathlib`, `encoding="utf-8"` siempre explícito, rutas con espacios y acentos, sin suponer `bash`. Lo importante se escribe en un temporal y luego `os.replace`.
- **Todo comando se puede repetir** y con `--json` imprime un solo objeto en la salida estándar; los avances van a la de errores.
- **`mlsas --help` y `mlsas gancho` son rápidos**: pandas, sklearn, saspy y mlflow se importan dentro de las funciones.
- **Quien decide es una persona.** Ningún comando ni flujo pone un modelo en uso sin su aprobación.
- Una skill: `SKILL.md` de 7,500 bytes o menos, el detalle en `references/`, y los comandos que cita existen (lo comprueba `revisar.py`).
- Los archivos generados (`plugins/kit-ml-sas/agents/`, `plugins/kit-ml-sas/codex/`, `references/agente-*.md`) no se editan a mano.
- Python 3.11 o más, líneas de hasta 100 caracteres. Un comentario explica un porqué, no narra el código.
