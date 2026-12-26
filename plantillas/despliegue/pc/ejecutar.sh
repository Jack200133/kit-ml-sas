#!/usr/bin/env bash
# Corre "mlsas correr" con el Python del proyecto, guarda un registro y devuelve su código.
# Lo usan systemd, cron y launchd; también se puede correr a mano:  bash despliegue/pc/ejecutar.sh
# Lo que se agregue pasa a "mlsas correr". --programada la pone sólo el programador de tareas: con
# ella, "mlsas estado" distingue una corrida que salió sola de una prueba a mano.
#
# Registros:  .mlsas/registros/corrida-FECHA.log
# Códigos:    los de mlsas (0, 1, 2, 3, 4) y 124 si pasó el límite de tiempo.
# Variables:  MLSAS_PYTHON, MLSAS_LIMITE_MINUTOS (240), MLSAS_CONSERVAR_DIAS (90)
#
# macOS trae bash 3.2: nada de lo que se use aquí puede ser más nuevo.
set -u

raiz="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)" || exit 2
cd "$raiz" || exit 2

python="${MLSAS_PYTHON:-{{python}}}"
registros="$raiz/.mlsas/registros"
mkdir -p "$registros" || exit 2
log="$registros/corrida-$(date +%Y%m%d-%H%M%S)-$$.log"

anotar() { printf '%s [ejecutar.sh] %s\n' "$(date +%Y-%m-%dT%H:%M:%S)" "$1" >>"$log"; }

if [ ! -x "$python" ]; then
  anotar "ERROR: no existe $python. Vuelve a crear el entorno virtual."
  cat "$log" >&2
  exit 2
fi

# cron y launchd arrancan con un PATH mínimo.
export PATH="$PATH:/usr/local/bin:/usr/bin:/bin:/opt/homebrew/bin"
export PYTHONUTF8=1 PYTHONUNBUFFERED=1
set -- "$python" -m mlsas correr "$@"

limite="${MLSAS_LIMITE_MINUTOS:-240}"
if command -v timeout >/dev/null 2>&1; then
  set -- timeout --kill-after=60 "${limite}m" "$@"
elif command -v gtimeout >/dev/null 2>&1; then
  set -- gtimeout --kill-after=60 "${limite}m" "$@"
else
  anotar "AVISO: macOS no trae 'timeout'; esta corrida no tiene límite. Se instala con: brew install coreutils"
fi

anotar "Inicio: $*"
"$@" >>"$log" 2>&1 &
hijo=$!
# Sin esto, al detener este script Python y Java quedarían corriendo solos.
trap 'kill -TERM "$hijo" 2>/dev/null' TERM INT HUP
wait "$hijo"
codigo=$?
while kill -0 "$hijo" 2>/dev/null; do # una señal interrumpe "wait" antes de tiempo
  wait "$hijo"
  codigo=$?
done
trap - TERM INT HUP
anotar "Fin con código $codigo"

# cron manda por correo lo que se escribe aquí: sólo cuando hay algo que ver.
if [ "$codigo" -ne 0 ]; then
  {
    echo "Código de salida $codigo. Últimas líneas de $log:"
    tail -n 20 "$log"
  } >&2
fi

find "$registros" -name 'corrida-*.log' -type f -mtime +"${MLSAS_CONSERVAR_DIAS:-90}" -delete
exit "$codigo"
