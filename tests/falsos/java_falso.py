"""Ocupa el lugar de Java y del puente de saspy: habla su protocolo de sockets, sin SAS."""

import os
import re
import socket
import sys
import time

from motor import MODOS, Motor

if "-version" in sys.argv:
    sys.stderr.write('openjdk version "21.0.1"\n')
    sys.exit(0)


def opcion(nombre):
    return sys.argv[sys.argv.index(nombre) + 1]


def conectar(nombre):
    return socket.create_connection(("127.0.0.1", int(opcion(nombre))))


# Java toma cada clase del primer .jar que la trae; el de un saspy viejo no conoce -cancelport.
puentes = [j for j in opcion("-classpath").split(os.pathsep) if j.endswith("saspyiom.jar")]
puente = next(filter(os.path.isfile, puentes), None)
if "java_atascado" in MODOS or (puente and "viejo" in puente):
    time.sleep(600)  # arranca y nunca se conecta con saspy
if "java_muere" in MODOS or not puente:
    sys.stderr.write("Error: Could not find or load main class pyiom.saspy2j\n")
    sys.exit(1)
entrada, salida, bitacora = (conectar(x) for x in ("-stdinport", "-stdoutport", "-stderrport"))
pendiente = b""


def leer_mas():
    global pendiente
    datos = entrada.recv(65_536)
    if not datos:
        sys.exit(0)
    pendiente += datos


while b"\n" not in pendiente:
    leer_mas()
clave, pendiente = pendiente.split(b"\n", 1)
cancelar = conectar("-cancelport")
if clave == b"mala":
    mensaje = f'The user ID "{opcion("-user")}" or the password is incorrect.'
    bitacora.sendall(f"We failed in getConnection\n{mensaje}\n".encode())
    time.sleep(1)  # Java tarda en apagarse; saspy no lee lo que dejó escrito uno ya muerto
    os._exit(1)
motor = Motor()
previo = ""


def respuesta_sd2df(codigo):
    """Lo que saspy pregunta para leer una tabla con su método normal."""
    t = motor.tablas.get(("WORK", "_MLSAS_COPIA"))
    if "VARNUMS=" in codigo:
        nombres = "\n".join(c[0] for c in t.columnas)
        tipos = "\n".join("N" if c[1] == "num" else "C" for c in t.columnas)
        return (
            f"LRECL= 100\nVARNUMS= {len(t.columnas)}\nVARLIST=\n{nombres}\nVARTYPE=\n{tipos}\n",
            b"",
        )
    if "FMT_CATS=" in codigo:
        return "FMT_CATS=\n" + "\n".join("BEST" if c[1] == "num" else "$" for c in t.columnas) + (
            "\n"
        ), b""
    if "dlm='02'x" in codigo:
        filas = b"".join(
            "\x02".join("." if v is None else motor._texto(v) for v in fila).encode()
            + b"\x02\x01\n"
            for fila in t.filas
        )
        return "", filas
    return None


while True:
    m = re.search(rb"tom says EOL=([\s\S]{33})", pendiente)
    if not m:
        leer_mas()
        continue
    crudo, marca, pendiente = pendiente[: m.start()], m[1], pendiente[m.end() :]
    if marca.startswith(b"ENDSAS"):
        sys.exit(0)
    if marca.startswith(b"ASYNCH"):
        previo = crudo.decode()
        continue
    if marca.startswith(b"DNLOAD"):
        salida.sendall(motor.archivos[motor.fileref])
        continue
    if marca.startswith(b"UPLOAD"):
        falta, partes = int(crudo.split()[-1]), []
        while falta:
            partes.append(salida.recv(min(falta, 65_536)))
            falta -= len(partes[-1])
        motor.archivos[motor.fileref] = b"".join(partes)
        continue
    if not marca.startswith(b"\nE3969"):
        continue
    codigo, previo = previo + crudo.decode("utf-8", "replace"), ""
    if "CORTA_SESION" in codigo:
        os._exit(5)
    especial = respuesta_sd2df(codigo)
    texto, datos = especial if especial else (motor.ejecutar(codigo), b"")
    salida.sendall(datos + marca)
    fin = marca[1:].decode()
    bitacora.sendall(f"\n{texto}\n3   %put {fin};\n{fin}\n".encode())
