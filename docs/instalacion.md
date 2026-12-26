# Instalación

El kit tiene dos piezas y se instalan por separado:

1. **El comando `mlsas`**: el programa que se conecta a SAS, extrae, entrena y predice. Funciona solo, sin ningún agente.
2. **Las skills**: instrucciones en español que lee tu agente (Claude Code, Codex o GitHub Copilot) para llevar el proceso contigo. Son archivos de texto; una skill no es un programa. Con ellas vienen cinco **subagentes**, ayudantes para tareas concretas como revisar un modelo.

## 1. El comando

Necesitas Python 3.11 o más. En Windows, `py -0` lista las versiones que tienes.

Sirve una computadora de oficina. Lo que más pide es entrenar: con 2.6 millones de filas y 38 columnas usó unos 6 GB de memoria y tardó 6 minutos en un equipo de 4 núcleos; con 100,000 filas, menos de un minuto.

### En un entorno del proyecto (recomendado)

Un entorno es una carpeta, `.venv`, con los paquetes de ese proyecto y de ninguno más. Así, instalar otra cosa en tu computadora no cambia las versiones con que se entrenó tu modelo. Entra a la carpeta del proyecto y corre, en Windows (PowerShell):

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install "kit-ml-sas[sas] @ git+https://github.com/Jack200133/kit-ml-sas"
mlsas --version
```

En Mac o Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install "kit-ml-sas[sas] @ git+https://github.com/Jack200133/kit-ml-sas"
mlsas --version
```

Activa el entorno cada vez que abras una terminal, y **abre tu agente desde esa terminal**: si no, no encuentra `mlsas`.

`[sas]` trae lo necesario para conectarse a SAS. Los demás extras (`lightgbm`, `mlflow`, `mcp`) se agregan ahí mismo, separados por coma: `kit-ml-sas[sas,mlflow]`.

### Una sola vez para toda la computadora

Con [uv](https://docs.astral.sh/uv/) o [pipx](https://pipx.pypa.io/), `mlsas` queda disponible en cualquier terminal, sin activar nada. A cambio, todos tus proyectos usan las mismas versiones:

```bash
uv tool install "kit-ml-sas[sas] @ git+https://github.com/Jack200133/kit-ml-sas"
pipx install "kit-ml-sas[sas] @ git+https://github.com/Jack200133/kit-ml-sas"
```

Es uno u otro. Si después la terminal no encuentra `mlsas`, corre `uv tool update-shell` o `pipx ensurepath` y abre otra.

### Sin git, sin internet o con la red restringida

- **Sin git:** la misma orden con la dirección del ZIP.

  ```bash
  python -m pip install "kit-ml-sas[sas] @ https://github.com/Jack200133/kit-ml-sas/archive/refs/heads/main.zip"
  ```

  Si `pip` no llega a GitHub pero tu navegador sí: *Code → Download ZIP*, extrae el archivo e instala la carpeta con `python -m pip install ".\kit-ml-sas-main[sas]"`.
- **Sin internet:** en una computadora con internet, con el mismo sistema operativo y la misma versión de Python, reúne todos los paquetes en una carpeta. Cópiala e instala desde ahí:

  ```bash
  python -m pip wheel --wheel-dir paquetes "kit-ml-sas[sas] @ git+https://github.com/Jack200133/kit-ml-sas"
  python -m pip install --no-index --find-links paquetes "kit-ml-sas[sas]"
  ```

- **Sin permisos de administrador, con proxy o con certificados de la empresa:** los pasos y los errores más comunes están en [la guía de instalación de la skill](../plugins/kit-ml-sas/skills/ml-preparar-proyecto/references/instalar.md).

## 2. Las skills

Elige **una** forma para cada agente. Con dos a la vez, cada skill aparece repetida.

### Copiadas en el proyecto (recomendado)

Desde la carpeta del proyecto:

```bash
mlsas instalar --simular
mlsas instalar
```

El primero sólo muestra lo que haría. El segundo copia las skills y los subagentes para los tres agentes; si usas uno solo, `mlsas instalar --para claude` (o `codex`, o `copilot`). Guarda en git lo que aparezca: quien clone el proyecto ya las tiene.

| | Claude Code | Codex | GitHub Copilot |
|---|---|---|---|
| Skills | `.claude/skills` | `.agents/skills` | `.agents/skills` |
| Subagentes | `.claude/agents` | `.codex/agents` | `.github/agents` |
| Reglas del proyecto | `CLAUDE.md`, que lleva a `AGENTS.md` | `AGENTS.md` | `AGENTS.md` |

Si ya tenías un `AGENTS.md`, sólo agrega un bloque marcado al final. Si ya tenías un `CLAUDE.md`, no lo toca y te pide agregarle un renglón. La lista de lo que puso queda en `.mlsas-instalacion.json`.

Para tenerlas en todos tus proyectos sin copiarlas en cada uno: `mlsas instalar --usuario`.

### Como plugin

El plugin se instala en tu cuenta, no en el proyecto, y cada persona del equipo instala el suyo.

| Agente | En la terminal |
|---|---|
| Claude Code | `claude plugin marketplace add Jack200133/kit-ml-sas` y `claude plugin install kit-ml-sas@kit-ml-sas` |
| Copilot | `copilot plugin marketplace add Jack200133/kit-ml-sas` y `copilot plugin install kit-ml-sas@kit-ml-sas` |
| Codex | `codex plugin marketplace add Jack200133/kit-ml-sas` y `codex plugin add kit-ml-sas@kit-ml-sas` |

En Codex, el plugin trae las skills pero **no los subagentes**: Codex no los admite en un plugin. Las skills funcionan igual, porque llevan dentro las instrucciones de cada uno; si los quieres, usa `mlsas instalar --para codex` en vez del plugin.

También sirve `npx skills add Jack200133/kit-ml-sas --copy`, si ya usas ese instalador. Trae sólo las skills.

## 3. Comprueba que quedó

Abre una sesión **nueva** de tu agente en la carpeta del proyecto. Si pregunta si confías en la carpeta, responde que sí: sin eso Codex no carga los subagentes.

| Agente | Cómo verlas |
|---|---|
| Claude Code | escribe `/skills` |
| Codex | escribe `/skills` |
| Copilot | en la terminal, `copilot skill list` |

Deben salir once skills que empiezan con `ml-`. Como plugin, en Claude Code llevan delante `kit-ml-sas:`. Después pídele algo, por ejemplo: «¿en qué paso va este proyecto?».

## 4. Opcional: el gancho

```bash
mlsas instalar --gancho
```

Un gancho es un programa que el agente llama antes de cada acción. Éste frena descuidos: mostrar `.env` u otra contraseña, editar a mano el modelo en producción o los datos bajados de SAS, promover un modelo sin una persona, subir directo a la rama principal, aprobar o unir un pull request y abrir SAS por fuera del kit. Para ver qué haría con un comando:

```bash
mlsas gancho --probar "cat .env"
```

**Es una ayuda, no una barrera de seguridad.** Reconoce las formas comunes de escribir un comando, no todas. Lo que de verdad protege es una cuenta de SAS que sólo pueda leer y una rama principal protegida en GitHub.

Tampoco corre siempre, y el agente no siempre avisa:

- **Codex** no lo usa hasta que lo apruebas en `/hooks`.
- **Copilot** no lo usa si no confías en la carpeta.
- Ninguno lo usa si no encuentra el comando `mlsas`: abre el agente con el entorno activado.

Para salir de dudas, pídele al agente que muestre un `.env` de prueba, sin claves reales: debe responder que está negado.

`mlsas instalar --mcp` conecta, además, el servidor de consulta de tablas. Escribe `.mcp.json` para Claude Code y Copilot, y `.codex/config.toml` para Codex. Si `.codex/config.toml` ya existe y no se le puede agregar sin dañarlo, el comando lo dice; agrega tú esto:

```toml
[mcp_servers.mlsas]
command = "mlsas"
args = ["mcp"]
startup_timeout_sec = 30
tool_timeout_sec = 600
```

Qué puede ver el agente con ese servidor, cómo probarlo y qué pedirle a tecnología: [Servidor MCP](mcp.md).

## Actualizar

Primero el comando y después las skills, que vienen dentro de él:

```bash
python -m pip uninstall -y kit-ml-sas
python -m pip install "kit-ml-sas[sas] @ git+https://github.com/Jack200133/kit-ml-sas"
mlsas instalar
```

- Se quita antes de instalar porque, si el número de versión es el mismo, `pip` deja el que ya estaba y no avisa.
- Con uv es `uv tool upgrade kit-ml-sas`; con pipx, `pipx upgrade kit-ml-sas`.
- `mlsas instalar` no pisa lo que tú editaste: avisa y sigue. Para quedarte con lo del kit, agrega `--forzar`; tu versión se guarda en `.mlsas/respaldo`.
- Como plugin: `claude plugin marketplace update kit-ml-sas` y `claude plugin update kit-ml-sas@kit-ml-sas`; `copilot plugin update kit-ml-sas@kit-ml-sas`; `codex plugin marketplace upgrade kit-ml-sas` y otra vez `codex plugin add kit-ml-sas@kit-ml-sas`.

## Quitar

| Qué | Cómo |
|---|---|
| Lo copiado en el proyecto | `mlsas instalar --quitar` |
| Sólo el gancho, o sólo el servidor | `mlsas instalar --quitar --gancho`, `mlsas instalar --quitar --mcp` |
| Lo copiado en tu cuenta | `mlsas instalar --usuario --quitar` |
| El plugin | `claude plugin uninstall kit-ml-sas@kit-ml-sas`, `copilot plugin uninstall kit-ml-sas@kit-ml-sas` o `codex plugin remove kit-ml-sas@kit-ml-sas` |
| El comando | `python -m pip uninstall kit-ml-sas`, `uv tool uninstall kit-ml-sas` o `pipx uninstall kit-ml-sas` |

`--quitar` deja lo que era tuyo como estaba. Quita las skills antes que el comando.

## Si la empresa lo bloquea

| Qué bloquea | Qué hacer |
|---|---|
| Los plugins | `mlsas instalar`: son archivos de texto dentro del proyecto |
| Los archivos del proyecto y sólo permite plugins aprobados | pide a quien administra el agente que apruebe el catálogo `Jack200133/kit-ml-sas` |
| Los ganchos | sigue sin él: las reglas también están en `AGENTS.md` y las protecciones de fondo no dependen del gancho |
| Los servidores MCP | no uses `--mcp`; los comandos `mlsas sas` y `mlsas catalogo` hacen lo mismo |
| GitHub | instala desde una carpeta, como en [Sin git, sin internet](#sin-git-sin-internet-o-con-la-red-restringida) |
| El agente completo | `mlsas` funciona solo: `mlsas estado` dice siempre qué paso sigue |
