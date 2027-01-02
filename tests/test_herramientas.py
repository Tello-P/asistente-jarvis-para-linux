"""Comandos, aplicaciones y horas."""
import threading
import time

import pytest

from jarvis import herramientas as M
from jarvis.config import Cancelado


class Ov:
    log = estado = __call__ = lambda *a, **k: None


@pytest.fixture
def h():
    return M.Herramientas({"seguridad": {"confirmar": "minimo"}, "pantalla": {}}, None, Ov(), None, lambda *a: True, threading.Event(), papel="pantalla")


def test_comando_normal(h):
    assert h._comando("echo hola") == "hola" and h._comando("true") == "Hecho, sin salida"
    assert h._comando("echo mal >&2; exit 3") == "(código 3)\nmal"
    assert h._comando("exec >&- 2>&-; sleep 0.3; exit 2").startswith("(código 2)")      # cierra la salida antes de acabar


def test_lo_lanzado_con_ampersand_no_bloquea_ni_muere(h, tmp_path):
    """Antes esperaba tres minutos a que acabara y entonces lo mataba."""
    f, t0 = tmp_path / "vivo", time.time()
    r = h._comando(f"(sleep 1.5; echo sigo; touch {f}) & echo listo")
    assert time.time() - t0 < 1.4 and r.startswith("listo\n") and "segundo plano" in r
    fin = time.time() + 5
    while not f.exists() and time.time() < fin:
        time.sleep(0.05)
    assert f.exists()


def test_salida_enorme_sin_llenar_la_memoria(h):
    r = h._comando("echo PRINCIPIO; head -c 30000000 /dev/zero | tr '\\0' a; echo; echo FINAL")
    assert r.startswith("PRINCIPIO") and r.endswith("FINAL") and "[...]" in r and len(r) < 4000


def test_se_puede_parar(h):
    threading.Timer(0.3, h.cancel.set).start()
    t0 = time.time()
    with pytest.raises(Cancelado):
        h._comando("sleep 30")
    assert time.time() - t0 < 2


@pytest.fixture
def apps(tmp_path, monkeypatch):
    mio, sistema = tmp_path / "mio", tmp_path / "sistema"
    mio.mkdir(); sistema.mkdir()

    def pon(d, ident, nombre, mas=""):
        (d / f"{ident}.desktop").write_text(f"[Desktop Entry]\nName={nombre}\nExec=x\n{mas}")
    for i, x in (("codeblocks", "Code::Blocks IDE"), ("code-oss", "Code - OSS"), ("firefox", "Firefox"), ("oculta", "Secreta")):
        pon(sistema, i, x)
    pon(mio, "oculta", "Secreta", "NoDisplay=true\n")
    monkeypatch.setattr(M, "APPS", [mio, sistema])
    return lambda *a: pon(mio, *a)


def test_busca_app(h, apps):
    assert h.busca_app("Firefox") == ("firefox", 1.0)
    assert h.busca_app("code")[0] == "code-oss"         # el que menos le añade
    assert h.busca_app("firefos")[0] == "firefox" and h.busca_app("firefos")[1] > 0.72
    for vacio in ("", ".", " "):
        assert h.busca_app(vacio) == (None, 0.0)        # antes abría la primera que encontraba
    assert "oculta" not in h.apps()                     # la del usuario tapa a la del sistema
    apps("nueva", "Recién Instalada")
    assert h.busca_app("recien instalada") == ("nueva", 1.0)        # se entera sin reiniciar


def test_cuando():
    cerca = lambda t, s: abs(M.cuando_es(t) - time.time() - s) < 2
    for t, s in (("+10m", 600), ("+ 2h", 7200), ("+1h30m", 5400), ("+45 min", 2700), ("+2 horas", 7200), ("+30s", 30), ("+1 día", 86400), ("+1h 5 minutos", 3900)):
        assert cerca(t, s), t
    assert M.cuando_es("encender") is None
    assert time.strftime("%H:%M", time.localtime(M.cuando_es("2030-05-01T09:30"))) == "09:30"
    for t in ("+", "10m", "+10x", "mañana"):
        with pytest.raises(ValueError):
            M.cuando_es(t)


def test_desde_el_segundo_plano_ningun_programa_sale_en_la_pantalla_del_usuario(h, monkeypatch):
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    mira = "echo [$DISPLAY$WAYLAND_DISPLAY]"
    assert h._comando(mira) == "[:0wayland-0]"
    h.papel = "fondo"
    assert h._comando(mira) == "[]"
    assert "usa antes ver_pantalla" in h._comando("echo 'xeyes: Error: Can'\\''t open display:'; exit 1")
    h.env = {"DISPLAY": ":90", "PATH": "/usr/bin"}          # ya tiene la suya
    assert h._comando(mira) == "[:90]"


def test_si_el_lector_de_controles_no_arranca_no_insiste(tmp_path, monkeypatch):
    from jarvis import escritorio as E
    marca = tmp_path / "veces"
    falso = tmp_path / "python"
    falso.write_text(f"#!/bin/sh\necho x >> {marca}\nexit 1\n")
    falso.chmod(0o755)
    monkeypatch.setattr(E, "PY_SISTEMA", str(falso))
    e = E.Escritorio.__new__(E.Escritorio)
    e.acc, e.env, e.sin_acc = None, None, 0.0
    v = {"pid": 1, "titulo": "x"}
    assert e._accesible(v) == [] and e._accesible(v) == [] and e._accesible(v) == []
    assert marca.read_text().count("x") == 2 and e.sin_acc
    falso.write_text("#!/bin/sh\nread x\necho roto\n")      # contesta mal, pero vive: no se da por perdido
    e.sin_acc = 0.0
    assert e._accesible(v) == [] and not e.sin_acc


@pytest.mark.parametrize("env", [None, {"DISPLAY": ":90", "XAUTHORITY": "/virtual"}])
def test_la_contrasena_se_pide_en_la_pantalla_del_usuario(h, monkeypatch, tmp_path, env):
    """También desde el segundo plano: en la pantalla virtual nadie vería la ventana."""
    z = tmp_path / "zenity"
    z.write_text("#!/bin/sh\necho \"[$DISPLAY|$XAUTHORITY]\"\n"); z.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.setenv("DISPLAY", ":0")
    h.papel, h.env = "fondo", env
    monkeypatch.setenv("XAUTHORITY", "/mia")
    assert h._comando(str(M.BIN / "clave")) == "[:0|/mia]"
    monkeypatch.delenv("XAUTHORITY")
    assert h._comando(str(M.BIN / "clave")) == "[:0|]"
