---
name: ml-punta-a-punta
description: "Lleva un modelo de machine learning de principio a fin con datos de SAS: definir el caso, preparar el repositorio, conectar y documentar las tablas, entrenar, revisar, desplegar, monitorear y reentrenar. Úsala cuando alguien quiera crear un modelo, un pronóstico, un puntaje o una predicción; cuando retome una carpeta que tiene proyecto.yaml; o cuando pregunte en qué va, qué sigue o por dónde empezar, aunque no diga «machine learning»."
license: MIT
compatibility: "Necesita Python 3.11 o más y el comando mlsas (kit-ml-sas). Sirve en Claude Code, Codex y GitHub Copilot."
metadata:
  paso: "1 a 8"
---

# Modelo de punta a punta

Lleva el proyecto un paso adelante cada vez. Lo hecho vive en archivos, no en la conversación: cualquier persona o agente puede seguir donde quedó el anterior.

## Cómo trabajar

1. **Ubícate.** En la carpeta del proyecto corre `mlsas estado`. Muestra los ocho pasos con su evidencia y, al final, qué sigue y con qué skill.
   - Sin `proyecto.yaml`, el proyecto no existe todavía: empieza por `ml-definir-caso`.
   - Si no existe el comando `mlsas`, instálalo con `ml-preparar-proyecto`.
   - Si arriba dice «Datos inventados» y la persona cree que es su SAS, díselo antes de seguir: todo lo que salga es un ensayo.
   - Lee `docs/decisiones.md`: dice qué se probó y por qué se descartó.
2. **Dilo en una frase**: en qué va, qué sigue y qué necesitas de la persona.
3. **Usa la skill de ese paso** y termínalo antes de abrir otro.
4. **Comprueba** con `mlsas estado` que quedó hecho, y anota en `docs/decisiones.md` lo que se decidió y quién lo decidió.
5. **Detente donde decide una persona.** Si sigues de largo, el modelo termina contestando una pregunta que nadie hizo, o en uso sin que nadie se haga cargo.

| Paso | Skill | Queda hecho cuando | Decide una persona |
|---|---|---|---|
| 1. Definir el caso y la métrica | `ml-definir-caso` | `mlsas caso` termina sin errores | qué se predice, para qué, qué error es aceptable |
| 2. Repositorio y reglas | `ml-preparar-proyecto` | hay git, `AGENTS.md` y `.env` | quién entra y quién aprueba |
| 3. Conectar los datos | `ml-conectar-sas`, `ml-catalogar-tablas`, `ml-extraer-datos` | hay un corte extraído y validado | qué tablas se pueden usar |
| 4. Entrenar y comparar | `ml-entrenar` | hay un candidato con su reporte | |
| 5. Revisar y registrar | `ml-revisar-registrar` | hay un modelo aprobado | **si ese modelo se usa** |
| 6. Desplegar | `ml-desplegar` | la corrida programada terminó sola una vez | dónde corre y a qué hora |
| 7. Monitorear | `ml-monitorear` | hay reporte del último corte | qué hacer con una alerta |
| 8. Reentrenar | `ml-reentrenar` | la decisión quedó escrita | **si se cambia el modelo** |

## Reglas para todos los pasos

- **Los números salen de los comandos.** Cita la ruta del reporte de donde tomaste cada cifra. Si algo no se midió, dilo así.
- **No muestres filas de datos ni claves.** Lo que imprime un comando llega al modelo de lenguaje y puede quedar guardado fuera de la empresa. Trabaja con conteos, promedios y nombres de columnas; los comandos de `mlsas` ya lo hacen. Si piden «la lista» de predicciones, di en qué archivo quedó y cómo abrirlo (skill `ml-desplegar`).
- **No pongas un modelo en uso.** Puedes prepararlo todo (`mlsas proponer`), pero `mlsas promover` y unir el pull request le tocan a quien aprueba, aunque te digan «hazlo tú»: dale el comando listo para copiar.
- **Pregunta poco y con propuesta.** Máximo tres preguntas por turno, cada una con la opción que recomiendas. La persona suele saber mucho de su negocio y de SAS, y poco de Python: explica cada término nuevo la primera vez.
- **Que gane la línea base también es un resultado.** Si una regla simple acierta igual, dilo: ahorra meses de mantenimiento.

## Cuándo usar un subagente

Sirve para lo que trae mucho texto (bitácoras, catálogos) y para revisar con ojos nuevos.

| Trabajo | Subagente |
|---|---|
| Buscar tablas, escribir y probar programas SAS | `ml-datos-sas` |
| Explorar los datos ya extraídos | `ml-explorador` |
| Probar variables y candidatos | `ml-modelador` |
| Revisar un modelo antes de aprobarlo | `ml-revisor` |
| Programar la corrida o buscar por qué falló | `ml-operaciones` |

Pueden aparecer con prefijo (`kit-ml-sas:ml-revisor`). Si tu programa no los tiene, sigue tú la skill de ese paso y dilo. Las preguntas a la persona hazlas tú: un subagente no puede hablar con ella.

## Si sólo quieren verlo funcionar

`mlsas demo` crea un proyecto de práctica con datos inventados y sin SAS: extrae, entrena, aprueba, predice y monitorea en un par de minutos. Es la mejor forma de explicar el proceso antes de pedir accesos.

## Cómo cerrar cada turno

Tres líneas: qué quedó hecho (con la ruta del reporte), qué no se probó, y qué sigue o qué decisión falta.
