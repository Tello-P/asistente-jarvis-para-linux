"""El coordinador habla y reparte; los encargados hacen. Un solo ratón: de uno en uno."""
import json
import threading
import time
from types import SimpleNamespace as S

import pytest

from jarvis import claude as C, config, nucleo as N, rapidas, tareas as T
from jarvis.claude import Claude
from jarvis.herramientas import Herramientas
from jarvis.recetas import Recetas
from tests.test_claude import bien, falso, usa  # noqa: F401
from tests.test_fondo import espera, n  # noqa: F401


@pytest.fixture
def c(n, monkeypatch, tmp_path):
    """Núcleo con el papel de coordinador y encargados que hacen lo que diga `guion`."""
    monkeypatch.setattr(C, "DATOS", tmp_path)
    n.h = Herramientas(n.cfg, n.esc, n.ov, n.mem, n.confirmar, n.cancel, n, papel="coordinador")
    n.pantalla = S(cancel=None, t_clic=0, acc=None, activa=lambda: None)
    n.oido, n.pausa, n.permisos = None, 0, {}
    n.para = lambda: N.Nucleo.para(n)
    n.local = S(corta=lambda: None)
    n.claude = S(corta=lambda: None, lista=lambda: False, precalienta=lambda: None, pasos=[], fue_opus=False)
    n.dichas = []
    n.voz.decir = n.dichas.append
    yield n
    n.tareas.para_todas()


def quieto(t, ov=None):
    """Un encargado que trabaja hasta que le paran."""
    while not t.cancel.wait(0.01):
        pass
    raise config.Cancelado()


def en_marcha(c, orden="rellena el formulario", titulo="Formulario", hace=quieto, **k):
    t = c.tareas.lanza(orden, titulo, hace, sitio="pantalla", **k)
    espera(lambda: t.estado == "trabajando")
    return t


def arranca(c):
    threading.Thread(target=c.trabaja, daemon=True).start()


# ---- un solo ratón ----
def test_en_pantalla_de_una_en_una_y_por_orden(c):
    dentro, orden, solapes = [], [], []

    def hace(t):
        dentro.append(t.id)
        solapes.append(len(dentro))
        orden.append(t.id)
        time.sleep(0.05)
        dentro.remove(t.id)
        return "ok"
    ts = [c.tareas.lanza(f"cosa {i}", "", hace, sitio="pantalla") for i in range(5)]
    espera(lambda: all(t.estado == "hecha" for t in ts))
    assert orden == [t.id for t in ts] and max(solapes) == 1


def test_el_fondo_va_a_la_vez_que_la_pantalla(c):
    c.cfg["fondo"]["a_la_vez"] = 1
    c.tareas = T.Tareas(c)
    f = c.tareas.lanza("bajar", "Bajar", quieto)
    p = en_marcha(c)
    espera(lambda: f.estado == "trabajando")
    assert p.estado == "trabajando" and c.tareas.en_pantalla() == [p] and not c.ocupado


def test_el_turno_no_pasa_con_una_accion_a_medias(c, monkeypatch):
    """Parar una tarea no basta: la siguiente espera a que sus manos estén quietas."""
    pasos = []

    def lenta(h):
        pasos.append("empieza")
        time.sleep(0.4)
        pasos.append("acaba")
        return "Hecho"
    monkeypatch.setattr(Herramientas, "_ventanas", lenta)

    def hace(t):
        threading.Thread(target=t.h.usar, args=("ventanas", {}), daemon=True).start()
        quieto(t)
    a = en_marcha(c, hace=hace)
    espera(lambda: pasos == ["empieza"])
    b = c.tareas.lanza("otra", "Otra", lambda t: pasos.append("otra") or "ok", sitio="pantalla")
    c.tareas.para(a)
    espera(lambda: b.estado == "hecha")
    assert pasos == ["empieza", "acaba", "otra"] and a.estado == "parada"


def test_cada_encargado_tiene_su_parada(c):
    a = en_marcha(c)
    assert c.pantalla.cancel is a.cancel and a.h.esc is c.pantalla and a.h.papel == "pantalla"
    c.cancel.set()                      # cortar la charla no toca el encargo
    time.sleep(0.1)
    assert a.estado == "trabajando"


def test_agarrar_el_raton_lo_para_todo_en_pantalla(c):
    f = c.tareas.lanza("bajar", "Bajar", quieto)
    a = en_marcha(c)
    b = c.tareas.lanza("otra", "Otra", quieto, sitio="pantalla")
    c.pantalla.cancel.set()             # lo que hace Escritorio.mover si el usuario mueve el ratón
    espera(lambda: a.estado == b.estado == "parada")
    assert f.estado == "trabajando"


def test_un_comando_de_fondo_no_abre_ventanas_al_usuario(c, monkeypatch):
    usos = []
    monkeypatch.setattr(Herramientas, "_usa_virtual", lambda h: usos.append(1))
    monkeypatch.setattr(Herramientas, "_comando", lambda h, cmd: "ok")
    h = Herramientas(c.cfg, None, c.ov, c.mem, None, threading.Event(), c, S(sitio="fondo"))
    h.usar("comando", {"cmd": "ls ~"}); assert not usos
    h.usar("comando", {"cmd": "xdotool key Return"}); h.usar("comando", {"cmd": "xdg-open a.pdf"}); assert len(usos) == 2
    p = Herramientas(c.cfg, None, c.ov, c.mem, None, threading.Event(), c, S(sitio="pantalla"))
    p.usar("comando", {"cmd": "xdg-open a.pdf"}); assert len(usos) == 2


# ---- hablar mientras trabaja ----
def test_se_puede_hablar_mientras_trabaja(c):
    t = en_marcha(c)
    c.piensa = lambda texto: "París, señor."
    arranca(c)
    c.entiende("¿Cuál es la capital de Francia?", time.time())
    espera(lambda: "París, señor." in c.dichas)
    assert t.estado == "trabajando"


def test_como_va(c):
    t = en_marcha(c)
    t.h.ov.log("piensa", "Escribo el apellido")
    c.tareas.lanza("ordena el correo", "Correo", quieto, sitio="pantalla")
    for frase in ("¿Cómo va?", "¿Qué estás haciendo?", "¿por dónde vas?"):
        r = rapidas.intenta(frase, c.h)
        assert "Formulario en su pantalla" in r and "Escribo el apellido" in r and "esperando turno" in r, frase
    assert "Formulario" in rapidas.intenta("¿Cómo va lo del formulario?", c.h)
    assert rapidas.intenta("¿Cómo va el Madrid?", c.h) is None      # no es de los encargos
    f = c.encargos()
    assert f"nº {t.id} «Formulario» · en pantalla · trabajando" in f and "Escribo el apellido" in f and "espera turno" in f


def test_el_coordinador_encarga_con_sus_herramientas(c):
    c.actual, c.piensa_tarea = "usa Opus y rellena el formulario", lambda t, ov: quieto(t)
    r = c.h.usar("en_pantalla", {"tarea": "rellena", "titulo": "Formulario"}, claude=True)[0]
    t = c.tareas.lista[-1]
    assert f"número {t.id}" in r and "NO está hecho" in r and t.sitio == "pantalla" and t.opus and c.h.lanzadas == [t]
    assert "Espera turno" in c.h.usar("en_pantalla", {"tarea": "otra", "titulo": "Otra"}, claude=True)[0]
    f = c.h.usar("segundo_plano", {"tarea": "baja", "titulo": "Bajar"}, claude=True) and c.tareas.lista[-1]
    assert f.sitio == "fondo"
    espera(lambda: t.estado == f.estado == "trabajando")
    assert "Parado" in c.h.usar("parar_tarea", {"id": f.id}, claude=True)[0]
    espera(lambda: f.estado == "parada")
    assert t.estado == "trabajando" and c.h.usar("parar_tarea", {"id": 999}, claude=True)[0].startswith("Error")
    assert "Parados: 2" in c.h.usar("parar_tarea", {"id": 0}, claude=True)[0]


# ---- parar ----
@pytest.mark.parametrize("ocupado", [False, True])
def test_para_detiene_la_pantalla_y_no_el_fondo(c, ocupado):
    f = c.tareas.lanza("bajar", "Bajar", quieto)
    a = en_marcha(c)
    b = c.tareas.lanza("otra", "Otra", quieto, sitio="pantalla")
    espera(lambda: f.estado == "trabajando")
    c.ocupado = ocupado
    for t in ("Vale", "No", "Calla", "Gracias"):
        c.entiende(t, time.time())
        assert not c.cancel.is_set(), t
    assert a.estado == "trabajando"
    c.entiende("¡Para, para!", time.time())
    espera(lambda: a.estado == b.estado == "parada")
    assert f.estado == "trabajando" and c.cancel.is_set() == ocupado


def test_para_suelto_con_solo_fondo(c):
    a, b = c.tareas.lanza("bajar", "Bajar", quieto), c.tareas.lanza("vuelos", "Vuelos", quieto)
    c.cortado = True                    # solo quería que se callara
    c.entiende("Para", time.time()); assert not c.dichas and a.activa
    c.entiende("Para", time.time()); assert "¿Cuál paro?" in c.dichas[-1]
    c.tareas.para(a); espera(lambda: a.estado == "parada")
    c.entiende("Para", time.time()); espera(lambda: b.estado == "parada")


def test_parar_una_por_su_nombre(c):
    a, f = en_marcha(c), c.tareas.lanza("descargar los apuntes", "Apuntes", quieto)
    assert "Cuál" in rapidas.intenta("para la búsqueda", c.h) and a.activa and f.activa
    c.entiende("Para la descarga", time.time())         # no es un «para» a lo de la pantalla
    assert not a.quieta.is_set() and c.cola.get_nowait() == "Para la descarga"
    assert rapidas.intenta("para la descarga", c.h) == "Parado."
    espera(lambda: f.estado == "parada")
    assert a.estado == "trabajando"
    assert "Cuál" in rapidas.intenta("para la descarga", c.h) and a.activa     # la única que queda no es una descarga


def test_parada_de_emergencia(c):
    a, f = en_marcha(c), c.tareas.lanza("bajar", "Bajar", quieto)
    assert c.atiende({"op": "para"}) == {"texto": "Parado"}
    espera(lambda: a.estado == f.estado == "parada")


# ---- corregir ----
def test_corregir_sigue_la_misma_tarea_con_lo_hecho(c):
    vueltas = []

    def piensa(t, ov):
        vueltas.append((list(t.correcciones), t.hechos()))
        if len(vueltas) == 1:
            t.h._anota("comando", {"cmd": "mkdir x"})
            quieto(t)
        assert not t.cancel.is_set()
        return "Hecho en el otro."
    c.piensa_tarea = piensa
    a = en_marcha(c, hace=None)
    b = c.tareas.lanza("otra", "Otra", quieto, sitio="pantalla")
    espera(lambda: vueltas)
    assert "Corregido" in c.h.usar("corregir_tarea", {"id": a.id, "texto": "en el otro campo"}, claude=True)[0]
    espera(lambda: a.estado == "hecha")
    assert vueltas[1][0] == ["en el otro campo"] and "mkdir x" in vueltas[1][1][0] and a.resultado == "Hecho en el otro."
    espera(lambda: b.estado == "trabajando")        # y no perdió el turno


def test_corregir_una_que_espera_turno(c):
    en_marcha(c)
    visto = []
    c.piensa_tarea = lambda t, ov: visto.append(list(t.correcciones)) or "ok"
    b = c.tareas.lanza("abre el informe", "Informe", sitio="pantalla")
    assert c.tareas.corrige(b, "el de marzo") is b and b.estado == "en cola"
    c.tareas.para(c.tareas.lista[0])
    espera(lambda: b.estado == "hecha")
    assert visto == [["el de marzo"]]


def test_lo_pedido_antes_de_corregir_ya_no_vale(c, monkeypatch):
    """Una acción que esperaba su turno dentro de la tarea no se cuela tras la corrección."""
    hechas, empieza = [], threading.Event()

    def primera(h):
        empieza.set()
        time.sleep(0.3)
        return "ok"
    monkeypatch.setattr(Herramientas, "_ventanas", primera)
    monkeypatch.setattr(Herramientas, "_tecla", lambda h, combo: hechas.append(combo) or "ok")

    def piensa(t, ov):
        if t.correcciones:
            time.sleep(0.2)
            return "ok"
        threading.Thread(target=t.h.usar, args=("ventanas", {}), daemon=True).start()
        empieza.wait(2)

        def vieja():
            try:
                t.h.usar("tecla", {"combo": "Return"})
            except config.Cancelado:
                hechas.append("anulada")
        threading.Thread(target=vieja, daemon=True).start()
        quieto(t)
    c.piensa_tarea = piensa
    a = en_marcha(c, hace=None)
    empieza.wait(2)
    time.sleep(0.05)
    c.tareas.corrige(a, "no pulses Intro")
    espera(lambda: a.estado == "hecha")
    assert hechas == ["anulada"]


def test_parar_gana_a_corregir(c):
    c.piensa_tarea = lambda t, ov: quieto(t)
    a = en_marcha(c, hace=None)
    with a.lock:
        c.tareas.corrige(a, "x")
        c.tareas.para(a)
    espera(lambda: a.estado == "parada")


def test_no_en_el_otro_campo_la_deja_quieta_hasta_decidir(c, monkeypatch):
    pulsadas, decide, pensando = [], threading.Event(), threading.Event()
    monkeypatch.setattr(Herramientas, "_tecla", lambda h, combo: pulsadas.append(combo) or "ok")

    def hace(t):
        while True:
            t.h.usar("tecla", {"combo": "a"})
            time.sleep(0.01)
    a = en_marcha(c, hace=hace)
    c.piensa = lambda texto: pensando.set() or decide.wait(3) and "De acuerdo."
    arranca(c)
    espera(lambda: pulsadas)
    c.entiende("No, me refería a otra cosa", time.time())
    assert pensando.wait(2)
    time.sleep(0.2)
    antes = len(pulsadas)
    time.sleep(0.3)
    assert len(pulsadas) == antes and "quieto" in a.resumen()       # el ratón no se mueve mientras tanto
    decide.set()
    espera(lambda: len(pulsadas) > antes)                           # no iba con ella: sigue sola
    assert a.estado == "trabajando" and not a.correcciones


def test_corregir_una_acabada_la_retoma(c):
    c.piensa_tarea = lambda t, ov: "¿El de marzo o el de abril?" if not t.correcciones else f"Abierto el de {t.correcciones[-1]}."
    a = c.tareas.lanza("abre el informe", "Informe", sitio="pantalla")
    espera(lambda: a.estado == "hecha")
    r = c.h.usar("corregir_tarea", {"id": a.id, "texto": "abril"}, claude=True)[0]
    b = c.tareas.lista[-1]
    assert str(b.id) in r and b is not a and a not in c.tareas.lista
    espera(lambda: b.estado == "hecha")
    assert b.resultado == "Abierto el de abril." and b.orden == "abre el informe"


def test_una_pregunta_del_encargado_abre_el_micro(c):
    c.oido = S(seg=S(segundos=0))
    c.cuenta(S(orden="x"), "Hecho."); assert not c.abierta
    c.cuenta(S(orden="x"), "¿Cuál de los dos?"); assert c.abierta


# ---- sigue ----
def test_sigue_retoma_lo_parado(c):
    a = en_marcha(c)
    c.tareas.para(a)
    espera(lambda: a.estado == "parada")
    c.piensa_tarea = lambda t, ov: "Terminado."
    assert "Sigo" in c.procesa("Sigue")
    b = c.tareas.lista[-1]
    espera(lambda: b.estado == "hecha")
    assert b.orden == a.orden and b.correcciones == ["Sigue por donde ibas."]


def test_sigue_tras_reiniciar(c, tmp_path):
    (tmp_path / "claude").mkdir()
    f = tmp_path / "claude/ultima.json"
    u = {"orden": "resuelve el juego", "titulo": "Juego", "sesion": "s1", "opus": False, "acabada": False, "pasos": ["abrir x"], "ts": time.time()}
    for malo in ({**u, "acabada": True}, {**u, "ts": 0}, {k: v for k, v in u.items() if k != "orden"}):     # el último, de una versión anterior
        f.write_text(json.dumps(malo)); c.tareas.recupera(); assert not c.tareas.lista
    f.write_text(json.dumps(u))
    c.tareas.recupera()
    visto = []
    c.piensa_tarea = lambda t, ov: visto.append((t.sesion["sesion"], t.hechos())) or "ok"
    c.procesa("sigue")
    espera(lambda: visto)
    assert visto == [("s1", ["abrir x"])]


# ---- órdenes sencillas y recetas: también esperan turno ----
def test_abrir_al_momento_o_cuando_toque(c, monkeypatch):
    abiertas = []
    monkeypatch.setattr(Herramientas, "busca_app", lambda h, x: (x, 1.0))
    monkeypatch.setattr(Herramientas, "_abrir", lambda h, nombre: abiertas.append((h.papel, nombre)) or ("Error: no" if nombre == "roto" else "ok"))
    assert rapidas.intenta("Abre Firefox", c.h) == "Abro Firefox." and abiertas == [("pantalla", "firefox")]
    assert rapidas.intenta("Abre roto", c.h) == "No he podido abrirlo."
    a = en_marcha(c)
    assert "Formulario" in rapidas.intenta("Abre Spotify", c.h) and len(abiertas) == 2      # espera
    c.tareas.para(a)
    espera(lambda: abiertas[-1] == ("pantalla", "spotify"))
    assert c.cola.empty()               # salió bien: no hace falta decir más


def test_receta_en_su_turno_y_si_falla_se_piensa(c):
    c.recetas, usos = Recetas(c.mem), []
    c.recetas.busca = lambda t: [["tecla", {"combo": "a"}]]
    c.recetas.sigue = lambda pasos, h: (usos.append(h.papel) or len(usos) == 1, [])
    c.piensa_tarea = lambda t, ov: "Pensado."
    assert c.procesa("ordena la mesa") == "Hecho, señor."
    assert c.procesa("ordena la mesa") == "Pensado." and usos == ["pantalla"] * 2


def test_aprende_la_receta_de_un_encargo(c):
    c.recetas = Recetas(c.mem)
    t = S(sitio="pantalla", dicha="rellena el nombre", juntas=[1], correcciones=[], nuevas=[], cancel=threading.Event(), h=S(diario=[("tecla", {"combo": "a"})]))
    c.aprende_receta(t); c.aprende_receta(t)
    assert c.recetas.busca("rellena el nombre")
    t.dicha, t.juntas = "haz dos cosas", [1, 2]         # salieron dos encargos: ninguno es la orden entera
    c.aprende_receta(t); c.aprende_receta(t)
    assert not c.recetas.busca("haz dos cosas")


# ---- en local ----
def test_en_local_no_pasa_por_el_coordinador(c):
    c.piensa_tarea = lambda t, ov: quieto(t) if not t.correcciones else "Hecho."
    c.piensa = lambda *a: pytest.fail("ha salido del PC")
    c.procesa("en local, resume mi diario secreto")
    t = c.tareas.lista[-1]
    espera(lambda: t.estado == "trabajando")
    t.h.ov.log("piensa", "leo diario.txt")
    assert t.privada and "privado" in c.encargos() and not any(x in c.encargos() for x in ("diario", "secreto"))
    c.entiende("No, el del año pasado", time.time())
    espera(lambda: t.estado == "hecha")
    assert t.correcciones == ["No, el del año pasado"] and c.cola.get(timeout=1)[0] == "aviso" and c.cola.empty()
    c.cuenta(t, "Resumen."); assert not c.mem.ultimos(5, 999)
    c.procesa("en local, pon música de Queen")
    assert "Queen" not in c.encargos()


# ---- el cerebro ----
def test_cada_papel_con_sus_instrucciones(monkeypatch):
    monkeypatch.setattr(Claude, "ejecutable", staticmethod(lambda: "claude"))
    par = lambda a, k: a[a.index(k) + 1]
    o = {p: Claude(dict(config.DEFECTO["claude"]), None, None, papel=p).orden("m") for p in ("coordinador", "pantalla", "fondo")}
    s = {p: par(a, "--system-prompt") for p, a in o.items()}
    assert "coordinador: hablas" in s["coordinador"] and "encargado:" in s["pantalla"] and "segundo plano" in s["fondo"]
    assert par(o["coordinador"], "--tools") == "" and par(o["pantalla"], "--tools") == "WebSearch"
    n = N.Nucleo.__new__(N.Nucleo)
    n.cfg = {}
    pide = lambda p: {x["name"] for x in n.atiende({"op": "herramientas", "papel": p})["herramientas"]}
    assert "en_pantalla" in pide("coordinador") and "clic" not in pide("coordinador")
    assert {"clic", "progreso"} <= pide("pantalla") and "en_pantalla" not in pide("pantalla")


def test_el_encargado_se_corrige_en_la_misma_sesion(c, falso):
    """De punta a punta con un `claude` de mentira."""
    s = {"type": "system", "session_id": "s1"}
    cl = falso([[s, usa("comando", cmd="mkdir x")], [s, bien("Hecho en el otro. [[hecho]]")]])
    c.cfg["claude"], c.nube = cl.cfg, S(lista=lambda: False)
    c.cfg["local"] = dict(config.DEFECTO["local"])
    t = c.tareas.lanza("rellena el formulario", "Formulario", sitio="pantalla")
    espera(lambda: t.claude and t.claude.pasos)
    c.tareas.corrige(t, "en el otro campo")
    espera(lambda: t.estado == "hecha", 6)
    e = [json.loads(x) for x in cl.entrada()]
    dicho = [m["message"]["content"] for m in e if m["type"] == "user"]
    assert "rellena el formulario" in dicho[0] and dicho[1].startswith("[Corrección") and "en el otro campo" in dicho[1] and len(dicho) == 2
    assert t.resultado == "Hecho en el otro." and len(cl.usos()) >= 1 and t.sesion["sesion"] == "s1"
    assert json.loads((C.DATOS / "claude/ultima.json").read_text())["orden"] == "rellena el formulario"
    if c.relevo:
        c.relevo.cierra()
