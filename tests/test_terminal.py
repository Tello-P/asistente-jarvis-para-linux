"""Las órdenes de terminal, con el demonio y sin él."""
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from jarvis.memoria import Memoria

RAIZ = Path(__file__).parent.parent


@pytest.fixture
def jarvis(tmp_path):
    def f(*a):
        r = subprocess.run([sys.executable, "-m", "jarvis", *a], cwd=RAIZ, capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL,
                           env={**os.environ, "JARVIS_DATOS": str(tmp_path), "JARVIS_CONFIG": str(tmp_path / "config.toml"), "XDG_RUNTIME_DIR": str(tmp_path)})
        assert "Traceback" not in r.stderr, r.stderr
        return r.returncode, (r.stdout + r.stderr).strip()
    return f


def test_recien_instalado(jarvis, tmp_path):
    assert jarvis("memoria") == (0, "Aún no recuerdo nada") and jarvis("avisos") == (0, "No hay ninguno")
    assert not (tmp_path / "memoria.db").exists()       # mirar no crea una base vacía
    assert jarvis("olvida", "3") == (0, "No existe")


def test_errores_que_se_entienden(jarvis):
    for a, dice in ((("olvida",), "Falta el número"), (("olvida", "x"), "Falta el número"), (("di",), "Falta la orden"),
                    (("estad",), "¿Querías decir «jarvis estado»?"), (("estado",), "no está en marcha")):
        cod, t = jarvis(*a)
        assert cod == 1 and dice in t, a
    assert jarvis()[0] == 0 and "jarvis registro" in jarvis("--help")[1]


def test_memoria_y_avisos_sin_demonio(jarvis, tmp_path):
    m = Memoria(tmp_path / "memoria.db", {}, lambda t: [1.0, 0.0])
    m.guardar("Vivo en Cádiz"); b = m.guardar("Vivo en Soria")      # el segundo jubila al primero
    i = m.avisar("llamar", time.time() + 3600)
    m.cola.join()
    assert "Soria" in jarvis("memoria")[1] and "Cádiz" not in jarvis("memoria")[1]
    assert "llamar" in jarvis("avisos")[1]
    assert jarvis("avisos", "quita", str(i))[1] == "Quitado" and not m.avisos()
    assert jarvis("olvida", str(b))[1] == "Olvidado" and not m.recuerdos()
    assert not m.db.execute("SELECT 1 FROM enlaces WHERE memoria=?", (b,)).fetchone()


def test_con_demonio_se_lo_pide_a_el(jarvis, tmp_path):
    pedido = []
    s = socket.socket(socket.AF_UNIX)
    s.bind(str(tmp_path / "jarvis.sock")); s.listen()

    def sirve():
        for r in ({"texto": "Olvidado"}, {"error": "vaya"}):
            c, _ = s.accept()
            pedido.append(json.loads(c.makefile().readline()))
            c.sendall(json.dumps(r).encode() + b"\n"); c.close()
    threading.Thread(target=sirve, daemon=True).start()
    assert jarvis("olvida", "7") == (0, "Olvidado") and jarvis("di", "hola", "tú") == (1, "vaya")
    assert pedido == [{"op": "olvida", "texto": "7"}, {"op": "di", "texto": "hola tú"}]
    s.close()
