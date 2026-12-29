"""Descarga los modelos de voz a ~/.local/share/jarvis (repetible)."""
import sys
import time

from .config import DATOS, cargar


def intenta(nombre, f):
    for n in range(4):
        try:
            print(f"· {nombre}", flush=True)
            return f()
        except Exception as e:
            err = e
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

    def doble():
        from .voz import carga_doble
        carga_doble()

    intenta("palabra clave", wake)
    intenta("voz", piper)
    intenta("reconocimiento de voz", whisper)
    if v["motor"] == "doble":
        intenta("transcriptores Parakeet y Canary (~1,7 GB)", doble)


if __name__ == "__main__":
    main()
