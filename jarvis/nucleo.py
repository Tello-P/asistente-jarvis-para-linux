"""Demonio: une oído, cerebro, manos y pantalla."""
import json
import os
import queue
import re
import signal
import socketserver
import sys
import threading
import time

from . import rapidas
from .claude import Claude
from .config import DATOS, SOCKET, Cancelado, cargar
from .escritorio import Escritorio, Overlay
from .herramientas import Herramientas
from .local import Local
from .memoria import Memoria
from .nube import NoDisponible, Nube, nota
from .politica import normaliza


def es_si(t):
    t = re.sub(r"[^\w\s]", "", normaliza(t)).strip()
    return bool(re.match(r"(si|vale|claro|adelante|hazlo|confirmo|confirmado|ok|okay|de acuerdo|dale)\b", t)) and not re.search(r"\bno\b", t)


PRIVADO = re.compile(r"\s*(?:(?:oye |hey )?jarvis[\s,.]*)?(?:en local|modo local|en privado)\b[\s,:.]*", re.I)


class Nucleo:
    def __init__(self):
        self.cfg = cargar()
        self.cancel = threading.Event()
        self.cola = queue.Queue()
        self.ocupado = False
        self.confirmacion = None        # cola de la confirmación pendiente
        self.ov = Overlay(self.cfg["pantalla"]["panel"])
        self.esc = Escritorio(self.cfg["pantalla"], self.ov, self.cancel)
        self.mem = Memoria(DATOS / "memoria.db", self.cfg["local"])
        os.chmod(DATOS / "memoria.db", 0o600)
        self.h = Herramientas(self.cfg, self.esc, self.ov, self.mem, self.confirmar, self.cancel)
        self.local = Local(self.cfg["local"], self.h, self.mem, self.ov, self.cancel)
        self.nube = Nube(self.cfg["nube"], self.h, self.ov, self.cancel)
        self.claude = Claude(self.cfg["claude"], self.ov, self.cancel)
        self.oido = self.voz = self.trans = None
        if self.cfg["voz"]["activa"]:
            from .voz import Oido, Transcriptor, Voz
            self.voz = Voz(self.cfg["voz"])
            self.trans = Transcriptor(self.cfg["voz"])
            self.oido = Oido(self.cfg["voz"], self.despierta, self.oye)

    # ---- entrada ----
    def despierta(self):
        if self.ocupado:
            self.para()
        self.ov.estado("escuchando", "Te escucho…")
        self.voz.pitido()
        self.precarga()

    def oye(self, audio):
        if audio is None:
            self.ov.estado("listo", "No he oído nada", ms=2500)
        else:
            self.cola.put(audio)

    def precarga(self):
        if not self.nube.lista():       # con la nube activa no se gasta RAM en el modelo local
            threading.Thread(target=self.local.precarga, daemon=True).start()

    def escucha(self):
        if not self.oido:
            return "La voz está desactivada"
        self.despierta()
        self.oido.pedir_frase(self.oye)
        return "Escuchando"

    def para(self):
        """Parada de emergencia. Se puede llamar desde cualquier hilo."""
        self.cancel.set()
        while not self.cola.empty():
            try:
                t = self.cola.get_nowait()
                if isinstance(t, tuple):
                    t[1].put("Parado.")
            except queue.Empty:
                break
        c = self.confirmacion
        if c:
            c.put(False)
        if self.oido:
            self.oido.aborta.set()
        if self.voz:
            self.voz.calla()
        self.h.mata()
        self.local.corta()
        self.claude.corta()

    # ---- salida ----
    def di(self, texto):
        if texto:
            self.ov.log("dice", texto)
            if self.voz and not self.cancel.is_set():
                self.ov.estado("hablando", "Hablando")
                self.voz.decir(texto)

    def confirmar(self, motivo, detalle):
        """Pregunta por voz y pantalla. Sin un sí claro, es que no."""
        c = self.confirmacion = queue.Queue()
        try:
            self.ov.log("hace", f"¿Permites esto? ({motivo})\n{detalle}")
            self.ov.estado("confirmar", "¿Lo hago? Di sí o no (o usa los atajos)")
            if self.voz:
                self.voz.decir(f"{motivo.capitalize()}. " + (f"{detalle}. " if len(detalle) < 90 else "Míralo en pantalla. ") + "¿Lo hago?")
                if not self.cancel.is_set() and c.empty():
                    self.ov.estado("confirmar", "¿Lo hago? Di sí o no (o usa los atajos)")
                    self.oido.pedir_frase(lambda a: c.put(a) if a is not None else None)
            fin = time.time() + self.cfg["seguridad"]["espera_s"]
            while True:
                try:
                    r = c.get(timeout=max(0.1, fin - time.time()))
                except queue.Empty:
                    r = False
                if self.cancel.is_set():
                    raise Cancelado()
                if not isinstance(r, bool):
                    t = self.trans(r)
                    self.ov.log("oye", t)
                    r = es_si(t)
                self.ov.log("hace", "Autorizado" if r else "No autorizado")
                return r
        finally:
            self.confirmacion = None
            if self.oido and not self.cancel.is_set():
                self.oido.aborta.set()      # deja de grabar si se contestó con el teclado

    # ---- cerebro ----
    def procesa(self, texto):
        self.ov.log("oye", texto)
        m = PRIVADO.match(texto)
        if m:       # ni sale del PC ni se guarda: el historial sí viaja a la nube
            texto = texto[m.end():].strip()
            return (rapidas.intenta(texto, self.h) or self.local.responder(texto)) if texto else "Dime qué hago en local."
        c = self.cfg["claude"]
        m = c["activo"] and re.search(c["frase"], normaliza(texto))
        if m:
            # normaliza() conserva la longitud para texto NFC, así que el corte vale en el original
            tarea = (texto[:m.start()] + " " + texto[m.end():]).strip(" ,.:;¿?¡!") or "Ayúdame con lo que hay en pantalla."
            seguir = bool(re.search(r"\b(sigue|continua|lo anterior)\b", normaliza(texto)))
            r = self.claude.responder(tarea, seguir)
        else:
            r = rapidas.intenta(texto, self.h)
            if r is None:
                r = self.piensa(texto)
        if r:
            self.mem.turno(texto, r)
        return r

    def piensa(self, texto):
        if not self.nube.lista():
            return self.local.responder(texto)
        try:
            return self.nube.responder(self.local.contexto(texto))
        except NoDisponible as e:
            self.ov.log("piensa", f"Nube no disponible ({e}). Sigo con el modelo local, más lento.")
            return self.local.responder(texto, nota(e.hechos))

    def trabaja(self):
        while True:
            t = self.cola.get()
            self.ocupado = True
            self.cancel.clear()
            respuesta = None
            if isinstance(t, tuple):
                t, respuesta = t
            r = ""
            try:
                if not isinstance(t, str):
                    self.ov.estado("pensando", "Transcribiendo…")
                    t = self.trans(t)
                r = self.procesa(t) if t else "No te he entendido."
                self.di(r)
                self.ov.estado("listo", "Listo")
            except Cancelado:
                r = "Parado."
                self.ov.log("hace", r)
                self.ov.estado("listo", r, ms=2500)
            except ConnectionRefusedError:
                r = "El modelo local no responde. Comprueba que Ollama está en marcha."
                self.di(r)
                self.ov.estado("listo", "Error")
            except Exception as e:
                import traceback
                traceback.print_exc()
                r = f"Ha fallado algo: {e}"
                self.ov.log("error", r[:300])
                self.ov.estado("listo", "Error")
            finally:
                self.ocupado = False
                if respuesta:
                    respuesta.put(r)

    # ---- control ----
    def atiende(self, m):
        op = m.get("op")
        if op == "di":
            q = queue.Queue()
            self.cola.put((m["texto"], q))
            return {"texto": q.get()}
        if op == "escucha":
            return {"texto": self.escucha()}
        if op == "para":
            self.para()
            return {"texto": "Parado"}
        if op in ("si", "no"):
            c = self.confirmacion
            if c:
                c.put(op == "si")
            return {"texto": "Recibido" if c else "No hay nada que confirmar"}
        if op == "estado":
            return {"texto": "ocupado" if self.ocupado else "en espera"}
        if op == "herramientas":
            return {"herramientas": [{"name": k, "description": d, "inputSchema": p}
                                     for k, (d, p, _) in self.h.lista(True).items()]}
        if op == "usar":
            if not self.claude.token or m.get("token") != self.claude.token:
                return {"error": "sin permiso"}
            try:
                t, img = self.h.usar(m["nombre"], m.get("args"), claude=True)
                return {"texto": t, "imagen": img}
            except Cancelado:
                return {"error": "El usuario ha parado la tarea."}
        return {"error": f"orden desconocida: {op}"}

    def sirve(self):
        nucleo = self

        class Manejador(socketserver.StreamRequestHandler):
            def handle(self):
                try:
                    r = nucleo.atiende(json.loads(self.rfile.readline()))
                except Exception as e:
                    r = {"error": repr(e)}
                try:
                    self.wfile.write(json.dumps(r).encode() + b"\n")
                except OSError:
                    pass

        class Servidor(socketserver.ThreadingUnixStreamServer):
            daemon_threads = True

        SOCKET.unlink(missing_ok=True)
        viejo = os.umask(0o177)
        srv = Servidor(str(SOCKET), Manejador)
        os.umask(viejo)
        threading.Thread(target=self.trabaja, daemon=True).start()
        self.precarga()
        if self.oido:
            self.oido.arranca()
        signal.signal(signal.SIGTERM, lambda *_: (self.para(), SOCKET.unlink(missing_ok=True), os._exit(0)))
        self.ov.estado("listo", "Jarvis en marcha" + (" · di «hey Jarvis»" if self.oido else ""), ms=4000)
        print("Jarvis en marcha", file=sys.stderr, flush=True)
        srv.serve_forever()
