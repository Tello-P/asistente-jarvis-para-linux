"""Frases corrientes que se resuelven al instante, sin modelo (con él tardan de 2 a 5 s)."""
import json
import time
from types import SimpleNamespace as S

import pytest

from jarvis import herramientas as M
from jarvis import rapidas as R
from tests.test_herramientas import Ov


@pytest.fixture
def h(monkeypatch):
    hecho, avisos = [], []
    suena = [True]
    n = S(avisos=S(lista=lambda: avisos), tareas=S(activas=lambda: []), enseguida=lambda o, t, f, d="": hecho.append(t) or d or t)
    monkeypatch.setattr(R, "_volumen", hecho.append)
    return S(n=n, hecho=hecho, avisos=avisos, suena=suena, busca_app=lambda x: (x, 1.0 if x == "firefox" else 0.3),
             busca_ventana=lambda x, unica=False: 5 if x == "firefox" else None,
             usar=lambda q, a, **k: ("ok" if suena[0] else "Error: no", None))


@pytest.mark.parametrize("frase, hace", [
    ("¿Me abres Firefox?", "Abrir firefox"), ("Abre otra vez Firefox", "Abrir firefox"), ("Cierra Firefox", "Cerrar firefox"), ("Cierra esto", "Cerrar la ventana"),
    ("Escritorio 3", "Escritorio 3"), ("Pasa esta ventana al 3", "Mover la ventana al 3"), ("Pantalla completa", "Pantalla completa"), ("Más volumen", "+10%")])
def test_acciones(h, frase, hace):
    assert R.intenta(frase, h) is not None and h.hecho == [hace]


@pytest.mark.parametrize("frase", ["¿Qué hora tienes?", "¿Me dices la hora?", "¿Qué hora es ahora?", "¿A qué día estamos?", "¿Qué día de la semana es?", "¿Cómo está la batería?"])
def test_consultas(h, frase):
    assert R.intenta(frase, h)


@pytest.mark.parametrize("frase", ["Cierra la puerta", "Cierra sesión", "¿Cuánto queda?", "¿Qué hora es en Tokio?", "Recuerda que el viernes tengo dentista", "Baja un poco",
                                   "Pasa esta ventana al otro monitor", "¿Qué día es mañana?"])
def test_lo_dudoso_lo_piensa_el_modelo(h, frase):
    assert R.intenta(frase, h) is None and not h.hecho


def test_la_musica_solo_si_ya_habia(h):
    assert R.intenta("Pon música", h) == "Hecho." and R.intenta("Pasa de canción", h) == "Suena ok."
    h.suena[0] = False
    assert R.intenta("Pon música", h) is None and R.intenta("Pon la siguiente", h) is None
    assert R.intenta("Pausa la música", h) == "No hay música puesta."


def test_que_avisos_tengo(h, monkeypatch):
    monkeypatch.setattr(R.time, "time", lambda: time.mktime((2030, 5, 6, 10, 0, 0, 0, 0, -1)))
    l = time.localtime(time.mktime((2030, 5, 6, 10, 0, 0, 0, 0, -1)))
    real = time.localtime
    monkeypatch.setattr(R.time, "localtime", lambda t=None: l if t is None else real(t))
    assert R.intenta("¿Qué avisos tengo?", h) == "No tiene ninguno."
    en = lambda d, hh, m: time.mktime((2030, 5, d, hh, m, 0, 0, 0, -1))
    h.avisos += [(1, None, "regar"), (2, en(6, 13, 5), ""), (3, en(7, 1, 30), "llamar a Ana.")]
    assert R.intenta("¿Qué recordatorios tengo?", h) == \
        "Tiene 3: regar, la próxima vez que me encienda; un temporizador, a las 13:05; llamar a Ana, el martes 7 a la 1:30."
    assert R.intenta("¿Qué avisos tengo para hoy?", h) == "Tiene uno: un temporizador, a las 13:05."


def test_cerrar_un_programa_mira_el_programa_y_no_el_titulo(monkeypatch):
    """«Cierra Telegram» no puede cerrar el navegador porque tenga una pestaña que se llama así."""
    v = lambda i, clase, titulo: {"id": i, "window": i, "name": titulo, "window_properties": {"class": clase}}
    arbol = {"nodes": [v(1, "firefox", "Telegram Web"), v(2, "code", "a"), v(3, "code", "b"), v(4, "Gimp", "x")]}
    monkeypatch.setattr(M.Herramientas, "_i3msg", lambda h, *a: json.dumps(arbol))
    x = M.Herramientas({}, None, Ov(), None, None, None)
    assert x.busca_ventana("telegram") == 1 and x.busca_ventana("telegram", unica=True) is None
    assert x.busca_ventana("gimp", unica=True) == 4 and x.busca_ventana("code", unica=True) is None        # hay dos: ¿cuál?


def test_manda_en_otros_reproductores(monkeypatch):
    pedido = []

    def run(a, **k):
        pedido.append(a[1])
        return S(returncode=0, stdout="Under Pressure|Queen\n")
    monkeypatch.setattr(M.shutil, "which", lambda x: "/usr/bin/" + x)
    monkeypatch.setattr(M.subprocess, "run", run)
    x = M.Herramientas({}, None, Ov(), None, None, None)
    assert x._reproductor("pausa") == "hecho" and x._reproductor("siguiente") == "Under Pressure de Queen" and pedido == ["pause", "next", "metadata"]
    monkeypatch.setattr(M.subprocess, "run", lambda a, **k: S(returncode=1, stdout=""))
    assert x._reproductor("pausa") is None
    monkeypatch.setattr(M.shutil, "which", lambda x: None)
    assert x._reproductor("pausa") is None
