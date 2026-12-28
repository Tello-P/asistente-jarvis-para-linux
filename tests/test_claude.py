import copy
import json
import threading
from types import SimpleNamespace as S

from jarvis import claude, config
from jarvis.claude import Claude
from jarvis.nucleo import Nucleo


def test_modelo_y_esfuerzo(monkeypatch):
    monkeypatch.setattr(Claude, "ejecutable", staticmethod(lambda: "claude"))
    c = Claude(dict(config.DEFECTO["claude"]), None, None)
    a = c.orden("m.json", False)
    assert "--model" not in a and "--effort" not in a
    c.cfg.update(modelo="haiku", esfuerzo="low")
    a = c.orden("m.json", False)
    assert a[a.index("--model") + 1] == "haiku" and a[a.index("--effort") + 1] == "low"


CTX = [{"role": "system", "content": "S"}, {"role": "user", "content": "hola"}, {"role": "assistant", "content": "buenas"},
       {"role": "user", "content": "abre eso"}]


def falso(tmp_path, monkeypatch, *lineas):
    """Un «claude» de mentira que guarda lo que recibe y contesta las líneas dadas."""
    sal = tmp_path / "sal"
    sal.write_text("\n".join(json.dumps(x) for x in lineas) + "\n")
    exe = tmp_path / "claude-falso"
    exe.write_text(f'#!/bin/sh\ncat > "{tmp_path}/entrada"\ncat "{sal}"\n')
    exe.chmod(0o700)
    monkeypatch.setattr(Claude, "ejecutable", staticmethod(lambda: str(exe)))
    monkeypatch.setattr(claude, "DATOS", tmp_path)
    ov = S(log=lambda *a: None, estado=lambda *a, **k: None)
    return Claude({**config.DEFECTO["claude"], "siempre": True}, ov, threading.Event())


def test_principal_lleva_la_conversacion(tmp_path, monkeypatch):
    c = falso(tmp_path, monkeypatch, {"type": "result", "result": "Hecho.", "is_error": False, "session_id": "x"})
    assert c.lista() and c.principal(CTX) == "Hecho."
    t = (tmp_path / "entrada").read_text()
    assert "Usuario: hola" in t and "Jarvis: buenas" in t and t.endswith("abre eso")
    c.cfg["siempre"] = False
    assert not c.lista()


def test_si_claude_falla_sigue_la_reserva_sin_repetir(tmp_path, monkeypatch):
    c = falso(tmp_path, monkeypatch,
              {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "mcp__jarvis__comando", "input": {"cmd": "mkdir x", "motivo": "m"}}]}},
              {"type": "result", "result": "límite de uso", "is_error": True})
    n = Nucleo.__new__(Nucleo)
    vistos = []
    n.claude, n.ov = c, c.ov
    n.local = S(contexto=lambda t: copy.deepcopy(CTX))
    n.nube = S(lista=lambda: True, responder=lambda ctx: vistos.append(ctx[-1]["content"]) or "Desde la reserva")
    assert n.piensa("abre eso") == "Desde la reserva"
    assert "YA están hechos" in vistos[0] and "mkdir x" in vistos[0]
