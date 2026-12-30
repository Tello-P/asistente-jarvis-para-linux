"""Oír y hablar: openWakeWord + Whisper + Piper, con audio por PipeWire/PulseAudio."""
import os
import queue
import re
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

from .config import DATOS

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


class CancelaEco:
    """Micro y altavoz virtuales que restan la voz de Jarvis de lo que oye el micro."""
    MICRO, VOZ = "jarvis_micro", "jarvis_voz"

    def __init__(self):
        self.modulo = None

    @staticmethod
    def _pactl(*a):
        r = subprocess.run(["pactl", *a], capture_output=True, text=True, timeout=8)
        return r.stdout.strip() if r.returncode == 0 else None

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
        if self.n % 2:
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
class Espanol:
    """«Hey Jarvis» con acento español: red pequeña sobre las características que ya calcula openWakeWord."""
    def __init__(self, ruta=Path(__file__).with_name("hey_jarvis_es.npz")):
        with np.load(ruta) as d:
            self.mu, self.sd, self.w1, self.b1, self.w2, self.b2 = (d[k] for k in ("mu", "sd", "w1", "b1", "w2", "b2"))

    def __call__(self, rasgos):
        """rasgos: las últimas 16 tramas de 96 valores (1,3 s). Devuelve 0..1."""
        x = (np.asarray(rasgos, np.float32).reshape(-1) - self.mu) / self.sd
        z = np.maximum(x @ self.w1 + self.b1, 0) @ self.w2 + self.b2
        return float(1 / (1 + np.exp(-np.clip(z[0], -50, 50))))


class Oido:
    """Hilo que siempre lee el micro. Dormido solo busca la palabra clave; con la
    conversación abierta o Jarvis trabajando, entrega cada frase que oye.

    `n` es el núcleo: atento(), ocupado, despierta(), oye_voz(segundos, volumen, audio), oye(audio, desde), tic(hay_voz)."""
    def __init__(self, cfg, n, micro=None):
        from openwakeword.model import Model
        self.cfg, self.n, self.micro = cfg, n, micro
        self.wake = Model(wakeword_models=[str(DATOS / "oww" / f"{cfg['palabra_clave']}.onnx")], inference_framework="onnx",
                          melspec_model_path=str(DATOS / "oww/melspectrogram.onnx"),
                          embedding_model_path=str(DATOS / "oww/embedding_model.onnx"))
        self.seg = Segmentador(cfg)
        self.es = Espanol() if cfg["espanol"] else None
        self.p = None

    def arranca(self):
        threading.Thread(target=self._bucle, daemon=True).start()

    def parecido(self, x):
        """(inglés, español) para este trozo de audio."""
        en = float(max(self.wake.predict(x).values()))
        return en, self.es(self.wake.preprocessor.get_features(16)) if self.es else 0.0

    def despierta(self, en, es):
        return en >= self.cfg["umbral"] or es >= self.cfg["umbral_es"]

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
                self._paso(self._lee())
            except Exception as e:
                print("oído:", repr(e), flush=True)
                time.sleep(1)

    def _paso(self, x):
        if self.despierta(*self.parecido(x)):
            self.wake.reset()
            self.seg.reinicia()     # «hey Jarvis» no forma parte de la orden
            self.n.despierta()
            return
        if not self.n.atento():
            if self.seg.trozos:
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
    print(f"Di «hey Jarvis». Se activa desde {cfg['umbral']} en inglés o {cfg['umbral_es']} en español. Ctrl+C para salir.")
    en, es, n = 0.0, 0.0, 0
    try:
        while True:
            x = o._lee()
            a, b = o.parecido(x)
            en, es, n = max(en, a), max(es, b), n + 1
            if n % 12 == 0:
                print(f"volumen {int(abs(x.astype(int)).max()):5}  inglés {en:.2f}  español {es:.2f} {'ACTIVADO' if o.despierta(en, es) else ''}", flush=True)
                en = es = 0.0
    except KeyboardInterrupt:
        o.p.kill()


# Lo que Whisper se inventa cuando solo hay ruido.
INVENTADO = re.compile(r"\W*(¡?suscr[ií]b\w+|subt[ií]tulos|gracias por ver|amara\.org|m[uú]sica\W*$)", re.I)


class Whisper:
    def __init__(self, cfg):
        from faster_whisper import WhisperModel
        self.m = WhisperModel(cfg["whisper"], device="cpu", compute_type="int8", cpu_threads=4,
                              download_root=str(DATOS / "whisper"), local_files_only=True)

    def __call__(self, audio):
        segs, _ = self.m.transcribe(audio, language="es", beam_size=2, hotwords="Jarvis, Claude, Firefox",
                                    condition_on_previous_text=False, without_timestamps=True)
        return " ".join(s.text.strip() for s in segs
                        if not (s.no_speech_prob > 0.5 and s.avg_logprob < -0.6) and not INVENTADO.match(s.text)).strip()


PARAKEET = "nemo-parakeet-tdt-0.6b-v3"
RUIDO = re.compile(r"^\W*(?:(?:m+\W?h*m+|uh+|um+|hm+|yeah|okay|thank you|bye)\b\W*)+", re.I)      # lo que saca del ruido


class Parakeet:
    def __init__(self, cfg):
        import onnx_asr
        import onnxruntime as rt
        o = rt.SessionOptions()
        o.intra_op_num_threads = 4
        self.m = onnx_asr.load_model(PARAKEET, str(DATOS / "parakeet"), quantization="int8", sess_options=o,
                                     providers=["CPUExecutionProvider"])

    def __call__(self, audio):
        t = self.m.recognize(np.asarray(audio, np.float32), sample_rate=HZ).strip()
        t = RUIDO.sub("", t)
        return t if re.search(r"\w{2}", t) else ""


def Transcriptor(cfg):
    if cfg["oido"] == "parakeet":
        try:
            return Parakeet(cfg)
        except Exception as e:
            print(f"Parakeet no disponible ({e}); uso Whisper", flush=True)
    return Whisper(cfg)


class Escucha:
    """El transcriptor, que suelta la memoria cuando nadie lo usa y vuelve al despertar."""
    def __init__(self, cfg):
        self.cfg, self.m, self.lock, self.usado = cfg, Transcriptor(cfg), threading.Lock(), time.time()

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
    def __init__(self, cfg):
        from piper_tts import PiperVoice
        self.v = PiperVoice.load(str(DATOS / "voces" / f"{cfg['piper']}.onnx"))
        self.hz, self.filtro = self.v.config.sample_rate, ""

    def __call__(self, frase):
        for c in self.v.synthesize(frase):
            yield c.audio_int16_bytes


VOCES_POCKET = ("charles", "paul", "george", "michael", "peter_yearsley", "stuart_bell", "javert", "bill_boerst", "jean", "marius",
                "anna", "vera", "jane", "mary", "eve", "alba", "lola")


class Pocket:
    """Pocket TTS (Kyutai): habla mientras genera. Voces del catálogo del modelo, con licencia libre."""
    def __init__(self, cfg):
        os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
        import torch
        from pocket_tts import TTSModel
        if cfg["pocket"] not in VOCES_POCKET:
            raise ValueError(f"voz desconocida «{cfg['pocket']}»; elige una de: {', '.join(VOCES_POCKET)}")
        torch.set_num_threads(4)
        self.m = TTSModel.load_model(language="spanish", temp=cfg["expresividad"])
        self.estado = self.m.get_state_for_audio_prompt(cfg["pocket"])
        self.hz = self.m.sample_rate
        v, tono = cfg["velocidad"], 2 ** (cfg["tono"] / 12)
        pausas = "silenceremove=stop_periods=-1:stop_duration=0.3:stop_threshold=-42dB"
        filtros = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
        if " rubberband " in filtros:
            self.filtro = f"{pausas},rubberband=tempo={v:.3f}:pitch={tono:.4f}:formant=preserved"
        else:                           # sin rubberband el tono arrastra un poco el timbre
            self.filtro = f"{pausas},asetrate={round(self.hz * tono)},aresample={self.hz},atempo={v / tono:.3f}"

    def __call__(self, frase):
        for c in self.m.generate_audio_stream(self.estado, frase):
            yield (c.numpy().clip(-1, 1) * 32767).astype(np.int16).tobytes()


class Voz:
    def __init__(self, cfg, altavoz=None, pronuncia=None):
        self.cfg, self.pronuncia = cfg, pronuncia or (lambda t: t)
        self.salida = [f"--device={altavoz}"] if altavoz else []
        self.hablando = False
        self.desde = 0.0            # cuándo empezó a hablar
        self.fin = 0.0              # cuándo terminó de hablar
        self.texto = ""             # lo último que ha dicho, para reconocer su propio eco
        self.reserva = None
        try:
            self.v = Pocket(cfg) if cfg["motor"] == "pocket" else Piper(cfg)
        except Exception as e:
            print(f"Voz Pocket no disponible ({e}); uso Piper", flush=True)
            self.v = Piper(cfg)
        self.procs, self.entrada = [], None
        self.callado = False

    def limpia(self, t):
        t = re.sub(r"```.*?```", " ", t, flags=re.S)
        t = re.sub(r"https?://\S+", "un enlace", t)
        t = re.sub(r"[*_`#>|]", "", t)
        if len(t) > self.cfg["hablar_max"]:
            t = t[:self.cfg["hablar_max"]].rsplit(" ", 1)[0] + "… El resto está en pantalla."
        return t.strip()

    def decir(self, texto):
        """Bloquea hasta terminar; `calla` lo corta. `texto`: una cadena o frases que van llegando."""
        self.callado = False
        self.texto, dicho = "", 0
        try:
            for frase in [texto] if isinstance(texto, str) else texto:
                if self.callado:
                    break
                frase = self.limpia(frase)
                if not re.search(r"\w", frase):
                    continue
                if dicho and dicho + len(frase) > self.cfg["hablar_max"]:
                    frase, dicho = "El resto está en pantalla.", 10 ** 9
                self.texto = f"{self.texto} {frase}".strip()
                if not self.hablando:
                    self.desde, self.hablando = time.time(), True
                self._suena(self.pronuncia(frase))
                if dicho >= 10 ** 9:
                    break
                dicho += len(frase)
            if self.procs and not self.callado:
                self.entrada.close()
                self.procs[-1].wait(timeout=90)
        except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
            pass
        finally:
            self.calla()
            self.procs, self.entrada = [], None
            if self.hablando:
                self.fin, self.hablando = time.time(), False

    def _suena(self, frase):
        for trozo in self.v(frase):
            if self.callado:
                return
            if not self.procs:
                self._abre()
            self.entrada.write(trozo)
            self.entrada.flush()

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
        for p in self.procs:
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
