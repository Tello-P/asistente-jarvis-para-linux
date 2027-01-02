"""Descarga los modelos de voz a ~/.local/share/jarvis (repetible)."""
import hashlib
import sys
import time

from .config import DATOS, cargar
from .quien import SUMA


def intenta(nombre, f):
    for n in range(4):
        try:
            print(f"· {nombre}", flush=True)
            return f()
        except Exception as e:
            err = e
            if n < 3:
                print(f"  ha fallado ({e!r:.150}); lo repito en {20 * (n + 1)} s", flush=True)
                time.sleep(20 * (n + 1))
    sys.exit(f"No se ha podido descargar {nombre}: {err}")


def main():
    v = cargar()["voz"]

    def wake():
        from openwakeword.utils import download_models
        d = DATOS / "oww"
        d.mkdir(exist_ok=True)
        download_models([v["palabra_clave"]], str(d))
        if not (d / f"{v['palabra_clave']}.onnx").exists():
            raise RuntimeError("palabra clave desconocida")

    def piper():
        from piper_tts.download_voices import download_voice
        d = DATOS / "voces"
        d.mkdir(exist_ok=True)
        if not (d / f"{v['piper']}.onnx.json").exists():
            download_voice(v["piper"], d)

    def whisper():
        from faster_whisper import download_model
        download_model(v["whisper"], cache_dir=str(DATOS / "whisper"))

    def quien():
        import requests
        from .quien import MODELO, URL
        if not MODELO.exists():
            MODELO.parent.mkdir(exist_ok=True)
            d = requests.get(URL, timeout=120)
            d.raise_for_status()
            if hashlib.sha256(d.content).hexdigest() != SUMA:
                raise RuntimeError("el archivo no es el esperado")
            MODELO.write_bytes(d.content)

    def pocket():
        from .voz import Pocket
        Pocket(v)

    intenta("palabra clave", wake)
    intenta("reconocer quién habla", quien)
    if v["motor"] == "pocket":
        intenta("voz natural (Pocket TTS)", pocket)
    intenta("voz", piper)

    from .voz import CANARY, PARAKEET, carga_onnx
    if v["oido"] in ("doble", "parakeet"):
        intenta("reconocimiento de voz (Parakeet, ~650 MB)", lambda: carga_onnx(PARAKEET))
    if v["oido"] == "doble":
        intenta("segundo transcriptor (Canary, ~1 GB)", lambda: carga_onnx(CANARY))
    if v["oido"] == "whisper" or v["solo_nombre"]:
        intenta("reconocer su nombre (Whisper)", whisper)


if __name__ == "__main__":
    main()
