# Instalar el kit

## Contenido

- [Lo normal](#lo-normal)
- [Windows sin permisos de administrador](#windows-sin-permisos-de-administrador)
- [Red de empresa: proxy y certificados](#red-de-empresa-proxy-y-certificados)
- [Sin acceso a internet](#sin-acceso-a-internet)
- [Si algo falla](#si-algo-falla)

## Lo normal

El kit se instala en un entorno propio del proyecto para que las versiones con que se entrenó un modelo no cambien sin querer.

Windows (PowerShell):

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install "kit-ml-sas[sas] @ git+https://github.com/Jack200133/kit-ml-sas"
mlsas --version
```

macOS o Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install "kit-ml-sas[sas] @ git+https://github.com/Jack200133/kit-ml-sas"
mlsas --version
```

Extras, separados por coma entre los corchetes:

| Extra | Para qué |
|---|---|
| `sas` | conectarse a SAS (saspy; en Windows también pywin32) |
| `lightgbm` | el candidato `lightgbm`; en Windows pide el Visual C++ Redistributable |
| `mlflow` | registrar modelos |
| `mcp` | que el agente consulte SAS como herramienta de sólo lectura |

`mlsas demo`, entrenar y predecir funcionan sin extras.

## Windows sin permisos de administrador

- Python: el instalador de python.org permite «Install for me only», sin administrador. La Microsoft Store también sirve si la empresa la permite. `py -0` lista las versiones instaladas; hace falta 3.11 o más.
- `Activate.ps1` bloqueado: no hace falta activar el entorno; usa la ruta completa, `.venv\Scripts\python -m mlsas --version`.
- El antivirus bloquea `mlsas.exe`: `python -m mlsas` hace lo mismo.
- Evita OneDrive y unidades de red para la carpeta del proyecto: sincronizan mientras el kit escribe y dañan la base de MLflow. `C:\proyectos\mi-proyecto` es buena opción.
- Rutas de más de 260 caracteres fallan: usa carpetas cortas.

## Red de empresa: proxy y certificados

1. Si hay un índice interno de paquetes (Artifactory, Nexus, Posit Package Manager), es la vía correcta: `python -m pip install --index-url URL_INTERNA ...`. Pregunta a tecnología por la dirección.
2. Con proxy: `python -m pip install --proxy http://servidor:puerto ...`.
3. Error `CERTIFICATE_VERIFY_FAILED`: la empresa revisa el tráfico con su propio certificado. Con pip 24.2 o más, pip usa los certificados de Windows por sí solo; si no, `python -m pip install --cert RUTA\certificado-empresa.pem ...`. No desactives la verificación (`--trusted-host`): dejaría pasar un paquete alterado.

## Sin acceso a internet

En una computadora con internet, git, el mismo sistema operativo y la misma versión de Python:

```bash
python -m pip wheel --wheel-dir paquetes "kit-ml-sas[sas] @ git+https://github.com/Jack200133/kit-ml-sas"
```

Copia la carpeta y, en la otra computadora:

```bash
python -m pip install --no-index --find-links paquetes "kit-ml-sas[sas]"
```

No uses `pip download`: guarda el kit sin preparar y para instalarlo volvería a hacer falta internet.

## Si algo falla

| Mensaje | Qué hacer |
|---|---|
| `mlsas` no se reconoce como comando | activa el entorno o usa su ruta completa: `.venv\Scripts\python -m mlsas` en Windows, `.venv/bin/python -m mlsas` en macOS y Linux. Para que el agente lo encuentre, ábrelo desde una terminal con el entorno activado |
| `requires a different Python` | la versión es menor a 3.11: instala otra y crea de nuevo `.venv` |
| `Failed building wheel` | casi siempre es una versión de Python demasiado nueva para algún paquete: usa 3.12 |
| `lightgbm`: falta `vcomp140.dll` o `lib_lightgbm.dll` | instala Microsoft Visual C++ Redistributable (x64), o quita `lightgbm` de `modelo.candidatos` |
| `git` no encontrado al instalar | instala git (hará falta para el proyecto), o usa el ZIP: `python -m pip install "kit-ml-sas[sas] @ https://github.com/Jack200133/kit-ml-sas/archive/refs/heads/main.zip"` |
| lo actualizaste y sigue igual | `pip` no cambia nada si el número de versión es el mismo: `python -m pip uninstall -y kit-ml-sas` e instala otra vez. Después, `mlsas instalar` actualiza las skills |
