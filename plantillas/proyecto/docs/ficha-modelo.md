# Ficha del modelo: {{nombre}}

Para quien revisa, aprueba o audita el modelo sin haberlo construido. Se llena antes de proponer el
primero y se actualiza con cada cambio. Las cifras salen de
`reportes/entrenamiento/<version>/resumen.md`; la versión en uso está en `modelos/campeon.yaml`.

## Uso previsto

- **Para qué se usa y quién lo usa:** PENDIENTE
- **Para qué no se debe usar:** PENDIENTE
- **Quién decide al final, el modelo o una persona:** PENDIENTE

## Datos

- **Tablas de SAS y período:** PENDIENTE
- **Población, y quién queda fuera:** PENDIENTE
- **Con qué total cuadraron:** PENDIENTE (ver `decisiones.md`)

## Qué tan bien funciona

| | Validación | Prueba | Línea base en prueba |
|---|---|---|---|
| Métrica principal | | | |

- **Dónde falla más:** PENDIENTE
- **Cuándo no hay que creerle:** PENDIENTE (casos nuevos, poca historia, sucesos nunca vistos)

## Datos sensibles y trato justo

- **Columnas de datos personales, y si el modelo las usa:** PENDIENTE. Escribirlas en
  `datos.sensibles` sólo evita que los reportes las muestren; para que el modelo no las use van en
  `datos.excluir`.
- **Otras que podrían reemplazarlas** (la zona puede delatar el ingreso): PENDIENTE
- **¿Afecta a personas (crédito, empleo, salud, precios)?** PENDIENTE. Si es así, quién lo revisó en
  riesgos o cumplimiento, y cuándo.

## Riesgos

| Qué puede salir mal | Cómo se nota | Qué se hace |
|---|---|---|
| La fuente llega tarde o incompleta | `mlsas correr` termina con código 4 o avisa | esperar; no rellenar a mano |
| El negocio cambia y el modelo envejece | alerta del monitoreo | `mlsas reentrenar` y decide una persona |
| PENDIENTE | | |

## Operación

- **Dónde corre, a qué hora y con qué cuenta:** PENDIENTE (el nombre de la cuenta, nunca la clave)
- **Dónde se ven los registros y a quién avisa:** PENDIENTE
- **Cómo se detiene:** PENDIENTE
- **Cómo se vuelve al modelo anterior:**
  `mlsas promover --regresar --aprobado-por "NOMBRE" --motivo "..."`

## Responsables

| Papel | Quién |
|---|---|
| Usa el resultado | PENDIENTE |
| Lo mantiene | PENDIENTE |
| Aprueba los cambios | PENDIENTE |

## Historial de aprobaciones

Lo escribe el kit en `modelos/historial.md`.
