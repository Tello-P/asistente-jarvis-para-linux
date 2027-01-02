import re
import tomllib
from pathlib import Path

import pytest

from jarvis import config


@pytest.fixture
def lee(tmp_path):
    def f(t):
        (tmp_path / "c.toml").write_text(t)
        return config.cargar(tmp_path / "c.toml")
    return f


@pytest.mark.parametrize("t, dice", [
    ("[voz]\numbrral = 1", "¿querías decir «umbral»?"), ("[vos]\na = 1", "¿querías decir «voz»?"),
    ("[voz\n", "no se entiende"), ("voz = 1", "es una sección"),
])
def test_dice_que_esta_mal(lee, t, dice):
    with pytest.raises(SystemExit, match=re.escape(dice)):
        lee(t)


def test_un_valor_malo_se_avisa_y_no_lo_para(lee, capsys):
    c = lee('[voz]\numbral = "0.5"\ninterrumpir = "no"\npocket = 3\ntono = true\n[seguridad]\nconfirmar = "mínimo"\n[nube]\nmodelos = "x"\n[claude]\nturnos = 4')
    for s, k in (("voz", "umbral"), ("voz", "interrumpir"), ("voz", "pocket"), ("voz", "tono"), ("seguridad", "confirmar"), ("nube", "modelos")):
        assert c[s][k] == config.DEFECTO[s][k], k
    e = capsys.readouterr().err
    assert c["claude"]["turnos"] == 4 and e.count("Uso") == 6 and '"minimo" o "riesgo" o "siempre"' in e


def test_lo_que_valia_sigue_valiendo(lee, capsys):
    c = lee('[voz]\ninterrumpir = 0\numbral = 1\nmicro_volumen = 80.0\nmotor = "whisper"\nvoz_animos = { bien = "a.wav" }\n'
            '[claude]\nexperto = "opus"\n[pronunciacion]\nhyprland = "jáiperland"')
    assert not c["voz"]["interrumpir"] and c["voz"]["oido"] == "whisper" and c["voz"]["motor"] == "pocket"
    assert c["claude"]["modelo_dificil"] == "opus" and c["pronunciacion"] == {"hyprland": "jáiperland"}
    assert not capsys.readouterr().err


def test_el_ejemplo_esta_al_dia(tmp_path, capsys):
    """Todo lo que enseña config.ejemplo.toml existe, es del tipo correcto y coincide con el valor de fábrica salvo lo que es un ejemplo."""
    t = (Path(config.__file__).parent.parent / "config.ejemplo.toml").read_text()
    vivo = re.sub(r"^# (?=\w+ = )", "", t, flags=re.M)
    vivo = re.sub(r'^url = "https://api.deepseek.*?^razonar = ""$', "", vivo, flags=re.M | re.S)      # la alternativa de DeepSeek repite claves
    f = tmp_path / "c.toml"
    f.write_text(vivo)
    c = config.cargar(f)
    assert not capsys.readouterr().err
    ejemplos = {"nube_url", "micro_volumen", "voz_muestra", "voz_animos", "voz_python", "palabra"}
    for s, vs in tomllib.loads(vivo).items():
        for k in set(vs) - ejemplos - {"hyprland"}:
            assert c[s][k] == config.DEFECTO[s][k], (s, k)
