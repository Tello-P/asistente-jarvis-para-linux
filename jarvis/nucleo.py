"""Demonio: une oído, cerebro, manos y pantalla."""
import json
import os
import queue
import re
import signal
import socketserver
import subprocess
import sys
import threading
import time

from . import claude as _claude, local as _local, rapidas
from .claude import SEGUIR, Claude
from .config import DATOS, ENTONACION, SOCKET, Cancelado, cargar, sin_animo
from .escritorio import Escritorio, Overlay
from .herramientas import Herramientas
from .local import Local
from .memoria import Memoria
from .nube import NoDisponible, Nube, nota
from .politica import normaliza
from .voz import Dicho


SILENCIO = DATOS / "silenciado"          # si existe, Jarvis no escucha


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
    if m[1] == "no" and (r := corte(resto)) is not None:
        return r                    # «no, no, espera»
    # «no, en el otro campo»: el no forma parte de la corrección
    return "" if len(resto.split()) < 2 else t.strip() if m[1] == "no" else resto


def no_suelto(t):
    """«No» o «no maravilla»: casi siempre alguien hablando. Para pararlo a media tarea hace falta
    «para», «espera»… o una corrección entera («no, en el otro campo»)."""
    m = CORTE.match(normaliza(t))
    if not m or m[1] != "no":
        return False
    resto = t[m.end():]
    return no_suelto(resto) or (corte(resto) is None and len(resto.split()) < 3)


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


EN_PAUSA = ("pausa", "En pausa · di «sigue»")
SIGUE = re.compile(r"(oye |hey |ey )?(jarvis )?(ya )?(puedes )?((sigue|seguir|continua|continuar|reanuda|reanudar) ?)+( ?hablando| leyendo)?( jarvis)?( por favor)?")

CALLA = re.compile(r"(oye |hey |ey )?(jarvis )?((calla|callate|silencio|pausa) ?)+(un momento|un segundo|un poco)?( ?jarvis)?( por favor)?")

# «Jarvis» o «Claude» al principio de la frase, tal como los suele escribir el transcriptor.
NOMBRE = re.compile(r"\W*(?:(?:oye|hey|ey|hola|eh|y|e|el|hay|ay|ok)\W+)?(?:[jyh]ar[vb]i[sz]?|charvis|claude?|clod|cloud|clot)\b\W*")


def sin_nombre(t):
    """Lo que sigue al nombre («» si solo lo ha llamado) o None si la frase no empieza llamándolo."""
    m = NOMBRE.match(normaliza(t))
    if not m:
        return None
    while m2 := NOMBRE.match(normaliza(t[m.end():])):       # «Jarvis, Jarvis…»
        t, m = t[m.end():], m2
    return t[m.end():].strip()


# «activa / desactiva las interrupciones», «no me interrumpas», «modo charla»
SIN_INTERRUMPIR = re.compile(r"(jarvis )?(desactiva|quita|apaga) (las? |lo de )?(interrupci\w+|interrumpir\w*)|(jarvis )?(activa |pon )?(el )?modo charla|(jarvis )?voy a hablar con alguien")
CON_INTERRUMPIR = re.compile(r"(jarvis )?(activa|pon|enciende) (las? |lo de )?(interrupci\w+|interrumpir\w*)|(jarvis )?(quita|desactiva) (el )?modo charla")
APAGATE = re.compile(r"(vale |bueno )?(jarvis )?(ya )?(apagate|cierrate|desconectate)( ya| del todo)?( jarvis)?( por favor)?")


def palabras(t):
    return " ".join(re.findall(r"\w+", normaliza(t)))

class Aviso:
    """Recordatorio que ya toca, en la misma cola que las órdenes para no pisar a nadie."""
    def __init__(self, id, texto, cuando, repetir=""):
        self.id, self.texto, self.cuando = id, texto, cuando

    def frase(self):
        t = self.texto.rstrip(". ")
        if self.cuando is None:
            return f"Señor, me pidió que al encenderme le recordara esto: {t}."
        if time.time() - self.cuando < 180:
            return f"Disculpe, señor. Me pidió que le recordara esto: {t}."
        l, h = time.localtime(self.cuando), time.localtime()
        dia = "" if l[:3] == h[:3] else time.strftime(" del %-d/%-m", l)
        return f"Señor, tenía un aviso para las {time.strftime('%-H:%M', l)}{dia} y no pude dárselo a tiempo: {t}."


class Nucleo:
    def __init__(self):
        self.cfg = cargar()
        if self.cfg["voz"]["voz_animos"]:
            _local.SISTEMA += ENTONACION
            _claude.SISTEMA += ENTONACION
        self.interrumpir = self.cfg["voz"]["interrumpir"]
        self.micro_antes = None
        self.silenciado = SILENCIO.exists()     # sigue así aunque se reinicie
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
        self.pausa = 0.0                # hasta cuándo no escucha (lo usa `jarvis entrena`)
        self.cortado = False            # el usuario ha hablado encima de la respuesta
        self.t_corte = 0.0
        self.volumen = 0.0              # a qué volumen suele llegar la voz del usuario
        self.frases = queue.Queue()
        self.a_medias, self.t_medias = "", 0.0      # frase sin terminar y hasta cuándo se espera el resto
        self.eco = self.oido = self.voz = self.trans = None
        if self.cfg["voz"]["activa"]:
            from .voz import CancelaEco, Oido, Transcriptor, Voz, volumen_micro
            if self.cfg["voz"]["micro_volumen"]:
                self.micro_antes = volumen_micro(self.cfg["voz"]["micro_volumen"])
            self.eco = CancelaEco()
            self.sin_eco = self.cfg["voz"]["cancelar_eco"] and self.eco.activa()
            if self.cfg["voz"]["cancelar_eco"] and not self.sin_eco:
                print("Sin cancelación de eco: para cortarle mientras habla, di «hey Jarvis»", file=sys.stderr)
            self.voz = Voz(self.cfg["voz"], CancelaEco.VOZ if self.sin_eco else None)
            self.trans = Transcriptor(self.cfg["voz"])
            self.oido = Oido(self.cfg["voz"], self, CancelaEco.MICRO if self.sin_eco else None)

    # ---- entrada ----
    falsa = False                   # en esta respuesta ya se ha callado una vez por un ruido
    interrumpir = True              # la voz puede cortarle y el micro sigue abierto tras responder
    silenciado = False              # no escucha nada, ni su nombre, hasta que se quite
    dudando = False                 # se ha callado porque alguien hablaba y aún no sabe qué quiere

    def pon_pausa(self, v):
        """Pausa o reanuda la voz y cambia el botón del panel."""
        self.dudando = self.cortado = False
        if self.voz:
            if v:
                self.voz.pausa()
                self.ov.estado(*EN_PAUSA)
            else:
                self.voz.sigue()
            self.ov("pausado", valor=v)

    def reanuda(self):
        if not (self.voz and self.voz.pausada):
            return False
        self.pon_pausa(False)
        self.ov.estado(*(("hablando", "Hablando") if self.voz.activa else ("pensando", "Pensando…")))
        return True

    def pausado(self):
        return self.silenciado or time.time() < self.pausa

    def pon_silencio(self, v):
        """Deja de oír del todo. Solo se quita a mano; las respuestas y los avisos siguen sonando."""
        self.silenciado = v
        if v:
            SILENCIO.touch()
            self.abierta, self.a_medias = False, ""
            if self.dudando:
                self.reanuda()
        else:
            SILENCIO.unlink(missing_ok=True)
        t = "Micro silenciado: no te oigo" if v else "Te vuelvo a oír"
        self.ov.log("hace", t)
        if not self.ocupado:
            self.ov.estado("listo", t, ms=3000)

    def atento(self):
        if self.ocupado and not self.interrumpir and not self.cortado:
            return bool(self.confirmacion)      # solo «hey Jarvis»; a una pregunta sí se le contesta
        return self.abierta or self.ocupado

    def pon_interrumpir(self, v):
        self.interrumpir = v
        if not v and self.dudando:
            self.reanuda()
        self.ov.log("hace", "Interrupciones " + ("activadas" if v else "desactivadas: di «hey Jarvis» para llamarme"))
        if not self.ocupado:
            self.ov.estado("listo", "Puede interrumpirme" if v else "Modo charla: solo atiendo a «hey Jarvis»", ms=3000)
            if not v:
                self.abierta, self.a_medias = False, ""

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
        if self.dudando and not hay_voz and self.frases.empty() and time.time() > max(self.t_corte + 1.2, self.t_medias):
            self.cortado = False        # era un ruido: sigue donde iba y, en esta respuesta, ya solo para si entiende que se lo piden
            self.falsa = True
            self.reanuda()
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
        # Recién empieza a hablar, el cancelador aún deja pasar su propia voz: ahí solo vale lo que
        # se entienda («calla», «para»), que llega por `entiende`.
        if not self.interrumpir or time.time() - self.voz.desde < 3:
            return
        if segundos >= 0.4 and self.fuerte(volumen) and self.voz.hablando and self.sin_eco and not self.confirmacion and not self.falsa:
            if not self.cortado:
                self.ov.log("hace", "Me callo")
            self.cortado, self.t_corte = True, time.time()
            self.dudando = True         # según lo que diga: pausa, orden nueva o nada
            self.voz.pausa()

    def fuerte(self, volumen):
        """Distingue al usuario del resto de eco. El cancelador tarda un par de segundos
        en ajustarse cada vez que Jarvis empieza a hablar: ahí se exige más."""
        ajustando = self.voz.hablando and time.time() - self.voz.desde < 2.5
        if not self.volumen:            # aún no conoce la voz del usuario
            return volumen >= 0.012
        return volumen >= max(0.002, (0.6 if ajustando else 0.25) * self.volumen)

    def oye(self, audio, desde):
        self.t_medias = max(self.t_medias, time.time() + 5)       # da tiempo a transcribir la continuación
        self.frases.put((audio, desde))

    def oye_dormido(self, audio):
        """Alguien ha hablado sin la palabra clave: se mira si empieza por «Jarvis» o «Claude»."""
        if self.frases.qsize() < 2:             # con la tele puesta no se acumula trabajo
            self.frases.put((audio, None))

    def llamado(self, audio):
        """No guarda ni muestra lo oído si no lo han llamado."""
        busca = getattr(self.trans, "nombre", self.trans)
        t = busca(audio[:40000])                # 2,5 s bastan para el nombre
        if sin_nombre(t) is None or self.atento() or self.pausado():
            return
        if self.voz.hablando and es_eco(t, self.voz.texto):
            return
        # El transcriptor bueno no conoce el nombre: si no lo ve, vale lo que entendió el otro.
        t2 = self.trans(audio)
        resto = sin_nombre(t2)
        if resto is None:
            resto = sin_nombre(t if len(audio) <= 40000 else busca(audio)) or ""
            otra = t2
        else:
            otra = getattr(t2, "otra", "")
        ocupado = self.ocupado
        self.despierta()
        if len(resto.split()) >= 2:
            self.cortado = ocupado              # ya se ha parado lo anterior: esto es una orden nueva
            self.entiende(Dicho(resto, otra), time.time())

    def transcribe(self):
        while True:
            audio, desde = self.frases.get()
            if self.silenciado:
                continue
            try:
                from .voz import nivel
                if desde is None:
                    if not self.abierta:
                        self.llamado(audio)
                        continue
                    desde = time.time()         # ha seguido hablando mientras se despertaba
                v = nivel(audio)
                if desde < self.fin_voz and self.t_corte < desde and not self.fuerte(v):
                    continue
                t = self.trans(audio)
                if re.search(r"\w", t):
                    if desde > self.fin_voz:
                        self.volumen = 0.7 * self.volumen + 0.3 * v if self.volumen else v
                    self.entiende(t, desde)
                else:
                    self.t_medias = 0.0         # no era voz: no hace falta esperar más
            except Exception as e:
                print("transcripción:", repr(e), file=sys.stderr, flush=True)

    def entiende(self, t, desde):
        """Decide qué hacer con una frase oída."""
        otra = getattr(t, "otra", "")
        if self.ocupado and not self.interrumpir and not self.cortado and not self.confirmacion:
            return                      # habla con otra persona
        if otra and SOLO_CORTE.fullmatch(normaliza(otra)) and not es_si(t):
            t, otra = str(otra), ""     # con que uno de los dos haya oído «para», para
        if es_eco(t, self.voz.texto) and desde < self.fin_voz + 1:
            return
        if otra and len(palabras(t).split()) <= 4 and SEGUIR.search(normaliza(otra)) and not SEGUIR.search(normaliza(t)):
            t, otra = str(otra), str(t)     # «Sí, así» / «Sigue, sigue»
        if self.voz.pausada and SIGUE.fullmatch(palabras(t)):
            self.ov.log("oye", t)
            self.reanuda()
            return
        c = self.confirmacion
        if c:
            # Solo vale lo dicho después de la pregunta.
            if desde >= self.fin_voz - 0.3 and not self.voz.hablando and (es_si(t) or es_no(t)):
                self.ov.log("oye", t)
                c.put(es_si(t) and not es_no(otra))
                if self.voz.pausada:
                    self.voz.calla()
            elif corte(t) is not None and not es_si(t):
                self.ov.log("oye", t)
                self.para()
            return
        if self.ocupado and CALLA.fullmatch(palabras(t)):
            self.ov.log("oye", t)
            self.pon_pausa(True)        # se queda esperando a «sigue»
            return
        if self.dudando:                # ha dicho otra cosa: la respuesta a medias se deja
            self.dudando = False
            self.voz.calla()
        if self.ocupado and not self.cortado:
            resto = None if no_suelto(t) else corte(t)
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
            t, otra, self.a_medias = f"{self.a_medias.rstrip(' .…')} {t}", "", ""
        if inacabada(t):
            self.ov.log("oye", f"{t}  (sigue, te espero)")
            self.abre()
            self.t_medias = time.time() + self.cfg["voz"]["medias_s"]
            self.a_medias = t
            return
        self.cola.put(Dicho(t, otra))

    @property
    def fin_voz(self):
        return self.voz.fin if not self.voz.hablando else time.time()

    def precarga(self):
        if not self.nube.lista() and not self.claude.lista():       # con la nube activa no se gasta RAM en el modelo local
            threading.Thread(target=self.local.precarga, daemon=True).start()

    def escucha(self):
        if not self.oido:
            return "La voz está desactivada"
        if self.silenciado:
            self.ov.estado("listo", "Micro silenciado: quítalo con el atajo", ms=3000)
            return "El micro está silenciado: jarvis silencio no"
        self.despierta()
        return "Escuchando"

    def para(self):
        """Parada de emergencia. Se puede llamar desde cualquier hilo."""
        self.a_medias, self.dudando = "", False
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
                self.ov.estado(*(EN_PAUSA if self.voz.pausada else ("hablando", "Hablando")))
                self.voz.decir(texto)

    def confirmar(self, motivo, detalle):
        """Pregunta por voz y pantalla. Sin un sí claro, es que no."""
        self.pon_pausa(False)               # la pregunta tiene que oírse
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
        otra = getattr(texto, "otra", "")
        self.ov.log("oye", texto + (f"  (o: {otra})" if otra else ""))
        p = palabras(texto)
        if SIN_INTERRUMPIR.fullmatch(p) or CON_INTERRUMPIR.fullmatch(p):
            v = bool(CON_INTERRUMPIR.fullmatch(p))
            self.pon_interrumpir(v)
            return "De acuerdo, puede interrumpirme." if v else "De acuerdo. Si me necesita, diga mi nombre."
        if APAGATE.fullmatch(p):
            self.di("Hasta luego, señor.")
            self.atiende({"op": "cierra"})
            return ""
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
            if r is None and otra:
                r = rapidas.intenta(otra, self.h)
            if r is None:
                r = self.piensa(texto)
        if r:
            self.mem.turno(texto, sin_animo(r))
        return r

    def piensa(self, texto):
        hechos = []
        if self.claude.lista():
            try:
                return self.claude.principal(self.local.contexto(texto), texto)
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

    def vigila_avisos(self):
        arranque = time.time()
        while True:
            try:
                self.mira_avisos(arranque)
            except Exception as e:
                print("avisos:", repr(e), file=sys.stderr, flush=True)
            time.sleep(3)

    def mira_avisos(self, arranque):
        hablando = self.oido and self.oido.seg.segundos
        if self.ocupado or hablando or self.a_medias or time.time() < self.pausa or not self.cola.empty() or not self.frases.empty():
            return                      # no interrumpe: lo dice en cuanto haya un hueco
        a = self.mem.aviso_pendiente(arranque)
        if a:
            self.cola.put(Aviso(*a))

    def avisa(self, a):
        t = a.frase()
        try:
            subprocess.run(["notify-send", "-u", "critical", "-a", "Jarvis", "Jarvis", a.texto], timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass                        # sin notificaciones queda la voz y el panel
        self.mem.guardar(t, "turno", "jarvis")      # para entender «recuérdamelo en diez minutos»
        try:
            self.di(t)
        finally:
            self.mem.aviso_dado(a.id)
        if self.oido and self.interrumpir and not self.silenciado:
            self.abierta = True         # puede contestar sin decir el nombre
        return ""

    def trabaja(self):
        while True:
            t = self.cola.get()
            self.ocupado = True
            self.cancel.clear()
            self.pon_pausa(False)
            self.falsa = False
            respuesta = None
            if isinstance(t, tuple):
                t, respuesta = t
            r = ""
            try:
                r = self.avisa(t) if isinstance(t, Aviso) else self.procesa(t)
                self.di(r)
                self.ov.estado("listo", "Listo")
            except Cancelado:
                r = "Parado."
                if isinstance(t, str) and not PRIVADO.match(t):        # para entender «no, en el otro campo»
                    pasos = "; ".join(x[:80] for x in self.claude.pasos[-6:])
                    self.mem.turno(t, "[El usuario me ha interrumpido antes de terminar" + (f". Últimos pasos hechos: {pasos}" if pasos else "") + "]")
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
                if self.abierta and not self.interrumpir and not self.cancel.is_set() and not sin_animo(r or "").rstrip().endswith("?"):
                    self.abierta = False        # modo charla: lo siguiente que oiga no es para él
                if self.abierta:
                    self.abre()                 # empieza a contar el silencio
                self.cortado = self.ocupado = False
                if respuesta:
                    respuesta.put(sin_animo(r))

    # ---- control ----
    def atiende(self, m):
        op = m.get("op")
        if op == "di":
            if self.voz and self.voz.pausada:
                self.para()             # una orden nueva sustituye a lo que estaba en pausa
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
        if op == "calla":           # pausa solo la voz: la tarea sigue
            if not (self.voz and self.ocupado):
                return {"texto": "No estoy diciendo nada"}
            self.pon_pausa(True)
            return {"texto": "En pausa"}
        if op == "sigue":
            return {"texto": "Sigo" if self.reanuda() else "No estaba en pausa"}
        if op == "silencio":        # sin texto, cambia al contrario
            v = m.get("texto", "").strip().lower()
            self.pon_silencio(not self.silenciado if not v else v in ("si", "sí", "on"))
            return {"texto": "Micro silenciado" if self.silenciado else "Micro abierto"}
        if op == "interrumpir":     # sin texto, cambia al contrario
            v = m.get("texto", "").strip().lower()
            self.pon_interrumpir(not self.interrumpir if not v else v in ("si", "sí", "on"))
            return {"texto": "Interrupciones " + ("activadas" if self.interrumpir else "desactivadas")}
        if op == "cierra":          # salida limpia: systemd no lo vuelve a abrir
            threading.Timer(0.3, os.kill, (os.getpid(), signal.SIGTERM)).start()
            return {"texto": "Cerrando"}
        if op in ("si", "no"):
            c = self.confirmacion
            if c:
                c.put(op == "si")
                if self.voz and self.voz.pausada:
                    self.voz.calla()        # ya ha respondido: no hace falta acabar la pregunta
            return {"texto": "Recibido" if c else "No hay nada que confirmar"}
        if op == "pausa":
            self.pausa = time.time() + min(600, float(m["texto"]))
            self.cierra()
            return {"texto": "En pausa"}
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
        from .voz import volumen_micro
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
        threading.Thread(target=self.vigila_avisos, daemon=True).start()
        self.precarga()
        if self.oido:
            threading.Thread(target=self.transcribe, daemon=True).start()
            self.oido.arranca()
        signal.signal(signal.SIGTERM, lambda *_: (self.para(), self.eco and self.eco.quita(), self.micro_antes and volumen_micro(self.micro_antes), SOCKET.unlink(missing_ok=True), os._exit(0)))
        self.ov.estado("listo", "Jarvis en marcha" + (" · micro silenciado" if self.silenciado else " · di «hey Jarvis»" if self.oido else ""), ms=4000)
        print("Jarvis en marcha", file=sys.stderr, flush=True)
        srv.serve_forever()
