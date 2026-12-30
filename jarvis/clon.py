"""Voz a partir de una grabación, con pocket-tts. Este mismo archivo hace dos papeles:
la clase `VozClonada`, que usa Jarvis, y el proceso que genera el audio, que corre en su
propio entorno de Python para no mezclar sus librerías con las de Jarvis."""
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
from types import SimpleNamespace

HZ = 24000

UNO = ("cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciséis diecisiete dieciocho "
       "diecinueve veinte veintiuno veintidós veintitrés veinticuatro veinticinco veintiséis veintisiete veintiocho veintinueve").split()
DIEZ = "treinta cuarenta cincuenta sesenta setenta ochenta noventa".split()
CIEN = "ciento doscientos trescientos cuatrocientos quinientos seiscientos setecientos ochocientos novecientos".split()
UNIDADES = {"%": "por ciento", "€": "euros", "$": "dólares", "KB": "kas", "MB": "megas", "GB": "gigas", "TB": "teras", "GHz": "gigahercios",
            "km/h": "kilómetros por hora", "km": "kilómetros", "kg": "kilos", "cm": "centímetros", "°C": "grados", "ºC": "grados", "°": "grados", "º": "grados"}


def numero(n):
    if n < 30:
        return UNO[n]
    if n < 100:
        return DIEZ[n // 10 - 3] + (f" y {UNO[n % 10]}" if n % 10 else "")
    if n < 1000:
        return "cien" if n == 100 else CIEN[n // 100 - 1] + (f" {numero(n % 100)}" if n % 100 else "")
    for base, uno, varios in ((10 ** 6, "un millón", "millones"), (1000, "mil", "mil")):
        if n >= base:
            k = re.sub(r"uno$", "un", numero(n // base)).replace("veintiun", "veintiún")
            return (uno if n < 2 * base else f"{k} {varios}") + (f" {numero(n % base)}" if n % base else "")


def cifras(t):
    """Escribe los números con palabras: el generador de voz no sabe leer cifras."""
    t = re.sub(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", lambda m: f"{numero(int(m[1]))} " + (("y " if int(m[2]) < 30 else "") + numero(int(m[2])) if int(m[2]) else "en punto"), t)
    t = re.sub(r"(?<=\d)[./-](?=\d{1,2}[./-]\d{2,4}\b)|(?<=\d[/-]\d\d)[/-](?=\d{4}\b)|(?<=[/-]\d)[/-](?=\d{4}\b)", " del ", t) if re.search(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{4}\b", t) else t
    t = re.sub(r"(?<=\d)\.(?=\d{3}\b)", "", t)                # separador de miles

    def uno(m):
        ent, dec, u = m[1], m[2], m[3]
        if len(ent) > 9 or (len(ent) > 1 and ent[0] == "0"):
            s = " ".join(UNO[int(c)] for c in ent)              # teléfonos, códigos
        else:
            s = numero(int(ent))
        if dec:
            s += (" punto " if m[0][len(ent)] == "." else " coma ") + ("cero " if dec[0] == "0" and int(dec) else "") + (numero(int(dec)) if len(dec) < 4 else " ".join(UNO[int(c)] for c in dec))
        return f" {s} {UNIDADES.get(u, '')} "
    unidad = "|".join(sorted(map(re.escape, UNIDADES), key=len, reverse=True))
    t = re.sub(rf"(\d+)(?:[.,](\d+))?(?:\s?({unidad})(?!\w))?", uno, t)
    t = re.sub(r"\bfirefox\b", "Fáirfox", t, flags=re.I)
    return re.sub(r"\s+([.,;:!?)]|$)", r"\1", re.sub(r"\s+", " ", t)).strip()


def partes(texto):
    """[(ánimo, texto)] según las marcas [bien], [mal]… Sin marca, normal."""
    t = re.split(r"[\[(]\s*(normal|bien|mal|serio)\s*[\])]", texto, flags=re.I)
    return [(a.lower(), x.strip()) for a, x in zip(["normal", *t[1::2]], t[::2]) if re.search(r"\w", x)]


class VozClonada:
    """Se usa igual que PiperVoice: `config.sample_rate` y `synthesize(texto)`."""
    config = SimpleNamespace(sample_rate=HZ)

    def __init__(self, python, muestra, velocidad=1.0, modelo="spanish", pausa=0.35, animos=None, cache=""):
        """`muestra`: una grabación .wav o el nombre de una voz de pocket-tts («charles»)."""
        self.orden = [str(python), __file__, os.path.expanduser(str(muestra)), str(velocidad), modelo, str(pausa), json.dumps(animos or {}), str(cache)]
        self.animos = animos
        self.p, self.pendiente = None, False
        self._arranca()

    def _arranca(self, red=False):
        entorno = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        if not red and os.path.isdir(os.path.expanduser(os.path.join(os.environ.get("HF_HOME", "~/.cache/huggingface"), "hub/models--kyutai--pocket-tts"))):
            entorno["HF_HUB_OFFLINE"] = "1"     # ya está descargado: arranca sin tocar la red
        # -I: sin la carpeta de este archivo en la ruta, para que no tape módulos ajenos
        self.p = subprocess.Popen([self.orden[0], "-I", *self.orden[1:]], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  env=entorno)
        self.pendiente = False
        if self._trozo() is None:
            if "HF_HUB_OFFLINE" in entorno and not red:
                return self._arranca(red=True)      # falta alguna voz por descargar
            raise OSError("no arranca la voz clonada")

    def _trozo(self):
        """Audio recibido, b"" al acabar la frase o None si el proceso ha muerto."""
        n = self.p.stdout.read(4)
        if len(n) < 4:
            return None
        n = struct.unpack("<I", n)[0]
        return self.p.stdout.read(n) if n else b""

    def _manda(self, m):
        self.p.stdin.write(json.dumps(m).encode() + b"\n")
        self.p.stdin.flush()

    def synthesize(self, texto):
        if self.p.poll() is not None:
            self._arranca()
        while self.pendiente:                   # restos de una frase que se cortó
            if not self._trozo():
                self.pendiente = False
        try:
            for animo, parte in partes(texto):
                self._manda({"texto": cifras(parte), "animo": animo})
                self.pendiente = True
                while b := self._trozo():
                    yield SimpleNamespace(audio_int16_bytes=b)
                self.pendiente = False
        finally:
            if self.pendiente and self.p.poll() is None:
                try:
                    self._manda({"para": True})
                except OSError:
                    pass


def proceso(muestra, velocidad, modelo, pausa, animos, cache):
    import threading
    import queue

    import torch
    from pocket_tts import TTSModel
    torch.set_num_threads(2)
    m = TTSModel.load_model(language=modelo, temp=1.0 if muestra.endswith(".wav") else 0.5)

    def estado(v):
        """Preparar una voz tarda más de un segundo: se guarda hecha."""
        v = os.path.expanduser(v)
        clave = hashlib.sha1(f"{v}|{modelo}|{os.path.getmtime(v) if os.path.exists(v) else ''}".encode()).hexdigest()[:16]
        f = os.path.join(cache, clave + ".safetensors") if cache else ""
        if f and os.path.exists(f):
            return m.get_state_for_audio_prompt(f)
        e = m.get_state_for_audio_prompt(v, truncate=True)
        if f:
            from pocket_tts.models.model_state import export_model_state
            os.makedirs(cache, exist_ok=True)
            export_model_state(e, f)
        return e
    voces = {k: estado(v) for k, v in {"normal": muestra, **animos}.items()}
    sal, textos, para = sys.stdout.buffer, queue.Queue(), threading.Event()

    def envia(b):
        sal.write(struct.pack("<I", len(b)) + b)
        sal.flush()

    def lee():
        for linea in sys.stdin.buffer:
            d = json.loads(linea)
            if d.get("para"):
                para.set()
            else:
                para.clear()
                textos.put((d["texto"], voces.get(d.get("animo"), voces["normal"])))
        os._exit(0)                             # Jarvis se ha cerrado
    threading.Thread(target=lee, daemon=True).start()
    envia(b"")                                  # listo
    while True:
        t, voz = textos.get()
        # Acorta las pausas largas (el modelo hace muchas y la voz parece ir a tirones) y acelera sin cambiar el tono.
        f = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-fflags", "nobuffer", "-probesize", "32", "-f", "s16le", "-ar", str(HZ), "-ac", "1",
                              "-i", "-", "-af", (f"silenceremove=stop_periods=-1:stop_duration={pausa}:stop_threshold=-38dB," if pausa else "") + f"atempo={velocidad}", "-f", "s16le", "-flush_packets", "1", "-"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)

        def genera():
            try:
                for c in m.generate_audio_stream(voz, t):
                    if para.is_set():
                        break
                    f.stdin.write((c.clamp(-1, 1) * 32767).short().numpy().tobytes())
                    f.stdin.flush()
            except Exception as e:
                print("voz clonada:", repr(e), file=sys.stderr, flush=True)
            finally:
                f.stdin.close()
        h = threading.Thread(target=genera)
        h.start()
        resto = b""
        while b := os.read(f.stdout.fileno(), 65536):
            b = resto + b
            resto = b[len(b) & ~1:]
            if b[:len(b) & ~1]:
                envia(b[:len(b) & ~1])
        h.join()
        f.wait()
        envia(b"")


if __name__ == "__main__":
    proceso(sys.argv[1], float(sys.argv[2]), sys.argv[3], float(sys.argv[4]), json.loads(sys.argv[5]), sys.argv[6])
