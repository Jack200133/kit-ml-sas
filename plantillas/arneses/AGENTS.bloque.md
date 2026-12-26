## Modelo con datos de SAS (kit-ml-sas)

Este proyecto se trabaja con el comando `mlsas` y con las skills `ml-*`. Antes de actuar, abre el
`SKILL.md` de la skill que corresponda y síguelo. Si no sabes por dónde ir, corre `mlsas estado`:
dice en qué paso va el proyecto y qué sigue. Explica en palabras sencillas: quien pregunta suele
conocer SAS y su negocio, no Python.

| Si piden... | Skill |
|---|---|
| empezar de cero, hacer todo el proceso, saber qué sigue | `ml-punta-a-punta` |
| aclarar qué se predice, para qué decisión y con qué métrica | `ml-definir-caso` |
| crear el proyecto o el repositorio, instalar lo que falta | `ml-preparar-proyecto` |
| conectarse a SAS, resolver un error de conexión o de contraseña | `ml-conectar-sas` |
| saber qué hay en una tabla, documentarla, buscar un dato | `ml-catalogar-tablas` |
| traer datos de SAS, usar un proyecto de Enterprise Guide (`.egp`) | `ml-extraer-datos` |
| crear variables, entrenar, comparar algoritmos | `ml-entrenar` |
| revisar un resultado, registrarlo, proponerlo para producción | `ml-revisar-registrar` |
| dejarlo corriendo solo: PC, Docker, Posit Connect, GitHub Actions | `ml-desplegar` |
| saber si el modelo sigue sirviendo, entender una alerta | `ml-monitorear` |
| entrenar de nuevo con datos recientes | `ml-reentrenar` |

### Reglas que no se saltan

1. **Contraseñas.** No abras ni muestres `.env`, `.authinfo`, `_authinfo` ni `sascfg_personal.py`.
   No pidas que escriban una contraseña en el chat: la persona la pone en `.env` con su editor.
2. **SAS es sólo para leer.** Consulta y extrae con `mlsas`, nunca con saspy directo.
3. **Nada de filas.** Trabaja con conteos y resúmenes. No muestres datos que identifiquen a alguien.
4. **No inventes** tablas ni columnas: búscalas con `mlsas catalogo buscar`.
5. **El modelo en producción lo aprueba una persona.** Prepara el cambio con `mlsas proponer`;
   `mlsas promover` lo ejecuta ella. No edites a mano `modelos/campeon*`, `datos/crudo` ni
   `catalogo/auto`.
6. **Los cambios van en una rama** y se revisan en un pull request.

### Subagentes

Puedes iniciarlos sin preguntar: `ml-datos-sas` (busca tablas, escribe y prueba programas SAS),
`ml-explorador` (explora los datos ya extraídos), `ml-modelador` (prueba variables y candidatos),
`ml-revisor` (revisa un modelo antes de proponerlo; nunca quien lo entrenó) y `ml-operaciones`
(programa la corrida y busca por qué falló). Si tu programa no los tiene, haz tú esa parte con la
skill del paso.
