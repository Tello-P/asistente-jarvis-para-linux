"""Tiempos y volumen dichos de viva voz."""
from types import SimpleNamespace as S

import pytest

from jarvis import avisos as A
from jarvis import rapidas as R


@pytest.fixture
def h():
    puestos = []
    return S(puestos=puestos, n=S(avisos=S(pon=lambda s, t="": puestos.append((s, t)))), busca_app=lambda n: (None, 0))


@pytest.mark.parametrize("frase, segundos, texto", [
    ("Avísame en 1,5 horas", 5400, ""),
    ("Avísame en una hora y veinte minutos.", 4800, ""),
    ("Avísame en una hora y veinte", 4800, ""),
    ("Avísame en dos horas y media", 9000, ""),
    ("Avísame en treinta y cinco minutos", 2100, ""),
    ("Avísame dentro de tres cuartos de hora", 2700, ""),
    ("Avísame en un cuarto de hora", 900, ""),
    ("Ponme un temporizador de dieciocho minutos", 1080, ""),
    ("Temporizador de 90 segundos", 90, ""),
    ("Pon un temporizador de 10 minutos para la pizza de Íñigo", 600, "la pizza de Íñigo"),
    ("Recuérdame en una hora y diez minutos sacar la pizza", 4200, "sacar la pizza"),
    ("Recuérdame en una hora y diez sacarla", 4200, "sacarla"),
    ("Recuérdame en media hora que llame a Marta", 1800, "llame a Marta"),
    ("Recuérdame llamar a mamá en 5 minutos", 300, "llamar a mamá"),
])
def test_temporizadores(h, frase, segundos, texto):
    assert R.intenta(frase, h)
    assert h.puestos == [(segundos, texto)]


@pytest.mark.parametrize("frase", ["Avísame en una hora y luego otra vez", "Avísame en muchos minutos", "Recuérdame en un rato llamar"])
def test_lo_que_no_se_entiende_entero_lo_piensa_el_modelo(h, frase):
    assert R.intenta(frase, h) is None and not h.puestos


def test_dura():
    assert [A.dura(s) for s in (1, 60, 90, 3599, 3600, 7190, 5400)] == \
        ["1 segundo", "1 minuto", "1 minuto y 30 segundos", "1 hora", "1 hora", "2 horas", "1 hora y 30 minutos"]


@pytest.mark.parametrize("frase, cambio", [
    ("Sube el volumen", "+10%"), ("Sube un poco el volumen", "+5%"), ("Baja el volumen un 20 por ciento", "-20%"),
    ("Sube el volumen al cincuenta", "50%"), ("Pon el volumen al treinta y cinco", "35%"), ("Pon el volumen al 300", "100%"),
    ("Pon el volumen al máximo", "100%"), ("Pon el volumen a la mitad", "50%"), ("Pon el volumen al 0", "0%"),
])
def test_volumen(h, monkeypatch, frase, cambio):
    visto = []
    monkeypatch.setattr(R, "_volumen", visto.append)
    assert R.intenta(frase, h) and visto == [cambio]


def test_la_una_va_en_singular(h, monkeypatch):
    import time
    for hora, dice in ((1, "Es la 1:05, señor."), (13, "Son las 13:05, señor.")):
        l = time.struct_time((2027, 1, 2, hora, 5, 0, 5, 2, 0))
        monkeypatch.setattr(R.time, "localtime", lambda *_: l)
        monkeypatch.setattr(R.time, "strftime", lambda f, *_, real=time.strftime: real(f, l))
        assert R.intenta("¿Qué hora es?", h) == dice
        monkeypatch.undo()
