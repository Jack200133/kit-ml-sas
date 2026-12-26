# Catálogo de tablas SAS

Aquí se guarda qué significa cada tabla. Es **privado**: no lo pongas en un repositorio público.

| Qué | Quién lo escribe |
|---|---|
| `guia.md` | Personas: qué tabla usar para cada pregunta |
| `tablas/*.md` | Personas, con ayuda del agente: una ficha por tabla |
| `codigos/*.csv` | Sale de SAS si lo pides, o lo agregas tú: qué significa cada código |
| `importado/` | `mlsas catalogo importar`: los diccionarios que ya tenías |
| `auto/`, `cambios.md`, `indice.md` | El kit. No los edites |

Para empezar:

```text
mlsas catalogo escanear VENTAS             columnas y tipos, directo de SAS
mlsas catalogo importar diccionario.xlsx   lo que ya está escrito
mlsas catalogo ver VENTAS.FACTURAS_DET     lo que se sabe y las preguntas que faltan
mlsas catalogo validar                     qué falta o se contradice
```
