import json
import socket

from .config import SOCKET


def pide(m, espera=10):
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(espera)
        s.connect(str(SOCKET))
        s.sendall(json.dumps(m).encode() + b"\n")
        return json.loads(s.makefile("rb").readline() or b'{"error":"sin respuesta"}')
