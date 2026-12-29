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
    v = lambda a, k: a[a.index(k) + 1]
    a = c.orden("m.json", False)
    assert (v(a, "--model"), v(a, "--effort")) == ("sonnet", "medium") and "ESCALAR" in v(a, "--system-prompt")
    a = c.orden("m.json", False, True)
    assert v(a, "--model") == "opus" and "ESCALAR" not in v(a, "--system-prompt")
    c.cfg.update(modelo="", esfuerzo="", experto="")
    a = c.orden("m.json", False)
    assert "--model" not in a and "--effort" not in a and "ESCALAR" not in v(a, "--system-prompt")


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


def test_sonnet_pasa_lo_dificil_a_opus(tmp_path, monkeypatch):
    c = falso(tmp_path, monkeypatch)
    r = lambda t: json.dumps({"type": "result", "result": t, "is_error": False, "session_id": "s1"})
    (tmp_path / "claude-falso").write_text(f"""#!/bin/sh
cat > /dev/null
echo "$@" | tr '\\n' ' ' >> "{tmp_path}/usos"; echo >> "{tmp_path}/usos"
case "$*" in *"--model opus"*) echo '{r("Resuelto a fondo.")}';; *) echo '{r("ESCALAR")}';; esac
""")
    assert c.principal(CTX) == "Resuelto a fondo."
    usos = (tmp_path / "usos").read_text().strip().splitlines()
    assert len(usos) == 2 and "--model sonnet" in usos[0] and "--model opus" in usos[1] and "--resume s1" in usos[1]


def test_solo_escala_si_lo_pide_claramente():
    assert claude.ESCALA.search("ESCALAR") and claude.ESCALA.search("**ESCALAR**.")
    assert not claude.ESCALA.search("Para escalar la imagen usa el botón") and not claude.ESCALA.search("He puesto ESCALAR en el título y guardado.")


def test_retoma_la_tarea_interrumpida(tmp_path, monkeypatch):
    c = falso(tmp_path, monkeypatch)
    (tmp_path / "claude-falso").write_text(f"""#!/bin/sh
cat > "{tmp_path}/entrada"
echo "$@" | tr '\\n' ' ' >> "{tmp_path}/usos"; echo >> "{tmp_path}/usos"
case "$*" in
*"--resume perdida"*) echo '{json.dumps({"type": "result", "result": "No conversation found", "is_error": True})}';;
*--resume*) echo '{json.dumps({"type": "result", "result": "Terminado.", "is_error": False, "session_id": "s1"})}';;
*) echo '{json.dumps({"type": "system", "session_id": "s1"})}'
   echo '{json.dumps({"type": "assistant", "session_id": "s1", "message": {"content": [{"type": "tool_use", "name": "mcp__jarvis__abrir", "input": {"nombre": "krillion"}}]}})}'
   [ -f "{tmp_path}/rapido" ] && echo '{json.dumps({"type": "result", "result": "Hecho.", "is_error": False, "session_id": "s2"})}' || exec sleep 20;;
esac
""")
    usos = lambda: (tmp_path / "usos").read_text().strip().splitlines()[-1]

    def corta():
        while not c.pasos:
            pass
        c.cancel.set(); c.corta()
    threading.Thread(target=corta).start()
    try:
        c.principal(CTX, "resuelve el juego"); assert False
    except config.Cancelado:
        pass
    c.cancel.clear()
    otro = Claude(c.cfg, c.ov, c.cancel)                    # tras reiniciar Jarvis también
    assert otro.principal(CTX, "sigue") == "Terminado." and "--resume s1" in usos()
    assert "se interrumpió" in (tmp_path / "entrada").read_text()
    (tmp_path / "rapido").touch()
    assert otro.principal(CTX, "abre spotify") == "Hecho." and "--resume" not in usos()     # ya acabada: tarea nueva
    f = tmp_path / "claude/ultima.json"
    f.write_text(json.dumps({**json.loads(f.read_text()), "sesion": "perdida"}))
    assert otro.principal(CTX, "continúa con eso") == "Hecho." and "--resume" not in usos()
    assert "krillion" in (tmp_path / "entrada").read_text()
