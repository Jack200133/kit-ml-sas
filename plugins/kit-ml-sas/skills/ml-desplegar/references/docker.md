# Correr en Docker

La imagen lleva Python, Java, el proyecto y el modelo aprobado. Corre una vez y termina; el horario lo pone el servidor.

## Requisitos

- Un servidor **que llegue a SAS** y tenga Docker con Compose v2 (`docker compose version`).
- `SAS_METODO=iom` probado antes desde la PC: `mlsas sas probar`. `com` no existe en Linux.
- En Windows, Docker Desktop es de pago para empresas de 250 personas o más, o que facturan más de 10 millones de dólares al año. En un servidor Linux, Docker Engine es gratis.

## Pasos

Desde la carpeta del proyecto:

```text
mlsas desplegar docker
```

1. **En `.env`** (se monta al correr; no entra en la imagen): `SAS_METODO=iom`, `SAS_HOST`, `SAS_PUERTO`, `SAS_USUARIO` y los avisos. `SAS_AUTHKEY` no sirve aquí.
2. **La clave** la escribe la persona en `despliegue/docker/claves/sas_clave.txt`. Git ignora esa carpeta y la imagen no la incluye. Hace falta aunque sólo se practique: Compose no arranca si falta.
3. Construir, probar y mirar:

```text
docker compose -f despliegue/docker/compose.yaml build correr
docker compose -f despliegue/docker/compose.yaml run --rm correr sas probar
docker compose -f despliegue/docker/compose.yaml run --rm correr
docker compose -f despliegue/docker/compose.yaml run --rm correr estado
```

Lo que va después de `correr` es un comando de `mlsas`. El código de salida es el suyo.

4. **Programarlo** en el servidor. La persona lo confirma. En cron, con la ruta completa:

```text
37 6 * * 1-5  cd /ruta/del/proyecto && docker compose -f despliegue/docker/compose.yaml run --rm -T correr
```

`-T` es necesario sin terminal. En Windows es una tarea del Programador con ese mismo comando.

## Dónde quedan los datos

En el volumen `datos`, montado en `/datos`: datos, reportes, registros y lo que ya se corrió. **`docker compose down -v` lo borra.**

Para verlos como archivos, crea `despliegue/docker/.env` en el servidor:

```text
MLSAS_DATOS=/srv/mlsas/datos
MLSAS_UID=1001
MLSAS_GID=1001
TZ=America/Mexico_City
```

Los números son los de `id -u` e `id -g` de quien es dueño de la carpeta. Cambia `TZ` por la tuya: con UTC, el cierre del período puede adelantarse unas horas.

## Red corporativa

- **Proxy:** define `HTTP_PROXY`, `HTTPS_PROXY` y `NO_PROXY` antes de construir. No quedan en la imagen.
- **Certificado propio:** guarda el raíz de la empresa como `.crt` en `despliegue/docker/certificados/`.
- **Sin salida a internet:** construye en un equipo que sí tenga, y pásala con `docker save` y `docker load`, o por el registro interno. `MLSAS_IMAGEN` cambia el nombre.

## MLflow para el equipo (opcional)

```text
docker compose -f despliegue/docker/compose.yaml up -d mlflow
```

Queda en `http://localhost:5000`, sólo desde ese equipo porque no pide clave. Quien registra modelos pone `MLFLOW_TRACKING_URI=http://localhost:5000`.

## Cómo saber que corre

`run --rm correr estado`, como arriba, muestra el último corte y su resultado. Lo que imprime cada corrida va a la salida del programador: guárdala en un archivo o deja que cron la mande por correo.

## Errores comunes

| Se ve | Pasa | Haz esto |
|---|---|---|
| `bind source path does not exist: …sas_clave.txt` | falta el archivo de la clave | que la persona lo cree. Con `…/.env` es lo mismo: falta ese archivo |
| `No hay permiso para … /proyecto/.env` | el archivo es privado y el contenedor usa otro usuario | define `MLSAS_UID`, `MLSAS_GID` y `MLSAS_DATOS` como arriba; no abras `.env` a todos |
| `CERTIFICATE_VERIFY_FAILED` al construir | la red revisa las conexiones | el certificado, como arriba |
| `apt` o `pip` sin respuesta al construir | no hay salida a internet | proxy, o construir en otro equipo |
| código 4: no se llega al servidor | el contenedor no tiene la ruta o el nombre | prueba con el nombre completo del servidor; revisa el firewall desde ese host |
| `no space left on device` | imágenes viejas | `docker image prune` |
| `no such service` al construir | falta el nombre | `build correr` |

## Cuando se aprueba otro modelo

El modelo va dentro de la imagen: hay que construirla otra vez.

```text
git pull
mlsas desplegar docker
docker compose -f despliegue/docker/compose.yaml build correr
```

El segundo comando ajusta las versiones de los paquetes a las del modelo nuevo.

## Límites

Se probó con el SAS simulado, sin red y con un usuario sin privilegios. La conexión IOM desde el contenedor a un servidor real se comprueba con `sas probar`.
