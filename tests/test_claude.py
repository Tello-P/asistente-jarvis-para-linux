import copy
import json
import sys
import threading
import time
from types import SimpleNamespace as S

import pytest

from jarvis import claude, config
from jarvis.claude import Claude
from jarvis.config import Cancelado
from jarvis.nucleo import Nucleo

FALSO = '''#!%s
import json, sys, time
guion = json.load(open("%s/guion.json"))
log = open("%s/entrada", "a")
opus = "opus" in sys.argv
for l in sys.stdin:
    m = json.loads(l)
    log.write(("OPUS " if opus else "") + json.dumps(m, ensure_ascii=False) + "\\n"); log.flush()
    if m["type"] == "control_request":
        print(json.dumps({"type": "result", "subtype": "error_during_execution", "is_error": True}), flush=True)
        continue
    for e in guion["opus" if opus else "normal"].pop(0):
        print(json.dumps(e), flush=True)
'''


@pytest.fixture
def falso(tmp_path, monkeypatch):
    def hace(normal, opus=(), **cfg):
        (tmp_path / "guion.json").write_text(json.dumps({"normal": normal, "opus": list(opus)}))
        exe = tmp_path / "claude-falso"
        exe.write_text(FALSO % (sys.executable, tmp_path, tmp_path))
        exe.chmod(0o700)
        monkeypatch.setattr(Claude, "ejecutable", staticmethod(lambda: str(exe)))
        monkeypatch.setattr(claude, "DATOS", tmp_path)
        ov = S(log=lambda *a: None, estado=lambda *a, **k: None)
        c = Claude({**config.DEFECTO["claude"], **cfg}, ov, threading.Event(), "H")
        c.entrada = lambda: (tmp_path / "entrada").read_text().splitlines()
        creados.append(c)
        return c
    creados = []
    yield hace
    for c in creados:
        c.cierra()


def bien(t):
    return {"type": "result", "result": t, "is_error": False}


def usa(nombre, **a):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": f"mcp__jarvis__{nombre}", "input": a}]}}


CTX = [{"role": "system", "content": "S"}, {"role": "user", "content": "hola"}, {"role": "assistant", "content": "buenas"},
       {"role": "user", "content": "abre eso"}]


def test_modelo_y_esfuerzo(monkeypatch):
    monkeypatch.setattr(Claude, "ejecutable", staticmethod(lambda: "claude"))
    c = Claude(dict(config.DEFECTO["claude"]), None, None)
    par = lambda a, k: a[a.index(k) + 1]
    a = c.orden("m.json")
    assert (par(a, "--model"), par(a, "--effort")) == ("sonnet", "medium") and "pasar_a_opus" in par(a, "--system-prompt")
    a = c.orden("m.json", opus=True)
    assert (par(a, "--model"), par(a, "--effort")) == ("opus", "medium") and "pasar_a_opus" not in par(a, "--system-prompt")
    c.cfg.update(modelo="", esfuerzo="")
    assert "--model" not in c.orden("m.json") and "--effort" not in c.orden("m.json")


def test_un_solo_proceso_para_varias_ordenes(falso):
    c = falso([[bien("Hecho.")], [bien("Otra.")]])
    assert c.lista() and c.principal(CTX) == "Hecho."
    p = c.proc
    assert c.principal(lambda nueva: f"nueva={nueva}") == "Otra." and c.proc is p
    e = c.entrada()
    assert "Usuario: hola" in e[0] and "Jarvis: buenas" in e[0] and "nueva=False" in e[1]
    assert not c.permisos and not c.token      # sin orden en marcha no puede usar nada


def test_pasa_a_opus_con_lo_ya_hecho(falso):
    c = falso([[usa("comando", cmd="mkdir x"), usa("pasar_a_opus", motivo="difícil")]], [[bien("De Opus.")]])
    assert c.principal(CTX) == "De Opus." and c.fue_opus
    o = [l for l in c.entrada() if l.startswith("OPUS")]
    assert "mkdir x" in o[0] and "YA están hechos" in o[0]


def test_opus_a_peticion():
    n = Nucleo.__new__(Nucleo)
    n.cfg = {"claude": config.DEFECTO["claude"]}
    assert all(map(n.dificil, ["usa Opus para esto", "Piénsalo bien y dime", "pregunta a opus"]))
    assert not any(map(n.dificil, ["abre firefox", "qué piensas", "busca opus magnum"]))


def test_habla_mientras_escribe(falso):
    d = lambda t: {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": t}}}
    c = falso([[d("Hola "), d("Tello."), bien("Hola Tello.")]])
    oido = []
    c.habla = oido.append
    assert c.principal(CTX) == "Hola Tello." and oido == ["Hola ", "Tello."]


def test_parada_inmediata_y_sesion_reutilizable(falso):
    c = falso([[], [bien("Sigo aquí.")]])
    threading.Timer(0.4, c.cancel.set).start()
    t = time.time()
    with pytest.raises(Cancelado):
        c.principal(CTX)
    assert time.time() - t < 0.8
    p = c.proc
    c.cancel.clear()
    assert c.principal(CTX) == "Sigo aquí." and c.proc is p


def test_si_claude_falla_sigue_la_reserva_sin_repetir(falso):
    c = falso([[usa("comando", cmd="mkdir x", motivo="m"), {"type": "result", "result": "límite de uso", "is_error": True}]])
    n = Nucleo.__new__(Nucleo)
    vistos = []
    n.claude, n.ov, n.cfg = c, c.ov, {"claude": c.cfg}
    n.local = S(contexto=lambda t, charla=True: copy.deepcopy(CTX))
    n.nube = S(lista=lambda: True, responder=lambda ctx: vistos.append(ctx[-1]["content"]) or "Desde la reserva")
    assert n.piensa("abre eso") == "Desde la reserva"
    assert "YA están hechos" in vistos[0] and "mkdir x" in vistos[0]
