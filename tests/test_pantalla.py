"""Ojos y manos de verdad sobre la pantalla virtual. Se salta donde falten Xvfb, i3, xdotool o GTK con AT-SPI.

JARVIS_PY_SISTEMA=/usr/bin/python3.12 si el python3 del sistema no es el que tiene «gi»."""
import shutil
import subprocess
import threading
import time
from types import SimpleNamespace as S

import pytest

from jarvis import config
from jarvis import virtual as V
from jarvis.escritorio import PY_SISTEMA, trozos_de_teclado
from jarvis.herramientas import Herramientas
from tests.test_herramientas import Ov

GI = "import gi;gi.require_version('Gtk','3.0');gi.require_version('Atspi','2.0');from gi.repository import Gtk,Atspi"
VENTANA = GI + """
w, b, e = Gtk.Window(title='Formulario'), Gtk.Box(orientation=1), Gtk.Entry()
w.add(b); b.add(Gtk.Label(label='Nombre')); b.add(e); g = Gtk.Button(label='Guardar'); b.add(g)
g.connect('clicked', lambda *_: w.set_title('Guardado ' + e.get_text())); w.show_all(); Gtk.main()"""


def hay():
    try:
        return V.Virtual.disponible() and shutil.which("xdotool") and not subprocess.run([PY_SISTEMA, "-c", GI], capture_output=True, timeout=10).returncode
    except (OSError, subprocess.TimeoutExpired):
        return False


def test_trozos():
    assert trozos_de_teclado("Él y Ñu ÁÉ") == ["É", "l y ", "Ñ", "u ", "ÁÉ"]
    assert "".join(trozos_de_teclado("a" * 60 + "Ñ\nb")) == "a" * 60 + "Ñ\nb" and max(map(len, trozos_de_teclado("a" * 60))) == 25


@pytest.fixture(scope="module")
def h(tmp_path_factory):
    if not hay():
        pytest.skip("sin pantalla virtual")
    V.DATOS, antes = tmp_path_factory.mktemp("datos"), V.DATOS
    cfg = {k: dict(v) for k, v in config.DEFECTO.items()}
    cfg["seguridad"]["confirmar"] = "minimo"
    v = V.Virtual()
    x = Herramientas(cfg, None, Ov(), None, lambda *a: True, threading.Event(), S(virtual=v, nav=None), S(sitio="fondo", quieta=threading.Event()))
    x._usa_virtual()
    p = subprocess.Popen([PY_SISTEMA, "-c", VENTANA], env=x.env, stderr=subprocess.DEVNULL)
    fin = time.time() + 10
    while "Guardar" not in x._ver_pantalla() and time.time() < fin:
        time.sleep(0.1)
    yield x
    p.kill()
    x.suelta(); v.cierra()
    V.DATOS = antes


@pytest.mark.parametrize("t", ["Hola, señor Ñandú 123", "ÁÉÍÓÚ áéíóú Üü ¿Qué? ¡Sí!", "a@b.es {x} [y] \\ | ~ # €", "«Ç» “hola” — ABC"])
def test_escribe_tal_cual(h, t):
    """xdotool escribía «ñandú» y «áéíóú»: sin mayúsculas en lo que no tiene tecla propia."""
    h._ver_pantalla()
    campo = next(i for i, e in enumerate(h.els, 1) if e["tipo"] == "campo")
    assert h._escribir(t, campo) == "Escrito"
    assert f"= «{t}»" in h._ver_pantalla()


def test_rellena_y_pulsa(h):
    h._ver_pantalla()
    n = {e["tipo"] if e["tipo"] == "campo" else e["nombre"]: i for i, e in enumerate(h.els, 1)}
    r, _ = h.usar("pasos", {"lista": [{"accion": "escribir", "id": n["campo"], "texto": "Íñigo"}, {"accion": "clic", "id": n["Guardar"]}]}, claude=True)
    assert r.startswith("Hecho todo") and "Guardado Íñigo" in h._ver_pantalla()
