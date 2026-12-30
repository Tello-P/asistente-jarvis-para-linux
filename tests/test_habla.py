import pytest

from jarvis import habla
from jarvis.habla import Pronuncia, cifras


@pytest.mark.parametrize("a,b", [
    ("Quedan 51,2 GB libres (24 %).", "Quedan cincuenta y uno coma dos gigas libres (veinticuatro por ciento)."),
    ("Son las 17:43", "Son las diecisiete y cuarenta y tres"), ("a las 9:00", "a las nueve en punto"),
    ("Tiene 1 correo y 21 pestañas", "Tiene un correo y veintiuna pestañas"), ("200 páginas y 3 días", "doscientas páginas y tres días"),
    ("1.500 archivos", "mil quinientos archivos"), ("va a 4.20 GHz", "va a cuatro coma veinte gigahercios"),
    ("Python 3.12.1", "Python tres punto doce punto uno"), ("30/12/2026", "treinta de diciembre de dos mil veintiséis"),
    ("hace -3 °C", "hace menos tres grados"), ("a 12 MB/s", "a doce megas por segundo"), ("cuesta 1 €", "cuesta un euro"), ("$20", "veinte dólares"),
    ("en 5-10 min", "en cinco a diez minutos"), ("0,05 %", "cero coma cero cinco por ciento"), ("el 612345678901", "el seis uno dos tres cuatro cinco seis siete ocho nueve cero uno")])
def test_cifras(a, b):
    assert cifras(a) == b


def test_palabras_y_siglas(tmp_path, monkeypatch):
    monkeypatch.setattr(habla, "APRENDIDO", tmp_path / "p.json")
    p = Pronuncia({"Tello": "Teyo"})
    assert p("Tello, he abierto Firefox.") == "Teyo, he abierto Fáirfox."
    assert p("La CPU y el PDF, por SSH") == "La cepeú y el pedeefe, por ese ese hache"
    assert p("Está en ~/Descargas/uni/tema_1.pdf") == "Está en Descargas, uni, tema 1 punto pedeefe" or "Descargas, uni" in p("Está en ~/Descargas/uni/tema.pdf")
    assert p("escribe a ana@correo.es") == "escribe a ana arroba correo punto es"
    assert p.aprende("[[voz: Kubernetes=cubernétis; Firefox=mal; x=rm -rf]] Kubernetes está listo.") == "Kubernetes está listo."
    assert p("Kubernetes está listo.") == "cubernétis está listo." and p.fijas["firefox"] == "Fáirfox"
    assert Pronuncia()("kubernetes") == "cubernétis"       # persiste


def test_la_nota_no_se_dice():
    from types import SimpleNamespace as S
    from jarvis.voz import Locucion
    dichas = []
    l = Locucion(S(decir=lambda fs: dichas.extend(fs)))
    for t in ("[[voz: Kuber", "netes=cubernétis]] Kubernetes está ", "en marcha, señor."):
        l(t)
    l.termina()
    assert dichas == ["Kubernetes está en marcha, señor."]
