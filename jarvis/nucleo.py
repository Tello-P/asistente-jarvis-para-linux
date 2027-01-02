"""Demonio: une oído, cerebro, manos y pantalla."""
import difflib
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
import types

from . import claude as _claude, local as _local, rapidas
from .avisos import Avisos
from .claude import SEGUIR, Claude
from .config import DATOS, ENTONACION, SOCKET, Cancelado, cargar, con_animos, sin_animo
from .escritorio import Escritorio, Overlay
from .habla import NOTA, Pronuncia
from .herramientas import Herramientas
from .local import Local
from .memoria import Memoria
from .navegador import Navegador
from .nube import NoDisponible, Nube, nota
from .politica import normaliza
from .quien import Quien
from .recetas import Recetas
from .tareas import Tarea, Tareas
from .virtual import Virtual
from .voz import Dicho

SILENCIO = DATOS / "silenciado"          # si existe, Jarvis no escucha


# Lo que puede seguir a un «si» escrito sin tilde para que sea un sí, y no «si quieres…».
TRAS_SI = r"(si|claro|vale|hazlo|adelante|confirm\w+|ok|okay|dale|venga|por favor|porfa|senor|jarvis|gracias|de acuerdo|autoriz\w+|permit\w+|puedes hacerlo)\b"


def es_si(t):
    """Un sí claro. Ante la duda no lo es: de esto depende que se borre algo o se use sudo."""
    sin_tilde = re.match(r"\W*si\b", (t or "").lower())
    t = re.sub(r"[^\w\s]", "", normaliza(t)).strip()
    if sin_tilde and t != "si" and not re.match(rf"si +{TRAS_SI}", t):
        return False
    return bool(re.match(r"(si|vale(?! la pena)|claro|adelante|hazlo|confirmo|confirmado|ok|okay|de acuerdo|dale(?! (a|al|a la)\b))\b", t)) \
        and not re.search(r"\b(no|nunca|espera|esperate|para|cancela|todavia|aun)\b(?! (ello|eso|esto)\b)", t)


def es_no(t):
    return bool(re.match(r"(no|nada|cancela\w*|mejor no|ni hablar|para|dejalo)\b", re.sub(r"[^\w\s]", "", normaliza(t)).strip()))


CORTE = re.compile(r"\W*(?:(?:oye|hey|ey)\W+)?(?:jarvis\W+)?(para|parate|pares|stop|basta|espera|callate|calla|cancela|detente|dejalo|silencio|no)\b\W*")
SOLO_CORTE = re.compile(r"\W*((jarvis|para|parate|stop|basta|espera|callate|calla|cancela|detente|dejalo|silencio|vale|ya)\b\W*)+")
# «Para» suelto detiene lo de la pantalla; «calla» o «vale», no.
FRENO = re.compile(r"\b(para|parate|stop|basta|espera|cancela|detente|dejalo)\b")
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



def suena_a(t, dicho):
    """Como es_eco, pero por sonido: el eco llega deformado («si quieres, te miro» -> «siquiera está mirado»)."""
    x, y = ("".join(re.findall(r"\w+", normaliza(k))) for k in (t, dicho))
    y = y[-400:]
    return es_eco(t, dicho) or any(difflib.SequenceMatcher(None, x, y[i:i + len(x) + 4], False).ratio() >= 0.52 for i in range(max(1, len(y) - len(x) // 2)))


RECUERDA = (150, 600)       # segundos tras los que repite la pregunta de un encargo si nadie contesta
ESPERA_RESPUESTA = 120      # segundos con el micro abierto tras esa pregunta
FRESCO = 10                 # segundos que se da por bueno lo que iba a decir de un encargo; después lo comprueba antes
LARGA = 12          # palabras: quien lleva tantas suele hacer pausas para pensar
VOLUMEN = 0.02      # voz normal cerca del micro, hasta conocer la del usuario
PRIVADO = re.compile(r"\s*(?:(?:oye |hey )?jarvis[\s,.]*)?(?:en local|modo local|en privado)\b[\s,:.]*", re.I)


DE_FONDO = re.compile(r"[\s,]*\b(?:en segundo plano|de fondo|sin molestarme|mientras (?:yo )?(?:sigo|trabajo|hago|miro|veo|leo)\b.*)[\s,.]*", re.I)
DE_PANTALLA = re.compile(r"\b(pulsa\w*|clic|click|dale a|escrib\w+|rellena\w*|selecciona\w*|marca\w*|elige|baja|desplaza\w*|en (la|mi) pantalla|en pantalla|esta (ventana|pagina|web)"
                         r"|este (campo|boton|formulario|texto|error)|lo que (hay|pone|veo)|que pone)\b")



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
        t, tarde = self.texto.rstrip(". "), self.cuando is not None and time.time() - self.cuando >= 180
        if not t:
            return "Señor, ha terminado el temporizador." + (" Debía haberle avisado antes." if tarde else "")
        if self.cuando is None:
            return f"Señor, me pidió que al encenderme le recordara esto: {t}."
        if not tarde:
            return f"Disculpe, señor. Me pidió que le recordara esto: {t}."
        l, h = time.localtime(self.cuando), time.localtime()
        dia = "" if l[:3] == h[:3] else time.strftime(" del %-d/%-m", l)
        return f"Señor, tenía un aviso para la{'s' * (l.tm_hour != 1)} {time.strftime('%-H:%M', l)}{dia} y no pude dárselo a tiempo: {t}."


class Nucleo:
    actual, actuable, fusion, t_frase, t_mira = "", None, False, 0.0, 0.0
    pensando_frase = False          # hay una frase oída que aún no se ha entendido
    tareas = locucion = oido = quien = pronuncia = recetas = None
    pantalla = relevo = claude = None
    por_decidir = None              # la frase por la que un encargado está quieto, hasta saber qué quería
    terminada, t_cierre = False, 0.0        # ha cerrado la conversación en plena respuesta, y cuándo
    mudo = False                    # le han dado a «Callar»: el resto de esta respuesta solo sale en el panel
    en_privado = False              # la orden en curso no puede salir del PC
    respondiendo = False                # la tarea ya está hecha: solo falta decirlo
    por_voz = 0.0                   # cuándo se oyó la orden en curso; 0 = no vino de la voz
    turno_pregunta = threading.Lock()       # una confirmación cada vez

    def __init__(self):
        self.cfg = cargar()
        if con_animos(self.cfg["voz"]):
            for m in (_local, _claude):
                m.SISTEMA += ENTONACION
                m.COORDINADOR += ENTONACION
        self.interrumpir = self.cfg["voz"]["interrumpir"]
        self.micro_antes = None
        self.silenciado = SILENCIO.exists()     # sigue así aunque se reinicie
        self.cancel = threading.Event()
        self.cola = queue.Queue()
        self.ocupado = False
        self.confirmacion = None        # cola de la confirmación pendiente
        self.ov = Overlay(self.cfg["pantalla"]["panel"], self.boton)
        self.esc = Escritorio(self.cfg["pantalla"], self.ov, self.cancel)
        self.pantalla = Escritorio(self.cfg["pantalla"], self.ov, threading.Event())      # las manos: del encargado al que le toque
        self.mem = Memoria(DATOS / "memoria.db", self.cfg["local"])
        os.chmod(DATOS / "memoria.db", 0o600)
        self.h = Herramientas(self.cfg, self.esc, self.ov, self.mem, self.confirmar, self.cancel, self, papel="coordinador")
        self.virtual = Virtual()
        self.nav = Navegador(self.cfg["fondo"], self.virtual)
        self.tareas = Tareas(self)
        self.avisos = Avisos(self.mem)
        self.recetas = Recetas(self.mem)
        self.quien = Quien(self.cfg["voz"]["solo_mi_voz"])
        self.pronuncia = Pronuncia(self.cfg["pronunciacion"])
        self.local = Local(self.cfg["local"], self.h, self.mem, self.ov, self.cancel)
        self.nube = Nube(self.cfg["nube"], self.h, self.ov, self.cancel)
        self.permisos = {}              # token de cada Claude trabajando -> sus herramientas
        self.claude = Claude(self.cfg["claude"], self.ov, self.cancel, self.h, self.permisos, papel="coordinador", habla=self.habla)
        self.tareas.recupera()
        self.abierta = False            # conversación en curso: no hace falta la palabra clave
        self.vence = 0.0
        self.pausa = 0.0                # hasta cuándo no escucha (lo usa `jarvis entrena`)
        self.cortado = False            # el usuario ha hablado encima de la respuesta
        self.t_corte = 0.0
        self.volumen = 0.0              # a qué volumen suele llegar la voz del usuario
        self.frases = queue.Queue()
        self.a_medias, self.t_medias = "", 0.0      # frase sin terminar y hasta cuándo se espera el resto
        self.eco = self.voz = self.trans = None
        if self.cfg["voz"]["activa"]:
            from concurrent.futures import ThreadPoolExecutor

            from .voz import CancelaEco, Escucha, Oido, Voz, volumen_micro
            if self.cfg["voz"]["micro_volumen"]:
                self.micro_antes = volumen_micro(self.cfg["voz"]["micro_volumen"])
            self.eco, v = CancelaEco(), self.cfg["voz"]
            self.sin_eco = v["cancelar_eco"] and self.eco.activa()
            if v["cancelar_eco"] and not self.sin_eco:
                print("Sin cancelación de eco: para cortarle mientras habla, di «hey Jarvis»", file=sys.stderr)
            with ThreadPoolExecutor(3) as ex:       # los tres modelos a la vez
                voz = ex.submit(Voz, v, CancelaEco.VOZ if self.sin_eco else None, self.pronuncia)
                trans = ex.submit(Escucha, v)
                oido = ex.submit(Oido, v, self, CancelaEco.MICRO if self.sin_eco else None)
                self.voz, self.trans, self.oido = voz.result(), trans.result(), oido.result()

    # ---- entrada ----
    falsa = False                   # en esta respuesta ya se ha callado una vez por un ruido
    interrumpir = True              # la voz puede cortarle y el micro sigue abierto tras responder
    cede = False                    # la confirmación lleva rato sin respuesta: lo que no sea sí o no se atiende normal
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
        if self.terminada:
            return self.abierta or bool(self.confirmacion)
        return self.abierta or self.ocupado or bool(self.confirmacion)

    def pon_interrumpir(self, v):
        self.interrumpir = v
        if not v and self.dudando:
            self.reanuda()
        self.ov.log("hace", "Interrupciones " + ("activadas" if v else "desactivadas: di «hey Jarvis» para llamarme"))
        if not self.ocupado:
            self.ov.estado("listo", "Puede interrumpirme" if v else "Modo charla: solo atiendo a «hey Jarvis»", ms=3000)
            if not v:
                self.abierta, self.a_medias = False, ""

    def abre(self, segundos=0):
        self.abierta = True
        self.vence = time.time() + max(segundos, self.cfg["voz"]["conversacion_s"])
        self.ov.estado("escuchando", "Te escucho…")

    def cierra(self):
        self.abierta, self.a_medias = False, ""
        self.afloja()
        self.ov.estado("listo", "Di «hey Jarvis» para volver a hablar", ms=2500)

    def termina(self):
        """Acaba la conversación: se calla y deja de escuchar hasta que lo llamen. Los encargos siguen."""
        self.terminada, self.t_cierre = self.ocupado, time.time()
        self.dudando = self.cortado = False
        if self.voz:
            self.voz.calla()
            self.ov("pausado", valor=False)
        self.cierra()

    def enmudece(self):
        """Botón «Callar»: no dice nada más de esta respuesta, que queda en el panel. Lo que esté haciendo sigue, y el micro también."""
        if not self.ocupado:
            return False
        self.mudo, self.dudando, self.cortado = True, False, False
        if self.voz:
            self.voz.calla()
            self.voz.sigue()            # si estaba en pausa, que no se quede esperando
        self.ov("pausado", valor=False)
        if not self.respondiendo:
            self.ov.estado("pensando", "Sigo con ello, en silencio")
        return True

    def despierta(self):
        if self.ocupado:                # se calla para escuchar; la tarea sigue
            self.cortado, self.dudando = True, False
            self.voz.calla()
        self.abre()
        self.voz.pitido()
        self.trans.despierta()
        self.precarga()

    def tic(self, hay_voz):
        """Lo llama el oído continuamente: cierra la conversación si nadie habla."""
        if self.dudando and not hay_voz and self.frases.empty() and not self.pensando_frase and time.time() > max(self.t_corte + 1.2, self.t_medias):
            self.cortado = False        # era un ruido: sigue donde iba y, en esta respuesta, ya solo para si entiende que se lo piden
            self.falsa = True
            self.reanuda()
        if self.ocupado or hay_voz or not self.frases.empty() or not self.cola.empty():
            return
        if self.abierta and self.tareas and self.tareas.en_pantalla():
            self.vence = time.time() + self.cfg["voz"]["conversacion_s"]       # para poder decirle «para»
        if self.a_medias:
            if time.time() > self.t_medias:     # no ha seguido: se atiende lo que hay
                t, self.a_medias = self.a_medias, ""
                self.cola.put(t)
            return
        if self.abierta and time.time() > self.vence:
            self.cierra()

    def oye_voz(self, segundos, volumen, audio=None):
        """Alguien está hablando ahora mismo. Si Jarvis está dando su respuesta, se calla.
        Con voz clara, al momento; si podría ser su propio eco, antes escucha qué dice."""
        if segundos < 0.4 or not self.interrumpir or not self.voz.hablando or not self.sin_eco or self.cortado:
            return
        if self.fuerte(volumen) and not self.confirmacion and not self.falsa and not (self.quien and self.quien.huella is not None):
            self.callate()
        elif audio and volumen >= 0.25 * (self.volumen or VOLUMEN) and time.time() - self.t_mira > 0.6:
            self.t_mira = time.time()
            self.frases.put((audio(), None, 0))

    def callate(self):
        self.ov.log("hace", "Me callo")
        self.cortado, self.t_corte = True, time.time()
        self.dudando = True             # según lo que diga: pausa, orden nueva o nada
        self.voz.pausa()

    def fuerte(self, volumen):
        """¿Es sin duda el usuario? El cancelador nunca deja un eco tan alto."""
        return volumen >= 0.6 * (self.volumen or VOLUMEN)

    def creible(self, t):
        """Oído a medias mientras Jarvis hablaba: ¿es el usuario o su propio eco?"""
        if SOLO_CORTE.fullmatch(normaliza(t)):
            return True
        return (corte(t) is not None or len(t.split()) >= 3) and not suena_a(t, self.voz.texto)

    def oye(self, audio, desde):
        self.anterior, self.t_frase = self.t_frase, time.time()
        self.pensando_frase = True
        self.t_medias = max(self.t_medias, time.time() + 5)       # da tiempo a transcribir la continuación
        self.frases.put((audio, desde, self.anterior))

    def oye_dormido(self, audio):
        """Alguien ha hablado sin la palabra clave: se mira si empieza por «Jarvis» o «Claude»."""
        if self.frases.qsize() < 2:             # con la tele puesta no se acumula trabajo
            self.frases.put((audio, "nombre", 0))

    def llamado(self, audio):
        """No guarda ni muestra lo oído si no lo han llamado."""
        busca = getattr(self.trans, "nombre", self.trans)
        t = busca(audio[:40000])                # 2,5 s bastan para el nombre
        if sin_nombre(t) is None or self.atento() or self.pausado():
            return
        if self.voz.hablando and es_eco(t, self.voz.texto) or self.quien and not self.quien.es_el(audio):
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
        if len(resto.split()) >= 2 or corte(resto) is not None:
            self.cortado = ocupado              # ya está callado
            self.entiende(Dicho(resto, otra), time.time())

    def transcribe(self):
        while True:
            audio, desde, anterior = self.frases.get()
            try:
                from .voz import nivel
                if self.silenciado:
                    continue
                if desde == "nombre":
                    if not self.abierta:
                        self.llamado(audio)
                        continue
                    desde = time.time()         # ha seguido hablando mientras se despertaba
                v = nivel(audio)
                if desde is None:               # vistazo mientras Jarvis habla
                    if not self.voz.hablando or self.cortado:
                        continue
                    t = self.trans(audio)
                    if self.confirmacion:       # mientras pregunta solo vale pedirle que pare
                        if self.pide_parar(t):
                            self.niega(t)
                    elif self.creible(t) and (self.pide_parar(t) or not self.quien or self.quien.es_el(audio)):
                        self.callate()
                    continue
                dudosa = desde < self.fin_voz and not self.fuerte(v)
                t = self.trans(audio)
                if dudosa and v < 0.25 * (self.volumen or VOLUMEN) and self.t_corte < desde and not self.pide_parar(t):
                    continue
                if self.quien and self.quien.muestras is not None:
                    if desde > self.fin_voz and len(t.split()) > 1 or self.pide_parar(t):   # nunca su propio eco
                        self.sigue_aprendiendo(audio, t)
                    continue
                if self.quien and re.search(r"\w", t) and not self.pide_parar(t) and not self.quien.es_el(audio):
                    self.ov.log("oye", f"{t}  (no reconozco su voz)")
                    if self.dudando:
                        self.t_medias = 0.0     # no era para él: que siga hablando
                    continue
                if re.search(r"\w", t) and (not dudosa or self.creible(t)):
                    if desde > self.fin_voz:
                        self.volumen = 0.7 * self.volumen + 0.3 * v if self.volumen else v
                    self.entiende(t, desde, anterior)
                else:
                    self.t_medias = 0.0         # no era voz: no hace falta esperar más
            except Exception as e:
                print("transcripción:", repr(e), file=sys.stderr, flush=True)
            finally:
                if self.frases.empty():
                    self.pensando_frase = False

    def pide_parar(self, t):
        """«Para», «espera»...: se atiende siempre, lo diga quien lo diga, salvo que lo acabe de decir Jarvis."""
        n = normaliza(t)
        m = re.search(r"\b(para|parate|stop|basta|espera|callate|calla|cancela|detente)\b", n)
        return bool(m and SOLO_CORTE.fullmatch(n) and not re.search(rf"\b{m[1]}\b", normaliza(self.voz.texto)[-120:] if self.voz.hablando else ""))

    def niega(self, t):
        """Han dicho «para» en plena pregunta: es un no, y se calla."""
        c = self.confirmacion
        self.ov.log("oye", t)
        self.voz.calla()
        if c:
            c.put(False)

    def aprende_voz(self):
        from .quien import MODELO
        if not self.oido:
            return "La voz está desactivada."
        if not MODELO.exists():
            return "Me falta el modelo para reconocer voces. Vuelva a ejecutar el instalador."
        if self.silenciado:
            return "Tengo el micro silenciado."
        self.quien.empieza()
        self.abierta = True
        return "Hábleme con normalidad unos veinte segundos: cuénteme qué ha hecho hoy, por ejemplo. No interpretaré lo que diga."

    def sigue_aprendiendo(self, audio, t):
        if re.fullmatch(r"\W*(cancela|dejalo|para)\W*", normaliza(t)):
            self.quien.muestras = None
            return self.di("Lo dejamos. No he guardado nada.")
        falta = self.quien.añade(audio)
        self.abre()
        if falta:
            self.ov.estado("escuchando", f"Siga hablando… {falta:.0f} s más")
        else:
            self.cola.put(("aviso", types.SimpleNamespace(orden="aprender la voz del usuario"), "Listo. A partir de ahora solo le haré caso a usted; «para» lo atenderé de cualquiera."))

    def sigue_hablando(self):
        """¿Está hablando el usuario, o falta por entender algo que acaba de decir?"""
        return bool(self.oido and self.oido.seg.segundos or not self.frases.empty() or self.pensando_frase)

    def margen(self, t):
        """Segundos de silencio, desde que se cortó la frase, para darla por terminada."""
        v = self.cfg["voz"]
        if inacabada(t):
            return v["medias_s"]
        return v["pausa_larga_s"] - v["adelanta_s"] if len(t.split()) >= LARGA else 0

    def continua(self, t, cuando, desde):
        """¿Lo que empezó a decir en `desde` es la continuación de `t`, cortada en `cuando`?"""
        return desde - cuando < max(self.cfg["voz"]["silencio_s"], self.margen(t) + 1)

    def asienta(self, minimo=None):
        """Antes de actuar o contestar: espera a que el usuario haya terminado. Mientras, ya se va pensando.
        minimo: por defecto, la pausa completa de las órdenes instantáneas."""
        if not self.por_voz:
            return
        v = self.cfg["voz"]
        limite = self.por_voz + max(v["pausa_s"] - v["adelanta_s"] if minimo is None else minimo, self.margen(self.actual))
        tope, callado = time.time() + v["max_frase_s"], 0
        while callado < 2:              # dos veces seguidas: entre oír la frase y apuntarla hay un instante
            # En modo charla, lo que se oye mientras trabaja no es para él.
            callado = 0 if time.time() < limite or self.interrumpir and self.sigue_hablando() and time.time() < tope else callado + 1
            if self.cancel.wait(0.02 if callado < 2 else 0):
                raise Cancelado()

    def entiende(self, t, desde, anterior=0.0):
        """Decide qué hacer con una frase oída."""
        otra = getattr(t, "otra", "")
        if desde < self.t_cierre:
            return                      # lo dijo antes de cerrar la conversación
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
                return
            if corte(t) is not None and not es_si(t):
                self.niega(t)
                return
            if not self.cede or es_si(t) or es_no(t):
                return
        if self.ocupado and CALLA.fullmatch(palabras(t)):
            self.ov.log("oye", t)
            self.pon_pausa(True)        # se queda esperando a «sigue»
            return
        hablaba = self.dudando or self.cortado or self.voz.hablando
        if self.dudando:                # ha dicho otra cosa: la respuesta a medias se deja
            self.dudando = False
            self.voz.calla()
        if self.frena(t, hablaba):
            return
        if self.ocupado and not (self.respondiendo and self.cortado):
            limpio = re.sub(r"[^\w\s]", "", normaliza(t)).strip()
            if self.tareas and re.fullmatch(rapidas.CONTROL, limpio):
                self.ov.log("oye", t)           # va por las tareas de fondo, no por lo de ahora
                self.di(rapidas.intenta(t, self.h))
                return
            resto = None if no_suelto(t) else corte(t)
            if resto is not None:               # lo ha pedido: parar o corregir
                self.ov.log("oye", t)
                if self.respondiendo:           # ya estaba hecha: callarse y no tirar la cola
                    self.voz.calla()
                elif resto and normaliza(resto).startswith("no"):
                    self.corrige(resto)         # la corrección va antes que lo encolado
                    return
                else:
                    self.para()
                self.abre()
                if resto:
                    self.cola.put(resto)
                return
            # Un «no», «vale», «sigue», «gracias» o una palabra suelta no son un encargo.
            if no_suelto(t) or SOLO_CORTE.fullmatch(normaliza(t)) or ADIOS.fullmatch(normaliza(t)) \
                    or SIGUE.fullmatch(palabras(t)) or es_si(t) and len(palabras(t).split()) <= 2 \
                    or len(palabras(t).split()) < 2 and not rapidas.intenta(t, None):
                self.ov.log("oye", f"{t}  (sigo con lo mío; di «para» para cortarme)")
                return
            if self.actual and not self.respondiendo and not self.h.actuado and not self.voz.hablando and all(map(self.es_aviso, list(self.cola.queue))) \
                    and self.continua(self.actual, anterior, desde):
                junto = f"{self.actual.rstrip(' .…')} {t}"      # no había terminado de hablar: se junta
                if self.por_decidir is self.actual:
                    self.por_decidir = junto
                self.fusion = True
                self.corrige(None if inacabada(junto) else junto)
                if inacabada(junto):        # y aún no ha terminado
                    self.ov.log("oye", f"{junto}  (sigue, te espero)")
                    self.t_medias = time.time() + self.cfg["voz"]["medias_s"]
                    self.a_medias = junto
                return
            if self.junta_en_cola(t, desde):
                return
            if self.voz.pausada:
                self.voz.calla()                # en pausa bloquearía la cola
            self.ov.log("oye", f"{t}  (en cola)")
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
            junto = f"{self.a_medias.rstrip(' .…')} {t}"
            if self.por_decidir is self.a_medias:
                self.por_decidir = junto
            t, otra, self.a_medias = junto, "", ""
        if inacabada(t):
            self.ov.log("oye", f"{t}  (sigue, te espero)")
            self.abre()
            self.t_medias = time.time() + self.cfg["voz"]["medias_s"]
            self.a_medias = t
            return
        d = Dicho(t, otra)
        if self.por_decidir is t:
            self.por_decidir = d
        self.cola.put(self.de_voz(d))

    def de_voz(self, t):
        """Para la cola: la frase y cuándo se oyó, si vino de la voz."""
        return ("voz", self.t_frase, t) if self.t_frase else t

    @staticmethod
    def es_aviso(x):
        """Lo de la cola que dice Jarvis por su cuenta, no el usuario."""
        return isinstance(x, Aviso) or isinstance(x, tuple) and x[0] == "aviso"

    def junta_en_cola(self, t, desde):
        """Si es la continuación de lo último que ha dicho y espera turno, se le añade."""
        with self.cola.mutex:
            i, u = next(((i, x) for i, x in reversed(list(enumerate(self.cola.queue))) if not self.es_aviso(x)), (0, None))
            if not (isinstance(u, tuple) and u[0] == "voz" and self.continua(u[2], u[1], desde)):
                return False
            junto = f"{u[2].rstrip(' .…')} {t}"
            if self.por_decidir is u[2]:
                self.por_decidir = junto
            self.cola.queue[i] = ("voz", self.t_frase, junto)
        self.ov.log("oye", f"{junto}  (en cola)")
        return True

    def afloja(self):
        """El encargado que estaba quieto sigue, salvo que quede por atender la frase por la que se paró."""
        p = self.por_decidir
        if p is not None:
            with self.cola.mutex:
                if p is self.a_medias or any(x is p or isinstance(x, tuple) and x[-1] is p for x in self.cola.queue):
                    return
        self.por_decidir = None
        if self.tareas:
            self.tareas.suelta()

    def frena(self, t, hablaba):
        """Parar o corregir lo que hace un encargado en la pantalla. False si la frase no va de eso."""
        n, manos = normaliza(t), self.tareas.en_pantalla() if self.tareas else []
        if SOLO_CORTE.fullmatch(n):
            if not FRENO.search(n):
                return False            # «calla», «vale»: solo la voz
            if manos:
                self.ov.log("oye", t)
                self.tareas.para_pantalla()
                if self.ocupado and not self.respondiendo:
                    self.para()
                else:
                    self.voz.calla()
                self.abre()
                self.ov.log("hace", "Parado: " + ", ".join(x.titulo for x in manos))
                return True
            if not self.ocupado and not hablaba and self.tareas and self.tareas.activas():
                self.ov.log("oye", t)
                self.abre()
                self.di(rapidas.intenta("para la tarea", self.h))      # si hay varias, pregunta cuál
                return True
            return False
        if not manos or no_suelto(t) or corte(t) is None or re.fullmatch(rapidas.CONTROL, palabras(t)):
            return False
        # «No, en el otro campo», «para, mejor en Chrome»: se queda quieto y el coordinador decide a qué se refiere.
        self.ov.log("oye", t)
        if manos[0].privada:
            self.tareas.corrige(manos[0], str(t))       # no sale del PC: ni siquiera pasa por el coordinador
        else:
            self.por_decidir = t
            self.tareas.aguanta()
            self.corrige(t)
        self.abre()
        return True

    @property
    def fin_voz(self):
        return self.voz.fin if not self.voz.hablando else time.time()

    def precarga(self):
        self.claude.precalienta()
        self.mem.calienta()
        self.prepara_relevo()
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
        """Corta lo que esté pensando o diciendo el coordinador; los encargos se paran aparte. Se puede llamar desde cualquier hilo."""
        self.a_medias, self.dudando = "", False
        self.cancel.set()
        while not self.cola.empty():
            try:
                t = self.cola.get_nowait()
                if isinstance(t, tuple) and t[0] == "di":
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

    def corrige(self, orden):
        """Corta lo que esté pensando y pone esto delante, sin perder lo que esperaba turno."""
        espera = []
        while not self.cola.empty():
            espera.append(self.cola.get_nowait())
        self.para()
        self.abre()
        for x in [*([self.de_voz(orden)] if orden else []), *espera]:
            self.cola.put(x)

    # ---- salida ----
    def habla(self, trozo):
        """Claude escribe su respuesta: se va diciendo sin esperar al final."""
        if not self.voz or self.cancel.is_set() or (self.terminada or self.mudo) and not self.locucion:
            return
        if not self.locucion:
            self.asienta(0)
            from .voz import Locucion
            self.ov.estado(*(EN_PAUSA if self.voz.pausada else ("hablando", "Hablando")))
            self.locucion = Locucion(self.voz, self.pronuncia.aprende)
        self.locucion(trozo)
        visto = NOTA.sub("", self.locucion.todo)
        if not visto.startswith("[["):
            self.ov("vivo", tipo="dice", texto=visto)

    def di(self, texto):
        l, self.locucion = self.locucion, None
        tapada = False
        if l:
            # Callado mientras aún trabajaba: el resultado no se ha oído.
            tapada = getattr(self.voz, "callado", False)
            if self.cancel.is_set() or not texto:
                self.voz.calla()
            else:
                self.ov.log("dice", texto)
            l.termina()
            if texto and normaliza(texto)[-25:].strip() in normaliza(l.todo) and not tapada:
                return                          # ya está dicho
        if texto:
            self.ov.log("dice", texto)
            if self.voz and not self.cancel.is_set() and not self.terminada and not self.mudo:
                self.ov.estado(*(EN_PAUSA if self.voz.pausada else ("hablando", "Hablando")))
                self.voz.decir(texto)

    def confirmar(self, motivo, detalle, tarea=None):
        """Pregunta por voz y pantalla. Sin un sí claro, es que no. A un encargo que trabaja mientras el usuario
        está a otra cosa le insiste; si aun así no contesta, devuelve None."""
        cancel = tarea.cancel if tarea else self.cancel
        while not self.turno_pregunta.acquire(timeout=0.1):
            if cancel.is_set():
                raise Cancelado()
        try:
            # Una tarea de fondo espera a que Jarvis y el usuario acaben lo que estén haciendo.
            while tarea and (self.ocupado or not self.cola.empty() or self.sigue_hablando() or self.a_medias):
                if cancel.wait(0.2):
                    raise Cancelado()
            self.pon_pausa(False)           # la pregunta tiene que oírse
            c = self.confirmacion = queue.Queue()
            de = f"Es por la tarea «{tarea.titulo}». " if tarea else ""
            self.ov.log("hace", f"¿Permites esto? ({motivo})\n{detalle}")
            self.ov("pregunta", motivo=de + motivo, detalle=detalle)
            self.ov.estado("confirmar", "¿Lo hago?")
            if self.voz and not cancel.is_set():
                self.voz.decir(f"{de}{motivo.capitalize()}. " + (f"{detalle}. " if len(detalle) < 90 else "Míralo en pantalla. ") + "¿Lo hago?")
            r = None
            for vez in range(3 if tarea else 1):
                if vez:
                    self.cede = True
                    self.ov.log("hace", "Sin respuesta: vuelvo a preguntar")
                    self.notifica(f"{de}{motivo.capitalize()}. ¿Lo hago?")
                    if self.voz and not self.ocupado and not self.sigue_hablando():
                        self.voz.decir(f"{de}Sigo esperando su permiso: {motivo}. ¿Lo hago?")
                fin = time.time() + self.cfg["seguridad"]["espera_s"] * (vez + 1)
                while r is None and time.time() < fin:
                    if cancel.is_set():
                        raise Cancelado()
                    try:
                        r = c.get(timeout=0.1)
                    except queue.Empty:
                        pass
                if r is not None:
                    break
            if cancel.is_set():
                raise Cancelado()
            self.ov.log("hace", "Autorizado" if r else "No autorizado" if r is False else "Sin respuesta: no lo hago")
            return r if tarea else bool(r)
        finally:
            self.confirmacion, self.cede = None, False
            self.turno_pregunta.release()
            self.ov("pregunta")
            if tarea and not self.ocupado:
                self.ov.estado("escuchando" if self.abierta else "listo", "Te escucho" if self.abierta else "Listo", ms=1500)

    def boton(self, cual):
        """Clic del usuario en el panel. No valen los clics que da el propio Jarvis."""
        if time.time() - (self.pantalla or self.esc).t_clic > 1:
            self.atiende({"op": cual})

    # ---- encargados ----
    def avisa(self, tarea, texto):
        """Una tarea ha terminado: se cuenta en cuanto no moleste."""
        self.cola.put(("aviso", tarea, texto))

    def prepara_relevo(self):
        """Deja abierto el cerebro del próximo encargado de pantalla: así no espera a que arranque."""
        if self.claude and self.claude.lista():
            self.relevo = self.relevo or Claude(self.cfg["claude"], self.ov, threading.Event(), None, self.permisos)
            self.relevo.precalienta()

    def cerebro(self, t, ov):
        c = None
        if t.sitio == "pantalla":
            c, self.relevo = self.relevo, None
        c = c or Claude(self.cfg["claude"], ov, t.cancel, t.h, self.permisos, papel=t.sitio)
        c.ov, c.cancel, c.h = ov, t.cancel, t.h
        c.apunte = {"orden": t.orden, "titulo": t.titulo}
        return c

    def piensa_tarea(self, t, ov):
        """Resuelve un encargo, o lo continúa si trae correcciones."""
        local = t.local = Local(self.cfg["local"], t.h, self.mem, ov, t.cancel)
        orden = t.orden
        if t.correcciones:
            orden += "\n[Después el usuario ha dicho, por orden: " + " / ".join(f"«{c}»" for c in t.correcciones) \
                     + ". Lo último manda. Mira cómo está todo y sigue desde ahí.]"
        if t.empujon:
            orden += "\n" + t.empujon
        t.exige = False
        vista = self.pantalla_previa(t.orden, t.h) if t.sitio == "pantalla" and not t.correcciones and not t.empujon else ""
        if t.privada:
            return local.responder(orden, nota(t.hechos()) + vista)
        if not t.claude:
            t.claude = self.cerebro(t, ov)
        t.claude.apunte["correcciones"] = t.correcciones
        if t.claude.lista() or t.con_claude and t.claude.ejecutable():
            def pide(nueva):
                if t.empujon and not nueva:
                    return t.empujon
                if nueva or not t.correcciones:
                    return Claude.une(local.contexto(orden, charla=False)) + nota(t.hechos()) + vista
                return "[Corrección del usuario a la tarea que estás haciendo. Mira cómo está todo y sigue desde ahí, sin repetir lo ya hecho.]\n" + "\n".join(nuevas)
            nuevas, t.dadas = t.correcciones[t.dadas:], len(t.correcciones)
            opus = t.opus or bool(t.claude.ultima and t.claude.ultima["opus"])      # si iba por Opus, sigue Opus
            try:
                sesion, t.sesion = t.sesion, None
                if t.empujon:           # en la misma sesión, aunque ya sea larga: sabe lo que ha hecho
                    sesion = t.claude.ultima
                r = t.claude.principal(pide, opus=opus, sesion=sesion)
                t.exige = True
                return r
            except NoDisponible as e:
                ov.log("piensa", f"Claude no disponible ({e}). Sigo con la reserva.")
        if self.nube.lista():
            ctx = local.contexto(orden, charla=False)
            ctx[-1]["content"] += nota(t.hechos()) + vista
            try:
                return Nube(self.cfg["nube"], t.h, ov, t.cancel, self.nube).responder(ctx)
            except NoDisponible as e:
                ov.log("piensa", f"Nube no disponible ({e}). Sigo con el modelo local, más lento.")
        return local.responder(orden, nota(t.hechos()) + vista, charla=False)

    def aprende_receta(self, t):
        """Solo si la frase salió entera en este encargo y a la primera."""
        if self.recetas and t.sitio == "pantalla" and t.dicha and len(t.juntas) == 1 and not t.correcciones and not t.nuevas and not t.cancel.is_set():
            self.recetas.apunta(t.dicha, t.h.diario)

    def enseguida(self, orden, titulo, hace, dicho=""):
        """Algo sencillo en la pantalla, sin modelo, cuando toque. Devuelve qué decir.
        hace(herramientas): lo hace y devuelve qué ha salido mal, o lo que haya que contar."""
        antes = self.tareas.en_pantalla()
        t = self.tareas.lanza(orden, titulo, lambda t: hace(t.h) or "", sitio="pantalla", recogida=True, privada=self.en_privado)
        self.h.lanzadas.append(t)
        fin = time.time() + (0 if antes else 1.5)
        while time.time() < fin and not t.acabada.wait(0.02):
            if self.cancel.is_set():
                raise Cancelado()
        with t.lock:
            if t.acabada.is_set():
                return t.resultado or ("" if t.estado == "parada" else dicho)
            t.recogida = False          # tarda: si hay algo que contar, avisará
        return f"En cuanto termine con «{antes[0].titulo}», señor." if antes and not antes[0].privada else "Enseguida, señor." if antes else dicho

    def sigue_receta(self, texto, pasos):
        def hace(h):
            bien, _ = self.recetas.sigue(pasos, h)
            if bien:
                return "Hecho, señor."
            if h.cancel.is_set():
                raise Cancelado()
            self.recetas.olvida(texto)      # algo ha cambiado: se piensa de nuevo, sabiendo lo ya hecho
            return self.tareas.resuelve(h.tarea, h.ov)
        return self.enseguida(texto, texto[:45], hace)

    def pon_musica(self, que):
        def hace(t):
            r = t.h.usar("musica", {"accion": "pon", "consulta": que}, directa=True)[0]
            if r.startswith("Error"):
                raise RuntimeError(r[7:])
            return ""                           # suena: no hace falta decir nada
        self.tareas.lanza(f"Pon música: {que}", f"Música: {que}", hace, privada=self.en_privado)
        return f"Pongo {que}."

    def energia(self, que):
        """Apaga, reinicia o suspende el PC porque lo ha mandado el usuario: sin preguntar, pero con tiempo de decir «para»."""
        self.di({"poweroff": "Apago el equipo, señor.", "reboot": "Reinicio el equipo, señor.", "suspend": "Suspendo el equipo, señor."}[que])
        if self.cancel.wait(3):
            raise Cancelado()
        r = subprocess.run(["systemctl", que], capture_output=True, text=True, timeout=20)
        if r.returncode:
            self.ov.log("error", r.stderr.strip()[:200])
            return "El sistema no me ha dejado. Mire el panel."
        return ""

    def mira(self):
        """Enseña una foto de la pantalla virtual."""
        import subprocess
        v = self.virtual
        if not v.env:
            return "Ahora mismo no estoy usando mi pantalla."
        from .virtual import EscritorioVirtual
        e = EscritorioVirtual(self.cfg["pantalla"], threading.Event(), v.env)
        ruta = DATOS / "virtual/ahora.png"
        e.captura([0, 0, 10 ** 5, 10 ** 5])[0].save(ruta)
        e.d.close()
        try:
            subprocess.Popen(["xdg-open", str(ruta)], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            return f"La foto está en {ruta}"
        return "Esto es lo que tengo delante."

    # ---- cerebro ----
    def procesa(self, texto):
        otra = getattr(texto, "otra", "")
        self.ov.log("oye", texto + (f"  (o: {otra})" if otra else ""))
        de_claude = False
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
            if not texto:
                return "Dime qué hago en local."
            self.asienta(0)
            self.en_privado = True
            try:
                r = rapidas.intenta(texto, self.h)
            finally:
                self.en_privado = False
            if r is not None:
                return r
            self.h.lanzadas.append(self.tareas.lanza(texto, "Encargo privado", sitio="pantalla", privada=True, dicha=texto))
            return ""
        if SIGUE.fullmatch(p) and self.tareas and not self.tareas.en_pantalla() and (t := self.tareas.a_medias()):
            self.h.lanzadas.append(self.tareas.retoma(t))
            return "Sigo con ello, señor."
        c = self.cfg["claude"]
        m = c["activo"] and re.search(c["frase"], normaliza(texto))
        if m:
            # normaliza() conserva la longitud para texto NFC, así que el corte vale en el original
            tarea = (texto[:m.start()] + " " + texto[m.end():]).strip(" ,.:;¿?¡!") or "Ayúdame con lo que hay en pantalla."
            if self.claude.lista():
                r = self.piensa(tarea)
                de_claude = self.claude.lista() and not self.claude.fue_opus
            else:                       # no es el cerebro principal: se le encarga directamente a él
                self.asienta(0)
                self.h.lanzadas.append(self.tareas.lanza(tarea, tarea[:45], sitio="pantalla", con_claude=True, opus=self.dificil(texto), dicha=tarea))
                r = "Se lo paso a Claude."
        else:
            if rapidas.intenta(texto, None):        # ¿lo sería? Sin hacerla todavía
                self.asienta()
            r = rapidas.intenta(texto, self.h)
            if r is None and otra:
                r = rapidas.intenta(otra, self.h)
            if r is None and self.tareas and DE_FONDO.search(texto):
                t = DE_FONDO.sub(" ", texto).strip(" ,.")
                if len(t.split()) > 1:
                    self.asienta(0)
                    self.tareas.lanza(t[0].upper() + t[1:], re.sub(r"\s*\b(?:de|en|desde)?\s*https?://(?:www\.)?([^/\s:]+)\S*", r" de \1", t).capitalize(), dicha=t)
                    r = "Me pongo con ello. Le aviso al terminar."
            if r is None and self.recetas and (pasos := self.recetas.busca(texto)):
                self.asienta()
                self.ov.estado("actuando", "Esto ya me lo sé")
                r = self.sigue_receta(texto, pasos)
            if r is None:
                r = self.piensa(texto)
                de_claude = self.claude.lista() and not self.claude.fue_opus
        if r and self.pronuncia:
            r = self.pronuncia.aprende(r)
        if r:
            self.mem.turno(texto, sin_animo(r))
            if de_claude:
                self.claude.visto = self.mem.ultimo()
        return r

    def dificil(self, texto):
        """¿Ha pedido el usuario el modelo más capaz?"""
        c = self.cfg["claude"]
        return bool(c["modelo_dificil"] and re.search(c["frase_dificil"], texto, re.I))

    def para_claude(self, texto, nueva):
        """Una sesión nueva recibe el contexto entero; una abierta, solo lo que no ha visto."""
        if nueva:
            return self.encargos() + Claude.une(self.local.contexto(texto))
        otros = "\n".join(f"{'Usuario' if r == 'usuario' else 'Jarvis'}: {t[:400]}" for _, r, t in self.mem.desde(self.claude.visto)[-8:])
        return self.encargos() + (f"[Mientras tanto:\n{otros}]\n\n" if otros else "") + self.local.contexto(texto, charla=False)[-1]["content"]

    def encargos(self):
        """Qué está haciendo cada encargado, para contarlo o corregirlo."""
        f = self.tareas.fichas() if self.tareas else ""
        return f"[Encargos ahora mismo:\n{f or 'ninguno'}]\n\n"

    def pantalla_previa(self, texto, h):
        """Si la orden va de lo que hay en pantalla, se envía ya leída."""
        if not DE_PANTALLA.search(normaliza(texto)):
            return ""
        try:
            return "\n\n[Ya he hecho ver_pantalla:\n" + h.usar("ver_pantalla", {})[0][:5000] + "]"
        except Cancelado:
            raise
        except Exception:
            return ""

    def piensa(self, texto, hechos=()):
        hechos = list(hechos)
        if self.claude.lista():
            try:
                return self.claude.principal(lambda nueva: self.para_claude(texto, nueva) + nota(hechos), opus=self.dificil(texto), texto=texto)
            except NoDisponible as e:
                hechos += e.hechos
                self.ov.log("piensa", f"Claude no disponible ({e}). Sigo con la reserva.")
        if not self.nube.lista():
            return self.local.responder(texto, nota(hechos) + "\n\n" + self.encargos())
        try:
            ctx = self.local.contexto(texto)
            ctx[-1]["content"] = self.encargos() + ctx[-1]["content"] + nota(hechos)
            return self.nube.responder(ctx)
        except NoDisponible as e:
            self.ov.log("piensa", f"Nube no disponible ({e}). Sigo con el modelo local, más lento.")
            return self.local.responder(texto, nota(hechos + e.hechos) + "\n\n" + self.encargos())

    def vigila_avisos(self):
        arranque = time.time()
        while True:
            try:
                self.mira_avisos(arranque)
            except Exception as e:
                print("avisos:", repr(e), file=sys.stderr, flush=True)
            time.sleep(1)

    def mira_avisos(self, arranque):
        hablando = self.oido and self.oido.seg.segundos
        if self.ocupado or hablando or self.a_medias or time.time() < self.pausa or not self.cola.empty() or not self.frases.empty():
            return                      # no interrumpe: lo dice en cuanto haya un hueco
        a = self.mem.aviso_pendiente(arranque)
        if a:
            self.cola.put(Aviso(*a))
        elif t := self.tareas and self.tareas.por_recordar():
            preguntas = re.findall(r"[^.?!]*\?", sin_animo(t.resultado))
            que = t.resultado if len(t.resultado) <= 250 or not preguntas else preguntas[-1].strip()
            texto = f"Señor, «{t.titulo}» sigue a medias, a la espera de su respuesta. {que}"
            self.notifica(texto)
            self.cola.put(("aviso", t, texto, True))

    @staticmethod
    def notifica(texto):
        try:
            subprocess.run(["notify-send", "-u", "critical", "-a", "Jarvis", "Jarvis", sin_animo(texto)], timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass                        # sin notificaciones queda la voz y el panel

    def da_aviso(self, a):
        t = a.frase()
        self.notifica(a.texto or "Ha terminado el temporizador")
        self.mem.guardar(t, "turno", "jarvis")      # para entender «recuérdamelo en diez minutos»
        try:
            self.di(t)
        finally:
            self.mem.aviso_dado(a.id)
        if self.oido and self.interrumpir and not self.silenciado and not self.terminada:
            self.abierta = True         # puede contestar sin decir el nombre
        return ""

    def trabaja(self):
        while True:
            t = self.cola.get()
            try:
                self.hace(t)
            except Exception as e:          # este hilo no puede morir: Jarvis se quedaría sordo sin avisar
                print("orden:", repr(e), file=sys.stderr, flush=True)
                self.cortado = self.ocupado = False

    def hace(self, t):
        """Una cosa de la cola: una orden, un recordatorio o el resultado de un encargo."""
        self.ocupado = True
        self.cancel.clear()
        self.pon_pausa(False)
        self.falsa = self.respondiendo = self.terminada = self.mudo = False
        self.h.actuado = self.fusion = False
        self.h.lanzadas = []
        self.por_voz = 0.0
        if isinstance(t, tuple) and t[0] == "voz":
            self.por_voz, t = t[1], t[2]
        if isinstance(t, tuple) and t[0] == "aviso":
            self.cuenta(*t[1:])
            return
        respuesta = None
        if isinstance(t, tuple) and t[0] == "di":
            respuesta, t = t[1:]
        r = ""
        try:
            self.actual = "" if isinstance(t, Aviso) else t
            r = self.da_aviso(t) if isinstance(t, Aviso) else self.procesa(t)
            if r and not self.locucion:
                self.asienta(0)
            self.respondiendo = True
            self.di(r)
            self.ov.estado("listo", "Listo")
        except Cancelado:
            r = "Parado."
            for x in self.h.lanzadas:       # lo que acababa de encargar tampoco sigue
                self.tareas.para(x)
            self.di("")
            if self.fusion:
                return
            if isinstance(t, str) and not PRIVADO.match(t):        # para entender «no, en el otro campo»
                pasos = "; ".join(x[:80] for x in self.claude.pasos[-6:])
                self.mem.turno(t, "[El usuario me ha interrumpido antes de terminar" + (f". Últimos pasos hechos: {pasos}" if pasos else "") + "]")
            self.ov.log("hace", r)
            self.ov.estado("listo", r, ms=2500)
        except ConnectionRefusedError:
            r = "No he podido: el modelo local no responde. Compruebe que Ollama está en marcha."
            self.di_fallo(r)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.ov.log("error", f"Ha fallado algo: {e}"[:300])
            r = f"Señor, ha fallado algo y no he podido terminar: {str(e)[:150]}"
            self.di_fallo(r)
        finally:
            if self.abierta and not self.interrumpir and not self.cancel.is_set() and not sin_animo(r or "").rstrip().endswith("?"):
                self.abierta = False        # modo charla: lo siguiente que oiga no es para él
            if self.abierta:
                self.abre()                 # empieza a contar el silencio
            self.actual = ""
            self.afloja()                   # ya ha decidido: lo que no haya cambiado, sigue
            self.cortado = self.ocupado = False
            self.claude.precalienta()
            if respuesta:
                respuesta.put(sin_animo(r))

    def di_fallo(self, texto):
        """Que un fallo nunca acabe en silencio, ni pare el hilo que atiende las órdenes."""
        try:
            self.di(texto)
        except Exception as e:
            print("voz:", repr(e), file=sys.stderr, flush=True)
            self.notifica(texto)
        self.ov.estado("listo", "Error")

    def vigencia(self, tarea, visto, vueltas):
        """¿Vale aún lo que se iba a decir de un encargo? "" sí; "sobra", "mirar" (hay que comprobarlo) o "vieja" (no se puede)."""
        if not isinstance(tarea, Tarea) or not tarea.vista:
            return ""
        if tarea.retomada or tarea.fin == "descartado":
            return "sobra"
        if tarea.estado == "parada" or time.time() - (visto or tarea.vista) < FRESCO:
            return ""
        return "vieja" if tarea.privada or vueltas >= 2 or not self.claude.lista() else "mirar"

    def repasa(self, tarea, texto, repetido, vueltas):
        """Comprueba un aviso que ha esperado y lo devuelve a la cola puesto al día, o lo descarta. Va aparte: mientras, se le puede hablar."""
        visto = time.time()
        try:
            que, nuevo = self.tareas.revisa(tarea, texto)
            visto = time.time()
            if que == "nada":
                return self.sobra(tarea, texto, repetido)
            if que == "cambia":
                self.ov.log("hace", "Ha cambiado: actualizo lo que iba a decir")
                texto, repetido, tarea.resultado = nuevo, False, nuevo
                if tarea.fin == "pregunta" and not sin_animo(nuevo).rstrip().endswith("?"):
                    tarea.fin = "hecho"
        except (Exception, Cancelado) as e:
            print("repaso:", repr(e), file=sys.stderr, flush=True)
            visto, vueltas = 0.0, 9             # no se ha podido: lo dice, avisando de cuándo es
        self.cola.put(("aviso", tarea, texto, repetido, visto, vueltas + 1))

    def sobra(self, tarea, texto, repetido):
        """Lo que iba a decir ya no hace falta. Queda en el panel, y el coordinador lo sabe por si se le pregunta."""
        tarea.recuerda = []
        if tarea.fin == "pregunta":
            tarea.fin = "hecho"
        self.ov.log("hace", f"Ya no hace falta decirlo: {sin_animo(texto)[:200]}")
        if not repetido and not tarea.privada:
            self.mem.turno(f"[encargo] {tarea.orden}", "[No se ha dicho en voz alta porque ya no hacía falta] " + sin_animo(texto))

    def cuenta(self, tarea, texto, repetido=False, visto=0.0, vueltas=0):
        self.respondiendo = True
        try:
            # Que acabe de hablar, también si solo ha hecho una pausa.
            while self.oido and (self.sigue_hablando() or self.a_medias and time.time() < self.t_medias):
                if self.cancel.wait(0.05):
                    break
            if self.oido and any(isinstance(x, tuple) and x[0] == "voz" for x in list(self.cola.queue)):
                self.cola.put(("aviso", tarea, texto, repetido, visto, vueltas))        # primero, lo que acaba de decir
                return
            que = self.vigencia(tarea, visto, vueltas)
            if que in ("sobra", "mirar"):
                if que == "sobra":
                    self.sobra(tarea, texto, repetido)
                else:
                    threading.Thread(target=self.repasa, args=(tarea, texto, repetido, vueltas), daemon=True).start()
                texto = ""
                return
            hace = int(time.time() - (visto or tarea.vista)) // 60 if que == "vieja" else 0
            if hace and not repetido:
                texto = f"Esto es de hace {hace} minuto{'s' * (hace > 1)} y puede haber cambiado. {texto}"
            if not repetido and not getattr(tarea, "privada", False):
                self.mem.turno(f"[encargo] {tarea.orden}", sin_animo(texto) or "Hecho.")
            self.di(texto)
            if texto and not repetido and self.cortado and self.voz.fin - self.voz.desde < 1.5:
                self.cola.put(("aviso", tarea, texto, True))        # no ha llegado a oírse
            if not repetido and getattr(tarea, "fin", None) == "pregunta" and getattr(tarea, "recuerda", None) is None:
                tarea.recuerda = [time.time() + s for s in RECUERDA]
        except Exception as e:
            print("aviso:", repr(e), file=sys.stderr, flush=True)
        finally:
            if self.oido and not self.silenciado and not self.terminada and sin_animo(texto or "").rstrip().endswith("?"):
                self.abierta = True             # pregunta algo: puede contestar sin decir el nombre
            if self.abierta:
                self.abre(ESPERA_RESPUESTA if texto and getattr(tarea, "fin", None) == "pregunta" else 0)
            else:
                self.ov.estado("listo", "Listo")
            self.cortado = self.ocupado = False

    def mantiene(self):
        """Cada minuto: cierra lo que lleve rato sin usarse."""
        while True:
            time.sleep(60)
            try:
                self.nav.descansa()
                if self.trans and not self.abierta and not self.ocupado:
                    self.trans.descansa()
                if self.virtual.env and not self.nav.ctx and not self.virtual.duenyo.locked() and not self.tareas.activas() \
                        and time.time() - self.nav.usado > 600:
                    self.virtual.cierra()
            except Exception as e:
                print("mantenimiento:", repr(e), file=sys.stderr, flush=True)

    def despide(self, texto):
        """Lo último que dice antes de apagarse. Con límite: si se apaga el PC no puede retrasarlo."""
        self.ov.log("dice", texto)
        self.notifica(texto)
        if self.voz:
            h = threading.Thread(target=self.voz.decir, args=(texto,), daemon=True)
            h.start()
            h.join(12)

    def apaga(self):
        from .voz import volumen_micro
        medias = [t.titulo for t in self.tareas.activas() if not t.privada]
        self.tareas.apagando = True     # no las para el usuario: al volver se le recuerdan
        self.para()
        self.tareas.para_todas()
        if medias:
            self.despide("Señor, me apago y dejo a medias " + ", ".join(f"«{x}»" for x in medias) + ".")
        for c in [self.claude, self.relevo, *(t.claude for t in self.tareas.lista)]:
            if c:
                c.cierra()
        for f in (lambda: self.nav.ctx and self.nav.corre(self.nav.cierra(), limite=4), self.virtual.cierra, lambda: self.eco and self.eco.quita(),
                  lambda: self.micro_antes and volumen_micro(self.micro_antes)):
            try:
                f()
            except Exception:
                pass
        SOCKET.unlink(missing_ok=True)
        os._exit(0)

    # ---- control ----
    def atiende(self, m):
        op = m.get("op")
        if op == "di":
            if self.voz and self.voz.pausada:
                self.voz.calla()        # en pausa bloquearía la cola; la tarea sigue
            q = queue.Queue()
            self.cola.put(("di", q, m["texto"]))
            return {"texto": q.get()}
        if op == "escucha":
            return {"texto": self.escucha()}
        if op == "para":
            self.para()
            self.tareas.para_todas()
            if self.oido:
                self.cierra()
            return {"texto": "Parado"}
        if op == "calla":           # pausa solo la voz: la tarea sigue
            if not (self.voz and self.ocupado):
                return {"texto": "No estoy diciendo nada"}
            self.pon_pausa(True)
            return {"texto": "En pausa"}
        if op == "enmudece":        # botón «Callar» del panel
            return {"texto": "Me callo" if self.enmudece() else "No estoy diciendo nada"}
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
        if op == "termina":         # botón «Cerrar» del panel
            self.termina()
            return {"texto": "Conversación cerrada"}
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
            return {"texto": self.como_esta()}
        if op == "olvida":
            return {"texto": "Olvidado" if self.mem.olvidar(int(m["texto"]), "recuerdo") else "No existe"}
        if op == "quita_aviso":
            return {"texto": "Quitado" if self.mem.quita_aviso(int(m["texto"])) else "No existe"}
        if op == "mira":
            return {"texto": self.mira()}
        if op == "navegador":
            return {"texto": self.nav.presta(m.get("texto") or "https://accounts.google.com", dict(os.environ))}
        if op == "herramientas":
            papel = m.get("papel", "coordinador")
            h = Herramientas(self.cfg, None, None, None, None, None, self, papel != "coordinador", papel)
            return {"herramientas": [{"name": k, "description": d, "inputSchema": p} for k, (d, p, _) in h.lista("claude").items()]}
        if op == "usar":
            h = self.permisos.get(m.get("token"))
            if not h:
                return {"error": "sin permiso"}
            try:
                t, img = h.usar(m["nombre"], m.get("args"), claude=True)
                return {"texto": t, "imagen": img}
            except Cancelado:
                return {"error": "El usuario ha parado la tarea."}
        return {"error": f"orden desconocida: {op}"}

    def como_esta(self):
        """Para `jarvis estado`: lo que explica por qué contesta o no contesta."""
        l = ["esperando una confirmación" if self.confirmacion else "ocupado" if self.ocupado else "en espera"]
        if self.silenciado:
            l.append("micro silenciado (jarvis silencio no)")
        elif not self.oido:
            l.append("sin voz: solo órdenes escritas")
        elif not self.interrumpir:
            l.append("modo charla: solo atiende a «hey Jarvis»")
        elif self.abierta:
            l.append("conversación abierta: no hace falta decir su nombre")
        l.append("piensa con " + ("Claude" if self.claude.lista() else "la nube" if self.nube.lista() else "el modelo local"))
        return "\n".join(l + [f"· {t.resumen()}" for t in self.tareas.activas()])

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

        for f in (DATOS / "claude").glob("mcp-*.json"):       # restos de un cierre brusco
            f.unlink(missing_ok=True)
        SOCKET.unlink(missing_ok=True)
        viejo = os.umask(0o177)
        srv = Servidor(str(SOCKET), Manejador)
        os.umask(viejo)
        threading.Thread(target=self.trabaja, daemon=True).start()
        threading.Thread(target=self.mantiene, daemon=True).start()
        threading.Thread(target=self.vigila_avisos, daemon=True).start()
        self.precarga()
        if self.oido:
            threading.Thread(target=self.transcribe, daemon=True).start()
            self.oido.arranca()
        signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=self.apaga).start())
        self.ov.estado("listo", "Jarvis en marcha" + (" · micro silenciado" if self.silenciado else " · di «hey Jarvis»" if self.oido else ""), ms=4000)
        print("Jarvis en marcha", file=sys.stderr, flush=True)
        srv.serve_forever()
