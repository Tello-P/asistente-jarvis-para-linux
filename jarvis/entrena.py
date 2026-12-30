"""Aprende tu voz: graba «hey Jarvis» y «hey Claude» cerca y lejos y ajusta un detector solo para ti.

Todo queda en DATOS/entrena y DATOS/mi_voz.npz: nada sale del PC. Lo único que se descarga
son ejemplos ya procesados de voz, música y ruido, para aprender a qué no debe reaccionar."""
import subprocess
import sys
import time
import urllib.request

import numpy as np

from .config import DATOS, cargar

NEGATIVOS = "https://huggingface.co/datasets/davidscripka/openwakeword_features/resolve/main/validation_set_features.npy"
CARPETA, MODELO = DATOS / "entrena", DATOS / "mi_voz.npz"
HZ, VENTANA = 16000, 16
FRASES = ("Hey Jarvis", "Hey Claude")
SITIOS = (("Quédate cerca del ordenador.", 4), ("Ahora aléjate un par de metros.", 4), ("Ahora ponte lo más lejos desde donde me hablarías.", 4))
MAX_FALSAS_H = 0.5              # activaciones por error admitidas por hora


# ---- aprender ----
def ventanas(f, i):
    return f[np.asarray(i)[:, None] + np.arange(VENTANA)].reshape(len(i), -1).astype(np.float32)


def varia(voz, ruido, r, n=int(HZ * 2.5)):
    """Una variante de tu grabación: otra velocidad, volumen y ruido, acabando justo antes del final."""
    from scipy.signal import resample_poly
    s = resample_poly(voz.astype(np.float32), 100, int(r.integers(92, 109))) * 10 ** r.uniform(-0.35, 0.2)
    fin = n - int(r.integers(800, 5600))
    s = s[-fin:]
    z = np.zeros(n, np.float32)
    z[fin - len(s):fin] = s
    if len(ruido) > n:
        i = int(r.integers(0, len(ruido) - n))
        z += ruido[i:i + n].astype(np.float32) * r.uniform(0.3, 1.2)
    return z.clip(-32768, 32767).astype(np.int16)


def ajusta(pos, neg, banco, semilla=0):
    """Red pequeña que separa tus frases (pos) de lo demás. `banco`: tramas (T, 96) de audio ajeno."""
    from sklearn.neural_network import MLPClassifier
    r = np.random.default_rng(semilla)
    duros = ventanas(banco, r.choice(len(banco) - VENTANA, min(16000, len(banco) - VENTANA), replace=False))
    mu, sd = duros.mean(0), duros.std(0) + 1e-3
    for ronda in range(3):
        n = len(neg) + len(duros)
        k = max(1, round(0.25 * n / len(pos)))
        x = np.concatenate([np.repeat(pos, k, 0), neg, duros])
        y = np.r_[np.ones(k * len(pos)), np.zeros(n)]
        m = MLPClassifier((32,), alpha=0.3, learning_rate_init=8e-4, batch_size=256, max_iter=8, random_state=semilla)
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            m.fit((x - mu) / sd, y)
        red = {"mu": mu, "sd": sd, "w1": m.coefs_[0], "b1": m.intercepts_[0], "w2": m.coefs_[1], "b2": m.intercepts_[1]}
        red = {a: b.astype(np.float32) for a, b in red.items()}
        if ronda < 2:           # insiste en lo ajeno que más se le parece
            s = recorre(red, banco, 2)
            duros = np.concatenate([duros, ventanas(banco, np.argsort(s)[-3000:] * 2)])
    return red


def puntua(red, x):
    z = np.maximum((x - red["mu"]) / red["sd"] @ red["w1"] + red["b1"], 0) @ red["w2"] + red["b2"]
    return 1 / (1 + np.exp(-np.clip(z[:, 0], -50, 50)))


def recorre(red, f, paso=1):
    i = np.arange(0, len(f) - VENTANA, paso)
    return np.concatenate([puntua(red, ventanas(f, i[a:a + 20000])) for a in range(0, len(i), 20000)])


def elige_umbral(s, maximo=MAX_FALSAS_H):
    """El umbral más bajo que no pasa de `maximo` activaciones falsas por hora."""
    horas = len(s) * 0.08 / 3600
    for u in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.98, 0.99):
        i = np.flatnonzero(s >= u)
        falsas = 0 if len(i) == 0 else 1 + int((np.diff(i) > 25).sum())
        if falsas / horas <= maximo:
            return u, falsas / horas
    return None, None


# ---- grabar ----
class Micro:
    def __init__(self):
        fuentes = subprocess.run(["pactl", "list", "short", "sources"], capture_output=True, text=True).stdout
        d = ["--device=jarvis_micro"] if "jarvis_micro" in fuentes else []      # lo mismo que oye Jarvis
        self.p = subprocess.Popen(["parec", "--rate=16000", "--channels=1", "--format=s16le", "--latency-msec=80", *d], stdout=subprocess.PIPE)

    def graba(self, s):
        self.vacia()
        return np.frombuffer(self.p.stdout.read(int(HZ * s) * 2), np.int16)

    def vacia(self):
        """Tira lo acumulado mientras no se leía."""
        import fcntl
        import os
        fd = self.p.stdout.fileno()
        modo = fcntl.fcntl(fd, fcntl.F_GETFL)
        fcntl.fcntl(fd, fcntl.F_SETFL, modo | os.O_NONBLOCK)
        try:
            while self.p.stdout.read(65536):
                pass
        finally:
            fcntl.fcntl(fd, fcntl.F_SETFL, modo)


def recorta(a):
    """Solo la frase, o None si no se ha oído voz."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    ts = get_speech_timestamps(a.astype(np.float32) / 32768, VadOptions(threshold=0.35, min_silence_duration_ms=300, speech_pad_ms=60, min_speech_duration_ms=150))
    if not ts or ts[-1]["end"] - ts[0]["start"] < 0.25 * HZ:
        return None
    return a[ts[0]["start"]:ts[-1]["end"]]


def sesion(voz, di):
    mic = Micro()
    try:
        di("Vamos a grabar tu voz. Primero, quince segundos sin hablar, para aprender el ruido de la habitación.")
        ruido = mic.graba(15)
        clips = []
        for sitio, veces in SITIOS:
            di(sitio + " Tienes cinco segundos.")
            time.sleep(5)
            for frase in FRASES:
                di(f"Después de cada pitido, di: {frase}.")
                buenas = intentos = 0
                while buenas < veces and intentos < veces + 3:
                    intentos += 1
                    voz.pitido()
                    time.sleep(0.35)
                    c = recorta(mic.graba(2.4))
                    if c is None:
                        di("No te he oído. Otra vez.")
                        continue
                    clips.append(c)
                    buenas += 1
                    print(f"  {frase}: {buenas}/{veces}", flush=True)
        di("Por último, habla con normalidad veinte segundos, de lo que quieras, sin decir Jarvis ni Claude.")
        charla = mic.graba(20)
        return clips, ruido, charla
    finally:
        mic.p.kill()


def descarga():
    f = CARPETA / "neg.npy"
    if not f.exists():
        print("Descargo los ejemplos de ruido y voz ajena (177 MB, solo la primera vez)…", flush=True)
        t = f.with_suffix(".tmp")
        urllib.request.urlretrieve(NEGATIVOS, t)
        t.rename(f)
    return np.load(f, mmap_mode="r")


def rasgos():
    from openwakeword.utils import AudioFeatures
    af = AudioFeatures(melspec_model_path=str(DATOS / "oww/melspectrogram.onnx"),
                       embedding_model_path=str(DATOS / "oww/embedding_model.onnx"), inference_framework="onnx", ncpu=2)
    return lambda x: af.embed_clips(np.stack(x), batch_size=64, ncpu=2).astype(np.float32)


def aprende(clips, ruido, charla, banco, saca):
    """Devuelve (red, umbral, % reconocido de frases no usadas al aprender, falsas por hora)."""
    r = np.random.default_rng(0)
    n = int(HZ * 2.5)
    pos = [saca([varia(c, ruido, r) for _ in range(12)])[:, -VENTANA:].reshape(12, -1) for c in clips]
    trozos = [charla[i:i + n] for i in range(0, len(charla) - n + 1, HZ // 2)] + [ruido[i:i + n] for i in range(0, len(ruido) - n + 1, HZ // 2)]
    f = saca(trozos)
    neg = np.concatenate([f[:, k:k + VENTANA].reshape(len(f), -1) for k in range(f.shape[1] - VENTANA + 1)])
    neg = np.repeat(neg, 3, 0)           # tu habitación pesa más que el audio ajeno
    mitad = len(banco) // 2
    a, b = np.asarray(banco[:mitad], np.float32), np.asarray(banco[mitad:], np.float32)
    prueba = set(range(0, len(clips), 4))        # una de cada cuatro se guarda para comprobar
    red = ajusta(np.concatenate([p for i, p in enumerate(pos) if i not in prueba]), neg, a)
    u, falsas = elige_umbral(recorre(red, b))
    if u is None:
        return None, None, 0, None
    acierta = float(np.mean([puntua(red, pos[i]).mean() >= u for i in prueba]))
    return red, u, acierta, falsas


def main():
    from .cliente import pide
    from .voz import Voz
    cfg = cargar()["voz"]
    CARPETA.mkdir(exist_ok=True, mode=0o700)
    if "--otra-vez" in sys.argv and (CARPETA / "voz.npz").exists():
        d = np.load(CARPETA / "voz.npz")
        clips, ruido, charla = [d[k] for k in d.files if k.startswith("c")], d["ruido"], d["charla"]
    else:
        voz = Voz(cfg)

        def di(t):
            print(t, flush=True)
            voz.decir(t)
            time.sleep(0.3)
        try:
            pide({"op": "pausa", "texto": "400"})       # que no se active con las grabaciones
        except OSError:
            pass
        try:
            clips, ruido, charla = sesion(voz, di)
        except KeyboardInterrupt:
            sys.exit("\nCancelado: no se ha cambiado nada")
        finally:
            try:
                pide({"op": "pausa", "texto": "0"})
            except OSError:
                pass
        if len(clips) < 12:
            sys.exit(f"Solo te he oído {len(clips)} veces: no basta para aprender. Revisa el micro con «jarvis micro».")
        np.savez(CARPETA / "voz.npz", ruido=ruido, charla=charla, **{f"c{i:02}": c for i, c in enumerate(clips)})
        (CARPETA / "voz.npz").chmod(0o600)
        di("Gracias. Ya puedes volver. Ahora aprendo tu voz.")
    red, u, acierta, falsas = aprende(clips, ruido, charla, descarga(), rasgos())
    if red is None or acierta < 0.5:
        sys.exit(f"No ha salido bien (reconoce el {acierta:.0%} de las frases de prueba). No he cambiado nada; repite «jarvis entrena».")
    np.savez(MODELO, umbral=np.float32(u), **red)
    MODELO.chmod(0o600)
    print(f"Listo: reconoce el {acierta:.0%} de las frases que no usó para aprender, con unas {falsas:.1f} activaciones falsas por hora.")
    print("Para usarlo: systemctl --user restart jarvis     Para quitarlo: borra", MODELO)
