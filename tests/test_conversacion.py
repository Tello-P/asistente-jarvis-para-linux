import queue
import threading
import time
from types import SimpleNamespace as S

import numpy as np
import pytest

from jarvis import nucleo as N
from jarvis.voz import TROZO, Segmentador


def test_corte():
    for t in ("Para.", "¡Para, para!", "Jarvis, para", "Oye Jarvis, cállate", "Espera", "No."):
        assert N.corte(t) is not None, t
    assert N.corte("Para, abre Firefox") == "abre Firefox"
    assert N.corte("No, en el otro campo") == "No, en el otro campo"
    for t in ("Qué calor hace", "Parada de autobús", "Notario", "Vale, sigue"):
        assert N.corte(t) is None, t


def test_eco_adios_no():
    d = "He guardado el archivo en la carpeta de documentos."
    assert N.es_eco("guardado el archivo en la carpeta", d)
    assert not N.es_eco("para", "para ti") and not N.es_eco("abre la calculadora ahora", d)
    for t in ("gracias", "Vale, gracias.", "Adiós, Jarvis", "eso es todo"):
        assert N.ADIOS.fullmatch(N.normaliza(t)), t
    assert not N.ADIOS.fullmatch("gracias a quien puedo abrir esto")
    assert N.es_no("No, gracias") and not N.es_no("sí")


@pytest.fixture
def n():
    x = N.Nucleo.__new__(N.Nucleo)
    x.a_medias, x.t_medias = "", 0
    x.cfg = {"voz": {"conversacion_s": 30, "medias_s": 5}, "seguridad": {"espera_s": 1}}
    x.cola, x.frases, x.cancel = queue.Queue(), queue.Queue(), threading.Event()
    x.abierta = x.ocupado = x.cortado = False
    x.volumen = 0.1
    x.sin_eco, x.confirmacion, x.vence = True, None, 0
    x.ov = type("O", (), {"__call__": lambda *a, **k: None, "log": lambda *a: None, "estado": lambda *a, **k: None})()
    x.voz = S(texto="", fin=0, desde=0, hablando=False, calla=lambda: None, decir=lambda t: None)
    x.para = lambda: x.cancel.set()
    return x


def test_micro_abierto_30_s_y_se_cierra(n, monkeypatch):
    ahora = [1000.0]
    monkeypatch.setattr(N.time, "time", lambda: ahora[0])
    n.abre()
    ahora[0] += 29; n.tic(False); assert n.atento()
    ahora[0] += 5; n.tic(True); assert n.atento()          # está hablando
    n.ocupado = True; ahora[0] += 500; n.tic(False); assert n.atento()     # trabajando
    n.ocupado = False; n.abre(); ahora[0] += 29; n.tic(False); assert n.atento()
    ahora[0] += 2; n.tic(False); assert not n.atento()


def test_respuesta_sin_palabra_clave(n):
    n.abre(); n.entiende("El segundo", time.time())
    assert n.cola.get_nowait() == "El segundo"


def test_ocupado(n):
    n.ocupado = True
    n.entiende("Qué calor hace hoy", time.time())
    assert n.cola.empty() and not n.cancel.is_set()
    n.entiende("Para, abre Firefox", time.time())
    assert n.cancel.is_set() and n.cola.get_nowait() == "abre Firefox" and n.abierta


def test_hablar_encima(n):
    calladas = []
    n.ocupado = n.voz.hablando = True
    n.voz.texto = "Bebe agua y, si quieres, te miro la previsión del tiempo."
    n.voz.calla = lambda: calladas.append(1)
    n.oye_voz(0.2, 0.1); n.oye_voz(0.9, 0.01, lambda: "a"); assert not calladas
    n.oye_voz(0.9, 0.03, lambda: "a"); assert not calladas and n.frases.qsize() == 1      # dudoso: antes lo transcribe
    assert not n.creible("no ni siquiera está mirado") and not n.creible("sedm")
    assert n.creible("para") and n.creible("abre firefox por favor")
    n.oye_voz(0.5, 0.1); assert calladas                # voz clara: al momento
    n.voz.hablando = False
    n.entiende("Mejor dime la hora", time.time())
    assert n.cola.get_nowait() == "Mejor dime la hora"
    n.voz.hablando, n.sin_eco = True, False
    calladas.clear(); n.oye_voz(2, 0.1); assert not calladas      # sin cancelar eco sería él mismo


def test_confirmacion_por_voz(n):
    def responde(*frases):
        r = []
        h = threading.Thread(target=lambda: r.append(n.confirmar("m", "d")))
        n.ocupado = True; h.start(); time.sleep(0.05)
        for t, cuando in frases:
            n.entiende(t, time.time() + cuando)
        h.join(); return r[0]
    n.voz.fin = time.time()
    assert responde(("Hace calor", 1), ("Sí, hazlo", 1)) is True
    assert responde(("No", 1)) is False
    assert responde(("Sí", -20)) is False        # dicho antes de la pregunta: no vale


def test_segmentador():
    v = lambda a: ((lambda i: (len(i) > 0, (len(a) - i[-1] - 1) / 16000 if len(i) else 9))(np.nonzero(a)[0]))
    s = Segmentador({"max_frase_s": 20}, v)
    voz, sil = np.full(TROZO, 9000, np.int16), np.zeros(TROZO, np.int16)
    sal = [s.mete(x, 0.9) for x in [sil] * 100 + [voz] * 20 + [sil] * 6 + [voz] * 10 + [sil] * 20]
    frases = [f for f in sal if f is not None]
    assert len(frases) == 1 and 36 * TROZO <= len(frases[0]) <= 60 * TROZO and np.count_nonzero(frases[0]) == 30 * TROZO


def test_para_suelto_no_es_una_orden(n):
    n.abre()
    n.entiende("Para, para.", time.time()); assert n.cola.empty() and n.abierta
    for t in ("Para mañana", "No"):         # respuestas válidas a una pregunta
        n.entiende(t, time.time()); assert n.cola.get_nowait() == t
    n.entiende("Gracias", time.time()); assert n.cola.empty() and not n.abierta


def test_frase_a_medias():
    for t in ("Dile que no me oye y que además", "Busca en la carpeta de", "Quiero que abras...", "Apunta leche, pan,", "Ponme la canción de los."):
        assert N.inacabada(t), t
    for t in ("Abre Firefox", "¿Para qué?", "Creo que sí.", "Qué hora es", "Sube más", "Sí", "¿Y tú qué?"):
        assert not N.inacabada(t), t


def test_espera_y_junta_la_continuacion(n, monkeypatch):
    ahora = [1000.0]
    monkeypatch.setattr(N.time, "time", lambda: ahora[0])
    n.entiende("Dile que no me oye y que además", ahora[0])
    ahora[0] += 3; n.tic(False); assert n.cola.empty()
    n.entiende("espere más.", ahora[0])
    assert n.cola.get_nowait() == "Dile que no me oye y que además espere más." and not n.a_medias
    n.entiende("Busca en la carpeta de", ahora[0])
    ahora[0] += 6; n.tic(True); assert n.cola.empty()       # está hablando
    n.tic(False); assert n.cola.get_nowait() == "Busca en la carpeta de"
