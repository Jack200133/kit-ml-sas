# {{nombre}}

Modelo de {{tipo_en_palabras}} con datos de SAS. Usa el kit
`kit-ml-sas`, que se maneja con el comando `mlsas`.

- **Qué predice y para qué:** [docs/caso.md](docs/caso.md)
- **Qué se probó y por qué se eligió:** [docs/decisiones.md](docs/decisiones.md)
- **Límites, riesgos y operación:** [docs/ficha-modelo.md](docs/ficha-modelo.md)

## Empezar en una computadora nueva

Hace falta Python 3.11 o más y git. En Windows (PowerShell):

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

En macOS o Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Abre `.env` con tu editor, escribe el servidor y tu usuario de SAS, y comprueba con
`mlsas diagnostico`. Ese archivo no se comparte ni va a git.

## Usarlo

| Para | Comando |
|---|---|
| saber en qué paso va y qué sigue | `mlsas estado` |
| ver si falta algo en el acuerdo | `mlsas caso` |
| traer los datos de SAS | `mlsas extraer` |
| entrenar y comparar modelos | `mlsas entrenar` |
| proponer un modelo para producción | `mlsas proponer VERSION` |
| la corrida periódica: traer, predecir y vigilar | `mlsas correr` |
| programarla | `mlsas desplegar pc` (o `docker`, `posit`, `actions`) |

También puedes pedirlo con tus palabras a Claude Code, Codex o GitHub Copilot: las reglas que siguen
están en [AGENTS.md](AGENTS.md).

## Dónde ver los resultados

- `datos/salida/<corte>/`: las predicciones.
- `reportes/entrenamiento/<version>/`: qué tan bien le va a cada modelo.
- `reportes/monitoreo/<corte>/`: si el modelo en uso sigue sirviendo.

Estas carpetas no van a git porque pueden tener datos internos.

## Quién aprueba

Un modelo nuevo llega como pull request, con su evidencia. Unirlo es ponerlo en producción, y lo
decide la persona que dice `caso.duenos.aprueba` en `proyecto.yaml`. Nadie edita `modelos/campeon` a
mano.
