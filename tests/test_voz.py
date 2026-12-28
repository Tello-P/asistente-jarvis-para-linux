import numpy as np
import pytest

pytest.importorskip("openwakeword")
from jarvis import config, voz
from jarvis.voz import Espanol, Oido


def test_modelo_espanol_da_probabilidad():
    e = Espanol()
    for x in (np.zeros((1, 16, 96)), np.full((1, 16, 96), 1e4), np.full((1, 16, 96), -1e4)):
        assert 0 <= e(x) <= 1


def test_despierta_con_cualquiera_de_los_dos():
    o = Oido.__new__(Oido)
    o.cfg = {**config.DEFECTO["voz"], "umbral": 0.35, "umbral_es": 0.9}
    assert o.despierta(0.4, 0.0) and o.despierta(0.0, 0.95) and not o.despierta(0.3, 0.8)


@pytest.mark.parametrize("micro", [None, "micro_interno"])
def test_cancela_eco_respeta_el_micro_elegido(monkeypatch, micro):
    monkeypatch.setattr(voz.time, "sleep", lambda s: None)
    monkeypatch.delenv("PULSE_SOURCE", raising=False)
    if micro:
        monkeypatch.setenv("PULSE_SOURCE", micro)
    e, usos = voz.CancelaEco(), []
    e._pactl = lambda *a: usos.append(a) or {"load-module": "7", "list": e.MICRO if a[-1] == "sources" else ""}.get(a[0], "x")
    assert e.activa()
    carga = next(a for a in usos if a[0] == "load-module")
    assert [x for x in carga if x.startswith("source_master")] == ([f"source_master={micro}"] if micro else [])


def test_una_pausa_corta_no_corta_la_frase():
    vad = lambda a: ((lambda i: (len(i) > 0, (len(a) - i[-1] - 1) / 16000 if len(i) else 9))(np.nonzero(a)[0]))
    s = voz.Segmentador(config.DEFECTO["voz"], vad)
    habla, calla = np.full(voz.TROZO, 9000, np.int16), np.zeros(voz.TROZO, np.int16)
    pausa = config.DEFECTO["voz"]["silencio_s"]
    audio = [habla] * 20 + [calla] * 15 + [habla] * 20 + [calla] * 30        # pausa de 1,2 s en medio
    frases = [f for f in (s.mete(x, pausa) for x in audio) if f is not None]
    assert len(frases) == 1 and np.count_nonzero(frases[0]) == 40 * voz.TROZO
