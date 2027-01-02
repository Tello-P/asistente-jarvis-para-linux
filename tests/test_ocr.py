import shutil

import pytest
from PIL import Image, ImageDraw, ImageFont

from jarvis.escritorio import Escritorio, bandas


def pagina(alto=1000, paso=25):
    img = Image.new("L", (1200, alto), 255)
    d, letra = ImageDraw.Draw(img), ImageFont.load_default(16)
    d.line((600, 0, 600, alto), 0)           # un borde de lado a lado no impide cortar
    textos = [f"Linea numero {i} con texto corriente" for i in range(alto // paso)]
    for i, t in enumerate(textos):
        d.text((20, i * paso + 4), t, 0, letra)
    return img, textos


def ojos(img, leer=None):
    e = Escritorio.__new__(Escritorio)
    e.cfg, e.captura = {"ocr": "eng"}, lambda rect: (img.convert("RGB"), (100, 50))
    if leer:
        e._tesseract = leer
    return e


def test_las_bandas_no_cortan_texto():
    img, _ = pagina()
    cs = bandas(img, 4)
    assert len(cs) == 4 and cs[0][0] == 0 and cs[-1][1] == 1000 and all(a[1] == b[0] for a, b in zip(cs, cs[1:]))
    for y, _ in cs[1:]:
        fila = img.crop((0, y, 590, y + 1))
        assert fila.getextrema() == (255, 255), y
    assert bandas(img, 1) == [(0, 1000)] and bandas(img.crop((0, 0, 1200, 500)), 4) == [(0, 500)]
    lleno = Image.effect_noise((600, 1000), 200)
    assert bandas(lleno, 4) == [(0, 1000)]          # si no hay por dónde, entera


def test_agrupa_lo_que_va_junto_y_separa_lo_que_no():
    def leer(img):
        fila = lambda bloque, x, y, an, t, conf=90: f"5\t1\t{bloque}\t1\t1\t1\t{x * 2}\t{y * 2}\t{an * 2}\t{20 * 2}\t{conf}\t{t}"
        return "\n".join(["cabecera", fila(1, 0, 0, 80, "Guardar"), fila(1, 90, 0, 50, "como"), fila(1, 400, 0, 80, "Cancelar"),
                          fila(2, 145, 1, 60, "copia"), fila(3, 0, 100, 80, "Otra"), fila(3, 90, 100, 10, "~"), fila(4, 0, 200, 50, "borroso", 20)])
    r = ojos(Image.new("L", (600, 300), 255), leer).ocr([0, 0, 1, 1])
    assert [(e["nombre"], e["rect"]) for e in r] == [
        ("Guardar como copia", [100, 50, 205, 21]), ("Cancelar", [500, 50, 80, 20]), ("Otra ~", [100, 150, 100, 20])]


@pytest.mark.skipif(not shutil.which("tesseract"), reason="sin tesseract")
def test_por_bandas_lee_lo_mismo_que_entera(monkeypatch):
    from jarvis import escritorio as E
    img, textos = pagina()

    def lee():
        return {e["nombre"]: e["rect"] for e in ojos(img).ocr([0, 0, 1, 1]) if e["nombre"] in textos}
    por_bandas = lee()
    monkeypatch.setattr(E, "bandas", lambda g, n: [(0, g.height)])
    entera = lee()
    assert len(entera) > 20 and len(por_bandas) >= len(entera) - 2
    for t, r in por_bandas.items():     # y cada texto en su sitio, también en las bandas de abajo
        assert abs(r[1] - 50 - textos.index(t) * 25 - 4) < 12, t
