"""Un servidor SAS de mentira para probar la conexión: entiende sólo los programas del kit.

Lo comparten los tres dobles: el paquete saspy falso, los objetos COM y el puente de Java. El
texto que «escribe SAS» es el que se espera de SAS, no uno observado en un servidor real.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import os
import re
import time

CODIFICACION = "cp1252"
SALUDO = (
    "\nWORKPATH=C:\\SASWork\\_TD1 WORKPATHEND=\nENCODING=wlatin1 ENCODINGEND=\n"
    "SYSVLONG=9.04.01M7P08062020 SYSVLONGEND=\nSYSJOBID=1234 SYSJOBIDEND=\nSYSSCP=WIN SYSSCPEND=\n"
)
MODOS = set(filter(None, os.environ.get("FALSO_MODO", "").split(",")))
_LITERAL = re.compile(r"'((?:[^']|'')+)'n")
_CERO = dt.datetime(1960, 1, 1)


def dias(a: int, m: int, d: int) -> float:
    return float((dt.date(a, m, d) - _CERO.date()).days)


def segundos(*partes: int) -> float:
    return (dt.datetime(*partes) - _CERO).total_seconds()


class Tabla:
    def __init__(self, columnas, filas, tipo="DATA", externa=False):
        self.columnas = columnas  # (nombre, tipo, largo, formato, etiqueta)
        self.filas = filas
        self.tipo = tipo
        self.externa = externa

    def indice(self, nombre):
        return [c[0].upper() for c in self.columnas].index(nombre.upper())


def tablas_iniciales():
    columnas = [
        ("ID", "num", 8, "", "Número"),
        ("COD", "char", 5, "$20.", ""),
        ("FECHA", "num", 8, "DATE9.", "Día"),
        ("ALTA", "num", 8, "DATETIME20.", ""),
        ("HORA", "num", 8, "TIME8.", ""),
        ("Nombre del cliente", "char", 40, "", ""),
    ]
    filas = [
        [1.0, "007", 0.0, segundos(2024, 2, 29, 23, 59, 59), 37_800.0, "Muñoz"],
        [4111111111111111.0, "NA", dias(9999, 12, 31), None, None, 'dijo "hola"'],
        [None, "", None, None, 0.0, "tab\taquí\nlínea"],
        [1234.123456789, "1e5", dias(1582, 10, 15), 0.5, 86_399.0, "ñandú €"],
    ]
    return {
        ("MILIB", "T"): Tabla(columnas, filas),
        ("MILIB", "VACIA"): Tabla(columnas, []),
        ("MILIB", "EXTERNA"): Tabla(columnas[:1], [[1.0]], externa=True),
        ("MILIB", "RARA"): Tabla([("F", "num", 8, "DATE9.", "")], [[99_999_999.0], [1.0]]),
        ("MILIB", "SOLA"): Tabla([("C", "char", 3, "", "")], [["a"], [""], ["b"]]),
    }


class Motor:
    def __init__(self):
        self.tablas = tablas_iniciales()
        self.archivos: dict[str, bytes] = {}
        self.enviados: list[str] = []
        self.fileref = ""

    @staticmethod
    def no_baja(contenido: bytes) -> bool:
        """El diccionario sí se puede bajar; la tabla con datos, no."""
        return "no_baja" in MODOS and b"Mu\xc3\xb1oz" in contenido

    # --- enviar -----------------------------------------------------------------------

    def ejecutar(self, codigo: str) -> str:
        """Ejecuta y devuelve la bitácora, con el código repetido como hace SAS."""
        self.enviados.append(codigo)
        if "CUELGA" in codigo:
            time.sleep(600)
        if "MUERE" in codigo:
            os._exit(5)
        eco = "".join(f"\n{i:<5}{r}" for i, r in enumerate(codigo.splitlines(), 1))
        try:
            return f"{eco}\n{self._correr(codigo)}\n"
        except KeyError as error:
            return f"{eco}\nERROR: File {error.args[0]}.DATA does not exist.\n"
        except ValueError as error:
            return f"{eco}\nERROR: {error}\n"

    def _correr(self, c: str) -> str:
        if "WORKPATH=" in c:
            return SALUDO
        if m := re.search(r"filename \S+ '((?:[^']|'')+)'", c):
            self.fileref = m[1].replace("''", "'")
        if "fdelete(" in c:
            self.archivos.pop(self.fileref, None)
            return ""
        if "FILEREF_EXISTS=" in c:
            contenido = self.archivos.get(self.fileref)
            esta = contenido is not None and not self.no_baja(contenido)
            return f"FILEREF_EXISTS={int(esta)} FILE_EXTEND=\n"
        if "INFOSTART=" in c:
            return "INFOSTART=\nINFONAME=Filename INFONAMEEND=\nINFOVAL=X INFOVALEND=\nINFOEND=\n"
        if "DATO_INVALIDO" in c:
            return "ERROR: Limit set by ERRORS= option reached.  Further errors not printed.\n"
        if "TABLE_EXISTS" in c:
            return f"TABLE_EXISTS= {int(('WORK', '_MLSAS_COPIA') in self.tablas)}\n"
        if "FORZAR_ERROR" in c:
            return "ERROR 22-322: Syntax error, expecting one of the following: ;.\n"
        if m := re.search(
            r"create table work\.(\w+) as (select .*? from dictionary.*?); quit", c, re.S
        ):
            self.tablas["WORK", m[1].upper()] = self._diccionario(m[2])
            return f"NOTE: Table WORK.{m[1].upper()} created.\n"
        if m := re.search(r"^data (\w+)\.(\w+);\n  length", c, re.M):
            return self._subir(m[1].upper(), m[2].upper(), c)
        if " file '" in c and "_mlsas_fin" in c:
            return self._escribir(c)
        if m := re.search(r"data work\.(\w+);\s+set (.*?)\);\s+format _all_", c, re.S):
            origen = self._elegir(m[2])
            sin = [(n, t, a, "", e) for n, t, a, _, e in origen.columnas]
            self.tablas["WORK", m[1]] = Tabla(sin, origen.filas)
            return ""
        if m := re.search(r"count\(\*\).*?from work\.(\w+);", c, re.S):
            return f"MLSAS_FILAS={len(self.tablas['WORK', m[1]].filas)} MLSAS_FIN\n"
        for nombre in re.findall(r"drop table work\.(\w+)", c):
            self.tablas.pop(("WORK", nombre.upper()), None)
        return ""

    def _tabla(self, libreria: str, nombre: str) -> Tabla:
        clave = (libreria.upper(), nombre.upper())
        if clave not in self.tablas:
            raise KeyError(".".join(clave))
        return self.tablas[clave]

    def _elegir(self, texto: str) -> Tabla:
        """``LIB.TABLA(keep=... where=(...)`` con condiciones ``COLUMNA > número``."""
        libreria, nombre = re.match(r"(\w+)\.(\w+)", texto).groups()
        t = self._tabla(libreria, nombre)
        keep = texto.split("keep=")[1].split("where=")[0]
        nombres = [n.replace("''", "'") for n in _LITERAL.findall(keep)]
        filas = t.filas
        if m := re.search(r"where=\((\w+) > (\d+)", texto):
            if m[1].upper() not in [c[0].upper() for c in t.columnas]:
                raise ValueError(f"Variable {m[1]} is not on file {libreria}.{nombre}.")
            i = t.indice(m[1])
            filas = [f for f in filas if f[i] is not None and f[i] > float(m[2])]
        orden = [t.indice(n) for n in nombres]
        return Tabla([t.columnas[i] for i in orden], [[f[i] for i in orden] for f in filas])

    # --- los programas del kit ----------------------------------------------------------

    def _escribir(self, c: str) -> str:
        t = self._elegir(re.search(r"set (.*?)\) end=_mlsas_fin", c, re.S)[1])
        destino = re.search(r"file '((?:[^']|'')+)'", c)[1].replace("''", "'")
        if "no_escribe" in MODOS and t.columnas[0][0] != "nombre":
            return "ERROR: Insufficient authorization to access X.\nMLSAS_FILAS=0 MLSAS_FIN\n"
        put = _LITERAL.findall(re.search(r"\n  put (.*?);", c, re.S)[1])
        assert [n.replace("''", "'") for n in put] == [col[0] for col in t.columnas]
        salida = io.StringIO()
        escritor = csv.writer(salida, delimiter="\t", lineterminator="\n")
        for fila in t.filas:
            textos = [self._texto(v) for v in fila]
            if textos == [""]:
                salida.write("\n")
            else:
                escritor.writerow(textos)
        contenido = b"\xef\xbb\xbf" + salida.getvalue().encode("utf-8")
        if "corta_archivo" in MODOS and t.columnas[0][0] != "nombre":
            contenido = contenido[: contenido.rstrip(b"\n").rfind(b"\n") + 1]
        self.archivos[destino] = contenido
        return f"NOTE: The file is: X\nMLSAS_FILAS={len(t.filas)} MLSAS_FIN\n"

    @staticmethod
    def _texto(v) -> str:
        if v is None:
            return "." if "punto" in MODOS else ""
        if isinstance(v, str):
            return re.sub(r"[\t\r\n]", " ", v)
        return str(int(v)) if v == int(v) else repr(v)

    def _subir(self, libreria: str, nombre: str, c: str) -> str:
        if libreria == "PROHIBIDA":
            return (
                "ERROR: User does not have appropriate authorization level for library PROHIBIDA.\n"
                "MLSAS_FILAS=0 MLSAS_FIN\n"
            )
        largos = re.search(r"  length (.*?);", c, re.S)[1]
        formatos = dict(re.findall(r"  format '((?:[^']|'')+)'n (\S+);", c))
        columnas = [
            (n, "char" if d.startswith("$") else "num", int(d.lstrip("$")), formatos.get(n, ""), "")
            for n, d in re.findall(r"'((?:[^']|'')+)'n (\$?\d+)", largos)
        ]
        filas = []
        if "infile" in c:
            origen = re.search(r"infile '((?:[^']|'')+)'", c)[1].replace("''", "'")
            texto = self.archivos[origen].decode("utf-8")
            for fila in csv.reader(io.StringIO(texto), delimiter="\t"):
                valores = []
                for (_, tipo, largo, *_), v in zip(columnas, fila or [""], strict=True):
                    if tipo == "num":
                        valores.append(float(v) if v else None)
                    else:
                        valores.append(v.encode(CODIFICACION)[:largo].decode(CODIFICACION))
                filas.append(valores)
        self.tablas[libreria, nombre] = Tabla(columnas, filas)
        return f"MLSAS_FILAS={len(filas)} MLSAS_FIN\n"

    def _diccionario(self, consulta: str) -> Tabla:
        libreria = re.search(r"libname='(\w+)'", consulta)
        tabla = re.search(r"memname='(\w+)'", consulta)

        def texto(*nombres):
            return [(n, "char", 40, "", "") for n in nombres]

        if "dictionary.libnames" in consulta:
            nombres = sorted(
                {"WORK", "SASHELP", "PROHIBIDA", "TRABAJO", *(lib for lib, _ in self.tablas)}
            )
            if "readonly" in consulta:
                return Tabla(
                    texto("nombre", "solo_lectura"),
                    [[n, "yes" if n == "SASHELP" else "no"] for n in nombres],
                )
            return Tabla(texto("nombre"), [[n] for n in nombres])
        propias = {n: t for (lib, n), t in sorted(self.tablas.items()) if lib == libreria[1]}
        if "dictionary.tables" in consulta:
            columnas = [
                *texto("nombre", "tipo"),
                ("filas", "num", 8, "", ""),
                *texto("etiqueta"),
                ("modificada", "num", 8, "DATETIME20.", ""),
            ]
            return Tabla(
                columnas,
                [
                    [
                        n,
                        t.tipo,
                        None if t.externa else float(len(t.filas)),
                        "",
                        segundos(2025, 7, 1, 8, 30),
                    ]
                    for n, t in propias.items()
                    if n != "_MLSAS_DIC"
                ],
            )
        columnas = [
            *texto("nombre", "tipo"),
            ("largo", "num", 8, "", ""),
            *texto("formato", "etiqueta"),
        ]
        elegida = propias.get(tabla[1])
        return Tabla(
            columnas,
            [[n, t, float(a), f, e] for n, t, a, f, e in (elegida.columnas if elegida else [])],
        )
