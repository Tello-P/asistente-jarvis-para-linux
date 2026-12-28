"""Oír y hablar: openWakeWord + Whisper + Piper, con audio por PipeWire/PulseAudio."""
import queue
import re
import subprocess
import threading
import time

import numpy as np

from .config import DATOS

HZ, TROZO = 16000, 1280      # 80 ms, lo que pide openWakeWord


def silencio_final(audio):
    """(ha hablado, segundos de silencio al final) según Silero VAD."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    ts = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=100, speech_pad_ms=0, min_speech_duration_ms=120))
    return (True, (len(audio) - ts[-1]["end"]) / HZ) if ts else (False, len(audio) / HZ)


class Oido:
    """Hilo que siempre lee el micro. `pedir_frase` graba sin palabra clave."""
    def __init__(self, cfg, al_despertar, al_oir):
        from openwakeword.model import Model
        self.cfg, self.al_despertar, self.al_oir = cfg, al_despertar, al_oir
        self.wake = Model(wakeword_models=[str(DATOS / "oww" / f"{cfg['palabra_clave']}.onnx")], inference_framework="onnx",
                          melspec_model_path=str(DATOS / "oww/melspectrogram.onnx"),
                          embedding_model_path=str(DATOS / "oww/embedding_model.onnx"))
        self.peticiones = queue.Queue()
        self.aborta = threading.Event()
        self.p = None

    def arranca(self):
        threading.Thread(target=self._bucle, daemon=True).start()

    def pedir_frase(self, destino):
        self.aborta.clear()
        self.peticiones.put(destino)

    def _lee(self):
        while True:
            if not self.p or self.p.poll() is not None:
                self.p = subprocess.Popen(["parec", "--rate=16000", "--channels=1", "--format=s16le", "--latency-msec=80",
                                           "--client-name=jarvis"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            b = self.p.stdout.read(TROZO * 2)
            if len(b) == TROZO * 2:
                return np.frombuffer(b, np.int16)
            self.p.wait()
            time.sleep(2)           # sin servidor de audio: reintenta

    def _graba(self, inicio_s=6):
        trozos, hablado = [], False
        while not self.aborta.is_set():
            trozos.append(self._lee())
            dur = len(trozos) * TROZO / HZ
            if len(trozos) % 3:
                continue
            cola = np.concatenate(trozos[-38:]).astype(np.float32) / 32768      # últimos 3 s
            voz, sil = silencio_final(cola)
            hablado |= voz
            if hablado and sil >= self.cfg["silencio_s"] or dur >= self.cfg["max_frase_s"]:
                break
            if not hablado and dur >= inicio_s:
                return None
        else:
            return None
        return np.concatenate(trozos).astype(np.float32) / 32768 if hablado else None

    def _bucle(self):
        while True:
            try:
                x = self._lee()
                try:
                    destino = self.peticiones.get_nowait()
                except queue.Empty:
                    destino = None
                if destino:
                    destino(self._graba())
                    self.wake.reset()
                    continue
                if max(self.wake.predict(x).values()) >= self.cfg["umbral"]:
                    self.wake.reset()
                    self.al_despertar()     # si había tarea la para, y eso activa `aborta`
                    self.aborta.clear()
                    self.al_oir(self._graba())
                    self.wake.reset()
            except Exception as e:
                print("oído:", repr(e), flush=True)
                time.sleep(1)


def prueba_micro(cfg):
    """Muestra en vivo cuánto se parece lo que dices a la palabra clave."""
    o = Oido(cfg, None, None)
    print(f"Di «hey Jarvis» con pronunciación inglesa. Se activa desde {cfg['umbral']}. Ctrl+C para salir.")
    pico, n = 0.0, 0
    try:
        while True:
            x = o._lee()
            pico, n = max(pico, float(max(o.wake.predict(x).values()))), n + 1
            if n % 12 == 0:
                print(f"volumen {int(abs(x.astype(int)).max()):5}  parecido {pico:.2f} {'ACTIVADO' if pico >= cfg['umbral'] else ''}", flush=True)
                pico = 0.0
    except KeyboardInterrupt:
        o.p.kill()


class Transcriptor:
    def __init__(self, cfg):
        from faster_whisper import WhisperModel
        self.m = WhisperModel(cfg["whisper"], device="cpu", compute_type="int8", cpu_threads=4,
                              download_root=str(DATOS / "whisper"), local_files_only=True)

    def __call__(self, audio):
        segs, _ = self.m.transcribe(audio, language="es", beam_size=2, hotwords="Jarvis, Claude, Firefox",
                                    condition_on_previous_text=False, without_timestamps=True)
        return " ".join(s.text.strip() for s in segs if s.no_speech_prob < 0.8).strip()


class Voz:
    def __init__(self, cfg):
        from piper_tts import PiperVoice
        self.cfg = cfg
        self.v = PiperVoice.load(str(DATOS / "voces" / f"{cfg['piper']}.onnx"))
        self.p = None
        self.callado = False

    def limpia(self, t):
        t = re.sub(r"```.*?```", " ", t, flags=re.S)
        t = re.sub(r"https?://\S+", "un enlace", t)
        t = re.sub(r"[*_`#>|]", "", t)
        if len(t) > self.cfg["hablar_max"]:
            t = t[:self.cfg["hablar_max"]].rsplit(" ", 1)[0] + "… El resto está en pantalla."
        return t.strip()

    def decir(self, texto):
        """Bloquea hasta terminar; `calla` lo corta."""
        self.callado = False
        texto = self.limpia(texto)
        if not texto:
            return
        try:
            for c in self.v.synthesize(texto):
                if self.callado:
                    break
                if not self.p:
                    self.p = subprocess.Popen(["pacat", f"--rate={c.sample_rate}", "--channels=1", "--format=s16le",
                                               "--client-name=jarvis"], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
                self.p.stdin.write(c.audio_int16_bytes)
            if self.p and not self.callado:
                self.p.stdin.close()
                self.p.wait(timeout=60)
        except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
            pass
        finally:
            self.calla()
            self.p = None

    def calla(self):
        self.callado = True
        p = self.p
        if p and p.poll() is None:
            p.kill()

    @staticmethod
    def pitido():
        t = np.arange(int(HZ * 0.09)) / HZ
        s = (np.sin(2 * np.pi * 880 * t) * np.hanning(len(t)) * 5000).astype(np.int16).tobytes()
        try:
            p = subprocess.Popen(["pacat", "--rate=16000", "--channels=1", "--format=s16le"], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
            p.stdin.write(s)
            p.stdin.close()
            threading.Thread(target=p.wait, daemon=True).start()
        except OSError:
            pass
