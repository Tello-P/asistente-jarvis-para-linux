import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace as S

import numpy as np

from jarvis import papelera, rapidas
from jarvis.avisos import Avisos
from jarvis.recetas import Recetas
from tests.test_fondo import espera, n  # noqa: F401


def ventana(n, *els):
    n.esc.activa = lambda: {"id": 7, "titulo": "Demo", "clase": "demo Demo", "rect": [0, 0, 9, 9], "pid": 1}
    lista = [{"tipo": t, "nombre": x, "valor": "", "foco": False, "rect": [0, 0, 9, 9]} for t, x in els]
    n.esc.elementos, n.esc._accesible = lambda: (n.esc.activa(), list(lista)), lambda v: list(lista)
    n.hechos = []
    n.esc.clic = lambda *a: n.hechos.append("clic")
    n.esc.escribir, n.esc.tecla = lambda t: n.hechos.append(t), lambda c: n.hechos.append(c)
    n.h.esc = n.esc
    return lista


def test_pasos_de_golpe_y_como_queda(n):
    els = ventana(n, ("campo", "Nombre"), ("botón", "Guardar"), ("botón", "Eliminar"))
    els[0]["valor"] = "Ana"
    n.h.usar("ver_pantalla", {})
    r = n.h.usar("pasos", {"motivo": "m", "lista": [{"accion": "escribir", "id": 1, "texto": "Ana"}, {"accion": "clic", "id": 2}]}, claude=True)[0]
    assert r.startswith("Hecho todo") and "Ahora se ve" in r and n.hechos == ["clic", "ctrl+a", "Ana", "clic"]
    n.h.confirmar = lambda *a: False
    r = n.h.usar("pasos", {"lista": [{"accion": "clic", "id": 3}, {"accion": "clic", "id": 2}]}, claude=True)[0]
    assert "NO lo ha autorizado" in r and len(n.hechos) == 4        # el permiso corta la serie
    assert "desconocida" in n.h.usar("pasos", {"lista": [{"accion": "comando", "cmd": "ls"}]})[0]


def test_receta_a_la_tercera(n):
    els = ventana(n, ("campo", "Nombre"), ("botón", "Guardar"), ("botón", "Otro"))
    els[0]["valor"] = "Ana"
    rec = n.recetas = Recetas(n.mem)
    for _ in range(2):
        assert rec.busca("Rellena el nombre con Ana") is None
        n.h.diario = []
        n.h.usar("ver_pantalla", {})
        n.h.usar("pasos", {"lista": [{"accion": "escribir", "id": 1, "texto": "Ana"}, {"accion": "clic", "id": 2}]})
        rec.apunta("Rellena el nombre con Ana.", n.h.diario)
    pasos = rec.busca("jarvis, rellena el nombre con ana por favor")
    assert pasos[1] == ["clic", {"elemento": ["botón", "Guardar"]}]
    els.reverse()                       # los números han cambiado: va por el nombre
    n.hechos.clear()
    assert rec.sigue(pasos, n.h)[0] and "Ana" in n.hechos
    els.pop(1)                          # ya no hay «Guardar»
    bien, hechos = rec.sigue(pasos, n.h)
    assert not bien and len(hechos) == 1


def test_lo_que_no_se_aprende(n):
    rec = Recetas(n.mem)
    for orden, diario in (("dime qué pone", [("clic", {})]), ("borra la carpeta", [("clic", {})]), ("ordena esto", [("clic", {})]),
                          ("actualiza el sistema", [("comando", {"cmd": "x"})])):
        rec.apunta(orden, diario)
        rec.apunta(orden, diario)
        assert rec.busca(orden) is None, orden


def aparte(monkeypatch, tmp_path):
    """Papelera y diario dentro de la carpeta temporal del test."""
    monkeypatch.setattr(papelera, "PAPELERA", tmp_path / "Trash")
    monkeypatch.setattr(papelera, "DIARIO", tmp_path / "d.jsonl")


def test_papelera_y_deshacer(tmp_path, monkeypatch):
    aparte(monkeypatch, tmp_path)
    d = tmp_path / "casa"
    (d / "sub").mkdir(parents=True)
    (d / "a.txt").write_text("hola")
    (d / "sub/b").write_text("x")
    assert papelera.deshaz() is None
    assert papelera.tira([d / "a.txt", d / "sub"]) == [] and not (d / "a.txt").exists()
    assert "a.txt" in papelera.deshaz() and (d / "a.txt").read_text() == "hola" and (d / "sub/b").exists()
    papelera.apunta("descarga", [str(d / "a.txt")])
    assert "1 archivo" in papelera.deshaz() and not (d / "a.txt").exists() and papelera.deshaz() is None
    assert "no existe" in papelera.tira([d / "no"])[0]


def test_carpetas_intocables(tmp_path):
    # Solo se pregunta: aquí no se tira nada.
    for r in ("/", "/usr", "/home", Path.home(), Path.home().parent, papelera.PAPELERA, "/home/../"):
        assert papelera.intocable(r), r
    assert not papelera.intocable(tmp_path / "a.txt") and not papelera.intocable(Path.home() / "Descargas/x.pdf")


def test_el_rm_de_jarvis_usa_la_papelera(tmp_path):
    (tmp_path / "x y").write_text("1")
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "casa"), "XDG_DATA_HOME": str(tmp_path / "share"),
           "JARVIS_DATOS": str(tmp_path / "datos"), "JARVIS_PYTHON": sys.executable}
    guion = Path(papelera.__file__).parent / "bin/rm"
    r = subprocess.run([guion, "-f", tmp_path / "x y", tmp_path / "nada"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert not (tmp_path / "x y").exists() and (tmp_path / "share/Trash/files/x y").read_text() == "1"


def test_avisos(n):
    n.avisos = Avisos(n.mem, n.avisa)
    i = lambda t: rapidas.intenta(t, n.h)
    assert i("Ponme un temporizador de 10 minutos") == "Le aviso en 10 minutos."
    assert i("Recuérdame en una hora y media que saque la basura") == "Se lo recuerdo en 1 hora y 30 minutos."
    assert i("Recuérdame llamar a Marta en 5 minutos") == "Se lo recuerdo en 5 minutos."
    assert {t for _, _, t in n.avisos.lista()} == {"", "saque la basura", "llamar a marta"}
    assert "5 minutos" in i("¿Cuánto queda para el temporizador?")
    assert i("cancela los temporizadores") == "Quitado."
    n.avisos.pon(-1, "la reunión")
    n.avisos.vencidos()
    assert "la reunión" in n.cola.get_nowait()[2] and not n.avisos.lista()


def test_para_mientras_pregunta(n):
    n.voz.hablando, n.voz.texto = True, "Es por la tarea «Lenta». Usa funciones avanzadas. ¿Lo hago?"
    n.voz.decir = lambda t: time.sleep(0.5)
    r, t = [], S(titulo="Lenta", cancel=threading.Event())
    h = threading.Thread(target=lambda: r.append(n.confirmar("m", "d", t)))
    h.start()
    espera(lambda: n.confirmacion)
    assert n.pide_parar("¡Para, para!") and not n.pide_parar("para mañana") and not n.pide_parar("sí")
    n.niega("Para")
    h.join(2)
    assert r == [False]
    n.voz.texto = "Eso es para usted, espera"
    assert not n.pide_parar("espera")           # lo acaba de decir él


def test_solo_mi_voz(tmp_path, monkeypatch):
    from jarvis import quien
    monkeypatch.setattr(quien.Quien, "vector", lambda s, a: (a / np.linalg.norm(a), 2.0))
    monkeypatch.setattr(quien, "HUELLA", tmp_path / "v.npy")
    q = quien.Quien(0.45)
    yo, otro = np.array([1.0, 0.1, 0]), np.array([0, 0.1, 1.0])
    assert q.es_el(otro)                # sin huella, todos
    q.huella = yo / np.linalg.norm(yo)
    assert q.es_el(yo) and not q.es_el(otro)


def test_ordenes_instantaneas_esperan_a_que_termine(n):
    n.oido = S(seg=S(segundos=0))
    n.cfg["voz"].update(pausa_s=0.6, adelanta_s=0.3)
    n.por_voz = t = time.time()
    n.asienta()
    assert 0.25 < time.time() - t < 0.5
    n.oido.seg.segundos = 1             # sigue hablando
    threading.Timer(0.2, lambda: setattr(n.oido.seg, "segundos", 0)).start()
    n.por_voz, t = time.time() - 9, time.time()
    n.asienta()
    assert time.time() - t >= 0.18
    assert rapidas.intenta("sube el volumen", None) and not rapidas.intenta("¿qué hora es?", None)


def test_va_a_una_ventana_abierta(n):
    arbol = {"nodes": [{"id": 5, "window": 1, "name": "Correo - Mozilla Firefox", "window_properties": {"class": "firefox"}}]}
    enviado = []
    n.h._i3msg = lambda *a: json.dumps(arbol) if "get_tree" in a else enviado.append(a[-1]) or ""
    assert rapidas.intenta("ve a Firefox", n.h) == "Aquí está." and enviado == ["[con_id=5] focus"]
    assert rapidas.intenta("ve a la cocina", n.h) is None


def test_pantalla_por_adelantado(n):
    ventana(n, ("botón", "Guardar"), ("botón", "A"), ("botón", "B"))
    assert "Guardar" in n.pantalla_previa("Pulsa el botón guardar") and not n.pantalla_previa("¿Quién pintó el Guernica?")


def test_ruido_del_transcriptor():
    from jarvis.voz import RUIDO
    limpia = lambda t: RUIDO.sub("", t)
    assert limpia("Mm-hmm.") == "" and limpia("Mm-hmm ¿Qué día es hoy?") == "Qué día es hoy?" and limpia("Uh, yeah.") == ""
    assert limpia("Muestra la hora") == "Muestra la hora" and limpia("Sí.") == "Sí." and limpia("Humedad") == "Humedad"
