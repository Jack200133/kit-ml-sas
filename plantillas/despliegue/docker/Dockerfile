# Imagen de la corrida periódica: Python, Java (saspy lo usa para conectarse por IOM) y el proyecto.
# Se construye desde la carpeta del proyecto:
#   docker compose -f despliegue/docker/compose.yaml build correr
# Red corporativa: certificados/LEEME.txt y los ARG de abajo.

ARG IMAGEN_BASE=python:{{version_python}}-slim-trixie

# ---------- 1. Certificados y Java ----------
FROM ${IMAGEN_BASE} AS base
ARG JAVA=default-jre-headless
ARG ESPEJO_APT=http://deb.debian.org

COPY despliegue/docker/certificados/ /usr/local/share/ca-certificates/mlsas/
RUN update-ca-certificates
ENV PIP_CERT=/etc/ssl/certs/ca-certificates.crt \
    REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt

# Sin fijar versión: Debian retira las viejas de sus espejos y la construcción fallaría.
# hadolint ignore=DL3008
RUN sed -i "s|http://deb.debian.org|${ESPEJO_APT}|g" /etc/apt/sources.list.d/debian.sources \
 && apt-get update \
 && apt-get install -y --no-install-recommends "${JAVA}" tini \
 && rm -rf /var/lib/apt/lists/* \
 && java -version

# ---------- 2. Paquetes de Python ----------
FROM base AS paquetes
ENV PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /construccion
RUN python -m venv /opt/venv
COPY despliegue/docker/requisitos.txt despliegue/docker/*.whl ./
RUN --mount=type=cache,target=/root/.cache/pip \
    /opt/venv/bin/pip install -r requisitos.txt

# ---------- 3. Imagen final, con un usuario sin privilegios ----------
FROM base AS final
RUN groupadd --gid 10001 mlsas \
 && useradd --uid 10001 --gid 10001 --no-log-init --create-home --shell /usr/sbin/nologin mlsas \
 && install -d -o mlsas -g mlsas /datos

COPY --from=paquetes /opt/venv /opt/venv
WORKDIR /proyecto
# Sólo entra lo que permite Dockerfile.dockerignore: nunca .env, datos ni reportes.
COPY . .

# Lo que está aquí manda sobre el .env que se monta, que puede traer rutas de Windows.
ENV PATH=/opt/venv/bin:$PATH \
    HOME=/home/mlsas \
    PYTHONUTF8=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    SAS_JAVA=/usr/bin/java \
    MLSAS_TRABAJO=/datos

USER 10001:10001

# tini reenvía la señal de detener y recoge los procesos que deja Java.
ENTRYPOINT ["/usr/bin/tini", "--", "python", "-m", "mlsas"]
CMD ["correr"]
