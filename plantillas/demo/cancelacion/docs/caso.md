# Caso: qué clientes van a cancelar

> Proyecto de práctica con datos inventados. Sirve de ejemplo de cómo queda esta hoja una vez llena.

## La decisión

Al empezar cada mes, Atención al cliente llama a los clientes con más riesgo de irse. Alcanza a
llamar a uno de cada diez, así que lo importante es **ordenarlos bien**.

Llamar a quien no se iba a ir cuesta una llamada. No llamar a quien se va cuesta el cliente.

## Qué se predice

| | |
|---|---|
| Objetivo | Si el cliente cancela en los 2 meses siguientes (1 sí, 0 no) |
| Una fila es | Un cliente activo al cierre de un mes |
| Cuándo se predice | El día 2, con el mes anterior ya cerrado |
| Hasta dónde | 2 meses |

## Con qué se compara

Hoy no hay ningún orden: se llama al azar. La línea base le da a todos la misma probabilidad.

La medida es el **AUC**: si se toma un cliente que canceló y otro que no, es la probabilidad de que
el modelo le haya dado más riesgo al que canceló. Adivinar da 0.50. Atención al cliente acepta desde
0.70; por debajo de 0.65 hay que avisar.

## Lo que hay que saber de los datos

- Lo que pasó con un cliente se sabe **2 meses después**. Por eso los dos últimos meses no sirven para
  entrenar, y `datos.maduracion` vale 2.
- El mes en que alguien cancela aparece con `ESTADO = 'C'`; después ya no aparece.
- El uso viene en una fila por dispositivo: hay que sumarlo antes de cruzar.
- Si un cliente no tiene registro de uso, se deja vacío. No es lo mismo que cero.
- El plan y la cuota se toman de la foto de cada mes, no de cómo está el cliente hoy.

## Fuera de este caso

- Qué ofrecerle a cada cliente. El modelo dice quién, no qué hacer.
- Por qué se va cada quien. Los datos dicen que canceló, no el motivo.
