"""Demonio: une oído, cerebro, manos y pantalla."""
import difflib
import json
import os
import queue
import re
import signal
import socketserver
import sys
import threading
import time
import types

from . import rapidas
from .avisos import Avisos
from .claude import Claude
from .config import DATOS, SOCKET, Cancelado, cargar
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
from .tareas import Tareas
from .virtual import Virtual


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



def suena_a(t, dicho):
    """Como es_eco, pero por sonido: el eco llega deformado («si quieres, te miro» -> «siquiera está mirado»)."""
    x, y = ("".join(re.findall(r"\w+", normaliza(k))) for k in (t, dicho))
    y = y[-400:]
    return es_eco(t, dicho) or any(difflib.SequenceMatcher(None, x, y[i:i + len(x) + 4], False).ratio() >= 0.52 for i in range(max(1, len(y) - len(x) // 2)))


VOLUMEN = 0.02      # voz normal cerca del micro, hasta conocer la del usuario
PRIVADO = re.compile(r"\s*(?:(?:oye |hey )?jarvis[\s,.]*)?(?:en local|modo local|en privado)\b[\s,:.]*", re.I)


DE_FONDO = re.compile(r"[\s,]*\b(?:en segundo plano|de fondo|sin molestarme|mientras (?:yo )?(?:sigo|trabajo|hago|miro|veo|leo)\b.*)[\s,.]*", re.I)
DE_PANTALLA = re.compile(r"\b(pulsa\w*|clic|click|dale a|escrib\w+|rellena\w*|selecciona\w*|marca\w*|elige|baja|desplaza\w*|en (la|mi) pantalla|en pantalla|esta (ventana|pagina|web)"
                         r"|este (campo|boton|formulario|texto|error)|lo que (hay|pone|veo)|que pone)\b")
CONTINUA = re.compile(r"\W*(y|e|tambien|ademas|luego|despues|pero)\b")


class Nucleo:
    actual, actuable, fusion, t_frase, t_mira = "", None, False, 0.0, 0.0
    previa = ""
    pensando_frase = False          # hay una frase oída que aún no se ha entendido
    tareas = locucion = oido = quien = pronuncia = recetas = None
    por_voz = 0.0                   # cuándo se oyó la orden en curso; 0 = no vino de la voz
    turno_pregunta = threading.Lock()       # una confirmación cada vez

    def __init__(self):
        self.cfg = cargar()
        self.cancel = threading.Event()
        self.cola = queue.Queue()
        self.ocupado = False
        self.confirmacion = None        # cola de la confirmación pendiente
        self.ov = Overlay(self.cfg["pantalla"]["panel"], self.boton)
        self.esc = Escritorio(self.cfg["pantalla"], self.ov, self.cancel)
        self.mem = Memoria(DATOS / "memoria.db", self.cfg["local"])
        os.chmod(DATOS / "memoria.db", 0o600)
        self.h = Herramientas(self.cfg, self.esc, self.ov, self.mem, self.confirmar, self.cancel, self)
        self.virtual = Virtual()
        self.nav = Navegador(self.cfg["fondo"], self.virtual)
        self.tareas = Tareas(self)
        self.avisos = Avisos(self.mem, self.avisa)
        self.recetas = Recetas(self.mem)
        self.quien = Quien(self.cfg["voz"]["solo_mi_voz"])
        self.pronuncia = Pronuncia(self.cfg["pronunciacion"])
        self.local = Local(self.cfg["local"], self.h, self.mem, self.ov, self.cancel)
        self.nube = Nube(self.cfg["nube"], self.h, self.ov, self.cancel)
        self.permisos = {}              # token de cada Claude trabajando -> sus herramientas
        self.claude = Claude(self.cfg["claude"], self.ov, self.cancel, self.h, self.permisos, habla=self.habla)
        self.abierta = False            # conversación en curso: no hace falta la palabra clave
        self.vence = 0.0
        self.cortado = False            # el usuario ha hablado encima de la respuesta
        self.t_corte = 0.0
        self.volumen = 0.0              # a qué volumen suele llegar la voz del usuario
        self.frases = queue.Queue()
        self.a_medias, self.t_medias = "", 0.0      # frase sin terminar y hasta cuándo se espera el resto
        self.eco = self.voz = self.trans = None
        if self.cfg["voz"]["activa"]:
            from concurrent.futures import ThreadPoolExecutor

            from .voz import CancelaEco, Escucha, Oido, Voz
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
    def atento(self):
        return self.abierta or self.ocupado or bool(self.confirmacion)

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
        self.trans.despierta()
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

    def oye_voz(self, segundos, volumen, audio=None):
        """Alguien está hablando ahora mismo. Si Jarvis está dando su respuesta, se calla.
        Con voz clara, al momento; si podría ser su propio eco, antes escucha qué dice."""
        if segundos < 0.4 or not self.voz.hablando or not self.sin_eco or self.cortado:
            return
        if self.fuerte(volumen) and not self.confirmacion and not (self.quien and self.quien.huella is not None):
            self.callate()
        elif audio and volumen >= 0.25 * (self.volumen or VOLUMEN) and time.time() - self.t_mira > 0.6:
            self.t_mira = time.time()
            self.frases.put((audio(), None, 0))

    def callate(self):
        self.ov.log("hace", "Me callo")
        self.cortado, self.t_corte = True, time.time()
        self.voz.calla()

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

    def transcribe(self):
        while True:
            audio, desde, anterior = self.frases.get()
            try:
                from .voz import nivel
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
                    continue
                if re.search(r"\w", t) and (not dudosa or self.creible(t)):
                    if desde > self.fin_voz:
                        self.volumen = 0.7 * self.volumen + 0.3 * v if self.volumen else v
                    self.entiende(t, desde, anterior)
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

    def asienta(self):
        """Las órdenes instantáneas esperan a la pausa completa, por si el usuario sigue hablando."""
        if not self.por_voz:
            return
        limite = self.por_voz + self.cfg["voz"]["pausa_s"] - self.cfg["voz"]["adelanta_s"]
        while time.time() < limite or self.oido and self.oido.seg.segundos or not self.frases.empty() or self.pensando_frase:
            if self.cancel.wait(0.02):
                raise Cancelado()

    def entiende(self, t, desde, anterior=0.0):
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
                self.niega(t)
            return
        if self.ocupado and not self.cortado:
            if self.tareas and re.fullmatch(rapidas.CONTROL, re.sub(r"[^\w\s]", "", normaliza(t)).strip()):
                self.ov.log("oye", t)           # va por las tareas de fondo, no por lo de ahora
                self.di(rapidas.intenta(t, self.h))
                return
            resto = corte(t)
            if resto is None and self.actual and not self.h.actuado and not self.voz.hablando \
                    and desde - anterior < self.cfg["voz"]["silencio_s"]:
                junto = f"{self.actual.rstrip(' .…')} {t}"      # no había terminado de hablar: se junta
                self.fusion = True
                self.para()
                self.abre()
                self.cola.put(junto)
                return
            if resto is None and CONTINUA.match(normaliza(t)):
                self.ov.log("oye", f"{t}  (enseguida)")
                self.cola.put(t)                # «...y busca gatos»: a continuación
                return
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
        self.cola.put(("voz", self.t_frase, t) if self.t_frase else t)

    @property
    def fin_voz(self):
        return self.voz.fin if not self.voz.hablando else time.time()

    def precarga(self):
        self.claude.precalienta()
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
                if isinstance(t, tuple) and t[0] not in ("voz", "aviso"):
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
    def habla(self, trozo):
        """Claude escribe su respuesta: se va diciendo sin esperar al final."""
        if not self.voz or self.cancel.is_set():
            return
        if not self.locucion:
            from .voz import Locucion
            self.ov.estado("hablando", "Hablando")
            self.locucion = Locucion(self.voz, self.pronuncia.aprende)
        self.locucion(trozo)
        visto = NOTA.sub("", self.locucion.todo)
        if not visto.startswith("[["):
            self.ov("vivo", tipo="dice", texto=visto)

    def di(self, texto):
        l, self.locucion = self.locucion, None
        if l:
            if self.cancel.is_set() or not texto:
                self.voz.calla()
            else:
                self.ov.log("dice", texto)
            l.termina()
            if texto and normaliza(texto)[-25:].strip() in normaliza(l.todo):
                return                          # ya está dicho
        if texto:
            self.ov.log("dice", texto)
            if self.voz and not self.cancel.is_set():
                self.ov.estado("hablando", "Hablando")
                self.voz.decir(texto)

    def confirmar(self, motivo, detalle, tarea=None):
        """Pregunta por voz y pantalla. Sin un sí claro, es que no."""
        cancel = tarea.cancel if tarea else self.cancel
        while not self.turno_pregunta.acquire(timeout=0.1):
            if cancel.is_set():
                raise Cancelado()
        try:
            # Una tarea de fondo espera a que Jarvis y el usuario acaben lo que estén haciendo.
            while tarea and (self.ocupado or not self.cola.empty() or self.oido and self.oido.seg.segundos):
                if cancel.wait(0.2):
                    raise Cancelado()
            c = self.confirmacion = queue.Queue()
            de = f"Es por la tarea «{tarea.titulo}». " if tarea else ""
            self.ov.log("hace", f"¿Permites esto? ({motivo})\n{detalle}")
            self.ov("pregunta", motivo=de + motivo, detalle=detalle)
            self.ov.estado("confirmar", "¿Lo hago?")
            if self.voz and not cancel.is_set():
                self.voz.decir(f"{de}{motivo.capitalize()}. " + (f"{detalle}. " if len(detalle) < 90 else "Míralo en pantalla. ") + "¿Lo hago?")
            fin, r = time.time() + self.cfg["seguridad"]["espera_s"], False
            while time.time() < fin:
                if cancel.is_set():
                    raise Cancelado()
                try:
                    r = c.get(timeout=0.1)
                    break
                except queue.Empty:
                    pass
            if cancel.is_set():
                raise Cancelado()
            self.ov.log("hace", "Autorizado" if r else "No autorizado")
            return r
        finally:
            self.confirmacion = None
            self.turno_pregunta.release()
            self.ov("pregunta")
            if tarea and not self.ocupado:
                self.ov.estado("escuchando" if self.abierta else "listo", "Te escucho" if self.abierta else "Listo", ms=1500)

    def boton(self, cual):
        """Clic del usuario en «Sí» o «No». No valen los clics que da el propio Jarvis."""
        c = self.confirmacion
        if c and time.time() - self.esc.t_clic > 1:
            c.put(cual == "si")

    # ---- segundo plano ----
    def avisa(self, tarea, texto):
        """Una tarea ha terminado: se cuenta en cuanto no moleste."""
        self.cola.put(("aviso", tarea, texto))

    def piensa_fondo(self, t, ov):
        ctx = self.local.contexto(t.orden, charla=False)
        hechos = []
        t.claude = Claude(self.cfg["claude"], ov, t.cancel, t.h, self.permisos, fondo=True)
        if t.claude.lista():
            try:
                return t.claude.principal(ctx, opus=self.dificil(t.orden))
            except NoDisponible as e:
                hechos = e.hechos
                ov.log("piensa", f"Claude no disponible ({e}). Sigo con la reserva.")
        if self.nube.lista():
            try:
                ctx[-1]["content"] += nota(hechos)
                return Nube(self.cfg["nube"], t.h, ov, t.cancel).responder(ctx)
            except NoDisponible as e:
                hechos += e.hechos
        t.local = Local(self.cfg["local"], t.h, self.mem, ov, t.cancel)
        return t.local.responder(t.orden, nota(hechos), charla=False)

    def pon_musica(self, que):
        def hace(t):
            r = t.h.usar("musica", {"accion": "pon", "consulta": que})[0]
            if r.startswith("Error"):
                raise RuntimeError(r[7:])
            return ""                           # suena: no hace falta decir nada
        self.tareas.lanza(f"Pon música: {que}", f"Música: {que}", hace)
        return f"Pongo {que}."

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
        self.ov.log("oye", texto)
        de_claude, hechos = False, []
        m = PRIVADO.match(texto)
        if m:       # ni sale del PC ni se guarda: el historial sí viaja a la nube
            texto = texto[m.end():].strip()
            return (rapidas.intenta(texto, self.h) or self.local.responder(texto)) if texto else "Dime qué hago en local."
        c = self.cfg["claude"]
        m = c["activo"] and re.search(c["frase"], normaliza(texto))
        if m:
            # normaliza() conserva la longitud para texto NFC, así que el corte vale en el original
            tarea = (texto[:m.start()] + " " + texto[m.end():]).strip(" ,.:;¿?¡!") or "Ayúdame con lo que hay en pantalla."
            r = self.claude.responder(lambda nueva: self.para_claude(tarea, nueva), opus=self.dificil(texto))
            de_claude = not self.claude.fue_opus
        else:
            if rapidas.intenta(texto, None):        # ¿lo sería? Sin hacerla todavía
                self.asienta()
            r = rapidas.intenta(texto, self.h)
            if r is None and self.tareas and DE_FONDO.search(texto):
                t = DE_FONDO.sub(" ", texto).strip(" ,.")
                if len(t.split()) > 1:
                    self.tareas.lanza(t[0].upper() + t[1:], re.sub(r"\s*\b(?:de|en|desde)?\s*https?://(?:www\.)?([^/\s:]+)\S*", r" de \1", t).capitalize())
                    r = "Me pongo con ello. Le aviso al terminar."
            if r is None and self.recetas and (pasos := self.recetas.busca(texto)):
                self.asienta()
                self.ov.estado("actuando", "Esto ya me lo sé")
                bien, hechos = self.recetas.sigue(pasos, self.h)
                if bien:
                    r = "Hecho, señor."
                else:
                    self.recetas.olvida(texto)      # algo ha cambiado: se piensa de nuevo
            if r is None:
                self.h.diario = []
                r = self.piensa(texto, hechos)
                de_claude = self.claude.lista() and not self.claude.fue_opus
                if r and self.recetas and not self.cancel.is_set():
                    self.recetas.apunta(texto, self.h.diario)
        if r and self.pronuncia:
            r = self.pronuncia.aprende(r)
        if r:
            self.mem.turno(texto, r)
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
            return Claude.une(self.local.contexto(texto)) + self.pantalla_previa(texto)
        otros = "\n".join(f"{'Usuario' if r == 'usuario' else 'Jarvis'}: {t[:400]}" for _, r, t in self.mem.desde(self.claude.visto)[-8:])
        return (f"[Mientras tanto:\n{otros}]\n\n" if otros else "") + self.local.contexto(texto, charla=False)[-1]["content"] + self.pantalla_previa(texto)

    def pantalla_previa(self, texto):
        """Si la orden va de lo que hay en pantalla, se envía ya leída."""
        if not self.tareas or self.previa == texto or not DE_PANTALLA.search(normaliza(texto)):
            return ""
        self.previa = texto
        try:
            return "\n\n[Ya he hecho ver_pantalla:\n" + self.h.usar("ver_pantalla", {})[0][:5000] + "]"
        except Cancelado:
            raise
        except Exception:
            return ""

    def piensa(self, texto, hechos=()):
        hechos, self.previa = list(hechos), ""
        if self.claude.lista():
            try:
                return self.claude.principal(lambda nueva: self.para_claude(texto, nueva) + nota(hechos), opus=self.dificil(texto))
            except NoDisponible as e:
                hechos += e.hechos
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
            self.h.actuado = self.fusion = False
            self.h.lanzadas = []
            self.por_voz = 0.0
            if isinstance(t, tuple) and t[0] == "voz":
                self.por_voz, t = t[1], t[2]
            if isinstance(t, tuple) and t[0] == "aviso":
                self.cuenta(*t[1:])
                continue
            respuesta = None
            if isinstance(t, tuple):
                t, respuesta = t
            r = ""
            try:
                self.actual = t
                r = self.procesa(t)
                self.di(r)
                self.ov.estado("listo", "Listo")
            except Cancelado:
                r = "Parado."
                for x in self.h.lanzadas:       # lo que acababa de encargar tampoco sigue
                    self.tareas.para(x)
                self.di("")
                if self.fusion:
                    continue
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
                self.actual = ""
                self.cortado = self.ocupado = False
                self.claude.precalienta()
                if respuesta:
                    respuesta.put(r)

    def cuenta(self, tarea, texto, repetido=False):
        try:
            while self.oido and (self.oido.seg.segundos or self.pensando_frase):       # que acabe de hablar
                if self.cancel.wait(0.05):
                    break
            if not repetido:
                self.mem.turno(f"[tarea en segundo plano] {tarea.orden}", texto or "Hecho.")
            self.di(texto)
            if texto and not repetido and self.cortado and self.voz.fin - self.voz.desde < 1.5:
                self.cola.put(("aviso", tarea, texto, True))        # no ha llegado a oírse
        except Exception as e:
            print("aviso:", repr(e), file=sys.stderr, flush=True)
        finally:
            if self.abierta:
                self.abre()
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

    def apaga(self):
        self.para()
        self.tareas.para_todas()
        self.claude.cierra()
        for f in (lambda: self.nav.ctx and self.nav.corre(self.nav.cierra(), limite=4), self.virtual.cierra, lambda: self.eco and self.eco.quita()):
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
            q = queue.Queue()
            self.cola.put((m["texto"], q))
            return {"texto": q.get()}
        if op == "escucha":
            return {"texto": self.escucha()}
        if op == "para":
            self.para()
            self.tareas.para_todas()
            if self.oido:
                self.cierra()
            return {"texto": "Parado"}
        if op in ("si", "no"):
            c = self.confirmacion
            if c:
                c.put(op == "si")
            return {"texto": "Recibido" if c else "No hay nada que confirmar"}
        if op == "estado":
            return {"texto": "\n".join(["ocupado" if self.ocupado else "en espera"] + [f"· {t.resumen()}" for t in self.tareas.activas()])}
        if op == "mira":
            return {"texto": self.mira()}
        if op == "navegador":
            return {"texto": self.nav.presta(m.get("texto") or "https://accounts.google.com", dict(os.environ))}
        if op == "herramientas":
            h = Herramientas(self.cfg, None, None, None, None, None, self, bool(m.get("fondo")))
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
        self.avisos.arranca()
        self.precarga()
        if self.oido:
            threading.Thread(target=self.transcribe, daemon=True).start()
            self.oido.arranca()
        signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=self.apaga).start())
        self.ov.estado("listo", "Jarvis en marcha" + (" · di «hey Jarvis»" if self.oido else ""), ms=4000)
        print("Jarvis en marcha", file=sys.stderr, flush=True)
        srv.serve_forever()
