"""Lo que va a decir de un encargo tiene que seguir siendo cierto en el momento de decirlo."""
import json
import threading
import time
from types import SimpleNamespace as S

import pytest

from jarvis import config, tareas as T
from jarvis.herramientas import Herramientas
from tests.test_acabar import encargo, notas  # noqa: F401
from tests.test_claude import bien, falso  # noqa: F401
from tests.test_coordinador import c  # noqa: F401
from tests.test_fondo import espera, n  # noqa: F401


@pytest.fixture
def viejo(c):
    """Un encargo que acabó hace un minuto largo y cuyo aviso aún no se ha dicho."""
    c.claude.lista = lambda: True

    def hace(texto="No hay internet. ¿Lo intento otra vez? [[pregunta]]", edad=70):
        t, _ = encargo(c, texto)
        t.vista -= edad
        return t, c.cola.get(timeout=1)[1:]
    return hace


def repaso(c, *r):
    vistos = []

    def revisa(t, texto):
        vistos.append(texto)
        if isinstance(r[0], BaseException):
            raise r[0]
        return r
    c.tareas.revisa = revisa
    return vistos


def test_lo_reciente_se_dice_sin_repasar(c, viejo):
    vistos = repaso(c, "nada", "")
    _, a = viejo("Hecho, señor. [[hecho]]", 0)
    c.cuenta(*a)
    assert c.dichas == ["Hecho, señor."] and not vistos


def test_si_ha_cambiado_dice_lo_nuevo(c, viejo):
    vistos = repaso(c, "cambia", "Ya ha vuelto internet, señor.")
    t, a = viejo()
    c.cuenta(*a)
    assert not c.dichas and not c.ocupado and not c.abierta      # mientras lo comprueba, está libre
    b = c.cola.get(timeout=1)[1:]
    c.cuenta(*b)
    assert c.dichas == ["Ya ha vuelto internet, señor."] and len(vistos) == 1
    assert t.fin == "hecho" and not t.recuerda and t.resultado == c.dichas[0]       # no vuelve a preguntar
    assert "vuelto internet" in c.mem.ultimos(2, 99)[-1][2]


def test_si_sigue_igual_lo_dice_tal_cual(c, viejo):
    repaso(c, "igual", "")
    t, a = viejo()
    c.cuenta(*a); c.cuenta(*c.cola.get(timeout=1)[1:])
    assert c.dichas == ["No hay internet. ¿Lo intento otra vez?"] and len(t.recuerda) == 2


def test_si_ya_no_hace_falta_se_calla_pero_queda_apuntado(c, viejo):
    repaso(c, "nada", "")
    t, a = viejo()
    c.cuenta(*a)
    espera(lambda: t.recuerda == [])
    time.sleep(0.1)
    assert not c.dichas and c.cola.empty() and "No se ha dicho" in c.mem.ultimos(2, 99)[-1][2]


def test_si_no_se_puede_comprobar_dice_de_cuando_es(c, viejo):
    repaso(c, config.Cancelado())               # se ha pasado de tiempo
    _, a = viejo("Hay tres correos. [[hecho]]", 130)
    c.cuenta(*a); c.cuenta(*c.cola.get(timeout=1)[1:])
    assert c.dichas == ["Esto es de hace 2 minutos y puede haber cambiado. Hay tres correos."]


def test_no_se_repasa_sin_fin(c, viejo):
    vistos = repaso(c, "igual", "")
    _, a = viejo()
    for _ in range(2):
        c.cuenta(*a)
        a = list(c.cola.get(timeout=1)[1:])
        a[3] -= 20                              # otra vez ha tenido que esperar
    c.cuenta(*a)
    assert len(vistos) == 2 and len(c.dichas) == 1


def test_lo_retomado_ya_no_se_cuenta(c, viejo):
    vistos = repaso(c, "igual", "")
    t, a = viejo(edad=0)
    c.piensa_tarea = lambda t, ov: "Ya está. [[hecho]]"
    c.tareas.retoma(t, "sí, inténtalo")
    c.cuenta(*a)
    assert not c.dichas and not vistos


def test_lo_privado_no_sale_del_pc_ni_para_repasarlo(c, viejo):
    vistos = repaso(c, "igual", "")
    t, a = viejo("Resumen. [[hecho]]")
    t.privada = True
    c.cuenta(*a)
    assert not vistos and c.dichas[0].endswith("Resumen.")


def test_los_recordatorios_tambien_se_repasan(c, viejo, notas):
    vistos = repaso(c, "nada", "")
    c.oido = S(seg=S(segundos=0))
    t, _ = viejo()
    t.recuerda = [0, 0]
    c.mira_avisos(0)
    c.cuenta(*c.cola.get(timeout=1)[1:])
    espera(lambda: t.recuerda == [])
    assert vistos and not c.dichas


def test_quien_repasa_solo_mira(c, monkeypatch):
    h = Herramientas(c.cfg, None, c.ov, c.mem, lambda m, d: True, threading.Event(), c, papel="revisa")
    assert set(h.lista("claude")) == {"ver_pantalla", "captura", "ventanas", "comando", "web_abrir", "web_leer", "buscar_memoria"}
    monkeypatch.setattr(Herramientas, "_comando", lambda h, cmd: "ok")
    for cmd in ("touch x", "ls > x", "rm x", "ls; touch x", "sed -i s/a/b/ x", "cat ~/.ssh/id_rsa", "python -c 1", "find . -delete"):
        assert h.usar("comando", {"cmd": cmd}, claude=True)[0].startswith("Error"), cmd
    assert h.usar("comando", {"cmd": "ls -la ~/Descargas && cat a.txt"}, claude=True)[0] == "ok"
    for otra in ("clic", "escribir", "abrir", "web_clic", "en_pantalla"):
        assert "no existe" in h.usar(otra, {}, claude=True)[0]


def test_repaso_de_punta_a_punta(c, falso, monkeypatch):
    """Con un `claude` de mentira."""
    monkeypatch.setattr("jarvis.escritorio.Escritorio", lambda *a: (_ for _ in ()).throw(OSError()))
    cl = falso([[bien("[[cambia]] Ya está arreglado.")], [bien("[[igual]]")], [bien("No sé.")]])
    c.cfg["claude"] = cl.cfg
    t = T.Tarea("mira si hay internet", "Internet")
    t.vista = time.time() - 90
    c.mem.turno("ya lo he arreglado yo", "Muy bien.")
    assert c.tareas.revisa(t, "No hay internet.") == ("cambia", "Ya está arreglado.")
    assert c.tareas.revisa(t, "No hay internet.") == ("igual", "")
    with pytest.raises(ValueError):
        c.tareas.revisa(t, "No hay internet.")
    dicho = json.loads(cl.entrada()[0])["message"]["content"]
    assert "No hay internet." in dicho and "hace 90 segundos" in dicho and "ya lo he arreglado yo" in dicho
    assert not c.permisos and "--effort low" in cl.usos()[0]
