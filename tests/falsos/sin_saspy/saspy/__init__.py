"""Un saspy de mentira con los mismos miembros que usa el kit, y sus malas costumbres."""

import logging
import os
import sys
import time
import types

from motor import CODIFICACION, MODOS, Motor

from .sasexceptions import SASIOConnectionTerminated

logger = logging.getLogger("saspy")
logger.addHandler(logging.StreamHandler(sys.stdout))
logger.setLevel(logging.INFO)


class SASsession:
    def __init__(self, cfgfile, cfgname="", prompt=True, results="", **credenciales):
        espacio = {}
        with open(cfgfile, encoding="utf-8") as archivo:
            texto = archivo.read()
        exec(texto, espacio)
        cfg = espacio[cfgname or espacio["SAS_config_names"][0]]
        if espacio.get("SAS_config_options", {}).get("lock_down", True):
            credenciales = {k: v for k, v in credenciales.items() if not cfg.get(k)}
        usuario, clave = ((cfg | credenciales).get(k, "") for k in ("omruser", "omrpw"))
        assert prompt is False
        if not usuario:
            raise RuntimeError("No SAS OMR User id provided.")
        assert not clave or clave not in texto or "omrpw" in cfg, "clave en la configuración"
        assert "SAS_CLAVE" not in os.environ or "omrpw" in cfg, "clave en el entorno de Java"
        print(f"conectando a {cfg.get('iomhost')} como {usuario} con {clave}")
        if "cuelga_al_abrir" in MODOS:
            time.sleep(600)
        if "java_muere" in MODOS:
            logger.fatal(f"Attempted to run program X with ['-user', {usuario!r}]")
            raise SASIOConnectionTerminated()
        if clave == "mala":
            logger.fatal(f'The user ID "{usuario}" or the password is incorrect.')
            raise SASIOConnectionTerminated()
        self.motor = Motor()
        self.sascfg = types.SimpleNamespace(mode="IOM")
        self._io = types.SimpleNamespace(sascfg=types.SimpleNamespace(encoding=CODIFICACION))
        self.sasver, self.sascei = "9.04.01M7P08062020", "wlatin1"
        self.workpath, self.hostsep = "C:\\SASWork\\_TD1\\", "\\"
        self.check_error_log = False

    def submit(self, codigo, results=""):
        try:
            codigo.encode(CODIFICACION)
        except UnicodeEncodeError:
            time.sleep(600)  # el puente de Java no contesta nunca
        if "CORTA_SESION" in codigo:
            raise SASIOConnectionTerminated()
        return {"LOG": self.motor.ejecutar(codigo), "LST": ""}

    def download(self, local, remoto):
        if Motor.no_baja(self.motor.archivos[remoto]):
            return {"Success": False, "LOG": ""}
        with open(local, "wb") as salida:
            salida.write(self.motor.archivos[remoto])
        return {"Success": True, "LOG": ""}

    def upload(self, local, remoto):
        with open(local, "rb") as entrada:
            self.motor.archivos[remoto] = entrada.read()
        return {"Success": True, "LOG": ""}

    def sd2df(self, tabla, libreria):
        import pandas as pd

        t = self.motor.tablas[libreria.upper(), tabla]
        return pd.DataFrame(t.filas, columns=[c[0] for c in t.columnas])

    def endsas(self):
        print("cerrada")
