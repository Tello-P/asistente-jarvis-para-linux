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



def es_no(t):
    return bool(re.match(r"(no|nada|cancela\w*|mejor no|ni hablar|para|dejalo)\b", re.sub(r"[^\w\s]", "", normaliza(t)).strip()))


CORTE = re.compile(r"\W*(?:(?:oye|hey|ey)\W+)?(?:jarvis\W+)?(para|parate|pares|stop|basta|espera|callate|calla|cancela|detente|dejalo|silencio|no)\b\W*")
SOLO_CORTE = re.compile(r"\W*((jarvis|para|parate|stop|basta|espera|callate|calla|cancela|detente|dejalo|silencio|vale|ya)\b\W*)+")
ADIOS = re.compile(r"\W*(?:(?:vale|ok|no|muchas)\W+)*(adios|gracias|nada mas|eso es todo|ya esta|hasta luego|duermete|descansa)(\W+(jarvis|gracias))*\W*")


def corte(t):
    """None si no pide parar; si no, el resto de la frase como nueva orden ('' si no hay)."""
    m = CORTE.match(normaliza(t))
    if not m:
        return None
    resto = t[m.end():].strip()
    # «no, en el otro campo»: el no forma parte de la corrección
    return "" if len(resto.split()) < 2 else t.strip() if m[1] == "no" else resto


def es_eco(t, dicho):
    """Jarvis oyéndose a sí mismo por los altavoces."""
    a, b = (re.findall(r"\w+", normaliza(x)) for x in (t, dicho))
    return len(a) >= 3 and sum(p in set(b) for p in a) / len(a) >= 0.7


# Palabras con las que nadie termina una frase. Con tilde no cuentan: «¿para qué?», «creo que sí».
COLGADA = re.compile(r"\b(y|e|o|u|ni|que|de|del|el|la|los|las|un|unos|unas|a|al|en|con|sin|por|para|pero|porque|como|cuando|donde"
                     r"|adem[aá]s|entonces|aunque|mientras|pues|mi|tu|su|mis|tus|sus|lo|le|les|se|muy|sobre|entre|hasta|desde|eh|em)$")


def inacabada(t):
    """¿Parece que el usuario se ha quedado a media frase?"""
    t = t.strip().lower()
    if t.endswith(("...", "…", ",", ":")):
        return True
    return not t.endswith(("?", "!")) and len(t.split()) > 1 and bool(COLGADA.search(t.rstrip(". ")))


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
        self.abierta = False            # conversación en curso: no hace falta la palabra clave
        self.vence = 0.0
        self.cortado = False            # el usuario ha hablado encima de la respuesta
        self.t_corte = 0.0
        self.volumen = 0.0              # a qué volumen suele llegar la voz del usuario
        self.frases = queue.Queue()
        self.a_medias, self.t_medias = "", 0.0      # frase sin terminar y hasta cuándo se espera el resto
        self.eco = self.oido = self.voz = self.trans = None
        if self.cfg["voz"]["activa"]:
            from .voz import CancelaEco, Oido, Transcriptor, Voz
            self.eco = CancelaEco()
            self.sin_eco = self.cfg["voz"]["cancelar_eco"] and self.eco.activa()
            if self.cfg["voz"]["cancelar_eco"] and not self.sin_eco:
                print("Sin cancelación de eco: para cortarle mientras habla, di «hey Jarvis»", file=sys.stderr)
            self.voz = Voz(self.cfg["voz"], CancelaEco.VOZ if self.sin_eco else None)
            self.trans = Transcriptor(self.cfg["voz"])
            self.oido = Oido(self.cfg["voz"], self, CancelaEco.MICRO if self.sin_eco else None)

    # ---- entrada ----
    def atento(self):
        return self.abierta or self.ocupado

    def abre(self):
        self.abierta = True
        self.vence = time.time() + self.cfg["voz"]["conversacion_s"]
        self.ov.estado("escuchando", "Te escucho…")

    def cierra(self):
        self.abierta, self.a_medias = False, ""
        self.ov.estado("listo", "Di «hey Jarvis» para volver a hablar", ms=2500)

    def despierta(self):
        if self.ocupado:
            self.para()
        self.abre()
        self.voz.pitido()
        self.precarga()

    def tic(self, hay_voz):
        """Lo llama el oído continuamente: cierra la conversación si nadie habla."""
        if self.ocupado or hay_voz or not self.frases.empty() or not self.cola.empty():
            return
        if self.a_medias:
            if time.time() > self.t_medias:     # no ha seguido: se atiende lo que hay
                t, self.a_medias = self.a_medias, ""
                self.cola.put(t)
            return
        if self.abierta and time.time() > self.vence:
            self.cierra()

    def oye_voz(self, segundos, volumen):
        """Alguien está hablando ahora mismo. Si Jarvis está dando su respuesta, se calla."""
        if segundos >= 0.4 and self.fuerte(volumen) and self.voz.hablando and self.sin_eco and not self.confirmacion:
            if not self.cortado:
                self.ov.log("hace", "Me callo")
            self.cortado, self.t_corte = True, time.time()
            self.voz.calla()

    def fuerte(self, volumen):
        """Distingue al usuario del resto de eco. El cancelador tarda un par de segundos
        en ajustarse cada vez que Jarvis empieza a hablar: ahí se exige más."""
        ajustando = self.voz.hablando and time.time() - self.voz.desde < 2.5
        return volumen >= max(0.002, (0.6 if ajustando else 0.25) * self.volumen)

    def oye(self, audio, desde):
        self.t_medias = max(self.t_medias, time.time() + 5)       # da tiempo a transcribir la continuación
        self.frases.put((audio, desde))

    def transcribe(self):
        while True:
            audio, desde = self.frases.get()
            try:
                from .voz import nivel
                v = nivel(audio)
                if desde < self.fin_voz and self.t_corte < desde and not self.fuerte(v):
                    continue
                t = self.trans(audio)
                if re.search(r"\w", t):
                    if desde > self.fin_voz:
                        self.volumen = 0.7 * self.volumen + 0.3 * v if self.volumen else v
                    self.entiende(t, desde)
            except Exception as e:
                print("transcripción:", repr(e), file=sys.stderr, flush=True)

    def entiende(self, t, desde):
        """Decide qué hacer con una frase oída."""
        if es_eco(t, self.voz.texto) and desde < self.fin_voz + 1:
            return
        c = self.confirmacion
        if c:
            # Solo vale lo dicho después de la pregunta.
            if desde >= self.fin_voz - 0.3 and not self.voz.hablando and (es_si(t) or es_no(t)):
                self.ov.log("oye", t)
                c.put(es_si(t))
            elif corte(t) is not None and not es_si(t):
                self.ov.log("oye", t)
                self.para()
            return
        if self.ocupado and not self.cortado:
            resto = corte(t)
            if resto is None:
                self.ov.log("oye", f"{t}  (sigo con lo mío; di «para» para cortarme)")
                return
            self.ov.log("oye", t)
            self.para()
            self.abre()
            if resto:
                self.cola.put(resto)
            return
        self.cortado = False
        if ADIOS.fullmatch(normaliza(t)):
            self.ov.log("oye", t)
            self.cierra()
            return
        self.abierta = True
        if SOLO_CORTE.fullmatch(normaliza(t)):
            self.ov.log("oye", t)       # ya se ha callado: no hay nada más que hacer
            self.abre()
            return
        if self.a_medias:
            t, self.a_medias = f"{self.a_medias.rstrip(' .…')} {t}", ""
        if inacabada(t):
            self.ov.log("oye", f"{t}  (sigue, te espero)")
            self.abre()
            self.t_medias = time.time() + self.cfg["voz"]["medias_s"]
            self.a_medias = t
            return
        self.cola.put(t)

    @property
    def fin_voz(self):
        return self.voz.fin if not self.voz.hablando else time.time()

    def precarga(self):
        if not self.nube.lista() and not self.claude.lista():       # con la nube activa no se gasta RAM en el modelo local
            threading.Thread(target=self.local.precarga, daemon=True).start()

    def escucha(self):
        if not self.oido:
            return "La voz está desactivada"
        self.despierta()
        return "Escuchando"

    def para(self):
        """Parada de emergencia. Se puede llamar desde cualquier hilo."""
        self.a_medias = ""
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
            if self.voz and not self.cancel.is_set():
                self.voz.decir(f"{motivo.capitalize()}. " + (f"{detalle}. " if len(detalle) < 90 else "Míralo en pantalla. ") + "¿Lo hago?")
            try:
                r = c.get(timeout=self.cfg["seguridad"]["espera_s"])
            except queue.Empty:
                r = False
            if self.cancel.is_set():
                raise Cancelado()
            self.ov.log("hace", "Autorizado" if r else "No autorizado")
            return r
        finally:
            self.confirmacion = None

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
        hechos = []
        if self.claude.lista():
            try:
                return self.claude.principal(self.local.contexto(texto))
            except NoDisponible as e:
                hechos = e.hechos
                self.ov.log("piensa", f"Claude no disponible ({e}). Sigo con la reserva.")
        if not self.nube.lista():
            return self.local.responder(texto, nota(hechos))
        try:
            ctx = self.local.contexto(texto)
            ctx[-1]["content"] += nota(hechos)
            return self.nube.responder(ctx)
        except NoDisponible as e:
            self.ov.log("piensa", f"Nube no disponible ({e}). Sigo con el modelo local, más lento.")
            return self.local.responder(texto, nota(hechos + e.hechos))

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
                r = self.procesa(t)
                self.di(r)
                self.ov.estado("listo", "Listo")
            except Cancelado:
                r = "Parado."
                if not PRIVADO.match(t):        # para entender «no, en el otro campo»
                    self.mem.turno(t, "[El usuario me ha interrumpido antes de terminar]")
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
                if self.abierta:
                    self.abre()                 # empieza a contar el silencio
                self.cortado = self.ocupado = False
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
            if self.oido:
                self.cierra()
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
            threading.Thread(target=self.transcribe, daemon=True).start()
            self.oido.arranca()
        signal.signal(signal.SIGTERM, lambda *_: (self.para(), self.eco and self.eco.quita(), SOCKET.unlink(missing_ok=True), os._exit(0)))
        self.ov.estado("listo", "Jarvis en marcha" + (" · di «hey Jarvis»" if self.oido else ""), ms=4000)
        print("Jarvis en marcha", file=sys.stderr, flush=True)
        srv.serve_forever()
