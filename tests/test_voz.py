import numpy as np
import pytest

pytest.importorskip("openwakeword")
from jarvis import config, voz
from jarvis.voz import Detector, Oido


def test_modelo_espanol_da_probabilidad():
    from pathlib import Path
    for e in [Detector(Path(voz.__file__).with_name(f), 0.5) for f in ("hey_jarvis_es.npz", "hey_claude_es.npz")]:
      for x in (np.zeros((1, 16, 96)), np.full((1, 16, 96), 1e4), np.full((1, 16, 96), -1e4)):
          assert 0 <= e(x) <= 1


def test_despierta_con_cualquiera():
    from types import SimpleNamespace as S
    o = Oido.__new__(Oido)
    o.cfg, o.propios = {"umbral": 0.35}, {"jarvis": S(umbral=0.6), "claude": S(umbral=0.9)}
    nada = {"inglés": 0.3, "jarvis": 0.5, "claude": 0.8}
    assert not o.despierta(nada)
    for k in nada:
        assert o.despierta({**nada, k: 0.95}), k


@pytest.mark.parametrize("micro", [None, "micro_interno"])
def test_cancela_eco_respeta_el_micro_elegido(monkeypatch, micro):
    monkeypatch.setattr(voz.time, "sleep", lambda s: None)
    monkeypatch.delenv("PULSE_SOURCE", raising=False)
    if micro:
        monkeypatch.setenv("PULSE_SOURCE", micro)
    e, usos = voz.CancelaEco(), []
    e._pactl = lambda *a: usos.append(a) or {"load-module": "7", "list": e.MICRO if a[-1] == "sources" else ""}.get(a[0], "x")
    bloques = []
    e._bloque = bloques.append              # sin tocar el audio real
    assert e.activa()
    carga = next(a for a in usos if a[0] == "load-module")
    assert [x for x in carga if x.startswith("source_master")] == ([f"source_master={micro}"] if micro else [])
    e.quita()
    assert bloques == [480, 0]              # al apagarse lo deja en automático


def test_una_pausa_corta_no_corta_la_frase():
    vad = lambda a: ((lambda i: (len(i) > 0, (len(a) - i[-1] - 1) / 16000 if len(i) else 9))(np.nonzero(a)[0]))
    s = voz.Segmentador(config.DEFECTO["voz"], vad)
    habla, calla = np.full(voz.TROZO, 9000, np.int16), np.zeros(voz.TROZO, np.int16)
    pausa = config.DEFECTO["voz"]["silencio_s"]
    audio = [habla] * 20 + [calla] * 15 + [habla] * 20 + [calla] * 30        # pausa de 1,2 s en medio
    frases = [f for f in (s.mete(x, pausa) for x in audio) if f is not None]
    assert len(frases) == 1 and np.count_nonzero(frases[0]) == 40 * voz.TROZO


def test_elige_entre_los_dos():
    e = voz.elige
    t = e("Abre Firefox.", "abre firefox")
    assert t == "Abre Firefox." and t.otra == ""
    assert e("See, that's it.", "sí, hazlo") == "sí, hazlo"                 # Parakeet se ha ido al inglés
    assert e("", "¡ gracias!") == ""                                        # ruido
    assert e("Abre fake box", "abre Firefox").otra == "" and e("Abre fake box", "") == "Abre Firefox"
    t = e("Abre es popi", "Abre Spotify")
    assert (t, t.otra) == ("Abre es popi", "Abre Spotify")


def test_transcriptor_externo(monkeypatch, tmp_path):
    from types import SimpleNamespace as S
    import requests
    monkeypatch.setattr(voz, "Transcriptor", lambda c: lambda a: voz.Dicho("en local"))
    t = voz.Escucha({**config.DEFECTO["voz"], "nube_url": "https://x.test/v1", "solo_nombre": False})
    monkeypatch.setattr(voz, "CLAVE_VOZ", tmp_path / "k")
    a = np.zeros(1600, np.float32)
    assert t(a) == "en local"                       # sin clave
    (tmp_path / "k").write_text("abc\n")
    visto = {}
    monkeypatch.setattr(requests, "post", lambda u, **k: visto.update(u=u, **k) or S(raise_for_status=lambda: None, json=lambda: {"text": " Abre fire box "}))
    assert t(a) == "Abre Firefox" and visto["u"] == "https://x.test/v1/audio/transcriptions" and visto["headers"]["Authorization"] == "Bearer abc"

    def cae(*a, **k):
        raise requests.ConnectionError
    monkeypatch.setattr(requests, "post", cae)
    assert t(a) == "en local"


def test_baja_la_musica_al_hablar_y_la_deja_como_estaba(monkeypatch):
    import json

    from jarvis import voz as V
    puestos = []
    lista = [{"index": 1, "volume": {"l": {"value": 60000}, "r": {"value": 40000}}, "properties": {"media.name": "YouTube"}},
             {"index": 2, "volume": {"m": {"value": 65536}}, "properties": {"application.process.binary": "pacat"}}]

    def run(a, **k):
        if "list" in a:
            return type("R", (), {"stdout": json.dumps(lista)})
        puestos.append(a[2:])
    monkeypatch.setattr(V.subprocess, "run", run)
    x = V.Atenuador(25)
    x.baja()
    x.baja()                            # ya está baja: no la baja dos veces
    assert puestos == [["1", "15000", "10000"]]
    x.sube()
    x.sube()
    assert puestos[1:] == [["1", "60000", "40000"]]
    V.Atenuador(100).baja()
    assert len(puestos) == 2


def test_la_voz_elegida_es_la_de_fabrica():
    """Michael, sin agudizar y a 1.15: la eligió el usuario el 30/12/2026. Una instalación nueva tiene que sonar igual."""
    import tomllib
    from pathlib import Path
    elegida = {"motor": "pocket", "pocket": "michael", "tono": 0, "velocidad": 1.15, "voz_muestra": ""}
    assert {k: config.DEFECTO["voz"][k] for k in elegida} == elegida
    ejemplo = (Path(config.__file__).parents[1] / "config.ejemplo.toml").read_text()
    for k in ("pocket", "tono", "velocidad"):
        linea = next(l for l in ejemplo.splitlines() if l.startswith(f"# {k} = "))      # la primera es la de [voz]
        assert tomllib.loads(linea[2:])[k] == elegida[k]
