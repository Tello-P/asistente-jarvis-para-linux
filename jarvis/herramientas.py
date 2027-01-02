"""Herramientas que usan el modelo local y Claude. Todas pasan por la política
de confirmación y se ven en pantalla."""
import base64
import difflib
import io
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

from . import papelera, politica
from .config import Cancelado

APPS = [Path.home() / ".local/share/applications", Path("/usr/local/share/applications"),
        Path("/usr/share/applications"), Path("/var/lib/flatpak/exports/share/applications"),
        Path.home() / ".local/share/flatpak/exports/share/applications"]
CHROMIUM = re.compile(r"chrom|brave|vivaldi|msedge|microsoft-edge|opera", re.I)
BIN = Path(__file__).parent / "bin"
# Hace que las apps abiertas por Jarvis expongan sus botones y textos.
ENV_APPS = {"GNOME_ACCESSIBILITY": "1", "QT_LINUX_ACCESSIBILITY_ALWAYS_ON": "1", "ACCESSIBILITY_ENABLED": "1"}


def _p(**props):
    req = [k for k, v in props.items() if not v.pop("opcional", False)]
    return {"type": "object", "properties": props, "required": req}


def _s(d, **k):
    return {"type": "string", "description": d, **k}


def _n(d, **k):
    return {"type": "integer", "description": d, **k}


DIAS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


def fecha(ts):
    return "la próxima vez que se encienda" if ts is None else time.strftime(f"{DIAS[time.localtime(ts).tm_wday]} %d/%m/%Y a las %H:%M", time.localtime(ts))


def cuando_es(s):
    """Hora de un aviso en segundos, o None si es para el próximo encendido."""
    s = s.strip().lower()
    if s == "encender":
        return None
    if re.fullmatch(r"\+(\s*\d+\s*(s|seg|segundos?|m|min|minutos?|h|horas?|d|d[ií]as?))+", s):      # «+10m», «+1h30m», «+2 horas»
        return time.time() + sum(int(n) * {"s": 1, "h": 3600, "d": 86400}.get(u, 60) for n, u in re.findall(r"(\d+)\s*([a-z])", s))
    try:
        return time.mktime(time.strptime(s.replace("t", " ")[:16], "%Y-%m-%d %H:%M"))
    except ValueError:
        raise ValueError(f"«cuando» debe ser AAAA-MM-DD HH:MM, +10m, +2h o encender; ahora es {fecha(time.time())}") from None


MOTIVO = _s("qué haces y por qué, en pocas palabras")
BOTON = _s("botón", enum=["izquierdo", "derecho", "medio"], opcional=True)


def _esquemas():
    """nombre -> (descripción, parámetros, solo_claude)"""
    m = lambda **k: _p(motivo=dict(MOTIVO), **{a: dict(b) for a, b in k.items()})
    return {
        "ver_pantalla": ("Lee la ventana activa: lista numerada de botones, campos y textos. Úsala antes de clic y para comprobar el resultado.", m(), False),
        "captura": ("Imagen del monitor activo. Úsala si ver_pantalla no basta. Sus coordenadas valen para clic_en y arrastrar.", m(), True),
        "clic": ("Clic en un elemento de la última ver_pantalla.", m(id=_n("número del elemento"), boton=BOTON, doble={"type": "boolean", "opcional": True}), False),
        "clic_en": ("Clic en coordenadas de la última captura.", m(x=_n("x"), y=_n("y"), etiqueta=_s("texto o función de lo que pulsas"), boton=BOTON, doble={"type": "boolean", "opcional": True}), True),
        "arrastrar": ("Arrastra entre dos puntos de la última captura.", m(x1=_n("x"), y1=_n("y"), x2=_n("x"), y2=_n("y")), True),
        "escribir": ("Escribe texto. Con id, en ese campo de ver_pantalla y sustituyendo lo que haya; sin id, donde esté el foco.", m(texto=_s("texto"), id=_n("número del campo", opcional=True)), False),
        "pasos": ("Varias acciones seguidas sobre la última ver_pantalla: mucho más rápido que de una en una. Se detiene si algo falla.", m(lista={"type": "array", "description": "en orden", "items": {"type": "object", "properties": {"accion": {"type": "string", "enum": ["clic", "escribir", "tecla"]}, "id": {"type": "integer"}, "texto": {"type": "string"}, "combo": {"type": "string"}}, "required": ["accion"]}}), False),
        "tecla": ("Pulsa una tecla o combinación: Return, Escape, Tab, ctrl+l, ctrl+s.", m(combo=_s("combinación")), False),
        "scroll": ("Desplaza la ventana.", m(direccion=_s("dirección", enum=["arriba", "abajo", "izquierda", "derecha"]), cantidad=_n("pasos, normal 5", opcional=True)), False),
        "abrir": ("Abre una aplicación por su nombre o una URL http(s).", m(nombre=_s("aplicación o URL")), False),
        "ventanas": ("Lista las ventanas abiertas y su escritorio.", m(), False),
        "i3": ("Orden de i3: 'workspace 2', '[class=\"firefox\"] focus', 'fullscreen toggle'.", m(orden=_s("orden")), False),
        "comando": ("Ejecuta un comando de bash y devuelve su salida. Lo mejor para archivos, sistema e información.", m(cmd=_s("comando")), False),
        "recordar": ("Guarda un dato duradero del usuario para siempre. No avisa: para eso está avisar. Nombra a quién, qué web o qué carpeta se refiere. Con sustituye, reemplaza un recuerdo que ya no es cierto.", m(texto=_s("dato, como frase completa"), sustituye=_n("número del recuerdo viejo, de buscar_memoria", opcional=True)), False),
        "olvidar": ("Borra un recuerdo guardado.", m(consulta=_s("sobre qué es el recuerdo")), False),
        "avisar": ("Programa un recordatorio: Jarvis lo dirá en voz alta a esa hora, o al encenderse si estaba apagado.",
                   m(texto=_s("qué recordarle, en infinitivo y de usted: «llamar a su madre»"),
                     cuando=_s("«AAAA-MM-DD HH:MM», «+10m», «+2h» o «encender» (la próxima vez que se encienda Jarvis)"),
                     repetir=_s("si se repite", enum=["diario", "laborables", "semanal"], opcional=True)), False),
        "avisos": ("Lista los recordatorios programados, con su número.", m(), False),
        "quitar_aviso": ("Cancela un recordatorio programado. Para cambiarlo, quítalo y crea otro.", m(id=_n("número en avisos")), False),
        "esperar": ("Espera a que cambie la pantalla y se quede quieta (cargas, animaciones, resultados). Vuelve en cuanto ocurre y trae la imagen: no hace falta captura después.",
                    m(maximo=_n("segundos como mucho; por defecto 15", opcional=True), texto=_s("si sabes qué va a aparecer: no vuelve hasta verlo", opcional=True)), False),
        "web_abrir": ("Abre una página en el navegador propio de Jarvis, invisible para el usuario. Devuelve texto y elementos numerados.", m(url=_s("dirección http(s)")), False),
        "web_leer": ("Vuelve a leer la página; con buscar, solo los elementos que lo contengan.", m(buscar=_s("filtro", opcional=True)), False),
        "web_clic": ("Clic en un elemento de la página.", m(id=_n("número")), False),
        "web_escribir": ("Escribe en un campo de la página, o elige en un desplegable.", m(id=_n("número"), texto=_s("texto"), intro={"type": "boolean", "description": "pulsar Intro después", "opcional": True}), False),
        "web_rellenar": ("Rellena varios campos de la página y, si quieres, pulsa un botón al final.", m(campos={"type": "array", "items": {"type": "object", "properties": {"id": {"type": "integer"}, "texto": {"type": "string"}}, "required": ["id", "texto"]}}, pulsar=_n("número del botón final", opcional=True)), False),
        "web_descargar": ("Descarga archivos con la sesión de la página: una url, o todos los enlaces que contengan el filtro.", m(url=_s("dirección de un archivo", opcional=True), filtro=_s("p. ej. .pdf", opcional=True), carpeta=_s("subcarpeta dentro de Descargas", opcional=True)), False),
        "musica": ("Música en YouTube Music, sin molestar.", m(accion=_s("qué hacer", enum=["pon", "pausa", "sigue", "siguiente", "anterior", "cierra"]), consulta=_s("canción, artista o lista; solo con pon", opcional=True)), False),
        "en_pantalla": ("Encarga a otro Jarvis algo que se hace o se mira en la pantalla del usuario, con sus programas y ventanas, su ratón y su teclado. Van de una en una: si hay otra en marcha, espera turno. No sabe nada de esta charla: dale todos los datos.", m(tarea=_s("encargo completo"), titulo=_s("3-5 palabras")), False),
        "segundo_plano": ("Encarga a otro Jarvis algo que no necesita verse: trabaja en su propia pantalla y navegador, a la vez que lo demás y sin molestar al usuario. No sabe nada de esta charla: dale todos los datos.", m(tarea=_s("encargo completo"), titulo=_s("3-5 palabras")), False),
        "corregir_tarea": ("Cambia, corrige o completa un encargo, o contesta a lo que preguntó. Si está en marcha, lo corta y sigue desde donde iba con lo nuevo; si ya acabó o se paró, lo retoma.", m(id=_n("número del encargo"), texto=_s("qué cambia, con todos los datos")), False),
        "parar_tarea": ("Para un encargo.", m(id=_n("número del encargo; 0 = todos")), False),
        "progreso": ("Informa de cómo va la tarea.", m(texto=_s("qué estás haciendo"), hecho=_n("cuántos llevas", opcional=True), total=_n("de cuántos", opcional=True)), False),
        "pasar_a_opus": ("Pasa la tarea a un modelo más capaz. Solo si de verdad hace falta.", m(), False),
        "buscar_memoria": ("Busca en recuerdos y conversaciones pasadas.", m(consulta=_s("qué buscar")), False),
    }


ESQUEMAS = _esquemas()
# Quien habla con el usuario solo encarga y recuerda; las manos las tienen los encargados.
ENCARGAR = {"en_pantalla", "segundo_plano", "corregir_tarea", "parar_tarea"}
DEL_COORDINADOR = ENCARGAR | {"recordar", "olvidar", "avisar", "avisos", "quitar_aviso", "buscar_memoria", "pasar_a_opus"}
SOLO_CLAUDE = {"pasar_a_opus"}
REVISAN = {"ver_pantalla", "captura", "ventanas", "comando", "web_abrir", "web_leer", "buscar_memoria"}      # quien repasa un aviso solo mira
SIN_EFECTO = {"ver_pantalla", "captura", "ventanas", "buscar_memoria", "web_leer", "progreso", "pasar_a_opus", "esperar", "avisos"}
PANTALLA = {"ver_pantalla", "pasos", "captura", "clic", "clic_en", "arrastrar", "escribir", "tecla", "scroll", "abrir", "ventanas", "i3", "esperar"}
CON_VISTA = {"clic", "escribir", "pasos", "abrir"}      # devuelven también cómo queda la ventana
MIRAN = {"ver_pantalla", "captura", "ventanas", "esperar", "comando", "web_abrir", "web_leer", "web_clic", "web_descargar"}     # enseñan cómo está todo
VISUALES = {"pasos", "clic", "clic_en", "arrastrar", "escribir", "tecla", "scroll", "abrir", "i3"}


# Comandos que abren o mueven ventanas: desde el segundo plano, solo en la pantalla virtual.
TOCA_VENTANAS = re.compile(r"\b(xdotool|ydotool|xte|wmctrl|xdg-open|gtk-launch|gio (open|launch)|i3-msg|i3)\b")
SIN_PANTALLA = re.compile(r"(open|connect to|the) display|no display|DISPLAY (environment )?variable|could not connect to display|platform plugin|Gtk couldn't be initialized", re.I)
SOLO_ESPERA = re.compile(r"\s*sleep\s+(\d+(?:\.\d+)?)([sm]?)\s*;?\s*$")
MINIMO = 10             # bloques de 8x8 que tienen que cambiar para que cuente


class Salida:
    """Lee la salida de un comando según llega. Guarda el principio y el final: un comando desbocado no puede llenar la memoria."""
    PRINCIPIO, FINAL = 16000, 8000

    def __init__(self, tubo):
        self.tubo, self.a, self.b = tubo, b"", b""
        self.hilo = threading.Thread(target=self._lee, daemon=True)
        self.hilo.start()

    def _lee(self):
        with self.tubo:
            while x := self.tubo.read1(65536):
                falta = self.PRINCIPIO - len(self.a)
                if falta > 0:
                    self.a, x = self.a + x[:falta], x[falta:]
                if x:
                    self.b = (self.b + x)[-self.FINAL:]

    def texto(self):
        return (self.a + self.b).decode(errors="replace")


class Herramientas:
    def __init__(self, cfg, esc, ov, mem, confirmar, cancel, nucleo=None, tarea=None, papel=None):
        """papel: "coordinador" (habla y encarga), "pantalla" (la del usuario), "fondo" (la virtual) o "revisa" (solo mira).
        tarea: el encargo que las usa; de él sale el papel si no se dice."""
        self.n, self.tarea = nucleo, tarea
        self.papel = papel or (getattr(tarea, "sitio", "fondo") if tarea else "pantalla")
        self.vuelta = 0                 # cambia al corregir: lo pedido antes ya no vale
        self.pag = None                 # pestaña del navegador de Jarvis
        self.env = None                 # entorno de la pantalla virtual
        self.lanzadas = []              # tareas de fondo que ha encargado esta orden
        self.diario = []                # lo hecho en esta orden, para aprender recetas
        self.actuado = False            # ¿ha hecho ya algo en esta orden?
        self.sin_comprobar = False      # lo último que ha hecho no lo ha mirado nadie
        self.cfg, self.esc, self.ov, self.mem = cfg, esc, ov, mem
        self.confirmar, self.cancel = confirmar, cancel
        self.lock = threading.Lock()
        self.els, self.ventana_els = [], None
        self.tocado = None              # [tipo, nombre] del último elemento usado
        self.cap = None                 # (ox, oy, escala) de la última captura
        self.visto = None               # cómo estaba la pantalla la última vez que la miró el modelo
        self.inquieto = None            # zona pequeña que cambia sola (un reloj, una cuenta atrás)
        self.ve = False                 # ¿quien pregunta puede ver imágenes?
        self.proc = None

    def lista(self, claude=False):
        if self.papel == "revisa":
            return {k: v for k, v in ESQUEMAS.items() if k in REVISAN}
        fuera = set(ESQUEMAS) - DEL_COORDINADOR if self.papel == "coordinador" else set(ENCARGAR)
        if not self.tarea:
            fuera = fuera | {"progreso"}
        if not self.n:
            fuera = fuera | {k for k in ESQUEMAS if k.startswith("web_")} | {"musica"}
        if claude != "claude":
            fuera = fuera | SOLO_CLAUDE
        return {k: v for k, v in ESQUEMAS.items() if (claude or not v[2]) and k not in fuera}

    def aguanta(self):
        """Quieto mientras el usuario dice qué quiere cambiar; sale si le paran."""
        while self.tarea and getattr(self.tarea, "quieta", None) and self.tarea.quieta.is_set():
            if self.cancel.wait(0.05):
                raise Cancelado()

    def nueva_vuelta(self):
        """Espera a que acabe la acción a medias e invalida las que estuvieran pedidas."""
        with self.lock:
            self.vuelta += 1

    def hechos(self):
        """Lo que ya ha cambiado algo, para no repetirlo."""
        return [f"{k} {json.dumps(a, ensure_ascii=False)[:200]}" for k, a in self.diario if k not in SIN_EFECTO][-25:]

    def usar(self, nombre, args, claude=False, nube=False, directa=False):
        """Ejecuta y devuelve (texto, imagen_base64 | None). Los fallos vuelven como texto.
        directa: la pide el propio programa, no un modelo."""
        if not directa and nombre not in self.lista("claude" if claude else nube):
            return f"Error: no existe la herramienta {nombre}", None
        if self.papel == "revisa" and nombre == "comando" and (m := politica.riesgo_comando(str((args or {}).get("cmd", "")))):
            return f"Error: aquí solo se puede mirar, con comandos sencillos de lectura; ese {m}", None
        if self.papel == "coordinador" and nombre not in SIN_EFECTO and not directa and self.n:
            self.n.asienta(0)           # que no encargue media frase
        vuelta = self.vuelta
        with self.lock:
            self.aguanta()
            if self.cancel.is_set() or vuelta != self.vuelta:
                raise Cancelado()
            args = dict(args or {})
            motivo = str(args.pop("motivo", "") or "")
            if motivo:
                self.ov.log("piensa", motivo)
            self.ov.estado("claude" if claude else "actuando", "Trabajando")
            if nombre not in SIN_EFECTO:
                self.actuado = True
                if not SOLO_ESPERA.match(str(args.get("cmd", ""))):
                    self.inquieto = None
            self.ve = claude or nube
            try:
                if self.papel == "fondo" and (nombre in PANTALLA or nombre == "comando" and TOCA_VENTANAS.search(str(args.get("cmd", "")))):
                    self._usa_virtual()
                r = getattr(self, "_" + nombre)(**args)
            except Cancelado:
                raise
            except TypeError as e:
                r = f"Error: argumentos incorrectos ({e})"
            except Exception as e:
                r = f"Error: {e}"
            if nombre in VISUALES:
                time.sleep(0.12)
            if isinstance(r, str) and not r.startswith("Error") and r != self.NO and nombre != "pasos":
                self._anota(nombre, args)
            if nombre in CON_VISTA and (claude or nube) and isinstance(r, str) and r != self.NO:
                v = self._vista()
                r += v
            else:
                v = ""
            self._comprobado(nombre, r, v)
            if isinstance(r, str) and r.startswith("Error"):
                self.ov.log("error", r[:200])
            return r if isinstance(r, tuple) else (r, None)

    def _comprobado(self, nombre, r, vista):
        """Apunta si, tras lo último que ha tocado, se ha visto cómo queda."""
        t = r if isinstance(r, str) else ""
        if t.startswith("Error") or t == self.NO:
            return
        if nombre in MIRAN:
            self.sin_comprobar = False
        elif nombre in VISUALES:
            self.sin_comprobar = not vista and not t.startswith("Abierto")
        elif nombre in ("web_escribir", "web_rellenar"):
            self.sin_comprobar = not t.startswith("Página")

    def _riesgo(self, que, *a, **k):
        """Motivo para preguntar según el nivel de `confirmar`, o None."""
        nivel = "minimo" if self.cfg["seguridad"]["confirmar"] == "minimo" else "riesgo"
        return getattr(politica, f"{nivel}_{que}")(*a, **k)

    def _permiso(self, motivo, detalle, que="", valor=""):
        """True si se puede seguir. que, valor: la acción, para no preguntar por lo que el usuario acaba de mandar él mismo."""
        if motivo and self.cfg["seguridad"]["confirmar"] != "siempre" and self._mandado(que, valor):
            self.ov.log("hace", f"Lo ha pedido usted: {detalle}"[:200])
            return True
        if not motivo and self.cfg["seguridad"]["confirmar"] == "siempre":
            motivo = "modo confirmar siempre"
        if not motivo:
            return True
        r = self.confirmar(motivo, detalle)
        self.NO = self.CALLADO if r is None else type(self).NO
        return bool(r)

    def _mandado(self, que, valor):
        t = self.tarea
        if not t or getattr(t, "correcciones", None) or getattr(t, "nuevas", None):       # ha cambiado de idea por el camino: se pregunta
            return False
        return politica.directa(getattr(t, "dicha", ""), que, valor)

    def _anota(self, nombre, args):
        a = {k: v for k, v in args.items() if k != "id"}
        if "id" in args and nombre in ("clic", "escribir") and self.tocado:
            a["elemento"] = self.tocado
        self.diario.append((nombre, a))

    def _vista(self):
        """La ventana tras actuar, si se puede leer al instante: ahorra una pregunta al modelo."""
        try:
            v = self.esc.activa()
            els = self.esc._accesible(v) if v else []
        except Exception:
            return ""
        if len(els) < 3:
            return ""
        self.els, self.ventana_els = els[:80], v["id"]
        self.visto = self._foto()
        return "\nAhora se ve (números nuevos):\n" + self._listado(v)

    # ---- pantalla virtual ----
    def _usa_virtual(self):
        """La primera vez que una tarea toca la pantalla, se queda con la virtual hasta acabar."""
        if self.env:
            return
        from .virtual import EscritorioVirtual
        v = self.n.virtual
        while not v.duenyo.acquire(timeout=0.2):
            if self.cancel.is_set():
                raise Cancelado()
        try:
            self.env = v.entorno()
            self.esc = EscritorioVirtual(self.cfg["pantalla"], self.cancel, self.env)
        except Exception:
            self.env = None
            v.duenyo.release()
            raise

    def suelta(self):
        """Fin de la tarea: cierra su pestaña y deja libre la pantalla virtual."""
        if self.pag:
            try:
                self.n.nav.corre(self.pag.close(), limite=5)
            except Exception:
                pass
            self.pag = None
        if self.env:
            self.env = None
            if self.esc.acc:
                self.esc.acc.kill()
            self.n.virtual.duenyo.release()

    NO = "El usuario NO lo ha autorizado. No lo intentes de otra forma; pregúntale."
    CALLADO = ("El usuario no ha contestado a la pregunta, así que NO está autorizado. No lo intentes de otra forma. "
               "Haz lo demás que no dependa de esto y termina con [[pregunta]], diciendo qué falta y pidiéndole permiso.")

    # ---- ver ----
    def _ver_pantalla(self):
        self.ov.log("hace", "Leo la ventana activa")
        v, self.els = self.esc.elementos()
        self.els = self.els[:80]
        self.ventana_els = v and v["id"]
        self.visto = self._foto()
        return self._listado(v)

    def _listado(self, v):
        cab = f"Ventana: «{v['titulo'][:80]}» ({v['clase'].split(' ')[-1]})" if v else "Sin ventana activa"
        lineas = []
        for i, e in enumerate(self.els, 1):
            lineas.append(f"{i} {e['tipo']} «{e['nombre'][:80]}»" + (f" = «{e['valor'][:60]}»" if e["valor"] else "")
                          + (" [foco]" if e["foco"] else ""))
        return cab + "\n" + ("\n".join(lineas) or "(nada legible)")

    def _captura(self):
        self.ov.log("hace", "Hago una captura")
        return self._imagen()

    def _imagen(self):
        img, (ox, oy) = self.esc.captura(self.esc.monitor())
        f = max(1, img.width / 1280)
        self.cap = (ox, oy, f)
        img = img.resize((round(img.width / f), round(img.height / f)))
        b = io.BytesIO()
        img.save(b, "JPEG", quality=82)
        self.visto = self._foto()
        return f"Captura de {img.width}x{img.height}", base64.b64encode(b.getvalue()).decode()

    # ---- esperar ----
    def _foto(self):
        """La pantalla en miniatura (un valor por bloque de 8x8), para saber si cambia. None si no se puede."""
        try:
            x, y, w, h = self.esc.monitor()
            img = self.esc._toma(x, y, w, h).convert("L").reduce(8)
            return np.asarray(img, np.int16)
        except Exception:
            return None

    def _tapa(self, forma):
        """Bloques que no cuentan: el panel de Jarvis y el cursor con su halo."""
        fuera = np.zeros(forma, bool)
        if self.env:
            return fuera                        # en la pantalla virtual no hay panel
        esquina, (alto, ancho) = self.cfg["pantalla"]["panel"], forma
        f = slice(0, 45) if "arriba" in esquina else slice(max(0, alto - 45), alto)
        fuera[f, slice(0, 52) if "izquierda" in esquina else slice(max(0, ancho - 52), ancho)] = True
        (x, y, *_), (cx, cy) = self.esc.monitor(), self.esc.raton()
        i, j = int(cy - y) // 8, int(cx - x) // 8
        fuera[max(0, i - 5):max(0, i + 6), max(0, j - 5):max(0, j + 6)] = True
        return fuera

    def _esperar(self, maximo=15, texto=""):
        maximo = min(60.0, max(0.5, float(maximo)))
        self.ov.log("hace", f"Espero a que salga «{texto[:60]}»" if texto else "Espero a que cambie la pantalla")
        t0 = time.time()
        base, antes = self.visto, self._foto()
        if antes is None:                       # sin forma de mirar: espera normal
            if self.cancel.wait(maximo):
                raise Cancelado()
            return f"Han pasado {maximo:.0f} s"
        if base is None or base.shape != antes.shape:
            base = antes
        fuera, quieta, cambia, movido = self._tapa(antes.shape), 0, None, None
        busca = politica.normaliza(texto).strip()
        if busca and self._se_lee(busca):
            return self._visto(f"Ya se ve «{texto}»")
        while time.time() - t0 < maximo:
            if self.cancel.wait(0.2):
                raise Cancelado()
            ahora = self._foto()
            if ahora is None or ahora.shape != base.shape:
                base = antes = ahora if ahora is not None else antes
                continue
            fuera |= self._tapa(base.shape)
            dif = (abs(ahora - base) > 10) & ~fuera
            quieta = quieta + 1 if ((abs(ahora - antes) > 10) & ~fuera).sum() < MINIMO else 0
            antes = ahora
            if self.inquieto is not None and self.inquieto.shape == dif.shape:
                dif &= ~self.inquieto
            if dif.sum() < MINIMO:
                cambia = None
                continue
            cambia = cambia or time.time()
            if quieta < 2 and time.time() - cambia < 3:
                continue                        # aún se está moviendo
            if busca and not self._se_lee(busca):
                base, cambia = ahora, None
                continue
            movido = dif
            break
        s = time.time() - t0
        if movido is None:
            return self._visto(f"En {s:.0f} s no ha {'salido «' + texto + '»' if texto else 'cambiado nada'}")
        # Si solo cambia un trozo pequeño, la próxima espera seguida no se despierta por él.
        if movido.mean() < 0.03:
            i, j = np.nonzero(movido)
            zona = np.zeros(movido.shape, bool)
            zona[max(0, i.min() - 1):i.max() + 2, max(0, j.min() - 1):j.max() + 2] = True
            if zona.mean() < 0.05:
                self.inquieto = zona if self.inquieto is None or self.inquieto.shape != zona.shape else self.inquieto | zona
        return self._visto(f"La pantalla ha cambiado; he esperado {s:.1f} s")

    def _se_lee(self, busca):
        """¿Está ese texto en la ventana activa?"""
        _, els = self.esc.elementos()
        return busca in politica.normaliza(" ".join(f"{e['nombre']} {e['valor']}" for e in els))

    def _visto(self, r):
        if not self.ve:
            return r + ". Usa ver_pantalla."
        t, img = self._imagen()
        return f"{r}. {t}", img

    # ---- ratón ----
    def _clic(self, id, boton="izquierdo", doble=False):
        id = int(id)
        if not 1 <= id <= len(self.els):
            return "Error: ese número no existe; usa ver_pantalla primero"
        act = self.esc.activa()
        if (act and act["id"]) != self.ventana_els:
            return "Error: la ventana activa ha cambiado; usa ver_pantalla otra vez"
        e = self.els[id - 1]
        self.tocado = [e["tipo"], e["nombre"]]
        nombre = e["nombre"] or e["valor"] or e["tipo"]
        self.ov("marca", rect=e["rect"], texto=nombre)
        if not self._permiso(self._riesgo("clic", nombre), f"Clic en «{nombre}»", "clic", nombre):
            return self.NO
        act = self.esc.activa()             # el permiso puede tardar
        if (act and act["id"]) != self.ventana_els:
            return "Error: la ventana activa ha cambiado; usa ver_pantalla otra vez"
        self.ov("marca", rect=e["rect"], texto=nombre)
        self.ov.log("hace", f"Clic en «{nombre}»")
        x, y, w, h = e["rect"]
        self.esc.clic(x + w / 2, y + h / 2, boton, doble)
        return f"Clic hecho en «{nombre}»"

    def _punto(self, x, y):
        if not self.cap:
            raise ValueError("usa captura primero")
        ox, oy, f = self.cap
        return int(ox + int(x) * f), int(oy + int(y) * f)

    def _clic_en(self, x, y, etiqueta="", boton="izquierdo", doble=False):
        px, py = self._punto(x, y)
        # Además de lo que diga el modelo, se mira lo que hay escrito ahí.
        real = " ".join(e["nombre"] for e in self.els
                        if e["rect"][0] <= px <= e["rect"][0] + e["rect"][2] and e["rect"][1] <= py <= e["rect"][1] + e["rect"][3])
        self.ov("marca", rect=[px - 22, py - 22, 44, 44], texto=etiqueta)
        riesgo = self._riesgo("clic", etiqueta) or self._riesgo("clic", real)
        if not self._permiso(riesgo, f"Clic en «{etiqueta or real}»", "clic", f"{etiqueta} {real}".strip()):
            return self.NO
        self.ov.log("hace", f"Clic en «{etiqueta}»")
        self.esc.clic(px, py, boton, doble)
        return "Clic hecho"

    def _arrastrar(self, x1, y1, x2, y2):
        a, b = self._punto(x1, y1), self._punto(x2, y2)
        if not self._permiso(None, "Arrastrar"):
            return self.NO
        self.ov.log("hace", "Arrastro")
        self.esc.arrastrar(*a, *b)
        return "Arrastrado"

    def _scroll(self, direccion, cantidad=5):
        self.ov.log("hace", f"Scroll {direccion}")
        self.esc.scroll(direccion, cantidad)
        return "Hecho"

    # ---- teclado ----
    def _teclado(self, detalle, **k):
        v = self.esc.activa()
        motivo = self._riesgo("teclado", v and v["clase"], v and v["titulo"], **k)
        if not self._permiso(motivo, detalle, "intro" if motivo == "puede enviar un mensaje" else "", detalle):
            return False
        # La confirmación tarda: el foco puede ser otro.
        d = self.esc.activa()
        if (v and v["id"]) != (d and d["id"]):
            raise ValueError("ha cambiado la ventana activa; no he escrito nada")
        return True

    def _escribir(self, texto, id=None):
        if id is not None:
            r = self._clic(id)
            if not r.startswith("Clic hecho"):
                return r
            time.sleep(0.15)
            if self.els[int(id) - 1]["tipo"] in ("campo", "contraseña"):
                self.esc.tecla("ctrl+a")
        if not self._teclado(f"Escribir «{texto[:300]}»", texto=texto):
            return self.NO
        self.ov.log("hace", f"Escribo «{texto[:200]}»")
        self.esc.escribir(texto)
        time.sleep(0.2)
        v = self.esc.activa()
        campos = [e for e in (self.esc._accesible(v) if v else []) if e["tipo"] == "campo"]
        inicio = texto.strip().split("\n")[0][:40]
        if campos and not any(inicio in e["valor"] for e in campos):
            return "Aviso: he tecleado, pero el texto no aparece en ningún campo. Usa ver_pantalla y escribir con id."
        return "Escrito"

    def _pasos(self, lista):
        hechos = []
        for n, p in enumerate(lista, 1):
            p = dict(p)
            accion = p.pop("accion", "")
            if accion not in ("clic", "escribir", "tecla"):
                return f"Error en el paso {n}: acción desconocida"
            self.aguanta()
            if self.cancel.is_set():
                raise Cancelado()
            try:
                r = getattr(self, "_" + accion)(**p)
            except (TypeError, ValueError, RuntimeError) as e:
                r = f"Error: {e}"
            if r == self.NO:
                return f"Hechos {n - 1} pasos. {self.NO}"
            if r.startswith(("Error", "Aviso")):
                return f"Hechos {n - 1} de {len(lista)} pasos. En el {n} ({accion}): {r}"
            self._anota(accion, p)
            hechos.append(r)
            time.sleep(0.08)
        return "Hecho todo: " + "; ".join(hechos)

    def _tecla(self, combo):
        if not self._teclado(f"Pulsar {combo}", tecla=combo):
            return self.NO
        self.ov.log("hace", f"Pulso {combo}")
        self.esc.tecla(combo)
        return "Pulsado"

    # ---- sistema ----
    _apps = None, {}                # (cuándo cambiaron las carpetas, {id: nombres}): leer cientos de archivos en cada «abre…» se nota

    def apps(self):
        """{id del .desktop: [nombres normalizados]}. Como manda el estándar, el primero que aparece tapa a los demás, aunque esté oculto."""
        def cambio(d):
            try:
                return d.stat().st_mtime_ns
            except OSError:
                return None
        sello = [(str(d), cambio(d)) for d in APPS]
        if Herramientas._apps[0] == sello:
            return Herramientas._apps[1]
        res, vistos = {}, set()
        for d in APPS:
            for f in d.glob("*.desktop") if d.is_dir() else ():
                if f.stem in vistos:
                    continue
                try:
                    t = f.read_text(errors="replace").split("\n[Desktop Action")[0]
                except OSError:
                    continue
                vistos.add(f.stem)
                if re.search(r"^(NoDisplay|Hidden)=true", t, re.M):
                    continue
                res[f.stem] = [politica.normaliza(x) for x in
                               re.findall(r"^(?:Name|Name\[es\]|GenericName\[es\]|GenericName)=(.+)$", t, re.M)]
        Herramientas._apps = sello, res
        return res

    def busca_app(self, nombre):
        """(id del .desktop, parecido 0-1). Entre varias que lo contienen gana la de nombre más corto: «code» es «Code - OSS», no «Code::Blocks IDE»."""
        n = politica.normaliza(nombre).strip(" .")
        mejor = (None, 0.0)
        if not n:
            return mejor
        palabra, parecido = re.compile(rf"\b{re.escape(n)}\b"), difflib.SequenceMatcher(None, b=n)
        for ident, nombres in self.apps().items():
            for c in nombres + [ident.lower().split(".")[-1]]:
                if c == n:
                    return ident, 1.0
                if palabra.search(c):
                    p = 0.92 + 0.07 * len(n) / len(c)
                else:
                    parecido.set_seq1(c)
                    p = parecido.ratio() if parecido.real_quick_ratio() > mejor[1] and parecido.quick_ratio() > mejor[1] else 0
                if p > mejor[1]:
                    mejor = (ident, p)
        return mejor

    def _lanza(self, args):
        subprocess.Popen(args, env={**(self.env or os.environ), **ENV_APPS}, start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    @staticmethod
    def orden_app(ident):
        """gtk-launch, salvo en navegadores Chromium: solo enseñan sus controles con un parámetro."""
        f = next((d / f"{ident}.desktop" for d in APPS if (d / f"{ident}.desktop").is_file()), None)
        m = f and re.search(r"^Exec=(.+)$", f.read_text(errors="replace"), re.M)
        if m:
            try:
                args = [a for a in shlex.split(m[1]) if not re.fullmatch(r"%[a-zA-Z]|@@u?", a)]
            except ValueError:
                args = []
            if args and CHROMIUM.search(Path(args[0]).name):
                return args + ["--force-renderer-accessibility"]
        return ["gtk-launch", ident]

    def _abrir(self, nombre):
        if re.match(r"https?://\S+$", nombre):
            args, que = ["xdg-open", nombre], nombre
        else:
            ident, p = self.busca_app(nombre)
            if p < 0.72:
                return f"Error: no encuentro la aplicación «{nombre}»"
            args, que = self.orden_app(ident), ident
        if not self._permiso(None, f"Abrir {que}"):
            return self.NO
        antes = self.esc.activa()
        self.ov.log("hace", f"Abro {que}")
        self._lanza(args)
        for _ in range(24):         # espera a que aparezca la ventana
            if self.cancel.wait(0.25):
                raise Cancelado()
            a = self.esc.activa()
            if a and a["titulo"] and a["id"] != (antes and antes["id"]):
                return f"Abierto {que}. Ventana activa: «{a['titulo'][:80]}»"
        return f"Lanzado {que}; aún no veo su ventana"

    def _i3msg(self, *a):
        r = subprocess.run(["i3-msg", *a], env=self.env, capture_output=True, text=True, timeout=5)
        return (r.stdout + r.stderr).strip()

    def _ventanas(self):
        res = []

        def baja(n, ws):
            if n.get("type") == "workspace":
                ws = n["name"]
            if n.get("window") and ws and ws != "__i3_scratch":
                p = n.get("window_properties", {})
                res.append(f"escritorio {ws}: [{p.get('class', '')}] «{(n.get('name') or '')[:80]}»" + (" (activa)" if n.get("focused") else ""))
            for h in n.get("nodes", []) + n.get("floating_nodes", []):
                baja(h, ws)
        baja(json.loads(self._i3msg("-t", "get_tree")), "")
        return "\n".join(res) or "No hay ventanas"

    def _i3(self, orden):
        if not self._permiso(self._riesgo("i3", orden), f"i3: {orden}", "i3", orden):
            return self.NO
        self.ov.log("hace", f"i3: {orden}")
        r = self._i3msg("--", orden)
        return "Error: " + r[:300] if '"success":false' in r or "ERROR" in r else "Hecho"

    def _comando(self, cmd):
        if (m := SOLO_ESPERA.match(cmd)) and self.esc:      # esperar a ciegas casi siempre sobra
            return self._esperar(float(m[1]) * (60 if m[2] == "m" else 1))
        if not self._permiso(self._riesgo("comando", cmd), cmd, "comando", cmd):
            return self.NO
        self.ov.log("hace", f"$ {cmd[:300]}")
        base = self.env or os.environ
        if self.papel == "fondo" and not self.env:          # sin pantalla: un programa con ventana no puede salirle al usuario
            base = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        env = {**base, "PATH": f"{BIN}:{os.environ.get('PATH', '/usr/bin')}", "PAGER": "cat", "JARVIS_PYTHON": sys.executable,
               "JARVIS_DISPLAY": os.environ.get("DISPLAY", ""), "JARVIS_XAUTHORITY": os.environ.get("XAUTHORITY", "")}      # para pedir la contraseña
        self.proc = p = subprocess.Popen(["bash", "-c", cmd], cwd=Path.home(), env=env, start_new_session=True,
                                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        sal, aparte = Salida(p.stdout), False
        try:
            fin = time.time() + 180
            while sal.hilo.is_alive() or p.poll() is None:
                if p.poll() is not None:            # ha acabado, pero algo lanzado con «&» conserva la salida: no se le espera
                    sal.hilo.join(0.5)
                    aparte = sal.hilo.is_alive()
                    break
                if self.cancel.is_set() or time.time() > fin:
                    self.mata()
                    if self.cancel.is_set():
                        raise Cancelado()
                    return ("Error: más de 3 minutos; detenido. Si es normal que tarde, repítelo con «nohup … > registro 2>&1 &» "
                            "y mira el registro hasta que acabe")
                if sal.hilo.is_alive():
                    sal.hilo.join(0.2)
                else:
                    time.sleep(0.05)
        finally:
            self.proc = None
        t = sal.texto().strip()
        if "DISPLAY" not in env and SIN_PANTALLA.search(t):
            t += "\n(Aquí no hay pantalla: abre el programa con «abrir», o usa antes ver_pantalla para tener la tuya)"
        if aparte:
            t = f"{t}\n(sigue en marcha en segundo plano)".strip()
        if len(t) > 4000:
            t = t[:2500] + "\n[...]\n" + t[-1400:]
        return f"(código {p.returncode})\n{t}" if p.returncode else t or "Hecho, sin salida"

    def mata(self):
        p = self.proc
        if p and p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    # ---- memoria ----
    def _recordar(self, texto, sustituye=None):
        if sustituye is not None:
            self.mem.sustituye(int(sustituye), texto)
        else:
            self.mem.guardar(texto)
        self.ov.log("hace", f"Recuerdo: {texto[:200]}")
        return "Guardado"

    def _olvidar(self, consulta):
        r = self.mem.buscar(consulta, 1, tipo="recuerdo")
        if not r:
            return "No hay ningún recuerdo sobre eso; no se ha borrado nada"
        if not self.confirmar("borra un recuerdo", f"Olvidar: «{r[0][3]}»"):
            return "No borrado: el usuario no lo ha confirmado"
        self.mem.olvidar(r[0][0])
        self.ov.log("hace", f"Olvido: {r[0][3][:200]}")
        return f"Olvidado: «{r[0][3]}»"

    def _avisar(self, texto, cuando, repetir=""):
        if not texto.strip():
            return "Error: falta qué recordar"
        ts = cuando_es(cuando)
        if ts and ts <= time.time():
            return f"Error: esa hora ya ha pasado; ahora es {fecha(time.time())}"
        if repetir and (repetir not in ("diario", "laborables", "semanal") or not ts):
            return "Error: para repetir hacen falta fecha y hora, y «diario», «laborables» (de lunes a viernes) o «semanal»"
        while repetir == "laborables" and time.localtime(ts).tm_wday > 4:       # el primero tampoco cae en fin de semana
            ts = time.mktime((*(l := time.localtime(ts))[:2], l.tm_mday + 1, *l[3:6], 0, 0, -1))
        i = self.mem.avisar(texto, ts, repetir)
        self.ov.log("hace", f"Aviso {i}: {texto[:150]} · {fecha(ts)} {repetir}")
        return f"Programado: {fecha(ts)}{', ' + repetir if repetir else ''}"

    def _avisos(self):
        return "\n".join(f"{i}. {t} · {fecha(c)} {r}".rstrip() for i, t, c, r in self.mem.avisos()) or "No hay ninguno"

    def _quitar_aviso(self, id):
        return "Quitado" if self.mem.quita_aviso(int(id)) else "Error: no existe ese aviso"

    def _buscar_memoria(self, consulta):
        self.ov.log("hace", f"Busco en mi memoria: {consulta[:100]}")
        r = self.mem.buscar(consulta, 8)
        return "\n".join(f"- {f[0]} [{time.strftime('%d/%m/%Y', time.localtime(f[4]))}, {f[2] or 'recuerdo'}] {f[3][:300]}" for f in r) or "Nada"

    # ---- órdenes rápidas ----
    def busca_ventanas(self, nombre, programa=False):
        """Identificadores de las ventanas que se llamen así. Con `programa`, sin mirar el título, que puede ser una pestaña de otro."""
        n, vistas = politica.normaliza(nombre), []

        def baja(x):
            if x.get("window") and x.get("window_type") != "dock":
                p = x.get("window_properties", {})
                if re.search(rf"\b{re.escape(n)}\b", politica.normaliza(f"{p.get('class', '')} {p.get('instance', '')} {'' if programa else x.get('name') or ''}")):
                    vistas.append(x)
            for y in x.get("nodes", []) + x.get("floating_nodes", []):
                baja(y)
        try:
            baja(json.loads(self._i3msg("-t", "get_tree")))
        except ValueError:
            return []
        return [x["id"] for x in vistas]

    def cierra_ventanas(self, ids, nombre):
        self.ov.log("hace", f"Cierro {nombre}")         # orden directa del usuario: no pregunta
        for i in ids:
            self._i3msg("--", f"[con_id={i}] kill")

    def enfoca(self, id, nombre):
        self._i3msg("--", f"[con_id={id}] focus")
        self.ov.log("hace", f"Voy a {nombre}")

    def abre_ultimo(self):
        from .navegador import carpeta_descargas
        fs = [f for f in carpeta_descargas().rglob("*") if f.is_file() and not f.name.startswith(".")
              and f.suffix.lower() in (".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp3", ".mp4", ".mkv", ".txt", ".odt", ".docx", ".xlsx", ".ods", ".pptx", ".csv", ".zip")]
        if not fs:
            return "No veo nada en Descargas que pueda abrir."
        f = max(fs, key=lambda x: x.stat().st_mtime)
        self._lanza(["xdg-open", str(f)])
        self.ov.log("hace", f"Abro {f}")
        return f"Abro {f.stem.replace('_', ' ')[:60]}."

    def abre_carpeta(self, cual):
        clave = {"descargas": "DOWNLOAD", "documentos": "DOCUMENTS", "imagenes": "PICTURES", "musica": "MUSIC", "videos": "VIDEOS", "escritorio": "DESKTOP"}[cual]
        r = subprocess.run(["xdg-user-dir", clave], capture_output=True, text=True, timeout=5).stdout.strip()
        if not r or not Path(r).is_dir():
            return "No encuentro esa carpeta."
        self._lanza(["xdg-open", r])
        return f"Abro {cual}."

    def foto(self):
        r = subprocess.run(["xdg-user-dir", "PICTURES"], capture_output=True, text=True, timeout=5).stdout.strip()
        d = Path(r) if r and Path(r).is_dir() else Path.home()
        f = d / time.strftime("captura-%Y%m%d-%H%M%S.png")
        self.esc.captura(self.esc.monitor())[0].save(f)
        self.ov.log("hace", f"Captura en {f}")
        return f"Guardada en {d.name}."

    # ---- web ----
    def _web(self, coro, limite=180):
        return self.n.nav.corre(coro, self.cancel, limite)

    def _pestana(self):
        if not self.pag or self.pag.is_closed():
            self.pag = self._web(self.n.nav.nueva())
        return self.pag

    def _web_abrir(self, url):
        if "://" not in url:
            url = "https://" + url
        self.ov.log("hace", f"Abro {url[:120]}")
        return self._web(self.n.nav.ir(self._pestana(), url))

    def _web_leer(self, buscar=""):
        return self._web(self.n.nav.leer(self._pestana(), buscar))

    def _web_clic(self, id):
        p = self._pestana()
        nombre = self.n.nav.elemento(p, id)[1]["nombre"]
        if not self._permiso(self._riesgo("clic", nombre), f"Clic en «{nombre}» en {p.url[:80]}", "clic", nombre):
            return self.NO
        self.ov.log("hace", f"Clic en «{nombre}»")
        return self._web(self.n.nav.clic(p, id))

    def _web_escribir(self, id, texto, intro=False):
        p = self._pestana()
        e = self.n.nav.elemento(p, id)[1]
        if e["tipo"] == "contraseña":
            return "Error: no escribo contraseñas; que el usuario entre con «jarvis navegador»"
        if intro and not self._permiso(self._riesgo("teclado", "", f"{p.url} {e['nombre']}", tecla="Return"), f"Enviar «{texto[:200]}» en {p.url[:80]}", "intro", texto):
            return self.NO
        self.ov.log("hace", f"Escribo «{texto[:120]}»")
        return self._web(self.n.nav.escribir(p, id, texto, intro))

    def _web_rellenar(self, campos, pulsar=None):
        for c in campos:
            r = self._web_escribir(c["id"], c["texto"])
            if r != "Escrito":
                return r
        return self._web_clic(pulsar) if pulsar is not None else "Campos rellenados"

    def _web_descargar(self, url="", filtro="", carpeta=""):
        from .navegador import carpeta_descargas, nombre_limpio
        p = self._pestana()
        if url:
            if not re.match(r"https?://", url):
                return "Error: solo direcciones http o https"
            enlaces = [(url, "")]
        elif filtro:
            self._web(self.n.nav.leer(p))
            f = filtro.lower()
            enlaces = list({e["href"]: e["nombre"] for _, e in p.els.values()
                            if e["href"].startswith("http") and (f in e["href"].lower() or f in e["nombre"].lower())}.items())
        else:
            return "Error: hace falta url o filtro"
        if not enlaces:
            return "Error: no hay enlaces que contengan eso"
        if len(enlaces) > 300 and not self.confirmar("descarga muchos archivos", f"{len(enlaces)} archivos de {p.url[:80]}"):
            return self.NO
        destino = carpeta_descargas()
        for parte in carpeta.replace("\\", "/").split("/"):
            if parte.strip(" ."):
                destino /= nombre_limpio(parte)
        self.ov.log("hace", f"Descargo {len(enlaces)} archivo{'s' * (len(enlaces) > 1)} en {destino}")

        def avance(a, b):
            if self.tarea:
                self.tarea.hecho, self.tarea.total = a, b
                self.n.tareas.cambia()
        bien, mal = self._web(self.n.nav.descargar(p, enlaces, destino, avance), limite=3600)
        if bien:
            papelera.apunta("descarga", [str(x) for x in bien])
        r = f"{len(bien)} de {len(enlaces)} guardados y comprobados en {destino}: " + ", ".join(x.name for x in bien[:40])
        return r + ("\nFallos:\n" + "\n".join(mal[:15]) if mal else "") if bien else "Error: " + "; ".join(mal[:5])

    def _musica(self, accion, consulta=""):
        if accion == "pon":
            if not consulta.strip():
                return "Error: di qué pongo"
            self.ov.log("hace", f"Busco «{consulta[:80]}» en YouTube Music")
            return "Suena: " + self._web(self.n.nav.musica(consulta), limite=90)
        return self._web(self.n.nav.mando(accion), limite=20) or self._reproductor(accion) or "Error: no hay música puesta"

    def _reproductor(self, accion):
        """Si Jarvis no ha puesto música, lo que suene en otro programa (Spotify, VLC, el navegador), si está playerctl."""
        if not shutil.which("playerctl"):
            return None

        def manda(*a):
            return subprocess.run(["playerctl", *a], capture_output=True, text=True, timeout=5)
        if manda({"pausa": "pause", "sigue": "play", "siguiente": "next", "anterior": "previous", "cierra": "stop"}[accion]).returncode:
            return None
        if accion not in ("siguiente", "anterior"):
            return "hecho"
        time.sleep(0.5)                 # el título tarda un poco en cambiar
        t = manda("metadata", "--format", "{{title}}|{{artist}}").stdout.strip()
        return " de ".join(filter(None, t.split("|"))) or "la siguiente"

    # ---- tareas ----
    def _encarga(self, tarea, titulo, sitio):
        antes = self.n.tareas.en_pantalla() if sitio == "pantalla" else []
        t = self.n.tareas.lanza(tarea, titulo, sitio=sitio, dicha=self.n.actual, juntas=self.lanzadas,
                                opus=self.n.dificil(f"{self.n.actual} {tarea}"))
        self.lanzadas.append(t)
        return (f"Encargado con el número {t.id}. " + (f"Espera turno detrás de {len(antes)}. " if antes else "")
                + "Aún NO está hecho. Díselo al usuario en pocas palabras; el resultado se le dirá solo al terminar.")

    def _en_pantalla(self, tarea, titulo):
        return self._encarga(tarea, titulo, "pantalla")

    def _segundo_plano(self, tarea, titulo):
        return self._encarga(tarea, titulo, "fondo")

    def _corregir_tarea(self, id, texto):
        t = self.n.tareas.numero(int(id))
        if not t:
            return "Error: no hay ningún encargo con ese número"
        nueva = self.n.tareas.corrige(t, texto)
        if nueva is t:
            return "Corregido: sigue desde donde iba, con el cambio."
        self.lanzadas.append(nueva)
        return f"Ya no estaba en marcha: la retoma el encargo {nueva.id}. El resultado se dirá solo al terminar."

    def _parar_tarea(self, id):
        ts = self.n.tareas
        if int(id) == 0:
            return f"Parados: {ts.para_todas()}"
        t = ts.numero(int(id))
        if t and not t.activa and t.fin in ("pregunta", "impedido"):
            t.fin = "descartado"
            return f"Descartado «{t.titulo}»: ya no se le recordará"
        if not t or not t.activa:
            return "Error: ese encargo no está en marcha"
        ts.para(t)
        return f"Parado «{t.titulo}»"

    def _progreso(self, texto, hecho=0, total=0):
        self.tarea.texto, self.tarea.hecho, self.tarea.total = texto[:80], int(hecho), int(total)
        self.n.tareas.cambia()
        return "Anotado"

    def _pasar_a_opus(self):
        return "De acuerdo"
