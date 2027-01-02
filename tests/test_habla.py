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


@pytest.mark.parametrize("a,b", [
    *((f"Pulse F{i}.", f"Pulse efe {n}.") for i, n in enumerate("uno dos tres cuatro cinco seis siete ocho nueve diez once doce".split(), 1)),
    ("f6", "efe seis"), ("«F6»", "«efe seis»"), ("Ctrl+F6", "control más efe seis"), ("$mod+F12", "$mod más efe doce"), ("Windows + F6:", "Uíndous más efe seis:"),
    ("Alt-F4", "Alt más efe cuatro"), ("F6/F7", "efe seis, efe siete"), ("F1-F12", "efe uno a efe doce"), ("F1 a F12", "efe uno a efe doce"),
    ("F3, F4 y F5", "efe tres, efe cuatro y efe cinco"), ("F-6", "efe seis"), ("F 6", "efe seis"),
    ("un F16", "un F16"), ("PDF 6", "pedeefe seis"), ("tema_f6", "tema_f6")])
def test_teclas_de_funcion(a, b, tmp_path, monkeypatch):
    monkeypatch.setattr(habla, "APRENDIDO", tmp_path / "p.json")     # sin que nadie se lo haya enseñado
    assert Pronuncia()(a) == b


def test_teclas_en_el_resultado_de_un_encargo(tmp_path, monkeypatch):
    """Se lee tal cual, sin pasar por el cerebro: la regla tiene que estar en la voz."""
    from types import SimpleNamespace as S
    from jarvis.voz import Voz
    monkeypatch.setattr(habla, "APRENDIDO", tmp_path / "p.json")
    v, oido = Voz.__new__(Voz), []
    v.cfg, v.pronuncia, v.callado, v.texto = {"hablar_max": 0}, Pronuncia(), False, ""
    v.v = lambda frase: oido.append(frase) or iter(())
    list(v._genera(v._frases("Hecho, señor. El micro se silencia con **Ctrl+F6** o `F6`.")))
    assert " ".join(x.strip() for x in oido) == "Hecho, señor. El micro se silencia con control más efe seis o efe seis."


@pytest.mark.parametrize("a,b", [
    ("El 1 de enero", "El uno de enero"), ("quedan 1 o 2", "quedan uno o dos"), ("el 21 de marzo", "el veintiuno de marzo"),
    ("1 noche y 1 mano", "una noche y una mano"), ("21 veces", "veintiuna veces"), ("1 mapa, 1 día y 200 temas", "un mapa, un día y doscientos temas"),
    ("200 canciones y 500 imágenes", "doscientas canciones y quinientas imágenes"),
    ("1.000.000 de euros", "un millón de euros"), ("192.168.1.10", "ciento noventa y dos punto ciento sesenta y ocho punto uno punto diez"),
    ("192.168.100.200", "ciento noventa y dos punto ciento sesenta y ocho punto cien punto doscientos"),
    ("El 2026-12-31", "El treinta y uno de diciembre de dos mil veintiséis"), ("del 5/1 al 7/1", "del cinco de enero al siete de enero"),
    ("3/4", "tres cuartos"), ("la 2ª", "la segunda"), ("nº 3", "número tres"), ("1920x1080", "mil novecientos veinte por mil ochenta"),
    ("2020-2024", "dos mil veinte a dos mil veinticuatro"), ("612345678", "seis uno dos tres cuatro cinco seis siete ocho")])
def test_cifras_con_sentido(a, b):
    assert cifras(a) == b


@pytest.mark.parametrize("a,b", [
    ("Está en mi_informe.pdf", "Está en mi informe.pdf"), ("Mira [la guía](https://a.b/c_d).", "Mira la guía."),
    ("Ve a https://x.es/a_b?c=1, señor.", "Ve a un enlace, señor."), ("**Hecho** 👍🏽, señor ✅.", "Hecho , señor ."),
    ("Hay dos:\n- Uno\n- Dos\n\nFin", "Hay dos:\nUno.\nDos.\nFin"), ("# Título", "Título"), ("Archivo → Guardar", "Archivo, Guardar")])
def test_limpia_lo_que_no_se_lee(a, b):
    from jarvis.voz import Voz
    import re
    assert re.sub(r"\n\s*", "\n", Voz.limpia(None, a)) == b
