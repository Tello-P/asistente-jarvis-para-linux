import copy
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jarvis import config, nube


class Ov:
    def __init__(self): self.t = []
    def log(self, *a): self.t.append(a)
    def estado(self, *a, **k): pass


class H:
    def __init__(self): self.usos = []
    def lista(self, _): return {"clic": ("d", {}, False)}

    def usar(self, n, a, nube=False):
        self.usos.append((n, a))
        return ("Captura", "QUJD") if n == "captura" else ("Clic hecho", None)


@pytest.fixture
def srv(monkeypatch, tmp_path):
    monkeypatch.setattr(nube, "CLAVE", tmp_path / "k")
    nube.guarda_clave("secreta")
    guion, pedidas = [], []

    class M(BaseHTTPRequestHandler):
        def do_POST(self):
            c = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            pedidas.append((c, self.headers["Authorization"]))
            cod, r = guion.pop(0)
            if r == "lento":
                time.sleep(3)
            self.send_response(cod); self.end_headers()
            self.wfile.write(json.dumps(r).encode())
        def log_message(self, *a): pass
    s = ThreadingHTTPServer(("127.0.0.1", 0), M)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    cfg = {**config.DEFECTO["nube"], "url": f"http://127.0.0.1:{s.server_port}/v1", "modelos": ["a", "b"]}
    n = nube.Nube(cfg, H(), Ov(), threading.Event())
    yield n, guion, pedidas
    s.shutdown()


def ok(texto=None, *calls):
    m = {"role": "assistant", "content": texto}
    if calls:
        m["tool_calls"] = [{"id": f"i{k}", "type": "function", "extra_content": {"google": {"thought_signature": "F"}},
                            "function": {"name": c, "arguments": json.dumps({"motivo": "x", "id": k})}} for k, c in enumerate(calls)]
    return 200, {"choices": [{"message": m}]}


CTX = [{"role": "system", "content": "S"}, {"role": "user", "content": "haz algo"}]
CUOTA = (429, [{"error": {"code": 429, "message": "Quota exceeded: GenerateRequestsPerDayPerProject"}}])


def test_herramientas_firma_e_imagen(srv):
    n, guion, ped = srv
    guion += [ok(None, "clic", "captura"), ok("Hecho.")]
    ctx = copy.deepcopy(CTX)
    assert n.responder(ctx) == "Hecho." and ctx == CTX
    assert ped[0][1] == "Bearer secreta" and ped[0][0]["reasoning_effort"] == "low"
    m = ped[1][0]["messages"]
    assert m[2]["tool_calls"][0]["extra_content"]["google"]["thought_signature"] == "F"
    assert [x["role"] for x in m[2:]] == ["assistant", "tool", "tool", "user"] and m[3]["tool_call_id"] == "i0"
    assert m[5]["content"][1]["image_url"]["url"].endswith("QUJD")


def test_cuota_pasa_al_siguiente_sin_repetir(srv):
    n, guion, ped = srv
    guion += [ok(None, "clic"), CUOTA, ok("Listo.")]
    assert n.responder(CTX) == "Listo."
    assert [p[0]["model"] for p in ped] == ["a", "a", "b"] and len(n.h.usos) == 1
    assert "YA están hechos" in ped[2][0]["messages"][-1]["content"]
    guion += [ok("Otra.")]
    n.responder(CTX)
    assert ped[-1][0]["model"] == "b"         # «a» sigue en pausa


def test_todo_agotado(srv):
    n, guion, _ = srv
    guion += [ok(None, "clic"), CUOTA, CUOTA]
    with pytest.raises(nube.NoDisponible) as e:
        n.responder(CTX)
    assert len(e.value.hechos) == 1 and "diaria" in str(e.value)


def test_clave_mala_no_prueba_mas(srv):
    n, guion, ped = srv
    guion += [(400, [{"error": {"message": "API key not valid."}}])]
    with pytest.raises(nube.NoDisponible):
        n.responder(CTX)
    assert len(ped) == 1 and "secreta" not in str(n.ov.t)


def test_sin_red(srv):
    n, _, _ = srv
    n.cfg["url"] = "http://127.0.0.1:9/v1"
    with pytest.raises(nube.NoDisponible, match="sin conexión"):
        n.responder(CTX)


def test_parada(srv):
    n, guion, _ = srv
    guion += [(200, "lento")]
    threading.Timer(0.3, n.cancel.set).start()
    t = time.time()
    with pytest.raises(config.Cancelado):
        n.responder(CTX)
    assert time.time() - t < 0.8


def test_clave_privada(srv):
    assert nube.CLAVE.stat().st_mode & 0o777 == 0o600
    nube.guarda_clave("")
    assert not nube.lee_clave() and not srv[0].lista()


def minuto(s, que="GenerateRequestsPerMinutePerProject"):
    return 429, [{"error": {"code": 429, "message": f"Quota exceeded for {que}. Please retry in {s}s."}}]


def test_limite_por_minuto_cambia_y_vuelve(srv):
    n, guion, ped = srv
    guion += [minuto(0.3), ok("Uno."), ok("Dos.")]
    assert n.responder(CTX) == "Uno."
    n.vetados["a"] = time.time() - 1          # renovado
    assert n.responder(CTX) == "Dos."
    assert [p[0]["model"] for p in ped] == ["a", "b", "a"]
    assert "peticiones por minuto" in str(n.ov.t)


def test_todos_al_limite_espera_poco(srv):
    n, guion, ped = srv
    guion += [ok(None, "clic"), minuto(0.2, "InputTokensPerMinute"), minuto(30), ok("Seguido.")]
    t = time.time()
    assert n.responder(CTX) == "Seguido." and 1 < time.time() - t < 3
    assert len(n.h.usos) == 1 and "límite de tokens" in str(n.ov.t) and ped[-1][0]["model"] == "a"
    guion += [minuto(300), minuto(300)]
    n.vetados.clear(); t = time.time()
    with pytest.raises(nube.NoDisponible):
        n.responder(CTX)
    assert time.time() - t < 1


def test_parada_mientras_espera(srv):
    n, guion, _ = srv
    guion += [minuto(20), minuto(20)]
    threading.Timer(0.3, n.cancel.set).start()
    with pytest.raises(config.Cancelado):
        n.responder(CTX)


def test_fallo_no_de_cuota_no_hace_bucle(srv):
    n, guion, ped = srv
    guion += [(400, {"error": {"message": "malo"}})] * 2
    with pytest.raises(nube.NoDisponible):
        n.responder(CTX)
    assert len(ped) == 2


def test_modelo_sin_nivel_de_razonamiento(srv):
    n, guion, ped = srv
    guion += [(400, {"error": {"message": "Thinking level low is not supported"}}), ok("Vale.")]
    assert n.responder(CTX) == "Vale."
    assert ped[1][0]["model"] == "a" and "reasoning_effort" not in ped[1][0]


def test_tipos_de_cuota():
    assert nube.interpreta_error(429, '{"error":{"message":"limit: 0, model: x"}}').espera == 86400
    assert 0 < nube.hasta_medianoche() <= 86460
    assert nube.interpreta_error(429, CUOTA_TXT).espera == pytest.approx(nube.hasta_medianoche(), abs=2)


CUOTA_TXT = json.dumps(CUOTA[1])


def test_modelo_lento_pasa_al_siguiente(srv):
    n, guion, ped = srv
    n.cfg["contesta_s"] = 0.5
    guion += [(200, "lento"), ok("Rápido.")]
    t = time.time()
    assert n.responder(CTX) == "Rápido." and time.time() - t < 2
    assert [p[0]["model"] for p in ped] == ["a", "b"] and n.vetados["a"] > time.time() + 60


def test_reutiliza_la_conexion_y_la_rehace_si_se_cae():
    """Cada paso de una tarea no puede pagar otra vez el saludo TCP y TLS."""
    from jarvis.red import Red
    clientes = []

    class M(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            clientes.append(self.client_address)
            self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers()
            self.wfile.write(b"{}")
            if self.path == "/corta":       # cierra sin avisar, como un servidor que se cansa de esperar
                self.close_connection = True
        def log_message(self, *a): pass
    s = ThreadingHTTPServer(("127.0.0.1", 0), M)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    r, u = Red(), f"http://127.0.0.1:{s.server_port}"
    for camino in ("/", "/", "/corta", "/", "/"):
        assert r.post(u + camino, json={}, timeout=3).status_code == 200
    assert clientes[0] == clientes[1] == clientes[2] != clientes[3] == clientes[4]
    s.shutdown(); s.server_close()


def test_una_conexion_guardada_que_falla_se_repite_una_vez(monkeypatch):
    import requests

    from jarvis.red import Red
    intentos = []

    def post(s, u, **k):
        intentos.append(s)
        if len(intentos) == 2:
            raise requests.ConnectionError("Connection reset by peer")
        if len(intentos) > 3:
            raise requests.ConnectTimeout("sin red")
        return "bien"
    monkeypatch.setattr(requests.Session, "post", post)
    r = Red()
    assert r.post("x") == r.post("x") == "bien" and len(intentos) == 3 and intentos[2] is not intentos[1]
    with pytest.raises(requests.ConnectTimeout):        # sin red no se espera el doble
        r.post("x")
    assert len(intentos) == 4


def test_los_encargos_comparten_los_modelos_agotados(srv):
    n, guion, ped = srv
    guion += [CUOTA, ok("Uno."), ok("Dos.")]
    assert n.responder(CTX) == "Uno."
    otra = nube.Nube(n.cfg, H(), Ov(), threading.Event(), n)
    assert otra.responder(CTX) == "Dos."
    assert [p[0]["model"] for p in ped] == ["a", "b", "b"]      # no vuelve a chocar con «a»
