# Contribuir

Gracias por querer mejorar el kit. Lo que más ayuda hoy es **probarlo contra un SAS de verdad** y contar qué pasó.

## Contar un problema

Abre un issue con:

1. lo que hiciste (el comando completo);
2. lo que esperabas y lo que salió;
3. `mlsas --version`, tu sistema operativo y, si es de conexión, la salida de `mlsas diagnostico`.

Antes de pegar algo, bórrale nombres de servidores, usuarios, librerías, tablas y personas. Si encontraste una forma de que el kit muestre datos o claves, no la cuentes en un issue público: usa «Report a vulnerability» en la pestaña Security del repositorio. Si no aparece, abre un issue que sólo diga que encontraste una falla de seguridad y pide por dónde seguir en privado.

## Proponer un cambio

1. Crea una rama y prepara el entorno:

   ```bash
   python -m venv .venv
   python -m pip install -e ".[dev]"
   ```

2. Haz el cambio con su prueba. Si corriges una falla, la prueba debe fallar sin tu corrección.
3. Corre lo que corre la integración continua:

   ```bash
   python -m pytest
   ruff check src tests herramientas
   python herramientas/generar.py --check
   python herramientas/revisar.py
   ```

4. Abre el pull request y di qué no pudiste probar.

Las reglas del código y de los textos están en [AGENTS.md](AGENTS.md): valen igual para personas y para agentes.

## Dónde va cada cosa

| Quieres… | Edita |
|---|---|
| cambiar lo que hace un paso | el módulo en `src/mlsas/`, y su skill si cambia el comando |
| cambiar cómo trabaja el agente | `plugins/kit-ml-sas/skills/<skill>/` |
| cambiar un subagente | `agentes/<nombre>.md` y corre `python herramientas/generar.py` |
| cambiar lo que recibe un proyecto nuevo | `plantillas/proyecto/` |
| agregar un destino de despliegue | `plantillas/despliegue/` y `src/mlsas/despliegue.py` |
| agregar un algoritmo | `src/mlsas/estimadores.py` |

Lo específico de una empresa (sus tablas, sus servidores, su formato) no entra aquí: va en el catálogo o en el repositorio de cada proyecto.
