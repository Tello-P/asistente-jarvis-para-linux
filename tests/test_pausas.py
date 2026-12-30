"""Pausas al hablar: no cortar al usuario, y no hacer esperar a las órdenes cortas."""
import threading
import time
from types import SimpleNamespace as S

import pytest

from jarvis import config
from jarvis.herramientas import Herramientas
from jarvis.voz import Dicho
from tests.test_coordinador import arranca, c, en_marcha  # noqa: F401
from tests.test_fondo import espera, n  # noqa: F401

LARGO = "eh otra cosa cuánto contexto eres capaz de guardar es decir si yo te digo algo hoy"


@pytest.fixture
def v(c):
    """Con oído, y un modelo que contesta en 0,1 s: lo que tarde de más es espera."""
    c.oido = S(seg=S(segundos=0))
    c.cfg["voz"].update(pausa_s=0.4, adelanta_s=0.2, pausa_larga_s=0.9, silencio_s=0.6, medias_s=1.5)
    c.pensadas, c.cuando = [], []

    def piensa(texto):
        c.pensadas.append(str(texto))
        if c.cancel.wait(0.1):
            raise config.Cancelado()
        return f"Respuesta a {len(texto.split())} palabras."
    c.piensa = piensa
    c.voz.decir = lambda t: (c.dichas.append(t), c.cuando.append(time.time()))
    arranca(c)
    return c


def dice(c, texto, dura=0.0):
    """El usuario habla `dura` segundos y calla; su frase llega al cortarse."""
    desde = time.time()
    c.oido.seg.segundos = dura or 0.01
    time.sleep(dura)
    c.pensando_frase = True
    c.oido.seg.segundos = 0
    anterior, c.t_frase = c.t_frase, time.time()
    c.entiende(Dicho(texto), desde, anterior)
    c.pensando_frase = False
    return c.t_frase


def test_una_orden_corta_no_espera(v):
    t = dice(v, "¿Cuál es la capital de Francia?")
    espera(lambda: v.dichas)
    assert v.cuando[0] - t < 0.35


def test_hablando_largo_espera_la_pausa_y_lo_junta(v):
    dice(v, LARGO)
    time.sleep(0.5)                     # el modelo ya ha contestado, pero el usuario solo estaba pensando
    assert v.pensadas and not v.dichas
    t = dice(v, "y mañana te pregunto por ello", 0.6)
    espera(lambda: v.dichas)
    assert v.pensadas[-1] == f"{LARGO} y mañana te pregunto por ello" and len(v.dichas) == 1
    assert v.cuando[0] - t >= 0.7       # y lo juntado conserva el margen
    time.sleep(0.2)
    assert v.cola.empty() and len(v.dichas) == 1


def test_no_contesta_encima_aunque_la_primera_parte_fuera_corta(v):
    dice(v, "Vale, está muy bien")
    dice(v, "pero hay veces que me cortas", 0.8)        # al hablar, la respuesta ya estaba lista
    espera(lambda: v.dichas)
    assert v.pensadas[-1] == "Vale, está muy bien pero hay veces que me cortas" and len(v.dichas) == 1


def test_no_encarga_media_frase(v):
    lanzadas = []
    v.tareas.lanza = lambda orden, *a, **k: lanzadas.append(orden) or S(id=1)
    v.dificil = lambda t: False

    def piensa(texto):
        v.h.usar("en_pantalla", {"tarea": str(texto), "titulo": "x"})
        return "Voy."
    v.piensa = piensa
    dice(v, LARGO)
    time.sleep(0.4)
    dice(v, "en la otra ventana", 0.5)
    espera(lambda: v.dichas)
    assert lanzadas == [f"{LARGO} en la otra ventana"]


def test_lo_juntado_que_queda_colgando_tambien_espera(v):
    dice(v, LARGO)
    dice(v, "y cómo es de", 0.2)
    time.sleep(0.9)
    assert v.a_medias.endswith("y cómo es de") and not v.dichas
    dice(v, "fiable", 0.2)
    espera(lambda: v.dichas)
    assert v.pensadas[-1] == f"{LARGO} y cómo es de fiable"


def test_un_encargo_que_acaba_no_se_cuela_en_la_pausa(v):
    v.oido.seg.segundos = 1
    v.avisa(S(orden="x", privada=False), "He terminado la descarga.")
    time.sleep(0.2)
    dice(v, LARGO)
    time.sleep(0.4)
    assert not v.dichas                 # solo ha hecho una pausa
    dice(v, "y algo más", 0.2)
    espera(lambda: len(v.dichas) == 2, 5)
    assert v.dichas[0].startswith("Respuesta") and v.dichas[1] == "He terminado la descarga."
    assert v.pensadas[-1] == f"{LARGO} y algo más"


def test_un_ruido_no_lo_deja_callado_para_siempre(v):
    v.cfg["voz"]["max_frase_s"] = 0.5
    dice(v, "¿Qué tal estás hoy?")
    v.oido.seg.segundos = 9             # la tele
    espera(lambda: v.dichas)


def test_en_modo_charla_no_espera_a_los_demas(v):
    v.interrumpir = False
    dice(v, "¿Qué tal estás hoy?")
    v.oido.seg.segundos = 9
    espera(lambda: v.dichas, 1)


@pytest.mark.parametrize("fin", ["en el otro campo", "en el campo de"])
def test_la_correccion_en_dos_partes_mantiene_quieto_al_encargado(v, monkeypatch, fin):
    monkeypatch.setattr(Herramientas, "_tecla", lambda h, combo: "ok")

    def hace(t):
        while True:
            t.h.usar("tecla", {"combo": "a"})
            time.sleep(0.01)
    a = en_marcha(v, hace=hace)
    dice(v, "No, pero también quiero que")
    time.sleep(0.2)
    assert a.quieta.is_set()
    dice(v, fin, 0.2)
    time.sleep(0.05)
    assert a.quieta.is_set()            # aún no se ha decidido nada
    if fin.endswith("de"):
        dice(v, "abajo", 0.2)
    espera(lambda: v.dichas)
    espera(lambda: not a.quieta.is_set())


def test_junta_lo_que_espera_turno_sin_tocar_los_avisos(n):
    n.ocupado = n.respondiendo = True
    n.t_frase = time.time()
    n.entiende("Busca el informe de marzo", n.t_frase)
    n.cola.put(("aviso", S(orden="x"), "Listo."))
    n.entiende("y mándaselo a Marta", time.time(), n.t_frase)
    assert n.cola.get_nowait()[2] == "Busca el informe de marzo y mándaselo a Marta" and n.cola.get_nowait()[0] == "aviso" and n.cola.empty()
