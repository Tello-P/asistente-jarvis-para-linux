"""Encargos: cada uno lo resuelve otro Jarvis, con su propio cerebro, herramientas y parada.

Los de «pantalla» usan el ratón y el teclado del usuario: van de uno en uno y por orden.
Los de «fondo» trabajan sin verse y a la vez."""
import itertools
import json
import sys
import threading
import time

from . import claude as _claude
from .config import Cancelado
from .herramientas import Herramientas

ACTIVAS = ("en cola", "trabajando")
RECIENTES = 6           # acabados que se recuerdan, para preguntar por ellos o retomarlos


class Tarea:
    num = itertools.count(1)
    dicha = ""                  # lo que dijo el usuario, para aprender recetas
    juntas = ()                 # los encargos que salieron de la misma frase
    opus = privada = False
    con_claude = False          # lo ha pedido expresamente, aunque no sea el cerebro principal
    recogida = False            # quien la lanzó espera el resultado: no hace falta avisar
    dadas = 0                   # correcciones que ya conoce su cerebro
    sesion = None               # sesión de Claude que retoma

    def __init__(self, orden, titulo, sitio="fondo", **mas):
        self.id, self.orden, self.titulo, self.sitio = next(self.num), orden, titulo[:60], sitio
        self.estado, self.texto, self.resultado = "en cola", "", ""
        self.hecho = self.total = 0
        self.desde = time.time()
        self.cancel, self.quieta, self.acabada = threading.Event(), threading.Event(), threading.Event()
        self.lock = threading.RLock()
        self.parada = self.cerrada = False
        self.nuevas, self.correcciones, self.previos = [], [], []     # previos: pasos hechos antes de retomarla
        self.h = self.claude = self.nube = self.local = None
        self.__dict__.update(mas)

    @property
    def activa(self):
        return self.estado in ACTIVAS

    def hechos(self):
        return self.previos + (self.h.hechos() if self.h else [])

    def resumen(self):
        """Cómo va, para decirlo en voz alta."""
        sitio = " en su pantalla" if self.sitio == "pantalla" else ""
        n = f"{self.hecho} de {self.total}" if self.total else ""
        que = "esperando turno" if self.estado == "en cola" else "quieto, a la espera de lo que me diga" if self.quieta.is_set() else self.texto or self.estado
        return ", ".join(filter(None, (self.titulo + sitio, n, "" if n and not self.texto else que.rstrip("."))))

    def ficha(self):
        """Cómo va, para el coordinador. De una privada no se cuenta nada: podría salir del PC."""
        sitio = "en pantalla" if self.sitio == "pantalla" else "en segundo plano"
        if self.privada:
            return f"nº {self.id} (privado) · {sitio} · {self.estado}"
        l = f"nº {self.id} «{self.titulo}» · {sitio} · {'espera turno' if self.estado == 'en cola' else self.estado}"
        if self.activa:
            if self.estado == "trabajando":
                l += f" desde hace {int(time.time() - self.desde)} s"
            if self.total:
                l += f" · {self.hecho} de {self.total}"
            if self.texto:
                l += f" · ahora: {self.texto}"
        elif self.resultado:
            l += f" · {self.resultado[:200]}"
        l += f" · encargo: {self.orden[:200]}"
        if h := self.hechos()[-4:]:
            l += " · últimos pasos: " + "; ".join(x[:80] for x in h)
        return l


class Aviso:
    """Hace de panel para una tarea: lo que diría va a su línea de progreso."""
    def __init__(self, tarea, cambia, panel=None):
        """panel: el de verdad, para señalar en la pantalla del usuario dónde va a pulsar."""
        self.t, self.cambia, self.panel = tarea, cambia, panel

    def __call__(self, op, *a, **k):
        if self.panel and op == "marca":
            self.panel(op, *a, **k)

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
        self.lock = threading.Lock()
        self.hueco = threading.Semaphore(n.cfg["fondo"]["a_la_vez"])

    def activas(self):
        return [t for t in list(self.lista) if t.activa]

    def en_pantalla(self):
        """La que tiene el ratón y las que lo esperan, por orden."""
        return [t for t in self.activas() if t.sitio == "pantalla"]

    def numero(self, i):
        return next((t for t in list(self.lista) if t.id == i), None)

    def fichas(self):
        return "\n".join(t.ficha() for t in list(self.lista))

    def cambia(self):
        self.n.ov("tareas", lista=[{"titulo": t.titulo, "texto": "Espera turno" if t.estado == "en cola" else t.texto, "hecho": t.hecho, "total": t.total,
                                    "estado": t.estado, "raton": t.sitio == "pantalla" and t.estado == "trabajando"} for t in self.activas()])

    def lanza(self, orden, titulo="", hace=None, sitio="fondo", **mas):
        """hace(tarea): función que resuelve la orden sin modelo; si no, piensa un cerebro."""
        t = Tarea(orden, titulo or orden[:45], sitio, **mas)
        with self.lock:
            acabadas = [x for x in self.lista if not x.activa][-RECIENTES:]
            self.lista = [x for x in self.lista if x.activa or x in acabadas] + [t]
        threading.Thread(target=self._corre, args=(t, hace), daemon=True).start()
        self.cambia()
        return t

    # ---- turnos ----
    def _espera_turno(self, t):
        if t.sitio != "pantalla":
            while not self.hueco.acquire(timeout=0.2):
                if t.cancel.is_set():
                    raise Cancelado()
            return
        while True:                     # un solo ratón: le toca cuando no queda ninguna anterior
            if t.parada:
                raise Cancelado()
            with self.lock:
                if next((x for x in self.lista if x.sitio == "pantalla" and x.activa), t) is t:
                    return
            t.cancel.wait(0.05)

    def _prepara(self, t):
        n = self.n
        ov = Aviso(t, self.cambia, n.ov if t.sitio == "pantalla" else None)
        esc = None
        if t.sitio == "pantalla":
            esc = n.pantalla or n.esc
            if esc:
                esc.cancel = t.cancel       # agarrar el ratón para esta tarea, no la charla
        t.h = Herramientas(n.cfg, esc, ov, n.mem, lambda m, d: n.confirmar(m, d, t), t.cancel, n, t)
        return ov

    def _corre(self, t, hace):
        n, r, con_turno, estado = self.n, "", False, "hecha"
        try:
            self._espera_turno(t)
            con_turno = True
            ov = self._prepara(t)
            with t.lock:
                if t.parada:
                    raise Cancelado()
                t.estado, t.desde = "trabajando", time.time()
            self.cambia()
            while True:
                cortada = False
                self._recoge(t)
                try:
                    r = hace(t) if hace and not t.correcciones else n.piensa_tarea(t, ov)
                except Cancelado:
                    cortada = True
                except Exception:
                    if not t.nuevas:
                        raise
                with t.lock:
                    if t.parada or cortada and not t.nuevas:
                        raise Cancelado()
                    if not t.nuevas:
                        t.cerrada = True        # a partir de aquí una corrección es otra tarea
                        break
        except Cancelado:
            estado = "parada"
        except Exception as e:
            estado, r = "fallida", f"No he podido con «{t.titulo}»: {str(e)[:200]}"
            print("tarea:", repr(e), file=sys.stderr, flush=True)
        with t.lock:
            t.cerrada = True
            quien = t.parada
        try:
            if t.h:
                t.h.nueva_vuelta()              # el turno no pasa hasta que las manos están quietas
                t.h.suelta()
            if t.claude:
                t.sesion = t.claude.ultima or t.sesion
                t.claude.cierra()
        except Exception as e:
            print("tarea:", repr(e), file=sys.stderr, flush=True)
        if estado == "parada" and t.sitio == "pantalla" and con_turno and not quien:
            n.ov.log("hace", "Le dejo el ratón")        # lo ha agarrado: las siguientes tampoco se lo quitan
            self.para_pantalla()
        with t.lock:
            t.resultado, t.estado = r or "", estado
            avisa = estado != "parada" and not t.recogida and (r or not hace)
            t.acabada.set()
        if con_turno and t.sitio != "pantalla":
            self.hueco.release()
        self.cambia()
        if t.sitio == "pantalla":
            n.prepara_relevo()
        if avisa:
            n.avisa(t, r)

    def _recoge(self, t):
        """Pasa a la tarea las correcciones pendientes y la deja lista para seguir."""
        with t.lock:
            if t.parada:
                raise Cancelado()
            if t.nuevas:
                t.h.nueva_vuelta()
                t.correcciones += t.nuevas
                t.nuevas = []
                t.cancel.clear()
            t.quieta.clear()

    # ---- parar y corregir ----
    @staticmethod
    def _corta(t):
        t.cancel.set()
        if t.h:
            t.h.mata()
        for c in (t.claude, t.local):
            if c:
                c.corta()

    def para(self, t):
        with t.lock:
            t.parada = True
            self._corta(t)

    def para_todas(self):
        ts = self.activas()
        for t in reversed(ts):          # primero las que esperan: si no, empezarían
            self.para(t)
        return len(ts)

    def para_pantalla(self):
        ts = self.en_pantalla()
        for t in reversed(ts):
            self.para(t)
        return ts

    def corrige(self, t, texto):
        """La misma tarea si aún seguía en marcha; si no, otra que la retoma."""
        with t.lock:
            if t.activa and not t.cerrada and not t.parada:
                t.nuevas.append(texto)
                if t.estado == "trabajando":
                    self._corta(t)
                return t
        return self.retoma(t, texto)

    def retoma(self, t, texto=""):
        t.acabada.wait(5)               # que suelte lo que tenga antes de copiar por dónde iba
        nueva = self.lanza(t.orden, t.titulo, sitio=t.sitio, opus=t.opus, privada=t.privada, con_claude=t.con_claude, sesion=t.sesion,
                           previos=t.hechos(), correcciones=t.correcciones + [texto or "Sigue por donde ibas."])
        with self.lock:
            self.lista = [x for x in self.lista if x is not t]
        return nueva

    def aguanta(self):
        """La de pantalla se queda quieta mientras se entiende qué quiere el usuario."""
        for t in self.en_pantalla()[:1]:
            t.quieta.set()
            self.cambia()

    def suelta(self):
        for t in list(self.lista):
            t.quieta.clear()

    def a_medias(self):
        """La última que se paró sin terminar."""
        return next((t for t in reversed(list(self.lista)) if t.estado == "parada"), None)

    def recupera(self):
        """Al encenderse: lo de pantalla que quedó a medias, para poder decir «sigue»."""
        try:
            u = json.loads((_claude.DATOS / "claude/ultima.json").read_text())
            if u["acabada"] or not u.get("orden") or time.time() - u["ts"] > 12 * 3600:
                return
        except (OSError, ValueError, KeyError):
            return
        t = Tarea(u["orden"], u.get("titulo", ""), "pantalla", sesion=u, previos=u["pasos"], correcciones=u.get("correcciones", []))
        t.estado, t.cerrada = "parada", True
        t.acabada.set()
        self.lista.append(t)
