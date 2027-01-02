"""Reconoce si quien habla es el usuario, con una huella de su voz que no sale del PC."""
import threading

import numpy as np

from .config import DATOS

MODELO = DATOS / "quien" / "resnet34.onnx"
HUELLA = DATOS / "mi_voz.npy"
URL = "https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM/resolve/main/voxceleb_resnet34_LM.onnx"
SUMA = "7bb2f06e9df17cdf1ef14ee8a15ab08ed28e8d0ef5054ee135741560df2ec068"
HZ = 16000


class Quien:
    def __init__(self, umbral):
        self.umbral, self.s, self.lock = umbral, None, threading.Lock()
        self.huella = self._guardada()
        self.muestras = None            # audios que se van juntando al aprender

    @staticmethod
    def _guardada():
        if not HUELLA.exists():
            return None
        try:
            h = np.load(HUELLA)
            if h.ndim == 1 and np.isfinite(h).all():
                return h
        except (OSError, ValueError, EOFError):
            pass
        print("La huella de tu voz está estropeada: di «aprende mi voz» para repetirla. Mientras, atiendo a cualquiera", flush=True)
        return None

    def _carga(self):
        with self.lock:
            if not self.s:
                import onnxruntime as rt
                o = rt.SessionOptions()
                o.intra_op_num_threads = 2
                self.s = rt.InferenceSession(str(MODELO), o, providers=["CPUExecutionProvider"])
        return self.s

    def vector(self, audio):
        import kaldi_native_fbank as k
        fuerte = np.where(np.abs(audio) > 0.15 * np.abs(audio).max())[0]
        audio = audio[fuerte[0]:fuerte[-1] + 1]
        o = k.FbankOptions()
        o.frame_opts.samp_freq, o.frame_opts.dither, o.frame_opts.window_type = HZ, 0, "hamming"
        o.mel_opts.num_bins = 80
        f = k.OnlineFbank(o)
        f.accept_waveform(HZ, (audio * 32768).tolist())
        f.input_finished()
        m = np.array([f.get_frame(i) for i in range(f.num_frames_ready)], np.float32)
        s = self._carga()
        v = s.run(None, {s.get_inputs()[0].name: (m - m.mean(0))[None]})[0][0]
        return v / np.linalg.norm(v), len(audio) / HZ

    def es_el(self, audio):
        """¿Es el usuario? Sin huella guardada, todos valen."""
        if self.huella is None:
            return True
        try:
            v, s = self.vector(audio)
        except Exception as e:
            print("quién habla:", repr(e), flush=True)
            return True                 # si falla el reconocimiento, no dejar al usuario sin Jarvis
        # En menos de 1 s hay poca voz que comparar: se exige menos.
        return float(v @ self.huella) >= self.umbral * (1 if s >= 1 else 0.6)

    # ---- aprender ----
    def empieza(self):
        self.muestras = []

    def añade(self, audio):
        """Suma una frase. Devuelve los segundos que faltan; al llegar a 0 guarda la huella."""
        if len(audio) >= HZ:            # en menos de 1 s no hay voz que medir: no cuenta
            self.muestras.append(audio)
        falta = 15 - sum(map(len, self.muestras)) / HZ
        if falta > 0:
            return falta
        vs = [self.vector(a)[0] for a in self.muestras]
        self.muestras = None
        h = np.mean(vs, axis=0)
        h /= np.linalg.norm(h)
        # Fuera las frases que no se parecen al resto (otra persona, un ruido).
        vs = [v for v in vs if v @ h > 0.4] or vs
        h = np.mean(vs, axis=0)
        self.huella = (h / np.linalg.norm(h)).astype(np.float32)
        HUELLA.touch(mode=0o600)
        np.save(HUELLA, self.huella)
        return 0

    def olvida(self):
        self.huella = self.muestras = None
        HUELLA.unlink(missing_ok=True)
