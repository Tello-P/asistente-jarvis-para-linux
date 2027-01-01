"""Encargos: cada uno lo resuelve otro Jarvis, con su propio cerebro, herramientas y parada.

Los de «pantalla» usan el ratón y el teclado del usuario: van de uno en uno y por orden.
Los de «fondo» trabajan sin verse y a la vez."""
import itertools
import json
import re
import sys
import threading
import time

from . import claude as _claude
from .config import Cancelado, sin_animo
from .herramientas import Herramientas, fecha

ACTIVAS = ("en cola", "trabajando")
RECIENTES = 6           # acabados que se recuerdan, para preguntar por ellos o retomarlos

CIERRE = re.compile(r"\s*\[\[\s*(hecho|pregunta|impedido)\b[^\]]*\]\]\s*", re.I)
RENDIDO = re.compile(r"He llegado al límite de pasos|Me he quedado atascado")       # lo que dicen nube.py y local.py
REPASO = re.compile(r"\s*\[\[\s*(igual|cambia|nada)\s*\]\]\s*", re.I)
REPASO_S = 25           # segundos como mucho para repasar un aviso antes de decirlo
EMPUJONES = 2           # veces que se le manda rematar antes de dar por bueno lo que diga


def cierre(texto):
    """(cómo ha acabado o None, el texto sin la marca)."""
    marcas = CIERRE.findall(texto or "")
    limpio = CIERRE.sub(" ", texto or "").strip()
    return marcas[-1].lower() if marcas else "impedido" if RENDIDO.match(limpio) else None, limpio


class Tarea:
    num = itertools.count(1)
    dicha = ""                  # lo que dijo el usuario, para aprender recetas
    juntas = ()                 # los encargos que salieron de la misma frase
    opus = privada = False
    con_claude = False          # lo ha pedido expresamente, aunque no sea el cerebro principal
    recogida = False            # quien la lanzó espera el resultado: no hace falta avisar
    dadas = 0                   # correcciones que ya conoce su cerebro
    sesion = None               # sesión de Claude que retoma
    fin = None                  # cómo dice que ha acabado: hecho, pregunta o impedido
    exige = False               # la ha resuelto Claude, que sí sabe cerrar con la marca
    empujon = ""                # lo que le falta para darla por terminada
    recuerda = None             # cuándo volver a decir la pregunta si no contesta
    vista = 0.0                 # cuándo se escribió el resultado: desde entonces puede haber cambiado
    retomada = False            # otra tarea ha seguido con ella: lo que dijera ya no vale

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
        como = {"pregunta": "sin terminar, espera la respuesta del usuario", "impedido": "sin terminar, no ha podido"}.get(self.fin) if self.estado == "hecha" else None
        l = f"nº {self.id} «{self.titulo}» · {sitio} · {'espera turno' if self.estado == 'en cola' else como or self.estado}"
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
        self.apagando = False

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

    @staticmethod
    def _falta(t):
        """Qué le falta a un encargo para darlo por terminado; vacío si nada."""
        if t.fin in ("pregunta", "impedido"):
            return ""
        if t.h and t.h.sin_comprobar:
            return ("[Aún no está cerrado: después de lo último que has hecho no has mirado cómo ha quedado. Compruébalo ahora; si no está bien o falta algo, "
                    "acábalo. Después da la respuesta final, con su marca.]")
        if t.fin is None and t.exige:
            return ("[Has parado sin decir cómo termina el encargo. Repásalo: si falta algo, hazlo ahora y compruébalo. "
                    "Después da la respuesta final entera, acabada en [[hecho]], [[pregunta]] o [[impedido]].]")
        return ""

    def resuelve(self, t, ov):
        """Piensa el encargo y no lo da por bueno hasta que esté acabado y comprobado, o diga qué se lo impide."""
        t.empujon = ""
        for i in range(EMPUJONES + 1):
            t.fin, r = cierre(self.n.piensa_tarea(t, ov))
            falta = self._falta(t)
            if not falta or i == EMPUJONES:
                break
            ov.log("piensa", "Compruebo que esté terminado")
            t.empujon = falta
        t.empujon = ""
        if t.fin is None:
            t.fin = "pregunta" if sin_animo(r).endswith("?") else "hecho"
        if t.fin == "hecho":
            if falta and t.h.sin_comprobar:
                r += " Eso sí, no he podido comprobar que haya quedado bien."
            else:
                self.n.aprende_receta(t)
        return r or {"hecho": "Hecho, señor.", "pregunta": f"Necesito que me diga cómo seguir con «{t.titulo}».",
                     "impedido": f"No he podido terminar «{t.titulo}»."}[t.fin]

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
                    r = hace(t) if hace and not t.correcciones else self.resuelve(t, ov)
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
                if quien and not self.apagando:
                    t.claude.descarta()
                t.claude.cierra()
        except Exception as e:
            print("tarea:", repr(e), file=sys.stderr, flush=True)
        soltada = estado == "parada" and t.sitio == "pantalla" and con_turno and not quien
        if soltada:
            n.ov.log("hace", "Le dejo el ratón")        # lo ha agarrado: las siguientes tampoco se lo quitan
            otras = [x for x in self.para_pantalla() if x is not t]
            r = f"He parado porque ha movido usted el ratón: «{t.titulo}» se queda a medias" \
                + (", y lo que esperaba turno también" if otras else "") + ". ¿Sigo con ello?"
        with t.lock:
            t.resultado, t.estado, t.vista = r or "", estado, time.time()
            avisa = (estado != "parada" or soltada) and not t.recogida and (r or not hace)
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

    def revisa(self, t, texto):
        """Comprueba si lo que se iba a decir de un encargo sigue siendo cierto. Devuelve (igual|cambia|nada, texto nuevo);
        lanza una excepción si no ha podido saberlo. No toca nada: sus herramientas solo miran."""
        from .escritorio import Escritorio
        n, cancel, ov = self.n, threading.Event(), Aviso(t, lambda: None)
        try:                            # ojos propios: los otros pueden estar en uso
            esc = Escritorio(n.cfg["pantalla"], n.ov, cancel)
        except Exception:
            esc = None
        h = Herramientas(n.cfg, esc, ov, n.mem, lambda m, d: False, cancel, n, papel="revisa")
        c = _claude.Claude({**n.cfg["claude"], "esfuerzo": "low", "modelo_dificil": ""}, ov, cancel, h, n.permisos, papel="revisa")
        hace = time.time() - t.vista
        charla = "\n".join(f"{'Usuario' if r == 'usuario' else 'Jarvis'}: {x[:300]}" for _, r, x in n.mem.ultimos(6, hace + 60))
        pide = (f"[Ahora: {fecha(time.time())}. El aviso se escribió hace {hace:.0f} segundos.]\n[Encargo: {t.orden[:600]}]\n"
                f"[Pasos que se hicieron:\n" + "\n".join(x[:150] for x in t.hechos()[-8:]) + "]\n"
                f"[Se ha hablado en este rato:\n{charla or 'nada'}]\n[Encargos:\n{self.fichas()}]\n\nAviso que se va a decir:\n{texto}")
        reloj = threading.Timer(REPASO_S, cancel.set)
        reloj.start()
        try:
            r = c.principal(lambda nueva: pide)
        finally:
            reloj.cancel()
            c.cierra()
            h.suelta()
            if esc:
                if esc.acc:
                    esc.acc.kill()
                esc.d.close()
        m = REPASO.search(r)
        nuevo = REPASO.sub(" ", r).strip()
        if not m or m[1].lower() == "cambia" and not nuevo:
            raise ValueError("el repaso no ha dicho nada claro")
        return m[1].lower(), nuevo

    def retoma(self, t, texto=""):
        t.retomada = True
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
        return next((t for t in reversed(list(self.lista)) if t.estado in ("parada", "fallida") or t.estado == "hecha" and t.fin in ("pregunta", "impedido")), None)

    def por_recordar(self):
        """La pregunta de un encargo que lleva un rato sin respuesta, o None."""
        for t in list(self.lista):
            if t.estado == "hecha" and t.fin == "pregunta" and t.recuerda and time.time() > t.recuerda[0]:
                t.recuerda = t.recuerda[1:]
                return t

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
        if not u.get("parada"):         # no la paró el usuario: se apagó o falló a mitad
            self.n.avisa(t, f"Señor, me apagué con «{t.titulo or t.orden[:45]}» a medias. ¿Sigo con ello?")
