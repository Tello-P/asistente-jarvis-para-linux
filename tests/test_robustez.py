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
