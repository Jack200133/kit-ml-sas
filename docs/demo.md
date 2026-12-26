# Practicar sin SAS

El kit trae dos proyectos de práctica con datos inventados y un SAS simulado. Sirven para ver el recorrido completo antes de tocar tus datos: no piden cuenta, clave ni red.

| Proyecto | Qué hace | Tipo |
|---|---|---|
| `demanda` | pronostica las ventas de las próximas cuatro semanas de un distribuidor | pronóstico semanal |
| `cancelacion` | estima qué clientes van a cancelar un servicio | clasificación mensual |

Con el kit [instalado](instalacion.md), abre tu agente en una carpeta vacía y dile: **«Crea el demo de demanda y llévame por los ocho pasos»**. Si prefieres hacerlo tú, son estos comandos.

## 1. Crear el proyecto y traer los datos

```text
mlsas demo demanda practica
cd practica
mlsas extraer
mlsas datos validar
```

`extraer` corre los tres programas de `sas/historia/`, igual que lo haría con tu servidor, y guarda el resultado en `datos/`:

```text
01_ventas_semana.sas: VENTAS_SEMANA 11,502 filas (0.1 s)
02_malla.sas: SEMANAS 124 filas, SERIES 100 filas, MALLA 11,903 filas (0.0 s)
03_base.sas: BASE 11,903 filas (0.0 s)
```

## 2. Entrenar

```text
mlsas entrenar
```

Tarda menos de un minuto. Prueba dos modelos, elige el mejor y lo mide con semanas que no usó para elegir:

```text
**Cumple lo acordado.** WAPE 22.8% en prueba, contra 35.8% de la línea base
(repetir el mismo período del ciclo anterior): 36.3% menos error. Valor aceptable: 28.0%.
```

Tus números pueden variar un poco, porque los datos llegan hasta la semana en que lo corres. El reporte completo es `reportes/entrenamiento/…/reporte.html`; ábrelo en el navegador. En «Lo que pronostica» están los totales de las próximas cuatro semanas, al lado de los últimos reales: míralos antes de aprobar.

## 3. Aprobar

Entrenar no pone nada en uso. Eso lo decide una persona, con la versión que mostró el paso anterior:

```text
mlsas promover 20261226-050928 --aprobado-por "Ana Pérez" --motivo "Práctica"
```

En un proyecto de verdad esto se hace con un pull request. El agente puede prepararlo, pero no aprobarlo.

## 4. Correr

```text
mlsas correr
```

Es el único comando que se programa cada semana: extrae, predice, publica el resultado en una tabla de SAS y revisa cómo va el modelo. Córrelo dos veces: la segunda dice que ese corte ya está hecho y no repite nada.

## 5. Hacer pasar el tiempo

Agrega seis semanas de datos nuevos y vuelve a correr. Cambia las fechas: la primera es la de hoy más seis semanas; la segunda, la que te diga el primer comando. El punto quiere decir «esta carpeta».

```text
mlsas demo demanda . --solo-datos --hasta 2027-02-01
mlsas correr --corte 2027-01-25
```

Ahora sí hay ventas reales con qué comparar lo que se pronosticó:

```text
WAPE 25.2% (2027-01-04 a 2027-01-25); línea base 35.7%; límite 32.0%.
No hay que hacer nada: el modelo sigue dentro de lo acordado.
```

Aunque no haga falta, puedes pedir un modelo nuevo con `mlsas reentrenar --corte 2027-01-25`. Tarda uno o dos minutos, compara el nuevo con el actual y recomienda. Aquí dirá que mantengas el actual, porque el nuevo es la misma receta y no predice mejor. Un modelo nuevo no reemplaza al otro sólo por ser nuevo.

## Dónde quedó cada cosa

| Paso | Míralo en |
|---|---|
| 1. El caso y la métrica | `proyecto.yaml` |
| 2. Las reglas para el agente | `AGENTS.md` |
| 3. Los datos y lo que significan | `sas/historia/`, `catalogo/tablas/` |
| 4. Los modelos probados | `reportes/entrenamiento/` |
| 5. El modelo aprobado | `modelos/campeon/` |
| 6. Cada corrida | `reportes/corridas/` |
| 7. Cómo va el modelo | `reportes/monitoreo/` |
| 8. Si conviene cambiarlo | `modelos/candidatos/` |

`mlsas estado` dice en cuál vas y qué sigue. Para probar algo distinto, cambia una variable en `src/variables.py` y entrena otra vez. Cuando termines, borra la carpeta: no queda nada más.

## Qué no demuestra

- **El SAS simulado no es SAS.** Entiende las consultas `PROC SQL` de los ejemplos, no el lenguaje completo. Un programa que ahí falla puede estar bien, y al revés.
- **Los datos inventados son más limpios que los tuyos.** Que el modelo le gane a la línea base aquí no dice nada de tu caso.

Para usar tus datos, sigue con [Conectar con SAS](conexion-sas.md).
