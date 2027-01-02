"""Casos raros que antes dejaban a Jarvis colgado o le hacían entender lo contrario."""
import threading

import pytest

from jarvis import nucleo as N
from jarvis import voz
from tests.test_conversacion import n  # noqa: F401
from tests.test_fondo import espera


@pytest.mark.parametrize("t", ["Sí.", "Si.", "Si, hazlo", "Sí, por favor", "Vale", "Claro", "Dale", "Ok, adelante", "Sí, puedes hacerlo", "Si claro", "Sí, para eso"])
def test_si_claro(t):
    assert N.es_si(t)


@pytest.mark.parametrize("t", ["Si quieres", "Si puedes, en otra carpeta", "Dale al botón de arriba", "Dale a guardar", "Vale la pena pensarlo",
                               "Sí, espera", "Vale, cancela", "Claro que no", "Sí, pero no lo borres", "Todavía no", "Siempre", ""])
def test_ante_la_duda_no_es_un_si(t):
    assert not N.es_si(t)


@pytest.mark.parametrize("t", ["Yarvis, para", "Harvis, para", "Jervis, para", "Charvis, para", "Jarbis, para"])
def test_le_para_aunque_el_nombre_llegue_mal_escrito(t):
    d = voz.elige(t, t)
    assert d == "Jarvis, para" and N.corte(d) == ""


def test_el_nombre_no_se_come_palabras():
    for t in ("El servicio de jardín", "Hervir agua", "Harris juega hoy", "Busca a Gervasio"):
        assert voz.nombres(t) == t


@pytest.mark.parametrize("orden", ["voz", "aviso", "di"])
def test_una_orden_escrita_nunca_mata_el_hilo(n, orden):  # noqa: F811
    """«jarvis di voz» se confundía con una marca interna y Jarvis dejaba de atender para siempre."""
    from types import SimpleNamespace as S
    n.h, n.claude = S(actuado=False, lanzadas=[]), S(precalienta=lambda: None, pasos=[])
    n.procesa, n.di = lambda t: f"He oído {t}", lambda t: None
    threading.Thread(target=n.trabaja, daemon=True).start()
    assert n.atiende({"op": "di", "texto": orden})["texto"] == f"He oído {orden}"
    assert n.atiende({"op": "di", "texto": "otra"})["texto"] == "He oído otra"


def test_un_fallo_interno_no_deja_sordo(n):  # noqa: F811
    hechas = []

    def hace(t):
        if t == "rota":
            raise RuntimeError("x")
        hechas.append(t)
    n.hace = hace
    threading.Thread(target=n.trabaja, daemon=True).start()
    n.cola.put("rota"); n.cola.put("buena")
    espera(lambda: hechas == ["buena"])
    assert not n.ocupado


def test_aprender_la_voz_no_cuenta_los_trozos_cortos(tmp_path, monkeypatch):
    """Con muchas frases de menos de 1 s guardaba una huella vacía y Jarvis dejaba de hacer caso a todos."""
    import numpy as np

    from jarvis import quien
    monkeypatch.setattr(quien, "HUELLA", tmp_path / "v.npy")
    monkeypatch.setattr(quien.Quien, "vector", lambda s, a: (np.array([1.0, 0.0]), len(a) / quien.HZ))
    q = quien.Quien(0.45)
    q.empieza()
    for _ in range(40):
        assert q.añade(np.ones(8000, np.float32)) == 15
    assert q.añade(np.ones(quien.HZ * 8, np.float32)) == 7 and q.añade(np.ones(quien.HZ * 8, np.float32)) == 0
    assert np.isfinite(quien.Quien(0.45).huella).all()
    for malo in (np.array([np.nan, 1.0]), None):        # una huella ya estropeada no le deja sordo
        np.save(tmp_path / "v.npy", malo) if malo is not None else (tmp_path / "v.npy").write_bytes(b"roto")
        assert quien.Quien(0.45).huella is None


def test_papelera_con_restos_y_diario_a_medias(tmp_path, monkeypatch):
    from jarvis import papelera
    monkeypatch.setattr(papelera, "PAPELERA", tmp_path / "Trash")
    monkeypatch.setattr(papelera, "DIARIO", tmp_path / "d.jsonl")
    (tmp_path / "Trash/files/cosa").mkdir(parents=True)     # un resto sin ficha con el mismo nombre
    f = tmp_path / "casa/cosa"
    f.parent.mkdir(); f.write_text("mía")
    assert papelera.tira([f]) == [] and not list((tmp_path / "Trash/files/cosa").iterdir())
    with open(papelera.DIARIO, "a") as d:
        d.write('{"ts": 1, "tipo": "pape')                  # se apagó a mitad de escribir
    assert "cosa" in papelera.deshaz() and f.read_text() == "mía"
    papelera.DIARIO.write_text("basura")
    assert papelera.deshaz() is None


def test_si_no_se_puede_tirar_no_queda_ficha(tmp_path, monkeypatch):
    from jarvis import papelera
    monkeypatch.setattr(papelera, "PAPELERA", tmp_path / "Trash")
    monkeypatch.setattr(papelera, "DIARIO", tmp_path / "d.jsonl")
    (tmp_path / "x").write_text("a")

    def falla(*a):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(papelera.shutil, "move", falla)
    assert papelera.tira([tmp_path / "x"]) and not list((tmp_path / "Trash/info").iterdir()) and not papelera.DIARIO.exists()


def test_aviso_laborable(tmp_path):
    """De lunes a viernes, también la primera vez."""
    import time

    from jarvis.herramientas import Herramientas
    from jarvis.memoria import Memoria
    from tests.test_herramientas import Ov
    mem = Memoria(tmp_path / "m.db", {}, lambda t: [1.0])
    h = Herramientas({}, None, Ov(), mem, None, threading.Event())
    sabado = time.mktime((2030, 1, 5, 8, 30, 0, 0, 0, -1))
    assert time.localtime(sabado).tm_wday == 5
    assert "lunes 07/01/2030 a las 08:30, laborables" in h._avisar("fichar", time.strftime("%Y-%m-%d %H:%M", time.localtime(sabado)), "laborables")
    i = mem.avisar("fichar", time.time() - 60, "laborables")
    mem.aviso_dado(i)
    otra = time.localtime(next(c for j, _, c, _ in mem.avisos() if j == i))
    assert otra.tm_wday < 5 and time.mktime(otra) > time.time()
    assert h._avisar("x", "+10m", "a diario").startswith("Error")
