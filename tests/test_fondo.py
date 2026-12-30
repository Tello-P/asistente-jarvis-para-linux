import queue
import threading
import time
from types import SimpleNamespace as S

import numpy as np
import pytest

from jarvis import config, nucleo as N, rapidas
from jarvis.herramientas import ESQUEMAS, Herramientas
from jarvis.memoria import Memoria, clave_unica, cosas
from jarvis.navegador import Navegador, libre, nombre_limpio
from jarvis.tareas import Tareas
from jarvis.voz import Locucion


@pytest.fixture
def n(tmp_path):
    x = N.Nucleo.__new__(N.Nucleo)
    x.cfg = {k: dict(v) for k, v in config.DEFECTO.items()}
    x.cfg["seguridad"]["espera_s"] = 1
    x.cola, x.frases, x.cancel = queue.Queue(), queue.Queue(), threading.Event()
    x.abierta = x.ocupado = x.cortado = False
    x.volumen, x.sin_eco, x.confirmacion, x.vence, x.a_medias, x.t_medias = 0.1, True, None, 0, "", 0
    x.ov = type("O", (), {"__call__": lambda *a, **k: None, "log": lambda *a: None, "estado": lambda *a, **k: None})()
    x.voz = S(texto="", fin=0, desde=0, hablando=False, calla=lambda: None, decir=lambda t: None, pausada=False, activa=False, pausa=lambda: None, sigue=lambda: None)
    x.esc = S(t_clic=0)
    x.mem = Memoria(tmp_path / "m.db", {}, lambda t: np.ones(8))
    x.h = Herramientas(x.cfg, None, x.ov, x.mem, x.confirmar, x.cancel, x)
    x.para = x.cancel.set
    x.tareas = Tareas(x)
    return x


def espera(f, s=3):
    fin = time.time() + s
    while not f() and time.time() < fin:
        time.sleep(0.02)
    assert f()


def test_tareas_a_la_vez_avisan_y_no_ocupan(n):
    n.cfg["fondo"]["a_la_vez"] = 2
    n.tareas = Tareas(n)
    suelta = threading.Event()
    for i in range(3):
        n.tareas.lanza(f"tarea {i}", "", lambda t: suelta.wait(3) and f"lista {t.id}")
    espera(lambda: sorted(t.estado for t in n.tareas.lista) == ["en cola", "trabajando", "trabajando"])
    assert not n.ocupado
    suelta.set()
    espera(lambda: n.cola.qsize() == 3 and not n.tareas.activas())
    assert n.cola.get()[0] == "aviso"


def test_parar_una_sin_tocar_las_demas(n):
    def hace(t):
        while not t.cancel.wait(0.01):
            pass
        raise config.Cancelado()
    a, b = n.tareas.lanza("bajar apuntes de clase", "Descarga apuntes", hace), n.tareas.lanza("buscar vuelos", "Vuelos", hace)
    espera(lambda: b.estado == "trabajando")
    n.ocupado = True                    # está con otra cosa en primer plano
    assert "Cuál" in rapidas.intenta("para la tarea de cocina", n.h)
    n.entiende("Cancela la descarga.", time.time())
    espera(lambda: a.estado == "parada")
    assert b.estado == "trabajando" and not n.cancel.is_set()
    assert "Vuelos" in rapidas.intenta("¿Cómo va?", n.h)
    n.tareas.para_todas()


def test_confirmacion_de_fondo_espera_a_que_acabes(n):
    r, t = [], S(titulo="Descarga", cancel=threading.Event())
    n.ocupado = True
    h = threading.Thread(target=lambda: r.append(n.confirmar("pulsa «Pagar»", "x", t)))
    h.start()
    time.sleep(0.3)
    assert n.confirmacion is None       # no interrumpe
    n.ocupado = False
    espera(lambda: n.confirmacion)
    assert n.atento()                   # escucha el sí aunque la conversación esté cerrada
    n.boton("si")
    h.join(2)
    assert r == [True]


def test_boton_ignora_los_clics_de_jarvis(n):
    n.confirmacion = queue.Queue()
    n.esc.t_clic = time.time()
    n.boton("si")
    assert n.confirmacion.empty()


def test_herramientas_segun_donde_trabaja(n):
    fondo = Herramientas(n.cfg, None, n.ov, n.mem, None, n.cancel, n, S())
    pantalla = Herramientas(n.cfg, None, n.ov, n.mem, None, n.cancel, n, S(sitio="pantalla"))
    coordina = Herramientas(n.cfg, None, n.ov, n.mem, None, n.cancel, n, papel="coordinador")
    assert {"en_pantalla", "segundo_plano", "corregir_tarea", "parar_tarea", "pasar_a_opus"} <= set(coordina.lista("claude"))
    assert not {"clic", "escribir", "tecla", "comando", "abrir", "ver_pantalla", "web_abrir", "musica", "progreso"} & set(coordina.lista("claude"))
    assert "no existe" in coordina.usar("comando", {"cmd": "true"}, claude=True)[0]
    assert {"clic", "comando", "progreso"} <= set(pantalla.lista(True)) and "en_pantalla" not in pantalla.lista(True)
    assert "progreso" in fondo.lista(True) and "segundo_plano" not in fondo.lista(True) and "pasar_a_opus" not in fondo.lista(True)


def test_web_respeta_permisos(n):
    p = S(url="https://tienda.es", is_closed=lambda: False, els={1: (None, {"tipo": "botón", "nombre": "Pagar ahora"}), 2: (None, {"tipo": "contraseña", "nombre": "Clave"})})
    n.h.pag, preguntas = p, []
    n.h.confirmar = lambda m, d: preguntas.append(d) or False
    n.nav = S(elemento=Navegador.elemento)
    assert "NO lo ha autorizado" in n.h.usar("web_clic", {"id": 1})[0] and "Pagar" in preguntas[0]
    assert n.h.usar("web_escribir", {"id": 2, "texto": "x"})[0].startswith("Error")
    assert n.h.usar("web_descargar", {"url": "file:///etc/passwd"})[0].startswith("Error")


def test_nombres_de_archivo(tmp_path):
    assert nombre_limpio("../../.bashrc") == "_.._.bashrc" or "/" not in nombre_limpio("../../.bashrc")
    assert not nombre_limpio("../../x").startswith(".") and nombre_limpio("") == "archivo"
    (tmp_path / "a.pdf").write_text("")
    assert libre(tmp_path / "a.pdf").name == "a (2).pdf"


def test_sigue_hablando_se_junta(n):
    n.ocupado, n.actual = True, "abre el informe"
    t = time.time()
    n.entiende("y mándamelo por correo", t, t - 0.7)
    assert n.cola.get_nowait() == "abre el informe y mándamelo por correo" and n.fusion and n.cancel.is_set()
    n.cancel.clear()
    n.h.actuado = True                  # ya ha empezado: va después, sin cortar
    n.entiende("y busca gatos", t, t - 0.7)
    assert n.cola.get_nowait() == "y busca gatos" and not n.cancel.is_set()


def test_ordenes_de_fondo():
    for t in ("Descárgame los PDF de la uni en segundo plano", "Busca vuelos mientras yo sigo con esto"):
        assert N.DE_FONDO.search(t), t
    assert not N.DE_FONDO.search("pon un fondo de pantalla") and not N.DE_FONDO.search("espera mientras tanto")


def test_musica_rapida(n):
    pedidas = []
    n.pon_musica = lambda q: pedidas.append(q) or "ok"
    for t in ("Pon la canción Bohemian Rhapsody", "Ponme música de Rosalía", "pon Nothing Else Matters en YouTube Music"):
        assert rapidas.intenta(t, n.h) == "ok", t
    assert pedidas == ["Bohemian Rhapsody", "Rosalía", "Nothing Else Matters"]
    assert rapidas.intenta("pon la mesa", n.h) is None


def test_locucion_por_frases():
    dichas = []
    l = Locucion(S(decir=lambda fs: dichas.extend(fs)))
    for t in ("He encontrado ", "el archivo. Está en", " Descargas"):
        l(t)
    l.termina()
    assert dichas == ["He encontrado el archivo.", "Está en Descargas"]


def test_red_y_datos_unicos(tmp_path):
    def roto(_):
        raise OSError
    m = Memoria(tmp_path / "m.db", {}, roto)
    for t in ("Marta es mi compañera de Bases de Datos", "Los apuntes de Bases de Datos están en campus.ejemplo.es",
              "Los PDF de campus.ejemplo.es van a ~/Descargas/uni", "El router es blanco"):
        m.guardar(t)
    assert [r[3][:8] for r in m.buscar("abre la web de lo de Marta", 3)] == ["Marta es", "Los apun", "Los PDF "]
    m.guardar("Mi perro se llama Toby")
    m.guardar("Mi perro se llama Rex")
    assert [t for _, t in m.ficha() if "perro" in t] == ["Mi perro se llama Rex"]
    assert not any("Toby" in r[3] for r in m.buscar("perro Toby"))
    assert clave_unica("Mi hermano es alto") is None and clave_unica("Mi color favorito es el azul")
    assert "campus.ejemplo.es" in cosas("mira https://campus.ejemplo.es/x?a=1") and not cosas("Abre la puerta")
    m2 = Memoria(tmp_path / "m.db", {}, roto)
    assert m2.buscar("lo de Marta", 3)[0][3].startswith("Marta")
