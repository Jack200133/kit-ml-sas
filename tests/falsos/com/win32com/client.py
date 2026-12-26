"""Lo mínimo de SASObjectManager y ADODB que usa saspy, sobre el motor falso."""

import types

from motor import MODOS, Motor


class _Texto:
    def __init__(self):
        self.motor, self.log = Motor(), ""

    def Submit(self, codigo):
        self.log += self.motor.ejecutar(codigo)
        if "data _saspy_sd2df;" in codigo:
            self.motor.tablas["WORK", "_SASPY_SD2DF"] = self.motor.tablas["WORK", "_MLSAS_COPIA"]

    def FlushLog(self, n):
        parte, self.log = self.log[:n], self.log[n:]
        return parte

    def FlushList(self, n):
        return ""

    def Reset(self):
        pass


class _Flujo:
    def __init__(self, archivos, ruta):
        self.archivos, self.ruta, self.i = archivos, ruta, 0

    def Read(self, n):
        if Motor.no_baja(self.archivos[self.ruta]):
            raise RuntimeError("com_error")
        parte = self.archivos[self.ruta][self.i : self.i + n]
        self.i += len(parte)
        return memoryview(parte)

    def Write(self, contenido):
        self.archivos[self.ruta] = bytes(contenido)

    def Close(self):
        pass


class _Archivos:
    def __init__(self, motor):
        self.motor = motor

    def AssignFileref(self, ref, motor, ruta, a, b):
        def abrir(modo):
            return _Flujo(self.motor.archivos, ruta)

        return (types.SimpleNamespace(FilerefName=ref, OpenBinaryStream=abrir),)

    def DeassignFileref(self, ref):
        pass


class _Espacio:
    UniqueIdentifier = "UNICO"

    def __init__(self):
        self.LanguageService = _Texto()
        self.FileService = _Archivos(self.LanguageService.motor)

    def Close(self):
        pass


_ESPACIOS = []


class _Fabrica:
    def CreateObjectByServer(self, nombre, sincrono, servidor, usuario, clave):
        if "sin_clase" in MODOS:
            raise RuntimeError("(-2147221005, 'Invalid class string', None, None)")
        if clave == "mala":
            raise RuntimeError(f'(-2147023570, The user "{usuario}" could not log on, {clave})')
        assert servidor.MachineDNSName and servidor.Port and usuario and clave
        _ESPACIOS.append(_Espacio())
        return _ESPACIOS[-1]


class _Filas:
    def __init__(self, nombres=(), filas=()):
        self.nombres, self.filas, self.i = list(nombres), list(filas), 0

    def Open(self, tabla, *_):
        t = _ESPACIOS[-1].LanguageService.motor.tablas["WORK", tabla.upper()]
        self.nombres, self.filas = [c[0] for c in t.columnas], t.filas

    @property
    def EOF(self):
        return self.i >= len(self.filas)

    def MoveFirst(self):
        if not self.filas:
            raise RuntimeError("Either BOF or EOF is True (3021)")
        self.i = 0

    def MoveNext(self):
        self.i += 1

    def Close(self):
        pass

    @property
    def Fields(self):
        fila = self.filas[self.i]
        return [
            types.SimpleNamespace(Name=n, Value=v)
            for n, v in zip(self.nombres, fila, strict=True)
        ]


class _Conexion:
    State = 0

    def Open(self, texto):
        self.State = 1

    def Close(self):
        self.State = 0

    def OpenSchema(self, tipo, criterio):
        t = _ESPACIOS[-1].LanguageService.motor.tablas["WORK", criterio[2].upper()]
        filas = [[c[0], c[3], 5 if c[1] == "num" else 129] for c in t.columnas]
        return _Filas(["COLUMN_NAME", "FORMAT_NAME", "DATA_TYPE"], filas)


class _Guardador:
    def AddObject(self, *_):
        pass

    def RemoveObject(self, *_):
        pass


_CLASES = {
    "SASObjectManager.ObjectFactoryMulti2": _Fabrica,
    "SASObjectManager.ServerDef": types.SimpleNamespace,
    "SASObjectManager.ObjectKeeper": _Guardador,
    "ADODB.Connection": _Conexion,
    "ADODB.RecordSet": _Filas,
}
dynamic = types.SimpleNamespace(Dispatch=lambda nombre: _CLASES[nombre]())
