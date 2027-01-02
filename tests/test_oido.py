"""Lo que de verdad escriben Parakeet y Canary con órdenes cortas (sacado de cinco voces sintéticas en español)."""
import numpy as np
import pytest

from jarvis import nucleo as N
from jarvis import voz


def par(a, b):
    t = voz.elige(a, b)
    return [x for x in (t, t.otra) if x]


@pytest.mark.parametrize("a, b", [
    ("Харвист пара.", "Harvist Para"), ("Харвист пара.", "Harvest para"), ("Харрис пара.", "¡ Harris para!"), ("Cariz, para.", "Caris, para."),
    ("Harvis espera.", "Jarvis espera."), ("Harris, espera.", "Arvis, espérate."), ("Carvis cállate.", "Carvis Callete."), ("Пора.", "Pará."), ("Кансела.", "")])
def test_parar_se_entiende_aunque_llegue_en_ruso_o_con_el_nombre_mal(a, b):
    assert any(N.SOLO_CORTE.fullmatch(N.normaliza(x)) for x in par(a, b))


@pytest.mark.parametrize("a, b, dice", [
    ("Harris abre Firefox.", "Harvies abre cinco follas.", "Jarvis abre Firefox."), ("Ey Harvis, sube el volumen.", "", "Ey Jarvis, sube el volumen."),
    ("E, Harvix, abre fay fox", "", "E, Jarvis, abre Firefox"), ("Claude, abres Potifi.", "", "Claude, abre Spotify."), ("Oye Haris, ¿qué hora es?", "", "Oye Jarvis, ¿qué hora es?")])
def test_nombres(a, b, dice):
    assert voz.elige(a, b) == dice


@pytest.mark.parametrize("t", ["Harris ha ganado las elecciones", "¿Quién es Harvey Keitel?", "El cariz que toma", "Busca a Harris en Google", "Hervís el agua", "La cerviz", "Gervasio llama", "Abre Facebook"])
def test_lo_que_no_hay_que_tocar(t):
    assert voz.elige(t, t) == t


def test_a_un_para_no_se_le_pide_segunda_opinion():
    """Canary añade unos 250 ms; para obedecer a un «para» basta Parakeet."""
    from types import SimpleNamespace as S
    veces = []
    p = voz.Parakeet.__new__(voz.Parakeet)
    p.canary = S(recognize=lambda a, **k: veces.append(1) or "abre la puerta")
    for oye, pide in (("Para.", 0), ("Харвис, пара.", 0), ("Jarvis, cállate ya", 1), ("Para la música", 1), ("", 0)):
        veces.clear()
        p.m = S(recognize=lambda a, **k: oye)
        t = p(np.zeros(16000, np.float32))
        assert len(veces) == pide, oye
        assert pide or not oye or N.corte(t) == ""


def test_en_silencio_no_se_gasta_procesador_y_la_voz_sale_entera():
    llamadas = []

    def vad(a):
        llamadas.append(1)
        i = np.nonzero(np.abs(a) > 0.01)[0]
        return len(i) > 0, (len(a) - i[-1] - 1) / voz.HZ if len(i) else len(a) / voz.HZ
    s, rng = voz.Segmentador({"max_frase_s": 20}, vad), np.random.default_rng(0)
    mudo = lambda: rng.integers(-15, 16, voz.TROZO).astype(np.int16)
    for _ in range(100):
        assert s.mete(mudo(), 0.3) is None
    assert not llamadas and len(s.trozos) <= 26
    for _ in range(8):
        s.mete(np.full(voz.TROZO, -32768, np.int16), 0.3)       # el valor más negativo no tiene positivo en 16 bits
    assert s.segundos
    frase = next(f for f in (s.mete(mudo(), 0.3) for _ in range(20)) if f is not None)
    assert (np.abs(frase) > 0.5).sum() == 8 * voz.TROZO
