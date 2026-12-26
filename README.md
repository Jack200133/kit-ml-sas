# kit-ml-sas

Un modelo de machine learning con datos de **SAS**, de punta a punta, con la ayuda de un agente de código: **Claude Code, Codex o GitHub Copilot**. El que uses.

Tú explicas el negocio y tomas las decisiones. El agente escribe los programas SAS, prepara las variables, compara modelos, deja la corrida programada y avisa cuando algo se mueve. Un comando, `mlsas`, hace el trabajo de forma repetible; por eso el resultado no depende del agente ni de la conversación.

Sirve para tres tipos de modelo:

| Tipo | Ejemplo |
|---|---|
| Pronóstico de muchas series | unidades por producto y bodega para las próximas 4 semanas |
| Regresión | gasto esperado de cada cliente el próximo mes |
| Clasificación | clientes que van a cancelar en los próximos 2 meses |

## Los ocho pasos

```mermaid
flowchart TB
  subgraph PREPARAR
    direction LR
    P1["1 · Caso y métrica"] --> P2["2 · Repositorio y reglas"] --> P3["3 · Datos de SAS"]
  end
  subgraph CONSTRUIR
    direction LR
    P4["4 · Entrenar y comparar"] --> P5["5 · Revisar y registrar"]
  end
  subgraph OPERAR
    direction LR
    P6["6 · Desplegar"] --> P7["7 · Monitorear"] --> P8["8 · Reentrenar con aprobación"] --> P7
  end
  PREPARAR --> CONSTRUIR --> OPERAR
```

| Paso | Qué queda | Skill para el agente | Comando |
|---|---|---|---|
| 1 | qué se predice, para qué decisión, con qué error sirve y quién aprueba | `ml-definir-caso` | `mlsas caso` |
| 2 | un repositorio con reglas que cualquier agente respeta | `ml-preparar-proyecto` | `mlsas nuevo` |
| 3 | tablas documentadas y una base extraída y validada | `ml-conectar-sas`, `ml-catalogar-tablas`, `ml-extraer-datos` | `mlsas diagnostico`, `catalogo`, `extraer` |
| 4 | candidatos comparados con una regla simple, probando en el pasado | `ml-entrenar` | `mlsas entrenar` |
| 5 | revisión independiente, registro en MLflow y pull request | `ml-revisar-registrar` | `mlsas comparar`, `registrar`, `proponer` |
| 6 | la corrida periódica programada | `ml-desplegar` | `mlsas desplegar`, `correr` |
| 7 | lo que se predijo contra lo que pasó, y alertas | `ml-monitorear` | `mlsas monitorear` |
| 8 | un modelo nuevo **propuesto**; una persona decide | `ml-reentrenar` | `mlsas reentrenar` |

`ml-punta-a-punta` los une: se le dice «quiero un modelo de…» y lleva el proyecto paso por paso. `mlsas estado` dice siempre en cuál vas y qué sigue.

## Pruébalo sin SAS

Con Python 3.11 o más y git ([sin git también se puede](docs/instalacion.md#sin-git-sin-internet-o-con-la-red-restringida)). Son datos inventados y un SAS simulado, en tu computadora:

```bash
python -m pip install "kit-ml-sas @ git+https://github.com/Jack200133/kit-ml-sas"
mlsas demo demanda practica
cd practica
mlsas extraer
mlsas entrenar
mlsas estado
```

[docs/demo.md](docs/demo.md) sigue el recorrido completo: aprobar el modelo, correrlo, monitorearlo y reentrenarlo.

## Instálalo

**1. El comando.** En un entorno propio del proyecto; `sas` trae lo necesario para conectarse:

```bash
python -m pip install "kit-ml-sas[sas] @ git+https://github.com/Jack200133/kit-ml-sas"
```

**2. Las skills.** Elige una forma:

| | Cómo |
|---|---|
| En tu proyecto, para los tres agentes | `mlsas instalar` |
| Claude Code, como plugin | `/plugin marketplace add Jack200133/kit-ml-sas` y luego `/plugin install kit-ml-sas@kit-ml-sas` |
| Codex o Copilot, como plugin | en [docs/instalacion.md](docs/instalacion.md) |

La primera viaja con el repositorio del proyecto: quien lo clone ya las tiene. [docs/instalacion.md](docs/instalacion.md) explica Windows sin permisos de administrador, proxy, computadoras sin internet y cómo actualizar.

## Úsalo con tus datos

```bash
mlsas nuevo mi-proyecto --tipo pronostico
```

Abre esa carpeta con tu agente y cuéntale el caso:

> Quiero pronosticar cuántas unidades vamos a vender por producto y bodega. Los datos están en SAS; tengo un Excel que explica las tablas.

### La conexión con SAS

Con [saspy](https://github.com/sassoftware/saspy), desde SAS 9.4 y Enterprise Guide 8, con tu usuario y contraseña:

| Método | Dónde | Qué usa |
|---|---|---|
| **COM** | Windows con Enterprise Guide instalado | lo mismo que Enterprise Guide; no hace falta Java |
| **IOM** | Windows, Linux o Mac | Java, y el servidor y el puerto del Workspace Server de SAS (casi siempre 8591) |

`SAS_METODO=auto` escoge. Si ya usas saspy, `SAS_METODO=cfg` aprovecha tu `sascfg_personal.py`. La clave vive en `.env`, que no va a git, o en el archivo `authinfo` de SAS. `mlsas diagnostico` revisa cada pieza y dice cuál falla. Más en [docs/conexion-sas.md](docs/conexion-sas.md).

### La documentación de tus tablas

El kit no trae nada de tus datos, y el agente no puede adivinar que `EST_CLI = 3` significa «suspendido». Eso va en `catalogo/`, una carpeta **privada de tu proyecto** con una ficha por tabla: qué es una fila, la llave, el corte, los filtros de siempre, cómo se cruza y qué significan los códigos.

Se llena de tres maneras, y se pueden mezclar:

- `mlsas catalogo importar diccionario.xlsx`: el Excel que ya tienes;
- `mlsas catalogo escanear LIBRERIA`: nombres, tipos y etiquetas que SAS ya conoce;
- una entrevista corta con el agente, para lo que nadie ha escrito.

El agente la consulta antes de escribir SQL, y `mlsas sas revisar` compara el programa con las fichas. Un equipo puede compartirla en su propio repositorio privado. Más en [docs/catalogo.md](docs/catalogo.md).

## Dónde corre

Un mismo comando, `mlsas correr`: extrae, predice, publica, monitorea y avisa. Se puede repetir sin miedo.

| Destino | Conviene si |
|---|---|
| Tu PC (Programador de tareas, systemd, launchd, cron) | es el primer despliegue; sirve COM o IOM |
| Docker | hay un servidor interno |
| Posit Connect | la empresa ya lo tiene |
| GitHub Actions | tienen un runner propio con acceso a SAS |

`mlsas desplegar pc|docker|posit|actions` escribe los archivos y dice los pasos que siguen. Más en [docs/despliegue.md](docs/despliegue.md).

## Qué ve el agente y qué puede hacer

- **No ve filas.** Los comandos devuelven conteos, totales, promedios y nombres de columnas; los grupos de menos de 11 casos se ocultan.
- **No ve claves.** Ningún comando las imprime, las pide por teclado ni las recibe como argumento.
- **Sólo escribe en tu librería de trabajo.** Una guardia revisa cada programa antes de enviarlo a SAS y rechaza lo que toque otra librería.
- **No pone modelos en uso.** Prepara la propuesta; una persona la aprueba, normalmente uniendo el pull request.

Son ayudas, no una barrera: la protección de verdad es una cuenta de SAS con sólo lectura en las fuentes. Qué cubre cada una y qué no, en [docs/seguridad.md](docs/seguridad.md).

## Qué se ha probado y qué no

| | Estado |
|---|---|
| Entrenar, comparar, aprobar, predecir y monitorear | pruebas automáticas en Windows, macOS y Linux, y dos proyectos de práctica completos |
| Skills y subagentes | cargados en Claude Code, Codex y Copilot CLI; el proceso completo, seguido por agentes que no conocían el kit, sólo con Claude |
| Servidor MCP | en Linux, con los tres agentes y datos inventados |
| Correr solo en una PC | el Programador de tareas, en un Windows real con SAS simulado. systemd y launchd, sin activar |
| Docker | en Linux, con SAS simulado |
| Conexión con SAS por IOM y COM | con dobles de prueba. **Todavía no contra un servidor SAS real** |
| Posit Connect y un runner propio de GitHub Actions | **todavía no en un servidor real** |

Si lo pruebas en alguno de los pendientes, cuenta cómo te fue en un issue, sin nombres de servidores ni de tablas.

## Documentos

[Instalación](docs/instalacion.md) · [Recorrido de práctica](docs/demo.md) · [Conexión con SAS](docs/conexion-sas.md) · [Catálogo de tablas](docs/catalogo.md) · [Despliegue](docs/despliegue.md) · [Servidor MCP](docs/mcp.md) · [Seguridad](docs/seguridad.md) · [Cómo está hecho](docs/arquitectura.md) · [Contribuir](CONTRIBUTING.md)

Licencia [MIT](LICENSE). SAS y Enterprise Guide son marcas de SAS Institute Inc.; este proyecto no tiene relación con esa empresa.
