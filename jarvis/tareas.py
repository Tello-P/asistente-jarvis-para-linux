"""Tareas en segundo plano: cada una con su propio cerebro, herramientas y parada."""
import itertools
import sys
import threading
import time

from .config import Cancelado
from .herramientas import Herramientas

ACTIVAS = ("en cola", "trabajando")


class Tarea:
    num = itertools.count(1)

    def __init__(self, orden, titulo):
        self.id, self.orden, self.titulo = next(self.num), orden, titulo[:60]
        self.estado, self.texto = "en cola", ""
        self.hecho = self.total = 0
        self.cancel = threading.Event()
        self.h = self.claude = self.nube = self.local = None

    def resumen(self):
        n = f"{self.hecho} de {self.total}" if self.total else ""
        return ", ".join(filter(None, (self.titulo, n, "" if n else self.texto or self.estado)))


class Aviso:
    """Hace de panel para una tarea: lo que diría va a su línea de progreso."""
    def __init__(self, tarea, cambia):
        self.t, self.cambia = tarea, cambia

    def __call__(self, *a, **k):
        pass

    def estado(self, *a, **k):
        pass

    def log(self, tipo, texto):
        print(f"[tarea {self.t.id} · {tipo}] {texto}", file=sys.stderr, flush=True)
        if tipo in ("piensa", "hace"):
            self.t.texto = texto.split("\n")[0][:80]
            self.cambia()


class Tareas:
    def __init__(self, n):
        self.n, self.lista = n, []
        self.hueco = threading.Semaphore(n.cfg["fondo"]["a_la_vez"])

    def activas(self):
        return [t for t in self.lista if t.estado in ACTIVAS]

    def cambia(self):
        self.n.ov("tareas", lista=[{"titulo": t.titulo, "texto": t.texto, "hecho": t.hecho, "total": t.total, "estado": t.estado}
                                   for t in self.activas()])

    def lanza(self, orden, titulo="", hace=None):
        """hace(tarea): función que resuelve la orden sin modelo; si no, piensa un cerebro."""
        t = Tarea(orden, titulo or orden[:45])
        self.lista = [x for x in self.lista if x.estado in ACTIVAS][-20:] + [t]
        threading.Thread(target=self._corre, args=(t, hace), daemon=True).start()
        self.cambia()
        return t

    def _corre(self, t, hace):
        n, r = self.n, ""
        while not self.hueco.acquire(timeout=0.2):
            if t.cancel.is_set():
                t.estado = "parada"
                return self.cambia()
        try:
            if t.cancel.is_set():
                raise Cancelado()
            t.estado = "trabajando"
            ov = Aviso(t, self.cambia)
            t.h = Herramientas(n.cfg, None, ov, n.mem, lambda m, d: n.confirmar(m, d, t), t.cancel, n, t)
            self.cambia()
            r = hace(t) if hace else n.piensa_fondo(t, ov)
            t.estado = "hecha"
        except Cancelado:
            t.estado = "parada"
        except Exception as e:
            t.estado, r = "fallida", f"No he podido con «{t.titulo}»: {str(e)[:200]}"
            print("tarea:", repr(e), file=sys.stderr, flush=True)
        finally:
            if t.h:
                t.h.suelta()
            if t.claude:
                t.claude.cierra()
            self.hueco.release()
            self.cambia()
        if t.estado != "parada":
            n.avisa(t, r)

    def para(self, t):
        t.cancel.set()
        if t.h:
            t.h.mata()
        for c in (t.claude, t.local):
            if c:
                c.corta()

    def para_todas(self):
        ts = self.activas()
        for t in ts:
            self.para(t)
        return len(ts)
