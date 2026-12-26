# Que el agente consulte SAS por su cuenta (servidor MCP)

MCP es la forma en que Claude Code, Codex y GitHub Copilot usan programas de fuera como si fueran suyos. El kit trae un servidor pequeño, `mlsas mcp`, que corre en tu computadora y sólo sabe mirar.

**Es opcional.** Sin él, el agente hace lo mismo con los comandos `mlsas sas` y `mlsas catalogo`. Lo que ganas: la sesión de SAS queda abierta entre una pregunta y otra, en vez de entrar cada vez.

## Qué ve el agente

| Herramienta | Qué responde | Usa SAS |
|---|---|---|
| `catalogo_buscar` | qué tablas documentadas hablan de un tema | no |
| `catalogo_ver` | la ficha de una tabla: qué es una fila, clave, corte, trampas y lo que advierte su diccionario | no |
| `sas_tablas` | tablas de una librería, con filas y etiqueta | sí |
| `sas_columnas` | columnas de una tabla y cuáles son sensibles | sí |
| `sas_resumen` | agregados de una columna, en total o por grupo | sí |

## Qué no ve

- **Filas**, y no puede ejecutar código SAS: no hay herramienta para eso.
- **Otras librerías.** Sólo las de `sas.librerias_lectura` y `sas.libreria_trabajo` en `proyecto.yaml`. Sin lista no ve ninguna.
- **Columnas sensibles.** Las que tu catálogo o `datos.sensibles` marcan, y las que parecen personales por su nombre, no se resumen. En la librería del proyecto, la marca sigue a la columna copiada mientras conserve su nombre.
- **Grupos de menos de 11 casos**, mínimos y máximos. Los valores de un texto sólo salen si hay 50 distintos o menos: con más, podría ser un identificador.

Los 11 casos son filas. En una tabla con una fila por cliente y mes, un solo cliente puede sumar 11: por eso importa marcar en el catálogo las columnas que identifican a alguien.

Tampoco es una caja fuerte: el agente puede escribir `proyecto.yaml` o usar la terminal. Lo que de verdad limita es que tu cuenta de SAS sólo pueda leer lo necesario; está explicado en [Seguridad](seguridad.md).

## Activarlo

1. Agrega el paquete, en el mismo entorno donde está el kit:

   ```text
   python -m pip install "mcp>=2.4,<3"
   ```

2. En la carpeta del proyecto, compruébalo sin agente. Abre SAS una vez y cuenta las tablas de cada librería:

   ```text
   mlsas mcp --probar
   ```

3. Conéctalo a tu agente:

   ```text
   mlsas instalar --mcp
   ```

4. Abre el agente en la carpeta del proyecto, desde una terminal donde `mlsas --version` funcione, y acéptalo:

   | | Qué hacer | Cómo ver que está |
   |---|---|---|
   | Claude Code | acepta el servidor `mlsas` del proyecto | `/mcp` |
   | Codex | responde que confías en la carpeta | `/mcp` |
   | Copilot, en la terminal o en VS Code | responde que confías en la carpeta | `/mcp show`; en VS Code, la lista de herramientas del chat |

Después pregunta algo como «¿en qué tabla están las ventas por bodega?».

## Escribir la configuración a mano

`.mcp.json`, en la raíz del proyecto. Lo leen Claude Code y Copilot:

```json
{
  "mcpServers": {
    "mlsas": {
      "type": "stdio",
      "command": "mlsas",
      "args": ["mcp"],
      "timeout": 600000,
      "tools": ["*"]
    }
  }
}
```

`.codex/config.toml`, para Codex. La primera línea va al principio del archivo, antes de cualquier `[sección]`:

```toml
mcp_optional_startup_grace_ms = 8000

[mcp_servers.mlsas]
command = "mlsas"
args = ["mcp"]
startup_timeout_sec = 30
tool_timeout_sec = 600
```

Ninguno lleva servidor, usuario ni clave: el kit los lee de `.env` o de `authinfo`. Si los tienes como variables del sistema, Codex no se las pasa al servidor; `mlsas instalar --mcp` agrega la lista de nombres que hace falta (`env_vars`).

## Qué pedirle a tecnología

Algunas empresas sólo permiten servidores MCP aprobados. Esta es la línea que tienen que autorizar, igual en todos los equipos:

```text
mlsas mcp
```

Es decir, comando `mlsas` con el argumento `mcp`. Es un programa local: habla con el agente por su entrada y salida, no abre puertos y no se conecta a nada más que a SAS. Se autoriza en `allowedMcpServers` para Claude Code y Copilot, con `{"serverCommand": ["mlsas", "mcp"]}`, y en `requirements.toml` para Codex.

**Copilot Business y Enterprise** traen los servidores MCP apagados. Los enciende quien administra Copilot, con la política «MCP servers in Copilot». Si no se puede, no pierdes nada: las skills del kit usan los comandos, y todo el proceso funciona igual.

## Problemas comunes

| Qué pasa | Qué hacer |
|---|---|
| El agente dice que el servidor falló o no existe | Corre `mlsas mcp --probar` en la misma terminal. Si no encuentra `mlsas`, activa el entorno y abre el agente desde ahí |
| «Falta el paquete 'mcp'» | Instálalo como en el paso 1. La versión 1 de ese paquete no sirve |
| Codex no ve las herramientas la primera vez | Abre otra sesión. Espera sólo un segundo al servidor; la línea `mcp_optional_startup_grace_ms` lo evita |
| «No está entre las librerías que se pueden mirar» | Agrégala en `sas.librerias_lectura`. Vale desde la siguiente pregunta, sin reiniciar |
| «No se volvió a intentar, para no bloquear la cuenta» | SAS rechazó la entrada. Corrige `.env` o `authinfo` y vuelve a preguntar |
| «SAS no terminó en 240 segundos» | La tabla es grande. Usa `mlsas catalogo perfil`, que mide un solo corte |
| La primera pregunta tarda | Está abriendo SAS. La sesión se cierra sola después de 15 minutos sin uso |
| El agente pide permiso en cada consulta | Es lo normal en Claude Code y Copilot. Puedes aprobar siempre el servidor `mlsas`: sólo lee |

Para quitarlo: `mlsas instalar --quitar --mcp`.

## Qué se ha probado

En Linux y con los programas reales de Claude Code, Codex y Copilot, sobre los datos inventados del kit: ven las cinco herramientas, reciben respuesta y el servidor termina con ellos. **Falta probarlo** en Windows y contra un servidor de SAS real.
