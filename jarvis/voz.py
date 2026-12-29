"""Oír y hablar: openWakeWord + Whisper + Piper, con audio por PipeWire/PulseAudio."""
import os
import re
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

from .config import CONFIG, DATOS, sin_animo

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
        if self.n % 3:
            return None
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

    `n` es el núcleo: pausado(), atento(), ocupado, despierta(), oye_voz(segundos, volumen), oye(audio, desde), tic(hay_voz)."""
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
        frase = self.seg.mete(x, 0.45 if self.n.ocupado else self.cfg["silencio_s"])
        if frase is not None:
            self.n.oye(frase, time.time() - len(frase) / HZ + 0.5)
        elif self.seg.segundos:
            self.n.oye_voz(self.seg.segundos, nivel(np.concatenate(self.seg.trozos[-6:]).astype(np.float32) / 32768))
        self.n.tic(bool(self.seg.segundos))


def prueba_micro(cfg):
    """Muestra en vivo cuánto se parece lo que dices a la palabra clave."""
    o = Oido(cfg, None)
    print(f"Di «hey Jarvis» o «hey Claude». Ctrl+C para salir.")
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
FIREFOX = re.compile(r"\b(?:fire|fair|fay|fake|face|fei|fai)[ -]?(?:fox|folks|box)\w*|\btypho[xp]s?\b", re.I)
# Parakeet no deja fijar el idioma: una orden corta a veces le suena a inglés.
INGLES = re.compile(r"\b(the|that|that's|this|it's|i|i'm|i've|you|my|for|with|and|been|well|what|see|bye|yeah|guys|having|have|they|us|so|to|of|is)\b", re.I)


class Dicho(str):
    """Una frase oída, con la versión del otro transcriptor (`otra`) si no coinciden."""
    otra = ""

    def __new__(cls, t, otra=""):
        s = super().__new__(cls, t)
        s.otra = otra
        return s


def elige(a, b):
    """Junta lo que han entendido Parakeet (a) y Canary (b)."""
    a, b = (re.sub(r"([¿¡])\s+", r"\1", FIREFOX.sub("Firefox", t)).strip() for t in (a, b))
    if not a or REPETIDO.search(a):     # Parakeet calla con el ruido; Canary se inventa cosas
        return Dicho("")
    if b and not REPETIDO.search(b) and INGLES.search(a) and not INGLES.search(b):
        a, b = b, ""
    iguales = re.findall(r"\w+", a.lower()) == re.findall(r"\w+", b.lower())
    return Dicho(a, "" if iguales or REPETIDO.search(b) else b)


class Transcriptor:
    def __init__(self, cfg):
        from faster_whisper import WhisperModel
        self.cfg, self.doble = cfg, None
        self.m = WhisperModel(cfg["whisper"], device="cpu", compute_type="int8", cpu_threads=4,
                              download_root=str(DATOS / "whisper"), local_files_only=True)
        if cfg["motor"] == "doble":
            try:
                self.doble = carga_doble()
            except Exception as e:
                print("transcriptor:", repr(e)[:200], "· uso solo Whisper", flush=True)

    def nombre(self, audio):
        """Whisper, al que se le puede decir que espere oír «Jarvis»."""
        segs, _ = self.m.transcribe(audio, language="es", beam_size=2, hotwords="Jarvis, Claude, Firefox",
                                    condition_on_previous_text=False, without_timestamps=True)
        return " ".join(s.text.strip() for s in segs
                        if not (s.no_speech_prob > 0.5 and s.avg_logprob < -0.6) and not INVENTADO.match(s.text) and not REPETIDO.search(s.text)).strip()

    def __call__(self, audio):
        if self.cfg["nube_url"]:
            try:
                return Dicho(FIREFOX.sub("Firefox", self.nube(audio)))
            except Exception as e:          # sin red o sin cuota: en el PC
                print("transcriptor externo:", repr(e)[:200], flush=True)
        if not self.doble:
            return Dicho(self.nombre(audio))
        a, b = self.doble
        t = a.recognize(audio, sample_rate=HZ)
        return elige(t, b.recognize(audio, sample_rate=HZ, language="es", target_language="es") if t.strip() else "")

    def nube(self, audio):
        import io
        import wave

        import requests
        clave = CLAVE_VOZ.read_text().strip()
        f = io.BytesIO()
        with wave.open(f, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(HZ)
            w.writeframes((audio * 32767).clip(-32768, 32767).astype(np.int16).tobytes())
        r = requests.post(self.cfg["nube_url"].rstrip("/") + "/audio/transcriptions", timeout=(3, 6), allow_redirects=False,
                          headers={"Authorization": "Bearer " + clave}, files={"file": ("voz.wav", f.getvalue(), "audio/wav")},
                          data={"model": self.cfg["nube_modelo"], "language": "es", "temperature": "0",
                                "prompt": "Órdenes a Jarvis: abre Firefox, Spotify, YouTube."})
        r.raise_for_status()
        t = r.json()["text"].strip()
        return "" if INVENTADO.match(t) or REPETIDO.search(t) else t


def carga_doble():
    """Los dos transcriptores locales. Tira de lo ya descargado; si falta, lo descarga."""
    import onnx_asr
    import onnxruntime
    op = onnxruntime.SessionOptions()
    op.intra_op_num_threads = 4
    return [onnx_asr.load_model(m, quantization="int8", sess_options=op) for m in ("nemo-parakeet-tdt-0.6b-v3", "nemo-canary-1b-v2")]


class Voz:
    def __init__(self, cfg, altavoz=None):
        from piper_tts import PiperVoice
        self.cfg = cfg
        self.salida = [f"--device={altavoz}"] if altavoz else []
        self.hablando = False
        self.desde = 0.0            # cuándo empezó a hablar
        self.fin = 0.0              # cuándo terminó de hablar
        self.texto = ""             # lo último que ha dicho, para reconocer su propio eco
        self.v = None
        if cfg["voz_muestra"]:
            from .clon import VozClonada
            try:
                self.v = VozClonada(cfg["voz_python"], cfg["voz_muestra"], cfg["voz_velocidad"], cfg["voz_modelo"], cfg["voz_pausa"],
                                     cfg["voz_animos"], DATOS / "voces/estados")
            except OSError as e:
                print("voz:", e, "· uso la normal", flush=True)
        self.ajustes = []
        if not self.v:
            self.v = PiperVoice.load(str(DATOS / "voces" / f"{cfg['piper']}.onnx"))
            if self.v.config.num_speakers > 1:
                from piper_tts import SynthesisConfig
                self.ajustes = [SynthesisConfig(speaker_id=cfg["piper_hablante"])]
        self.p = None
        self.callado = self.pausada = self.activa = False

    def limpia(self, t):
        t = re.sub(r"```.*?```", " ", t, flags=re.S)
        t = re.sub(r"https?://\S+", "un enlace", t)
        t = re.sub(r"[*_`#>|]", "", t)
        if len(t) > self.cfg["hablar_max"]:
            t = t[:self.cfg["hablar_max"]].rsplit(" ", 1)[0] + "… El resto está en pantalla."
        return t.strip()

    def decir(self, texto):
        """Bloquea hasta terminar; `calla` lo corta y `pausa` lo deja esperando a `sigue`."""
        self.callado = False
        texto = self.limpia(texto)
        if not texto:
            return
        self.texto, self.activa = sin_animo(texto), True
        if not getattr(self.v, "animos", None):
            texto = self.texto
        frases, audio, pos = iter(self.v.synthesize(texto, *self.ajustes)), bytearray(), 0
        try:
            while not self.callado:
                if self.pausada:
                    time.sleep(0.05)
                    continue
                acabado, pos = self._suena(frases, audio, pos)
                if acabado:
                    break
        finally:
            if hasattr(frases, "close"):
                frases.close()          # deja de generar lo que ya no se va a oír
            self.calla()
            self.p = None
            self.activa = False

    def _suena(self, frases, audio, pos):
        """Reproduce desde `pos` hasta el final, una pausa o un corte. Devuelve (acabado, por dónde va)."""
        p, enviado, hz, t0 = None, pos, self.v.config.sample_rate, time.time()
        self.desde, self.hablando = t0, True
        try:
            while not (self.callado or self.pausada):
                if enviado >= len(audio):
                    c = next(frases, None)
                    if c is None:
                        if p:
                            p.stdin.close()
                            p.wait(timeout=60)
                        if not self.pausada:
                            return True, len(audio)
                        break
                    audio += c.audio_int16_bytes
                    continue
                if not p:
                    p = self.p = subprocess.Popen(["pacat", f"--rate={hz}", "--channels=1", "--format=s16le",
                                                   "--client-name=jarvis", *self.salida], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
                    t0 = time.time()
                trozo = bytes(audio[enviado:enviado + 4096])
                p.stdin.write(trozo)
                enviado += len(trozo)       # puede ser menor: aún se está generando el resto
        except (OSError, ValueError, subprocess.TimeoutExpired):
            if not self.pausada:
                return True, pos
        finally:
            if p and p.poll() is None:
                p.kill()
            self.fin, self.hablando = time.time(), False
        # Lo enviado va por delante de lo que ha sonado: se calcula por tiempo y se repite un poco.
        sonado = max(0, int((time.time() - t0 - 0.6) * hz)) * 2 if p else 0
        return False, min(pos + sonado, len(audio))

    def pausa(self):
        self.pausada = True
        p = self.p
        if p and p.poll() is None:
            p.kill()

    def sigue(self):
        self.pausada = False

    def calla(self):
        self.callado = True
        p = self.p
        if p and p.poll() is None:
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
