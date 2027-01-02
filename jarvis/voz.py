"""Oír y hablar: openWakeWord + Whisper + Piper, con audio por PipeWire/PulseAudio."""
import json
import os
import queue
import re
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

from .config import ANIMO, CONFIG, DATOS, con_animos, sin_animo

CLAVE_VOZ = CONFIG.parent / "clave-voz"

HZ, TROZO = 16000, 1280      # 80 ms, lo que pide openWakeWord


def silencio_final(audio):
    """(ha hablado, segundos de silencio al final) según Silero VAD."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    ts = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=100, speech_pad_ms=0, min_speech_duration_ms=120))
    return (True, (len(audio) - ts[-1]["end"]) / HZ) if ts else (False, len(audio) / HZ)


def nivel(audio):
    """Volumen de la parte más fuerte de un audio en float (0-1)."""
    n = len(audio) // TROZO
    return float(np.percentile(np.sqrt(np.mean(audio[:n * TROZO].reshape(n, TROZO) ** 2, axis=1)), 80)) if n else 0.0


def volumen_micro(v):
    """Pone el volumen del micro y devuelve el que tenía (None si no se puede)."""
    fuente = os.environ.get("PULSE_SOURCE") or "@DEFAULT_SOURCE@"
    try:
        r = subprocess.run(["pactl", "get-source-volume", fuente], capture_output=True, text=True, timeout=5)
        antes = re.search(r"(\d+)%", r.stdout)
        subprocess.run(["pactl", "set-source-volume", fuente, f"{int(v)}%"], capture_output=True, timeout=5)
        return int(antes[1]) if antes else None
    except (OSError, subprocess.TimeoutExpired):
        return None


class Atenuador:
    """Baja todo lo demás que suena mientras Jarvis habla y luego lo deja como estaba."""

    def __init__(self, queda=25):
        self.queda, self.antes, self.cerrojo = queda, {}, threading.Lock()

    def baja(self):
        with self.cerrojo:
            if self.antes or self.queda >= 100:
                return
            try:
                r = subprocess.run(["pactl", "-f", "json", "list", "sink-inputs"], capture_output=True, text=True,
                                   timeout=3, env={**os.environ, "LC_ALL": "C.UTF-8"})
                for x in json.loads(r.stdout):
                    p = x.get("properties", {})
                    # La voz de Jarvis: la salida del cancelador de eco o, sin él, su pacat.
                    if p.get("media.name") == "Echo-Cancel Playback" or p.get("application.process.binary") == "pacat":
                        continue
                    vol = [c["value"] for c in x["volume"].values()]
                    self.antes[str(x["index"])] = vol
                    self._pon(x["index"], [v * self.queda // 100 for v in vol])
            except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
                pass

    def sube(self):
        with self.cerrojo:
            for i, vol in self.antes.items():
                try:
                    self._pon(i, vol)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            self.antes = {}

    @staticmethod
    def _pon(i, vol):
        subprocess.run(["pactl", "set-sink-input-volume", str(i), *map(str, vol)], capture_output=True, timeout=3)


class CancelaEco:
    """Micro y altavoz virtuales que restan la voz de Jarvis de lo que oye el micro."""
    MICRO, VOZ = "jarvis_micro", "jarvis_voz"

    def __init__(self):
        self.modulo = None

    @staticmethod
    def _pactl(*a):
        r = subprocess.run(["pactl", *a], capture_output=True, text=True, timeout=8)
        return r.stdout.strip() if r.returncode == 0 else None

    @staticmethod
    def _bloque(n):
        """Tamaño de bloque de PipeWire (0 = automático). El filtro trabaja de 480 en 480 muestras: en
        automático la tarjeta va a 256 y no llega a tiempo, y con más de 480 el filtro deja huecos. Las dos
        cosas se oyen como una voz entrecortada."""
        try:
            subprocess.run(["pw-metadata", "-n", "settings", "0", "clock.force-quantum", str(n)], capture_output=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass                    # PulseAudio clásico: no hace falta

    def activa(self):
        """True si queda funcionando. Sin él, Jarvis se oye a sí mismo por los altavoces."""
        try:
            for linea in (self._pactl("list", "short", "modules") or "").splitlines():
                if self.MICRO in linea:         # resto de un arranque anterior
                    self._pactl("unload-module", linea.split()[0])
            antes = self._pactl("get-default-source"), self._pactl("get-default-sink")
            # PulseAudio retoca el volumen del micro por defecto y eso impide distinguir el eco; PipeWire no.
            ganancia = [] if "PipeWire" in (self._pactl("info") or "") else \
                ["aec_args=analog_gain_control=0\\ digital_gain_control=0"]
            # El módulo ignora PULSE_SOURCE: hay que decirle qué micro limpiar.
            maestro = [f"source_master={os.environ['PULSE_SOURCE']}"] if os.environ.get("PULSE_SOURCE") else []
            self.modulo = self._pactl("load-module", "module-echo-cancel", "aec_method=webrtc",
                                      f"source_name={self.MICRO}", f"sink_name={self.VOZ}", *maestro, *ganancia)
            if not self.modulo:
                return False
            self._bloque(480)
            time.sleep(0.5)
            # Que el resto de programas siga usando los dispositivos de siempre.
            for tipo, nombre in zip(("source", "sink"), antes):
                if nombre and self._pactl(f"get-default-{tipo}") != nombre:
                    self._pactl(f"set-default-{tipo}", nombre)
            return self.MICRO in (self._pactl("list", "short", "sources") or "")
        except (OSError, subprocess.TimeoutExpired):
            return False

    def quita(self):
        if self.modulo:
            self._pactl("unload-module", self.modulo)
            self._bloque(0)
            self.modulo = None


class Segmentador:
    """Corta el audio en frases. `mete` devuelve la frase cuando termina."""
    PREVIO = 6                      # trozos anteriores a la voz que se conservan (~0,5 s)
    MUDO = 20                       # pico (de 32767) por debajo del cual no puede haber voz: Silero deja de oírla en 30

    def __init__(self, cfg, vad=silencio_final):
        self.cfg, self.vad = cfg, vad
        self.reinicia()

    def reinicia(self):
        self.trozos, self.inicio, self.n = [], None, 0

    @property
    def segundos(self):
        """Tiempo desde que empezó la voz actual (0 = no hay)."""
        return (len(self.trozos) - self.inicio) * TROZO / HZ if self.inicio is not None else 0

    def mete(self, x, silencio):
        self.trozos.append(x)
        self.n += 1
        if self.n % 2:
            return None
        if self.inicio is None and max(int(np.abs(t.astype(np.int32)).max()) for t in self.trozos[-4:]) < self.MUDO:
            self.trozos = self.trozos[-25:]
            return None                 # silencio: se ahorra el detector, que si no corre seis veces por segundo todo el día
        voz, sil = self.vad(np.concatenate(self.trozos[-25:]).astype(np.float32) / 32768)    # 2 s
        if self.inicio is None:
            if voz and sil < 0.3:
                self.inicio = max(0, len(self.trozos) - 5)
                self.trozos = self.trozos[max(0, self.inicio - self.PREVIO):]
                self.inicio = min(self.inicio, self.PREVIO)
            else:
                self.trozos = self.trozos[-25:]
            return None
        if voz and sil < silencio and self.segundos < self.cfg["max_frase_s"]:
            return None
        frase = np.concatenate(self.trozos).astype(np.float32) / 32768
        self.reinicia()
        return frase
class Detector:
    """Palabra clave propia: red pequeña sobre las características que ya calcula openWakeWord."""
    def __init__(self, ruta, umbral=None):
        with np.load(ruta) as d:
            self.umbral = float(d["umbral"]) if umbral is None else umbral
            self.mu, self.sd, self.w1, self.b1, self.w2, self.b2 = (d[k] for k in ("mu", "sd", "w1", "b1", "w2", "b2"))

    def __call__(self, rasgos):
        """rasgos: las últimas 16 tramas de 96 valores (1,3 s). Devuelve 0..1."""
        x = (np.asarray(rasgos, np.float32).reshape(-1) - self.mu) / self.sd
        z = np.maximum(x @ self.w1 + self.b1, 0) @ self.w2 + self.b2
        return float(1 / (1 + np.exp(-np.clip(z[0], -50, 50))))


class Oido:
    """Hilo que siempre lee el micro. Dormido solo busca la palabra clave; con la
    conversación abierta o Jarvis trabajando, entrega cada frase que oye.

    `n` es el núcleo: pausado(), atento(), ocupado, despierta(), oye_voz(segundos, volumen, audio), oye(audio, desde), tic(hay_voz)."""
    def __init__(self, cfg, n, micro=None):
        from openwakeword.model import Model
        self.cfg, self.n, self.micro = cfg, n, micro
        self.wake = Model(wakeword_models=[str(DATOS / "oww" / f"{cfg['palabra_clave']}.onnx")], inference_framework="onnx",
                          melspec_model_path=str(DATOS / "oww/melspectrogram.onnx"),
                          embedding_model_path=str(DATOS / "oww/embedding_model.onnx"))
        self.seg = Segmentador(cfg)
        aqui = Path(__file__).parent
        self.propios = {}
        if cfg["espanol"]:
            self.propios["jarvis"] = Detector(aqui / "hey_jarvis_es.npz", cfg["umbral_es"])
        if cfg["hey_claude"]:
            self.propios["claude"] = Detector(aqui / "hey_claude_es.npz", cfg["umbral_claude"])
        if cfg["mi_voz"] and (DATOS / "mi_voz.npz").exists():      # lo crea `jarvis entrena`
            self.propios["tu voz"] = Detector(DATOS / "mi_voz.npz")
        self.p = None

    def arranca(self):
        threading.Thread(target=self._bucle, daemon=True).start()

    def parecido(self, x):
        """Puntuación 0..1 de cada detector para este trozo de audio."""
        p = {"inglés": float(max(self.wake.predict(x).values()))}
        rasgos = self.wake.preprocessor.get_features(16)
        return {**p, **{k: d(rasgos) for k, d in self.propios.items()}}

    def despierta(self, p):
        return any(v >= (self.cfg["umbral"] if k == "inglés" else self.propios[k].umbral) for k, v in p.items())

    def _lee(self):
        while True:
            if not self.p or self.p.poll() is not None:
                self.p = subprocess.Popen(["parec", "--rate=16000", "--channels=1", "--format=s16le", "--latency-msec=80",
                                           "--client-name=jarvis", *([f"--device={self.micro}"] if self.micro else [])],
                                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            b = self.p.stdout.read(TROZO * 2)
            if len(b) == TROZO * 2:
                return np.frombuffer(b, np.int16)
            self.p.wait()
            time.sleep(2)           # sin servidor de audio: reintenta

    def _bucle(self):
        while True:
            try:
                if self.n.silenciado:       # ni siquiera lee el micro
                    if self.p:
                        self.p.kill()
                        self.p.wait()
                        self.p = None
                    self.seg.reinicia()
                    time.sleep(0.2)
                    continue
                self._paso(self._lee())
            except Exception as e:
                print("oído:", repr(e), flush=True)
                time.sleep(1)

    def _paso(self, x):
        if self.n.pausado():
            self.seg.reinicia()
            return
        if self.despierta(self.parecido(x)):
            self.wake.reset()
            self.seg.reinicia()     # «hey Jarvis» no forma parte de la orden
            self.n.despierta()
            return
        if not self.n.atento():
            if self.cfg["solo_nombre"]:
                frase = self.seg.mete(x, 0.45)
                if frase is not None:
                    self.n.oye_dormido(frase)
            elif self.seg.trozos:
                self.seg.reinicia()
            return
        # Para cortarle basta una pausa breve; una orden puede llevar pausas.
        frase = self.seg.mete(x, self.cfg["adelanta_s"])
        if frase is not None:
            self.n.oye(frase, time.time() - len(frase) / HZ + 0.5)
        elif self.seg.segundos:
            self.n.oye_voz(self.seg.segundos, nivel(np.concatenate(self.seg.trozos[-6:]).astype(np.float32) / 32768),
                           lambda: np.concatenate(self.seg.trozos).astype(np.float32) / 32768)
        self.n.tic(bool(self.seg.segundos))


def prueba_micro(cfg):
    """Muestra en vivo cuánto se parece lo que dices a la palabra clave."""
    o = Oido(cfg, None)
    print("Di «hey Jarvis» o «hey Claude». Ctrl+C para salir.")
    print("Se activa desde:", "  ".join([f"inglés {cfg['umbral']}"] + [f"{k} {d.umbral:.2f}" for k, d in o.propios.items()]))
    maximo, n = {}, 0
    try:
        while True:
            x = o._lee()
            maximo, n = {k: max(v, maximo.get(k, 0)) for k, v in o.parecido(x).items()}, n + 1
            if n % 12 == 0:
                print(f"volumen {int(abs(x.astype(int)).max()):5}  {'  '.join(f'{k} {v:.2f}' for k, v in maximo.items())} {'ACTIVADO' if o.despierta(maximo) else ''}", flush=True)
                maximo = {}
    except KeyboardInterrupt:
        o.p.kill()


# Lo que Whisper se inventa cuando solo hay ruido.
INVENTADO = re.compile(r"\W*(¡?suscr[ií]b\w+|subt[ií]tulos|gracias por ver|amara\.org|m[uú]sica\W*$)", re.I)


REPETIDO = re.compile(r"\b(\w+)(?:\W+\1\b){5,}", re.I)      # «9, 9, 9, 9, 9, 9»: ruido, no voz


# Firefox, tal como lo escriben los transcriptores.
FIREFOX = re.compile(r"\b(?:fire|fair|fay|fake|face|fei|fai|five|faith)[ -]?(?:fox|folks|box|focs|works)\w*|\btypho[xp]s?\b", re.I)
SPOTIFY = re.compile(r"\b(?:e?s ?)?po(?:r[ -]?)?t[ií]f[iíy]\b", re.I)
# «Yarvis», «Harvis», «Carvis»…: nada de eso es una palabra española.
JARVIS = re.compile(r"\b(?:[jyhg][ae]r[vb](?:i(?:e?s|z|x|st)|ys)|ch[ae]r[vb]i[sz]|dy[ae]r[vb]i[sz]|car[vb]i(?:s|x|st)|arvis|hardis)\b", re.I)
# Estas sí lo son: solo cuentan al principio de la frase, llamándolo o dándole una orden.
LLAMADO = re.compile(r"^(\W*(?:(?:oye|hey|ey|ei)\W+)?)(?:harr?is|harvest|harvey|harvista?|caris|cariz|candis|candice)(?=\s*[,!]|\W+(?:para|p[aá]rate|espera|c[aá]llate|calla|cancela|det[eé]n\w*"
                     r"|sigue|ap[aá]gate|abre|cierra|sube|baja|pon|quita|ve|busca|dime|haz|av[ií]same|recu[eé]rda\w*|qu[eé])\b)", re.I)
# Parakeet no deja fijar el idioma y las órdenes cortas le suenan a veces a ruso: «Харвис, пара». Suena igual: basta con cambiar las letras.
CIRILICO = dict(zip("абвгдежзийклмнопрстуфхцчшщъыьэюяё", ["a", "b", "v", "g", "d", "e", "y", "s", "i", "i", "c", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f", "j",
                                                       "s", "ch", "s", "s", "", "i", "", "e", "yu", "ya", "yo"], strict=True))


def al_oido(t):
    """El ruso, escrito como suena en español."""
    t = re.sub(r"к(?=[еиэы])", "qu", re.sub(r"К(?=[еиэы])", "Qu", t))
    t = re.sub(r"[а-яё]", lambda m: CIRILICO[m[0].lower()].capitalize() if m[0].isupper() else CIRILICO[m[0]], t, flags=re.I)
    return re.sub(r"\bcansela\b", "cancela", t, flags=re.I)


# Parakeet no deja fijar el idioma: una orden corta a veces le suena a inglés.
INGLES = re.compile(r"\b(the|that|that's|this|it's|i|i'm|i've|you|my|for|with|and|been|well|what|see|bye|yeah|guys|having|have|they|us|so|to|of|is)\b", re.I)


class Dicho(str):
    """Una frase oída, con la versión del otro transcriptor (`otra`) si no coinciden."""
    otra = ""

    def __new__(cls, t, otra=""):
        s = super().__new__(cls, t)
        s.otra = otra
        return s


def nombres(t):
    """Arregla los nombres que los transcriptores no conocen."""
    t = SPOTIFY.sub("Spotify", FIREFOX.sub("Firefox", t))
    return JARVIS.sub("Jarvis", re.sub(r"\b(abre|pon|cierra)s(?= (?:Spotify|Firefox)\b)", r"\1", t, flags=re.I))


def elige(a, b):
    """Junta lo que han entendido Parakeet (a) y Canary (b)."""
    ruso = re.search(r"[а-яё]", a, re.I)
    a, b = (LLAMADO.sub(r"\1Jarvis", re.sub(r"([¿¡])\s+", r"\1", nombres(al_oido(t)))).strip() for t in (a, b))
    if not a or REPETIDO.search(a):     # Parakeet calla con el ruido; Canary se inventa cosas
        return Dicho("")
    if b and not REPETIDO.search(b) and INGLES.search(a) and not INGLES.search(b):
        a, b = b, ""
    elif ruso and re.search(r"\w{2}", b) and not REPETIDO.search(b):
        a, b = b, a                     # Canary sí escribe en español
    iguales = re.findall(r"\w+", a.lower()) == re.findall(r"\w+", b.lower())
    return Dicho(a, "" if iguales or REPETIDO.search(b) else b)


class Whisper:
    """Es al único al que se le puede decir que espere oír «Jarvis»."""
    def __init__(self, cfg):
        from faster_whisper import WhisperModel
        self.m = WhisperModel(cfg["whisper"], device="cpu", compute_type="int8", cpu_threads=4,
                              download_root=str(DATOS / "whisper"), local_files_only=True)

    def __call__(self, audio):
        segs, _ = self.m.transcribe(audio, language="es", beam_size=2, hotwords="Jarvis, Claude, Firefox",
                                    condition_on_previous_text=False, without_timestamps=True)
        return Dicho(nombres(" ".join(s.text.strip() for s in segs
                                      if not (s.no_speech_prob > 0.5 and s.avg_logprob < -0.6) and not INVENTADO.match(s.text) and not REPETIDO.search(s.text)).strip()))


PARAKEET, CANARY = "nemo-parakeet-tdt-0.6b-v3", "nemo-canary-1b-v2"
RUIDO = re.compile(r"^\W*(?:(?:m+\W?h*m+|uh+|um+|hm+|yeah|okay|thank you|bye)\b\W*)+", re.I)      # lo que saca del ruido


def carga_onnx(nombre):
    """Uno de los transcriptores locales. Tira de lo ya descargado; si falta, lo descarga."""
    import onnx_asr
    import onnxruntime as rt
    o = rt.SessionOptions()
    o.intra_op_num_threads = 4
    return onnx_asr.load_model(nombre, str(DATOS / nombre.split("-")[1]), quantization="int8", sess_options=o, providers=["CPUExecutionProvider"])


PARA = re.compile(r"\W*(?:(?:oye|hey|ey)\W+)?(?:jarvis\W+)?(?:(?:para|p[aá]rate|espera|cancela|c[aá]llate|calla|stop|basta)\b\W*)+", re.I)


class Parakeet:
    """Rápido y preciso. Con `canary`, un segundo modelo da su versión y se corrigen entre sí."""
    def __init__(self, cfg):
        self.m, self.canary = carga_onnx(PARAKEET), None
        if cfg["oido"] == "doble":
            try:
                self.canary = carga_onnx(CANARY)
            except Exception as e:
                print(f"Canary no disponible ({e!r:.200}); uso solo Parakeet", flush=True)

    def __call__(self, audio):
        audio = np.asarray(audio, np.float32)
        t = RUIDO.sub("", self.m.recognize(audio, sample_rate=HZ).strip())
        if not re.search(r"\w{2}", t):
            return Dicho("")
        solo = elige(t, "")
        if not self.canary or PARA.fullmatch(solo):        # a un «para» no se le pide una segunda opinión: se obedece
            return solo
        return elige(t, self.canary.recognize(audio, sample_rate=HZ, language="es", target_language="es"))


def externo(cfg, audio):
    """Transcriptor de internet compatible con OpenAI (Groq...)."""
    import io
    import wave

    from .red import RED
    clave = CLAVE_VOZ.read_text().strip()
    f = io.BytesIO()
    with wave.open(f, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(HZ)
        w.writeframes((audio * 32767).clip(-32768, 32767).astype(np.int16).tobytes())
    r = RED.post(cfg["nube_url"].rstrip("/") + "/audio/transcriptions", timeout=(3, 6), allow_redirects=False,
                      headers={"Authorization": "Bearer " + clave}, files={"file": ("voz.wav", f.getvalue(), "audio/wav")},
                      data={"model": cfg["nube_modelo"], "language": "es", "temperature": "0",
                            "prompt": "Órdenes a Jarvis: abre Firefox, Spotify, YouTube."})
    r.raise_for_status()
    t = r.json()["text"].strip()
    return "" if INVENTADO.match(t) or REPETIDO.search(t) else t


def Transcriptor(cfg):
    if cfg["oido"] in ("doble", "parakeet"):
        try:
            return Parakeet(cfg)
        except Exception as e:
            print(f"Parakeet no disponible ({e}); uso Whisper", flush=True)
    return Whisper(cfg)


class Escucha:
    """El transcriptor, que suelta la memoria cuando nadie lo usa y vuelve al despertar."""
    def __init__(self, cfg):
        self.cfg, self.m, self.lock, self.usado = cfg, Transcriptor(cfg), threading.Lock(), time.time()
        # Para oír su nombre dormido: este no se suelta nunca.
        self.w = None
        if cfg["solo_nombre"]:
            try:
                self.w = self.m if isinstance(self.m, Whisper) else Whisper(cfg)
            except Exception as e:
                print(f"Whisper no disponible ({e!r:.200}): di «hey Jarvis» para llamarle", flush=True)

    def nombre(self, audio):
        return self.w(audio) if self.w else ""

    def despierta(self):
        if not self.m:
            threading.Thread(target=self._carga, daemon=True).start()

    def _carga(self):
        with self.lock:
            self.usado = time.time()
            if not self.m:
                self.m = Transcriptor(self.cfg)
            return self.m

    def __call__(self, audio):
        if self.cfg["nube_url"]:
            try:
                return Dicho(nombres(externo(self.cfg, audio)))
            except Exception as e:          # sin red o sin cuota: en el PC
                print("transcriptor externo:", repr(e)[:200], flush=True)
        return self._carga()(audio)

    def descansa(self):
        if self.m and self.cfg["dormir_min"] and time.time() - self.usado > self.cfg["dormir_min"] * 60:
            with self.lock:
                self.m = None
            import ctypes
            import gc
            gc.collect()
            try:
                ctypes.CDLL("libc.so.6").malloc_trim(0)     # devuelve la memoria al sistema
            except OSError:
                pass


class Piper:
    ritmo = 1                       # cuánto acelera el filtro

    def __init__(self, cfg):
        from piper_tts import PiperVoice, SynthesisConfig
        self.v = PiperVoice.load(str(DATOS / "voces" / f"{cfg['piper']}.onnx"))
        self.hz, self.filtro = self.v.config.sample_rate, ""
        self.ajustes = [SynthesisConfig(speaker_id=cfg["piper_hablante"])] if self.v.config.num_speakers > 1 else []

    def __call__(self, frase):
        for c in self.v.synthesize(frase, *self.ajustes):
            yield c.audio_int16_bytes


VOCES_POCKET = ("charles", "paul", "george", "michael", "peter_yearsley", "stuart_bell", "javert", "bill_boerst", "jean", "marius",
                "anna", "vera", "jane", "mary", "eve", "alba", "lola")


class Pocket:
    """Pocket TTS (Kyutai): habla mientras genera. Voces del catálogo del modelo, con licencia libre.
    Michael trae además cuatro referencias suyas en español, una por ánimo (`animos/`): el modelo copia su entonación."""
    def __init__(self, cfg):
        os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
        import torch
        from pocket_tts import TTSModel
        if cfg["pocket"] not in VOCES_POCKET:
            raise ValueError(f"voz desconocida «{cfg['pocket']}»; elige una de: {', '.join(VOCES_POCKET)}")
        torch.set_num_threads(4)
        self.m = TTSModel.load_model(language="spanish", temp=cfg["expresividad"], quantize=True)      # int8: empieza antes y gasta menos
        self.animos = con_animos(cfg)
        self.estados = {a: self._estado(a) for a in ("normal", "bien", "mal", "serio")} if self.animos else \
            {"normal": self.m.get_state_for_audio_prompt(cfg["pocket"])}
        self.hz = self.m.sample_rate
        self.ritmo = cfg["velocidad"]
        v, tono = cfg["velocidad"], 2 ** (cfg["tono"] / 12)
        pausas = "silenceremove=stop_periods=-1:stop_duration=0.3:stop_threshold=-42dB"
        filtros = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
        if " rubberband " in filtros:
            self.filtro = f"{pausas},rubberband=tempo={v:.3f}:pitch={tono:.4f}:formant=preserved"
        else:                           # sin rubberband el tono arrastra un poco el timbre
            self.filtro = f"{pausas},asetrate={round(self.hz * tono)},aresample={self.hz},atempo={v / tono:.3f}"
        self.filtro += ",volume=23dB,alimiter=limit=0.95:attack=5:release=80:level=false"     # sale floja: la sube sin saturar

    @staticmethod
    def _estado(animo):
        from safetensors.torch import load_file
        e = {}
        for k, v in load_file(Path(__file__).with_name("animos") / f"michael-{animo}.safetensors").items():
            modulo, clave = k.split("/")
            e.setdefault(modulo, {})[clave] = v.float() if v.is_floating_point() else v     # se guardan a media precisión: ocupan la mitad
        return e

    def __call__(self, frase):
        from .clon import partes
        for animo, parte in partes(frase):
            for c in self.m.generate_audio_stream(self.estados.get(animo, self.estados["normal"]), parte):
                yield (c.numpy().clip(-1, 1) * 32767).astype(np.int16).tobytes()


class Clonada:
    """Voz a partir de una grabación (`voz_muestra`), con distintos ánimos. Corre en su propio proceso."""
    filtro, ritmo = "", 1

    def __init__(self, cfg):
        from .clon import HZ as hz, VozClonada
        self.hz, self.animos = hz, cfg["voz_animos"]
        self.v = VozClonada(cfg["voz_python"], cfg["voz_muestra"], cfg["voz_velocidad"], cfg["voz_modelo"], cfg["voz_pausa"],
                            cfg["voz_animos"], DATOS / "voces/estados")

    def __call__(self, frase):
        for c in self.v.synthesize(frase):
            yield c.audio_int16_bytes


# Emoticonos y otros símbolos que la voz lee como ruido. Fuera: °, €, ™ y las flechas, que se tratan aparte.
DIBUJOS = re.compile("[\U0001f000-\U0001faff\u2600-\u27bf\u2b00-\u2bff\ufe0f\u200d\u20e3]")


class Voz:
    def __init__(self, cfg, altavoz=None, pronuncia=None):
        self.cfg, self.pronuncia = cfg, pronuncia or (lambda t: t)
        self.salida = [f"--device={altavoz}"] if altavoz else []
        self.hablando = False       # está sonando
        self.activa = False         # tiene algo que decir, aunque esté en pausa
        self.desde = 0.0            # cuándo empezó a hablar
        self.fin = 0.0              # cuándo terminó de hablar
        self.texto = ""             # lo último que ha dicho, para reconocer su propio eco
        clase = Clonada if cfg["voz_muestra"] else Pocket if cfg["motor"] == "pocket" else Piper
        try:
            self.v = clase(cfg)
        except Exception as e:
            print(f"Voz {clase.__name__} no disponible ({e}); uso Piper", flush=True)
            self.v = Piper(cfg)
        self.procs, self.entrada = [], None
        self.atenuador = Atenuador(cfg.get("atenua", 25))
        self.callado = self.pausada = False
        self.t_pausa = None         # cuándo se ha cortado lo que sonaba

    def limpia(self, t):
        t = re.sub(r"```.*?```", " ", t, flags=re.S)
        t = re.sub(r"!?\[([^\]\n]+)\]\([^)\s]*\)", r"\1", t)                       # [texto](enlace)
        t = re.sub(r"https?://\S+?(?=[.,;:!?)\]»\"']*(?:\s|$))", "un enlace", t)
        t = re.sub(r"(?<=[^\s.,;:!?…])[ \t]*\n+(?=\s*(?:[-•*]|\d+[.)])\s|\n)", ".\n", t)     # cada punto de una lista, con su pausa
        t = re.sub(r"^\s*[-•*]\s+", "", t, flags=re.M)
        t = re.sub(r"(?<=\w)_(?=\w)", " ", t)                                     # mi_informe.pdf
        t = re.sub(r"\s*[→⇒➜]\s*", ", ", DIBUJOS.sub("", t))
        return re.sub(r"[*_`#>|]", "", t).strip(" \n\t,")

    def decir(self, texto):
        """Bloquea hasta terminar; `calla` lo corta y `pausa` lo deja esperando a `sigue`.
        `texto`: una cadena o frases que van llegando."""
        self.callado, self.activa, self.texto = False, True, ""
        trozos, audio, pos = self._genera(self._frases(texto) if isinstance(texto, str) else texto), bytearray(), 0
        try:
            while not self.callado:
                if self.pausada:
                    time.sleep(0.05)
                    continue
                acabado, pos = self._suena(trozos, audio, pos)
                if acabado:
                    break
        finally:
            trozos.close()              # deja de generar lo que ya no se va a oír
            self.calla()
            self.procs, self.entrada, self.activa = [], None, False

    def _frases(self, t):
        """Por frases: así `self.texto` va a la par de lo que suena y no toma por eco lo que diga el usuario."""
        return Locucion.FRASE.sub(r"\1\0", self.limpia(t)).split("\0")

    def _genera(self, frases):
        """El audio de cada frase, según se necesita."""
        dicho, tope = 0, self.cfg["hablar_max"]     # 0 = sin límite
        animo = ""                                  # el de la frase anterior: la marca vale hasta la siguiente
        for frase in frases:
            if self.callado:
                return
            frase = self.limpia(frase)
            if not getattr(self.v, "animos", None):
                frase = sin_animo(frase)
            else:
                frase, marcas = animo + frase.strip(), ANIMO.findall(frase)
                animo = f"[{marcas[-1].lower()}] " if marcas else animo
            if not re.search(r"\w", sin_animo(frase)):
                continue
            ultima = tope and dicho and dicho + len(frase) > tope
            if ultima:
                frase = "El resto está en pantalla."
            self.texto = f"{self.texto} {sin_animo(frase)}".strip()[-max(600, len(frase)):]      # lo reciente: lo demás ya no puede ser eco
            yield from self.v(self.pronuncia(frase))
            if ultima:
                return
            dicho += len(frase)

    def _suena(self, trozos, audio, pos):
        """Reproduce desde `pos` hasta el final, una pausa o un corte. Devuelve (acabado, por dónde va)."""
        self.procs, self.t_pausa, enviado, acaba = [], None, pos, 0.0
        por_s = 2 * self.v.hz * self.v.ritmo        # bytes sin filtrar que se oyen por segundo
        try:
            while not (self.callado or self.t_pausa):
                if enviado >= len(audio):
                    c = next(trozos, None)
                    if c is not None:
                        audio += c
                        continue
                    if self.procs:
                        self.entrada.close()
                        self.procs[-1].wait(timeout=90)
                    if not self.t_pausa:
                        return True, len(audio)
                    break
                if not self.procs:
                    self.atenuador.baja()
                    self._abre()
                    self.desde, self.hablando = time.time(), True
                    if self.t_pausa or self.callado:
                        break
                trozo = bytes(audio[enviado:enviado + 4096])
                self.entrada.write(trozo)
                self.entrada.flush()
                enviado += len(trozo)
                acaba = max(acaba, time.time()) + len(trozo) / por_s
        except (OSError, ValueError, subprocess.TimeoutExpired):
            if not self.t_pausa:
                return True, pos
        finally:
            self._mata()
            self.atenuador.sube()
            if self.hablando:
                self.fin, self.hablando = time.time(), False
        # Lo enviado va por delante de lo que ha sonado: se vuelve a donde iba, repitiendo un poco.
        falta = int((max(0, acaba - (self.t_pausa or time.time())) + 0.6) * por_s) & ~1
        return False, min(enviado, max(pos, enviado - falta))

    def pausa(self):
        self.pausada, self.t_pausa = True, time.time()
        self._mata()
        if self.hablando:
            self.fin, self.hablando = time.time(), False

    def sigue(self):
        self.pausada = False

    def _abre(self):
        pacat = ["pacat", f"--rate={self.v.hz}", "--channels=1", "--format=s16le", "--latency-msec=100", "--client-name=jarvis", *self.salida]
        nada = {"stderr": subprocess.DEVNULL}
        if not self.v.filtro:
            p = subprocess.Popen(pacat, stdin=subprocess.PIPE, **nada)
            self.procs, self.entrada = [p], p.stdin
            return
        crudo = ["-f", "s16le", "-ar", str(self.v.hz), "-ac", "1"]
        f = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-fflags", "nobuffer", "-probesize", "32", "-analyzeduration", "0", *crudo, "-i", "-",
                              "-af", self.v.filtro, *crudo, "-flush_packets", "1", "-"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, **nada)
        p = subprocess.Popen(pacat, stdin=f.stdout, **nada)
        f.stdout.close()
        self.procs, self.entrada = [f, p], f.stdin

    def calla(self):
        self.callado = True
        self._mata()
        self.atenuador.sube()

    def _mata(self):
        for p in list(self.procs):
            if p.poll() is None:
                p.kill()

    def pitido(self):
        t = np.arange(int(HZ * 0.09)) / HZ
        s = (np.sin(2 * np.pi * 880 * t) * np.hanning(len(t)) * 5000).astype(np.int16).tobytes()
        try:
            p = subprocess.Popen(["pacat", "--rate=16000", "--channels=1", "--format=s16le", *self.salida], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
            p.stdin.write(s)
            p.stdin.close()
            threading.Thread(target=p.wait, daemon=True).start()
        except OSError:
            pass


class Locucion:
    """Dice una respuesta mientras se escribe: recibe trozos de texto y habla por frases."""
    FRASE = re.compile(r"(.{12,}?[.!?…:])(?=\s)", re.S)

    def __init__(self, voz, al_anotar=lambda t: t.partition("]]")[2].lstrip()):
        self.al_anotar = al_anotar
        self.q, self.resto, self.todo = queue.Queue(), "", ""
        self.hilo = threading.Thread(target=voz.decir, args=(iter(self.q.get, None),), daemon=True)
        self.hilo.start()

    def __call__(self, trozo):
        self.resto += trozo
        self.todo += trozo
        if self.resto.lstrip().startswith("[["):        # nota de pronunciación: no se dice
            if "]]" not in self.resto:
                return
            self.resto = self.al_anotar(self.resto.lstrip())
        while m := self.FRASE.match(self.resto):
            self.q.put(m[1].strip())
            self.resto = self.resto[m.end():].lstrip()

    def termina(self):
        """Dice lo que falte y espera a que acabe."""
        if self.resto.strip():
            self.q.put(self.resto.strip())
        self.q.put(None)
        self.hilo.join()
