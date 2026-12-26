# Correr en GitHub Actions

Sirve si la empresa ya usa GitHub y puede poner un **runner propio dentro de su red**. Los equipos de GitHub no llegan a un SAS interno. Si no hay runner, la PC es más simple.

## Requisitos

- **Repositorio privado.** Con un runner propio en uno público, cualquiera que abra un pull request podría ejecutar código en la red. No sigas si es público.
- El proyecto es la raíz de ese repositorio. GitHub no lee flujos de una subcarpeta.
- Un equipo con acceso a SAS que esté siempre encendido, con git y Python 3.11 o más nuevo.
- El modelo aprobado está en la rama principal.

## Pasos

```text
mlsas desplegar actions
```

Escribe tres flujos en `.github/workflows/` y lo que necesitan en `despliegue/actions/`:

| Flujo | Cuándo | Qué hace |
|---|---|---|
| `mlsas-correr.yml` | lunes a viernes | corre en el runner; si el modelo pide atención, abre un *issue* o comenta el que ya existe |
| `mlsas-reentrenar.yml` | a mano | entrena, compara y, si conviene, **propone** en un pull request. Nunca lo une |
| `mlsas-revisar.yml` | en cada pull request | en un equipo de GitHub, sin SAS ni secretos: revisa el caso, corre las pruebas y deja la evidencia del modelo |

**1. El runner** lo instala la persona: **Settings > Actions > Runners > New self-hosted runner**, con la etiqueta `sas`. En Windows, como servicio y con la cuenta que tiene SAS:

```text
.\config.cmd --url https://github.com/CUENTA/REPOSITORIO --token TOKEN --labels sas --runasservice --windowslogonaccount DOMINIO\usuario
```

**2. Variables y secretos**, en **Settings > Secrets and variables > Actions**. Los escribe la persona en la página:

| Tipo | Nombre | Valor |
|---|---|---|
| Variable | `MLSAS_TRABAJO` | carpeta fija del runner, fuera de `_work`; por ejemplo `D:\mlsas\demanda`. Ahí quedan datos, reportes y el entorno de Python |
| Variable | `SAS_HOST`, `SAS_USUARIO` | los de la cuenta de servicio |
| Variable, si hace falta | `SAS_METODO`, `SAS_PUERTO`, `SAS_JAVA`, `SAS_LIB_TRABAJO` | como en `.env` |
| Secreto | `SAS_CLAVE` | la clave |
| Secreto, opcional | `AVISO_WEBHOOK` | canal para los avisos |

Para que la clave no salga de la red, guárdala en el `authinfo` de la cuenta del runner y define la variable `SAS_AUTHKEY` en vez del secreto.

**3. Permisos del repositorio:**

- **Settings > Actions > General**: activa *Allow GitHub Actions to create and approve pull requests*. Sólo lo necesita reentrenar.
- Protege la rama principal y exige la aprobación de una persona.

**4. Sube los archivos.** La persona lo confirma. El horario sólo funciona cuando están en la rama principal.

**5. Pruébalo:** pestaña **Actions > mlsas correr > Run workflow**. La primera vez tarda más, porque crea el entorno.

## Horario

06:37 en la hora de tu equipo. En el archivo está en UTC, así que con horario de verano se mueve una hora. GitHub puede atrasarlo unos minutos. Para cambiarlo, edita `cron` en `mlsas-correr.yml`; `mlsas desplegar` respeta tu cambio.

## Cómo saber que corre

- Pestaña **Actions**. Verde: bien, o corrió y abrió un aviso. Rojo: el título del error trae el código y el resumen, el motivo.
- Los *issues* con la etiqueta `monitoreo`.
- GitHub manda correo cuando un flujo falla, pero **sólo a una persona**: la que editó el horario por última vez. Para todo el equipo usa `AVISO_WEBHOOK`.

## Errores comunes

| Se ve | Pasa | Haz esto |
|---|---|---|
| se queda en *Queued* | el runner está apagado o no tiene la etiqueta `sas` | enciéndelo. A las 24 horas se cancela |
| el runner desapareció | GitHub lo borra tras 14 días sin conexión | instálalo otra vez |
| «Falta MLSAS_TRABAJO» | no está la variable | créala como *Variable*, no como *Secret* |
| `python` no existe | la cuenta del servicio no lo ve | instala Python para todos los usuarios y reinicia el servicio |
| `com` falla sólo en el runner | el servicio usa otra cuenta | `--windowslogonaccount`, o `SAS_METODO=iom` |
| no puede crear el pull request | falta el permiso del paso 3 | actívalo; la rama `modelo/VERSION` ya quedó subida |
| las revisiones del pull request no arrancan | GitHub espera una aprobación cuando lo abre un flujo | *Approve workflows to run* en el pull request |
| dejó de correr sin errores | alguien desactivó el flujo o cambió la rama principal | pestaña Actions, *Enable workflow* |

## Cuando se aprueba otro modelo

Al unir el pull request, la siguiente corrida ya lo usa. Si `mlsas correr` dice que cambiaron las versiones de los paquetes, repite `mlsas desplegar actions` y sube el resultado.

## Límites

Los flujos pasaron las revisiones de sintaxis y seguridad, y sus pasos se ejecutaron en una PC con el SAS simulado. No se han corrido con un runner propio real.
