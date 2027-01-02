"""Comprueba dependencias y mide la velocidad real en este equipo."""
import json
import os
import shutil
import subprocess
import time
import urllib.request

from .config import cargar

mal = 0


def di(ok, que, arreglo=""):
    global mal
    mal += not ok
    print(("  OK    " if ok else "  FALLA ") + que + (f"  ->  {arreglo}" if not ok and arreglo else ""), flush=True)


def main():
    cfg = cargar()
    print("Programas")
    for b in ("xdotool", "tesseract", "i3-msg", "parec", "pacat", "pactl", "gtk-launch", "xdg-open", "zenity", "Xvfb", "xauth", "dbus-daemon", "ffmpeg"):
        di(shutil.which(b) is not None, b, "vuelve a ejecutar instalar.sh")
    di(bool(os.environ.get("DISPLAY")), "DISPLAY", "ejecútalo dentro de i3")
    r = subprocess.run([os.environ.get("JARVIS_PY_SISTEMA", "/usr/bin/python3"), "-c",
                        "import cairo,gi;gi.require_version('Gtk','3.0');gi.require_version('Atspi','2.0');from gi.repository import Gtk,Atspi"], capture_output=True)
    di(r.returncode == 0, "GTK y AT-SPI", "pacman -S python-gobject python-cairo gtk3 at-spi2-core")
    from .claude import Claude
    di(Claude.ejecutable() is not None, "Claude Code (opcional)", "instálalo y ejecuta `claude` para iniciar sesión")

    if cfg["voz"]["activa"]:
        print("Voz")
        try:
            import numpy as np
            from .voz import Oido, Transcriptor, Voz
            t = time.time()
            Oido(cfg["voz"], None)
            v, tr = Voz(cfg["voz"]), Transcriptor(cfg["voz"])
            di(True, f"modelos cargados en {time.time() - t:.1f} s")
            t = time.time()
            cs, primero = [], 0
            for c in v.v("Abre el navegador y busca el tiempo en Madrid."):
                primero = primero or time.time() - t
                cs.append(c)
            print(f"        voz {type(v.v).__name__}: empieza en {primero:.2f} s, frase entera en {time.time() - t:.1f} s")
            a = np.frombuffer(b"".join(cs), np.int16).astype(np.float32) / 32768
            hz = v.v.hz
            a = np.interp(np.arange(0, len(a), hz / 16000), np.arange(len(a)), a).astype(np.float32)
            t = time.time()
            txt = tr(a)
            print(f"        transcribir {len(a) / 16000:.1f} s de voz: {time.time() - t:.1f} s -> «{txt}»")
        except Exception as e:
            di(False, f"modelos de voz: {e}", "vuelve a ejecutar instalar.sh")
        try:
            p = subprocess.run(["timeout", "2", "parec", "--rate=16000", "--channels=1", "--format=s16le"], capture_output=True)
            import numpy as np
            x = np.frombuffer(p.stdout[:len(p.stdout) // 2 * 2], np.int16)
            di(len(x) > 8000 and int(abs(x).max()) > 0, f"micrófono (pico {int(abs(x).max()) if len(x) else 0}/32767)", "revisa el micro en pavucontrol")
        except Exception as e:
            di(False, f"micrófono: {e}")

    from .navegador import ejecutable
    di(ejecutable(cfg["fondo"]) is not None, "navegador para Jarvis", "sudo pacman -S chromium")

    print("Nube")
    import threading
    from .nube import Fallo, Nube, lee_clave
    if not lee_clave():
        print("  --    sin clave: se usará solo el modelo local (jarvis clave)")
    else:
        class Nada:
            lista = staticmethod(lambda _: {"hora": ("Dice la hora", {"type": "object", "properties": {}}, False)})
        n = Nube(cfg["nube"], Nada, None, threading.Event())
        funcionan = 0
        for m in cfg["nube"]["modelos"]:
            t = time.time()
            try:
                msgs = [{"role": "user", "content": "Usa la herramienta hora y dime qué hora es."}]
                r = n.pide(m, msgs)
                if not r.get("tool_calls"):
                    raise Fallo("no ha usado la herramienta de prueba", 0)
                msgs += [{"role": "assistant", **r}] + [{"role": "tool", "tool_call_id": c["id"], "content": "10:30"} for c in r["tool_calls"]]
                n.pide(m, msgs)
                funcionan += 1
                di(True, f"{m}, con herramientas: {time.time() - t:.1f} s")
            except Fallo as e:
                print(f"  --    {m}: {e}", flush=True)
                if e.todos:
                    break
        di(funcionan > 0, f"{funcionan} de {len(cfg['nube']['modelos'])} modelos disponibles", "revisa la clave con `jarvis clave` o espera a que se renueve la cuota")

    print("Modelo local")
    l = cfg["local"]
    try:
        tags = {m["name"] for m in json.load(urllib.request.urlopen(l["url"] + "/api/tags", timeout=5))["models"]}
        for m in (l["modelo"], l["embeddings"]):
            di(m in tags or m + ":latest" in tags, m, f"ollama pull {m}")

        from .herramientas import ESQUEMAS
        from .local import SISTEMA
        tools = [{"type": "function", "function": {"name": k, "description": d, "parameters": p}} for k, (d, p, c) in ESQUEMAS.items() if not c]

        def mide(texto):
            c = {"model": l["modelo"], "stream": False, "think": l["pensar"], "tools": tools, "keep_alive": l["mantener"],
                 "options": {"num_ctx": l["contexto"], "temperature": 0.2},
                 "messages": [{"role": "system", "content": SISTEMA}, {"role": "user", "content": texto}]}
            t = time.time()
            d = json.load(urllib.request.urlopen(urllib.request.Request(l["url"] + "/api/chat", json.dumps(c).encode()), timeout=600))
            return time.time() - t, d
        print("        midiendo (hasta un par de minutos la primera vez)...", flush=True)
        t1, d = mide("Hola")
        print(f"        primera respuesta, con carga: {t1:.0f} s")
        t2, d = mide("¿Cuánto espacio libre queda en el disco?")
        print(f"        orden con el modelo ya cargado: {t2:.1f} s")
        print(f"        genera {d['eval_count'] / d['eval_duration'] * 1e9:.1f} tokens/s")
    except Exception as e:
        di(False, f"Ollama: {e}", "sudo systemctl enable --now ollama")
    print("\nTodo correcto." if not mal else f"\n{mal} cosa(s) por arreglar.")
    raise SystemExit(bool(mal))
