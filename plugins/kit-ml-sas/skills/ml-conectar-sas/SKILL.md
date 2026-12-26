---
name: ml-conectar-sas
description: "Conecta el proyecto con SAS 9.4 o SAS Enterprise Guide usando saspy (IOM o COM, con usuario y contraseña) y explica por qué no conecta. Úsala cuando haya que leer datos de SAS desde Python, configurar .env o authinfo, elegir entre IOM y COM, o cuando aparezcan errores de Java, pywin32, puerto 8591, «No SAS process attached», clave rechazada o sesión colgada."
license: MIT
compatibility: "Necesita el comando mlsas con el extra sas, red hacia el servidor de SAS y, según el método, Java o Windows con Enterprise Guide."
metadata:
  paso: "3"
---

# Conectar con SAS

Al terminar, `mlsas diagnostico` abre una sesión real, muestra las librerías que se van a usar y confirma dónde se puede escribir.

## Dos cuidados

- **La clave la escribe la persona, en su editor.** No la pidas en el chat, no abras `.env` ni `_authinfo`, y no la pases como argumento: lo que lees o ejecutas queda en la conversación y en el historial.
- **Un solo intento cuando la clave falla.** Varios intentos seguidos bloquean la cuenta. Si el error habla de usuario o contraseña, detente y pide a la persona que la confirme entrando a Enterprise Guide.

## 1. Revisa la computadora, sin abrir sesión

```text
mlsas diagnostico --sin-sesion
```

Dice qué método se usaría y qué falta: Java, pywin32, componentes de SAS, variables vacías, puerto cerrado. Cada renglón trae qué hacer.

| Método | Cuándo | Necesita |
|---|---|---|
| `com` | Windows con Enterprise Guide 8 instalado | pywin32 (viene con el extra `sas`) |
| `iom` | Windows, macOS, Linux, Docker, servidores | Java 8 o más |
| `cfg` | ya hay un `sascfg_personal.py` que funciona | ese archivo |
| `simulado` | practicar sin SAS | nada |

Pregunta primero si ya se conecta desde Python con saspy: con `cfg` y ese archivo se ahorra casi todo ([cómo](references/datos-de-conexion.md#ya-tengo-un-sascfg_personalpy)). Si no, `SAS_METODO=auto` elige solo. Para la corrida programada en Docker, Posit Connect o un servidor Linux tiene que ser `iom`; conviene probarlo desde ahora.

## 2. Llena `.env`

La persona copia `.env.example` como `.env` y completa `SAS_HOST`, `SAS_PUERTO` (suele ser 8591), `SAS_USUARIO` y `SAS_CLAVE`. Si no sabe el servidor o el puerto, o prefiere no dejar la clave en el proyecto, sigue [references/datos-de-conexion.md](references/datos-de-conexion.md).

## 3. Abre la sesión

```text
mlsas diagnostico
```

- Código 0: funciona. Dice versión y codificación de SAS. Si termina con «Estás en modo de práctica», **no** es SAS, aunque los números se parezcan a los suyos. Si la persona cree que sí, díselo antes de seguir: `SAS_METODO=simulado` viene de `.env` o de una variable del equipo que alguien dejó puesta. Lo que salga así es un ensayo, y no se aprueba para usarlo.
- Código 2: hay algo que corregir (clave, servidor, puerto, permiso, Java). Repetir no ayuda. Con el puerto 8561 u 8581 sale este código: son de otros servicios de SAS.
- Código 4: SAS no contestó. Revisa la VPN y vuelve a intentar más tarde.

El mensaje ya trae la causa traducida. Si no alcanza, busca el texto en [references/problemas.md](references/problemas.md).

## 4. Di qué se puede leer y dónde se puede escribir

```text
mlsas sas librerias
mlsas sas tablas VENTAS
mlsas sas columnas VENTAS.FACTURAS
```

Con la persona, escribe en `proyecto.yaml`:

```yaml
sas:
  librerias_lectura: [VENTAS, DWH]     # las que el proyecto necesita, no todas las que se ven
  libreria_trabajo: TRABAJO            # donde el kit crea sus tablas; WORK si no hay otra
```

En modo de práctica, la librería de trabajo sale en la lista después de escribirla aquí.

El kit sólo acepta crear o borrar tablas en la librería de trabajo. Es una protección contra descuidos, no contra todo: lo que de verdad impide dañar algo es que **la cuenta de SAS sólo tenga lectura** en las demás. Si la cuenta puede escribir en todas, dilo y sugiere pedir una de lectura, sobre todo para la corrida programada.

## 5. Opcional: que el agente consulte SAS por MCP

`mlsas instalar --mcp` registra un servidor local de sólo lectura con cinco herramientas: `sas_tablas`, `sas_columnas`, `sas_resumen` (agregados de una columna), `catalogo_buscar` y `catalogo_ver`. No devuelve filas ni ejecuta código libre, y sólo ve las librerías escritas en el paso 4. Necesita el paquete `mcp`; `mlsas mcp --probar` dice si todo está listo.

Con los comandos de arriba se logra lo mismo, así que no lo instales si la empresa no permite servidores MCP.

## Cierra

`mlsas estado` debe mostrar avance en el paso 3. Sigue con `ml-catalogar-tablas`: escribir consultas sin saber qué significa cada tabla es la causa más común de modelos equivocados.

## Si hoy no se logra conectar

El proyecto no se detiene. Sin conexión se puede:

- leer el proceso que ya existe en Enterprise Guide: `mlsas egp proyecto.egp`, y sigue `ml-extraer-datos`;
- pasar el diccionario de Excel al catálogo y dejar las fichas en borrador, con `ml-catalogar-tablas`;
- escribir los programas SAS y revisarlos con `mlsas extraer --solo-revisar`;
- practicar todo el proceso con datos inventados, **en otra carpeta**: `mlsas demo demanda practica`.

Deja escrito qué falta y a quién pedirlo. No pongas `SAS_METODO=simulado` en el proyecto de verdad para «avanzar»: saldría un modelo de datos inventados.
