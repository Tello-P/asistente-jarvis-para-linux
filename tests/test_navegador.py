"""El navegador de Jarvis con páginas de verdad. Se salta donde no haya Playwright, Chromium y pantalla."""
import os
import shutil
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytest.importorskip("playwright")
from jarvis import navegador as W  # noqa: E402

CHROMIUM = os.environ.get("JARVIS_CHROMIUM") or next(filter(None, map(shutil.which, (*W.PROGRAMAS, "/opt/pw-browsers/chromium"))), None)
pytestmark = pytest.mark.skipif(not CHROMIUM or not os.environ.get("DISPLAY"), reason="sin Chromium o sin pantalla")

BUSCA = "<button onclick=\"fetch('/lento').then(r => r.text()).then(t => document.body.append('Resultado ' + t))\">Busca</button>"
PAGINAS = {
    "/spa": f"<title>spa</title>{BUSCA}",
    "/sondeo": "<title>sondeo</title><button onclick=\"document.body.append('pulsado')\">Ya</button><script>setInterval(() => fetch('/api'), 150)</script>",
    "/nueva": "<title>uno</title><a href=/spa target=_blank>Abre</a>",
    "/formulario": "<title>f</title><form action=/spa><label>Nombre <input name=n></label><select name=s aria-label=Color><option>Rojo<option>Azul</select><button>Enviar</button></form>",
}


@pytest.fixture(scope="module")
def web():
    class M(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/lento":
                time.sleep(1)
            b = PAGINAS.get(self.path.split("?")[0], "listo").encode()
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(b))); self.end_headers()
            self.wfile.write(b)
        def log_message(self, *a): pass
    s = ThreadingHTTPServer(("127.0.0.1", 0), M)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}"
    s.shutdown()


@pytest.fixture(scope="module")
def n(tmp_path_factory):
    antes, W.PERFIL = W.PERFIL, Path(tmp_path_factory.mktemp("perfil"))
    x = W.Navegador({"donde": "escritorio", "programa": CHROMIUM}, None)
    yield x
    x.corre(x.cierra())
    W.PERFIL = antes


def boton(p, nombre):
    return next(i for i, (_, e) in p.els.items() if e["nombre"] == nombre)


def test_espera_al_resultado_de_un_clic(n, web):
    """Antes volvía a los 0,4 s con la página sin el resultado, y había que leerla otra vez."""
    p = n.corre(n.nueva())
    assert "Resultado" not in n.corre(n.ir(p, web + "/spa"))
    assert "Resultado listo" in n.corre(n.clic(p, boton(p, "Busca")))


def test_una_pagina_que_no_para_de_preguntar_no_agota_el_tiempo(n, web):
    p = n.corre(n.nueva())
    n.corre(n.ir(p, web + "/sondeo"))
    t = time.time()
    assert "pulsado" in n.corre(n.clic(p, boton(p, "Ya"))) and time.time() - t < 1.8


def test_pestana_nueva_y_formulario(n, web):
    p = n.corre(n.nueva())
    n.corre(n.ir(p, web + "/nueva"))
    assert "Página: «spa»" in n.corre(n.clic(p, boton(p, "Abre")))
    n.corre(n.ir(p, web + "/formulario"))
    assert n.corre(n.escribir(p, boton(p, "Nombre"), "Ana", False)) == "Escrito"
    assert n.corre(n.escribir(p, boton(p, "Color"), "Azul", False)) == "Escrito"
    assert "n=Ana&s=Azul" in n.corre(n.clic(p, boton(p, "Enviar")))
