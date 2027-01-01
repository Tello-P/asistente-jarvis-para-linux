"""Lo que se le encarga se acaba y se comprueba; si no puede, lo dice. Nunca se para en silencio."""
import json
import threading
import time
from types import SimpleNamespace as S

import pytest

from jarvis import claude as C, config, nucleo as N, politica, tareas as T, voz
from jarvis.claude import Claude
from jarvis.herramientas import Herramientas
from tests.test_claude import CTX, bien, falso, usa  # noqa: F401
from tests.test_coordinador import arranca, c, en_marcha, quieto  # noqa: F401
from tests.test_fondo import espera, n  # noqa: F401


@pytest.fixture(autouse=True)
def notas(monkeypatch):
    """Sin notificaciones de verdad en el escritorio de quien prueba."""
    r = []
    monkeypatch.setattr(N.Nucleo, "notifica", staticmethod(r.append))
    return r


def encargo(c, *respuestas, exige=True, al_pensar=lambda t: None):
    """Un encargo cuyo cerebro contesta eso, por orden. Devuelve (tarea, lo que se le fue pidiendo)."""
    quedan, pedido = list(respuestas), []

    def piensa(t, ov):
        pedido.append(t.empujon)
        t.exige = exige
        al_pensar(t)
        return quedan.pop(0)
    c.piensa_tarea = piensa
    t = c.tareas.lanza("rellena el formulario", "Formulario", sitio="pantalla")
    espera(lambda: not t.activa)
    return t, pedido


# ---- acabar y comprobar ----
def test_marca_de_cierre():
    assert T.cierre("Listo, señor. [[hecho]]") == ("hecho", "Listo, señor.")
    assert T.cierre("Falta la clave. [[Impedido: sin clave]]") == ("impedido", "Falta la clave.")
    assert T.cierre("He llegado al límite de pasos sin terminar.")[0] == "impedido"
    assert T.cierre("Listo.") == (None, "Listo.") and T.cierre("[[voz: a=b]] Ya")[0] is None


def test_si_para_sin_cerrar_se_le_manda_seguir(c):
    t, pedido = encargo(c, "Voy por la mitad.", "Enviado. [[hecho]]")
    assert len(pedido) == 2 and "sin decir cómo termina" in pedido[1] and t.fin == "hecho" and t.resultado == "Enviado."


def test_no_vale_decir_hecho_sin_mirar(c):
    def al_pensar(t):
        t.h.sin_comprobar = not t.empujon
    t, pedido = encargo(c, "Hecho. [[hecho]]", "Comprobado. [[hecho]]", al_pensar=al_pensar)
    assert "no has mirado" in pedido[1] and t.resultado == "Comprobado."


def test_si_no_hay_forma_de_comprobarlo_lo_dice(c):
    t, pedido = encargo(c, *["Hecho. [[hecho]]"] * 3, al_pensar=lambda t: setattr(t.h, "sin_comprobar", True))
    assert len(pedido) == 3 and "no he podido comprobar" in t.resultado


def test_impedido_o_pregunta_no_se_discute(c):
    t, pedido = encargo(c, "No me deja entrar. [[impedido]]")
    assert len(pedido) == 1 and t.fin == "impedido" and "no ha podido" in t.ficha()
    assert c.cola.get(timeout=1)[2] == "No me deja entrar." and c.tareas.a_medias() is t       # «sigue» la retoma


def test_que_cuenta_como_comprobado(c, monkeypatch):
    h = Herramientas(c.cfg, None, c.ov, c.mem, None, threading.Event(), c, S(sitio="pantalla"))
    salidas = {"_tecla": "Pulsado", "_clic": "Clic hecho", "_captura": ("Captura", "img"), "_comando": "Error: x"}
    for k, v in salidas.items():
        monkeypatch.setattr(Herramientas, k, lambda h, _v=v, **a: _v)
    vista = [""]
    monkeypatch.setattr(Herramientas, "_vista", lambda h: vista[0])
    h.usar("tecla", {"combo": "a"}, claude=True); assert h.sin_comprobar
    h.usar("comando", {"cmd": "x"}, claude=True); assert h.sin_comprobar          # ha fallado: no enseña nada
    h.usar("captura", {}, claude=True); assert not h.sin_comprobar
    h.usar("clic", {"id": 1}, claude=True); assert h.sin_comprobar
    vista[0] = "\nAhora se ve"
    h.usar("clic", {"id": 1}, claude=True); assert not h.sin_comprobar


def test_remata_en_la_misma_sesion(c, falso):
    """De punta a punta con un `claude` de mentira."""
    s = {"type": "system", "session_id": "s1"}
    cl = falso([[s, usa("comando", cmd="mkdir x"), bien("He empezado.")], [s, bien("Creada. [[hecho]]")]])
    c.cfg["claude"], c.nube, c.cfg["local"] = cl.cfg, S(lista=lambda: False), dict(config.DEFECTO["local"])
    t = c.tareas.lanza("crea la carpeta", "Carpeta", sitio="pantalla")
    espera(lambda: not t.activa, 6)
    dicho = [m["message"]["content"] for m in map(json.loads, cl.entrada()) if m["type"] == "user"]
    assert t.resultado == "Creada." and len(dicho) == 2 and "sin decir cómo termina" in dicho[1] and len(cl.usos()) >= 1
    if c.relevo:
        c.relevo.cierra()


# ---- colgarse no es acabar ----
def test_si_claude_se_cuelga_lo_retoma(falso):
    s = {"type": "system", "session_id": "s1"}
    c = falso([[s, usa("comando", cmd="mkdir x")], [s, bien("Terminado.")]], sin_respuesta_min=0.01)
    assert c.principal(CTX) == "Terminado."
    assert "Se ha cortado" in c.entrada()[-1] and "mkdir x" in c.entrada()[-1]


def test_una_herramienta_lenta_no_es_un_cuelgue(falso):
    c = falso([[{"type": "system", "session_id": "s1"}]], sin_respuesta_min=0.005)
    c.h = S(lock=threading.Lock())
    c.h.lock.acquire()
    r = []
    h = threading.Thread(target=lambda: r.append(c._turno(c._listo(), "x", [])))
    h.start()
    time.sleep(1); assert not r         # más del triple del límite, pero está trabajando
    c.h.lock.release()
    h.join(3); assert r[0][0] == "error" and c.cortada


def test_configuracion_antigua(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATOS", tmp_path)
    (tmp_path / "c.toml").write_text("[claude]\nmax_minutos = 20\n")
    assert config.cargar(tmp_path / "c.toml")["claude"]["sin_respuesta_min"] == 20


# ---- avisar siempre ----
def test_soltar_el_raton_se_avisa(c):
    en_marcha(c)
    c.pantalla.cancel.set()
    a = c.cola.get(timeout=2)
    assert a[0] == "aviso" and "movido usted el ratón" in a[2] and a[2].endswith("?")


def test_pararla_a_proposito_no_se_avisa(c):
    t = en_marcha(c)
    c.tareas.para(t)
    espera(lambda: t.estado == "parada")
    time.sleep(0.1); assert c.cola.empty()


def test_un_fallo_se_dice_en_voz_alta(c):
    def rompe(t):
        raise RuntimeError("se ha roto")
    c.procesa = rompe
    arranca(c)
    c.cola.put("haz algo")
    espera(lambda: c.dichas)
    assert "no he podido terminar" in c.dichas[0]
    c.procesa = lambda t: "Sigo vivo."
    c.cola.put("otra"); espera(lambda: "Sigo vivo." in c.dichas)


def test_repite_la_pregunta_sin_contestar(c, notas):
    c.oido = S(seg=S(segundos=0))
    t, _ = encargo(c, "Está a medias. ¿Pongo el 10 de enero? [[pregunta]]")
    c.cuenta(*c.cola.get(timeout=1)[1:])
    assert c.abierta and c.vence - time.time() > 100 and len(t.recuerda) == 2
    c.mira_avisos(0); assert c.cola.empty()
    for quedan in (1, 0):
        t.recuerda = [0] + t.recuerda[1:]
        c.mira_avisos(0)
        a = c.cola.get_nowait()
        assert "Formulario" in a[2] and "10 de enero" in a[2] and len(t.recuerda) == quedan and notas
    c.mira_avisos(0); assert c.cola.empty()         # no machaca
    t.recuerda = [0]
    assert "Descartado" in c.h.usar("parar_tarea", {"id": t.id}, claude=True)[0]
    c.mira_avisos(0); assert c.cola.empty()


def test_lee_las_respuestas_enteras():
    """Vengan de golpe (un encargo) o según se escriben (el coordinador), y vaya o no una pregunta al final."""
    v = voz.Voz.__new__(voz.Voz)
    v.v, v.pronuncia, v.callado = (lambda f: [f]), (lambda t: t), False
    larga = " ".join(f"Esta es la frase número {i} de la respuesta." for i in range(60))
    frases = larga.replace(". ", ".|").split("|")

    def dice(x, tope):
        v.cfg, v.texto = {"hablar_max": tope}, ""
        return " ".join(v._genera(v._frases(x) if isinstance(x, str) else x))
    de_fabrica = config.DEFECTO["voz"]["hablar_max"]
    for fin in ("", " ¿Sigo?"):
        assert dice(larga + fin, de_fabrica) == larga + fin
    assert dice(iter(frases), de_fabrica) == larga
    assert len(v.texto) <= 600 and v.texto.endswith("59 de la respuesta.")
    for x in (larga, iter(frases)):         # quien quiera un límite lo sigue teniendo
        r = dice(x, 400)
        assert r.endswith("El resto está en pantalla.") and len(r) < 440


def test_insiste_antes_de_rendirse_con_un_permiso(c):
    c.cfg["seguridad"]["espera_s"] = 0.15
    c.turno_pregunta = threading.Lock()
    t = S(titulo="Mensaje", cancel=threading.Event())
    assert c.confirmar("borra datos", "rm x", t) is None and len(c.dichas) == 3 and not c.cede
    assert c.confirmar("borra datos", "rm x") is False          # al coordinador, una vez
    h = Herramientas(c.cfg, None, c.ov, c.mem, lambda m, d: None, threading.Event(), c, S(sitio="pantalla"))
    assert not h._permiso("borra", "x") and "no ha contestado" in h.NO
    h.confirmar = lambda m, d: False
    assert not h._permiso("borra", "x") and "NO lo ha autorizado" in h.NO


def test_mientras_insiste_atiende_lo_demas(c):
    c.confirmacion = S(put=lambda v: pytest.fail("no era una respuesta"))
    c.entiende("Qué tiempo hace hoy", time.time()); assert c.cola.empty()
    c.cede = True
    c.entiende("Qué tiempo hace hoy", time.time()); assert c.cola.get_nowait() == "Qué tiempo hace hoy"


# ---- apagarse ----
def test_al_apagarse_dice_lo_que_deja_y_al_volver_lo_recuerda(c, monkeypatch, tmp_path):
    (tmp_path / "claude").mkdir()
    f = tmp_path / "claude/ultima.json"
    u = {"orden": "rellena", "titulo": "Formulario", "sesion": "s1", "opus": False, "acabada": False, "pasos": [], "ts": time.time()}
    cl = Claude(c.cfg["claude"], c.ov, threading.Event())
    cl.ultima = dict(u)
    cl._guarda()
    t = en_marcha(c)
    t.claude = cl
    c.claude.cierra = lambda: None
    c.nav, c.virtual, c.eco = S(ctx=None), S(cierra=lambda: None), None
    salida = []
    monkeypatch.setattr(N.os, "_exit", salida.append)
    monkeypatch.setattr(N, "SOCKET", tmp_path / "sock")
    c.apaga()
    espera(lambda: t.estado == "parada")
    assert salida == [0] and "dejo a medias «Formulario»" in c.dichas[-1]
    c.tareas = T.Tareas(c)
    c.tareas.recupera()
    assert "«Formulario» a medias" in c.cola.get(timeout=1)[2]
    cl.descarta()                       # si la hubiera parado él, no se le recuerda
    c.tareas.recupera()
    assert json.loads(f.read_text())["parada"] and c.cola.empty() and c.tareas.a_medias()


# ---- falsos permisos ----
def test_su_en_espanol_no_es_administrador():
    for t in ("cat > m.txt <<'EOF'\nlos datos, descargados de su fuente\nEOF", "echo 'mide su tiempo'", "notify-send \"Ha llegado su pedido\""):
        assert politica.minimo_comando(t) is None, t
    for t in ("su", "su -", "su -c x", "ls; su bob", "echo x | su", "bash -c 'su bob'", "/bin/su bob", "x && su root", "timeout 5 su -c x", "env su bob", "$(su bob)", "sudo x"):
        assert politica.minimo_comando(t) == "necesita permisos de administrador", t
