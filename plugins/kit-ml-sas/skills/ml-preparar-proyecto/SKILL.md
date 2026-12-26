---
name: ml-preparar-proyecto
description: "Instala el kit mlsas y crea el repositorio de un proyecto de modelo: carpetas, proyecto.yaml, reglas en AGENTS.md, .env, git, GitHub y las skills para Claude Code, Codex o Copilot. Úsala cuando falte el comando mlsas, al empezar un proyecto, al sumar a otra persona u otra computadora, al llevar un trabajo que hoy vive en Enterprise Guide a un repositorio, o cuando pregunten cómo organizar o proteger el repo."
license: MIT
compatibility: "Necesita Python 3.11 o más y git. Para instalar, acceso a un índice de paquetes de Python."
metadata:
  paso: "2"
---

# Repositorio y reglas del proyecto

Al terminar hay una carpeta con git, reglas que cualquier agente lee al entrar, las claves fuera del repositorio y una forma clara de aprobar cambios.

## 1. Comprueba qué hay

```text
mlsas --version
git --version
```

Si falta `mlsas`, sigue [references/instalar.md](references/instalar.md): Windows sin permisos de administrador, red con proxy, versiones de Python. No instales nada con privilegios de administrador sin preguntar.

## 2. Crea el proyecto

```text
mlsas nuevo mi-proyecto --tipo pronostico
```

- `--tipo`: `pronostico`, `regresion` o `clasificacion`. Si todavía no está claro, pasa antes por `ml-definir-caso`.
- `--frecuencia`: `diaria`, `semanal` o `mensual`. Si no la dices, un pronóstico nace semanal y los demás, mensuales.
- Sobre un repositorio que ya existe: entra a la carpeta y usa `mlsas nuevo . --tipo ...`. No reemplaza archivos; al final dice cuáles dejó como estaban. Con código 3 hay algo que arreglar, por ejemplo un `.gitignore` que dejaría subir claves: haz lo que dice cada `[AVISO]` y repite el comando.
- Inicia git en la rama `main`, sin hacer commits, y copia las skills y los subagentes para Claude Code, Codex y Copilot. Con `--arneses claude` (o los que use el equipo) copia sólo esos.
- Con `--simular` sólo muestra lo que haría.

Las skills se versionan en git para que todo el equipo tenga las mismas. Para sumar otro agente o ponerlas al día después, `mlsas instalar` (con `--simular` sólo muestra qué haría).

## 3. Claves fuera del repositorio

1. Copia `.env.example` como `.env`.
2. Pide a la persona que escriba ahí su usuario y su clave **en su editor**, y que te avise al terminar. No los pidas en el chat ni abras `.env`: lo que lees queda en la conversación.
3. Comprueba que git lo ignora: `git check-ignore .env` debe responder `.env`.

En Windows es mejor guardar la clave en el archivo `_authinfo` del usuario que en `.env`; lo explica `ml-conectar-sas`.

## 4. Primer guardado y GitHub

1. Revisa `git status`. No deben aparecer `.env`, `datos/`, `reportes/` ni archivos `.egp`: un `.egp` guarda usuarios, servidores y a veces claves codificadas.
2. Haz el primer commit.
3. El repositorio remoto debe ser **privado**: `catalogo/` describe tablas internas. Crearlo y subirlo publica contenido, así que pregunta antes a la persona dónde y con qué nombre.
4. Protege la rama principal, porque unir un pull request es lo que pone un modelo en uso. Los pasos, lo que cambia según el plan de GitHub y cómo proponer después un cambio en un programa, también sin GitHub: [references/github.md](references/github.md).

## 5. Reglas propias del equipo

`AGENTS.md` ya trae las reglas de datos y de aprobación. Agrega sólo lo que alguien de fuera no podría adivinar: el calendario de cierres, cómo llaman a las cosas, qué no se toca. Mantenlo corto; un archivo largo se lee menos. Lo de las tablas va en `catalogo/`, no aquí.

`CLAUDE.md` tiene una sola línea, `@AGENTS.md`, para que las reglas vivan en un solo lugar.

## 6. Comprueba

`mlsas estado` debe mostrar el paso 2 como hecho. Sigue con `ml-definir-caso` si `mlsas caso` marca pendientes, o con `ml-conectar-sas`.

## Si el trabajo ya vive en Enterprise Guide

No muevas el `.egp` al repositorio. Déjalo donde está y saca sus programas con `mlsas egp RUTA.egp`, que los escribe en `sas/referencia/` y tapa los usuarios, servidores y claves que reconoce. Antes de subirlos a git, pide a la persona que los abra y busque alguna clave que haya quedado. Sirven de guía para escribir los programas nuevos con `ml-extraer-datos`.
