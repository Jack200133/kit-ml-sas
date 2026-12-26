# %% [markdown]
# ---
# title: "{{nombre}}"
# lang: es
# format:
#   email:
#     embed-resources: true
#     echo: false
# ---

# %%
#| output: false
# El formato es sólo "email" a propósito: con "html" además, Quarto corre este archivo dos veces.
import html
import json
import subprocess
import sys
from pathlib import Path

from IPython.display import HTML, Markdown, display

r = subprocess.run(
    [sys.executable, "-m", "mlsas", "correr", "--programada", "--json"],
    stdout=subprocess.PIPE,
    encoding="utf-8",
)
# 0: bien. 3: corrió y el modelo pide atención. Cualquier otro: no hay resultado, y al fallar aquí
# Connect conserva el reporte anterior y avisa por correo a quien publicó.
if r.returncode not in (0, 3):
    raise RuntimeError(f"mlsas correr terminó con código {r.returncode}. Lee el motivo arriba.")
corrida = json.loads(r.stdout)
alerta = r.returncode == 3
asunto = f"{'ALERTA: ' if alerta else ''}{corrida['caso']}, corte {corrida['corte']}"
resumen = (Path(corrida["carpeta"]) / "resumen.md").read_text(encoding="utf-8")

# %%
Markdown(resumen)

# %%
#| warning: false
if corrida["monitoreo"]:
    reporte = html.escape(Path(corrida["monitoreo"]["reporte"]).read_text(encoding="utf-8"))
    display(HTML(f'<iframe srcdoc="{reporte}" style="width:100%;height:85vh;border:0"></iframe>'))

# %% [markdown]
# ::: {.email}
# ::: {.subject}
# `{python} asunto`
# :::
# ::: {.email-scheduled}
# `{python} alerta`
# :::
# `{python} Markdown(resumen)`
# :::
