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
    monkeypatch.setattr(requests.Session, "post", lambda _, u, **k: visto.update(u=u, **k) or S(raise_for_status=lambda: None, json=lambda: {"text": " Abre fire box "}))
    assert t(a) == "Abre Firefox" and visto["u"] == "https://x.test/v1/audio/transcriptions" and visto["headers"]["Authorization"] == "Bearer abc"

    def cae(*a, **k):
        raise requests.ConnectionError
    monkeypatch.setattr(requests.Session, "post", cae)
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
    elegida = {"motor": "pocket", "pocket": "michael", "tono": 0, "velocidad": 1.15, "voz_muestra": "", "animos": True}
    assert {k: config.DEFECTO["voz"][k] for k in elegida} == elegida
    ejemplo = (Path(config.__file__).parents[1] / "config.ejemplo.toml").read_text()
    assert config.con_animos(config.DEFECTO["voz"])         # con ánimos: la eligió el 1/1/2027
    for k in ("pocket", "tono", "velocidad", "animos"):
        linea = next(l for l in ejemplo.splitlines() if l.startswith(f"# {k} = "))      # la primera es la de [voz]
        assert tomllib.loads(linea[2:])[k] == elegida[k]


def _habla(frases, animos=True):
    from types import SimpleNamespace as S
    oido = []

    class V:
        def __call__(self, f):
            oido.append(f)
            return iter(())
    v = voz.Voz.__new__(voz.Voz)
    v.cfg, v.pronuncia, v.callado, v.texto, v.v = {"hablar_max": 0}, lambda t: t, False, "", V()
    v.v.animos = animos
    list(v._genera(v._frases(frases) if isinstance(frases, str) else frases))
    return oido, v.texto


def test_el_animo_dura_hasta_la_siguiente_marca():
    """Igual si llega de una vez (encargos) que por frases, mientras lo escribe."""
    t = "Buenas tardes, señor. [mal] Lo siento mucho, señor. No he podido abrirlo. [bien] Pero hay una copia."
    esperado = ["Buenas tardes, señor.", "[mal] Lo siento mucho, señor.", "[mal] No he podido abrirlo.", "[mal] [bien] Pero hay una copia."]
    assert _habla(t)[0] == esperado == _habla(iter(esperado[:2] + ["No he podido abrirlo.", "[bien] Pero hay una copia."]))[0]
    from jarvis.clon import partes
    assert [partes(f) for f in esperado][1:] == [[("mal", "Lo siento mucho, señor.")], [("mal", "No he podido abrirlo.")], [("bien", "Pero hay una copia.")]]
    assert "[" not in _habla(t)[1]                          # lo que compara para no oírse a sí mismo
    assert _habla("[serio]")[0] == [] and _habla(t, None)[0][1] == "Lo siento mucho, señor."


def test_con_animos_solo_la_voz_que_los_tiene():
    v = config.DEFECTO["voz"]
    for cambio, hay in (({}, True), ({"animos": False}, False), ({"pocket": "charles"}, False), ({"motor": "piper"}, False),
                        ({"voz_muestra": "x.wav"}, False), ({"voz_muestra": "x.wav", "voz_animos": {"mal": "y.wav"}}, True)):
        assert bool(config.con_animos({**v, **cambio})) == hay, cambio


def test_las_referencias_de_michael_estan_enteras():
    pytest.importorskip("safetensors")
    pytest.importorskip("torch")
    estados = {a: voz.Pocket._estado(a) for a in ("normal", "bien", "mal", "serio")}
    for e in estados.values():
        assert e.keys() == estados["normal"].keys() and all(t.isfinite().all() for m in e.values() for t in m.values())


def test_la_marca_no_sale_en_la_notificacion(monkeypatch):
    from jarvis import nucleo
    puesto = []
    monkeypatch.setattr(nucleo.subprocess, "run", lambda a, **k: puesto.append(a[-1]))
    nucleo.Nucleo.notifica("[mal] Lo siento, señor.")
    assert puesto == ["Lo siento, señor."]
