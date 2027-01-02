"""Pantalla virtual: un X11 invisible (Xvfb) con su propio i3 donde Jarvis abre y maneja
programas sin que se vean ni toquen el ratón, el teclado o el foco del usuario."""
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path

from PIL import Image
from Xlib import X

from .config import DATOS
from .escritorio import Escritorio

ANCHO, ALTO = 1600, 1000
I3 = """font pango:Sans 9
ipc-socket {sock}
workspace_layout tabbed
focus_follows_mouse no
focus_on_window_activation focus
"""


class SinOverlay:
    """Sustituto mudo del panel: en la pantalla virtual no hay nada que señalar."""
    def __call__(self, *a, **k):
        pass

    estado = log = __call__


class Virtual:
    def __init__(self):
        self.env, self.procs = None, []
        self.lock = threading.Lock()
        self.duenyo = threading.Lock()      # una tarea a la vez maneja sus ventanas

    @staticmethod
    def disponible():
        return all(map(shutil.which, ("Xvfb", "xauth", "i3", "dbus-daemon")))

    def entorno(self):
        """Arranca la pantalla si hace falta y devuelve las variables para usarla."""
        with self.lock:
            if self.env and all(p.poll() is None for p in self.procs):
                return dict(self.env)
            self._cierra()
            if not self.disponible():
                raise RuntimeError("falta la pantalla virtual: sudo pacman -S xorg-server-xvfb xorg-xauth")
            d = DATOS / "virtual"
            d.mkdir(exist_ok=True, mode=0o700)
            n = next(i for i in range(90, 200) if not Path(f"/tmp/.X11-unix/X{i}").exists() and not Path(f"/tmp/.X{i}-lock").exists())
            auth = d / "xauth"
            auth.unlink(missing_ok=True)
            os.close(os.open(auth, os.O_CREAT | os.O_WRONLY, 0o600))
            # La clave va por stdin: así no aparece en la lista de procesos.
            subprocess.run(["xauth", "-q", "-f", str(auth), "source", "-"], input=f"add :{n} . {secrets.token_hex(16)}\n",
                           text=True, check=True, capture_output=True, timeout=10)
            nada = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "start_new_session": True}
            self.procs.append(subprocess.Popen(["Xvfb", f":{n}", "-screen", "0", f"{ANCHO}x{ALTO}x24", "-nolisten", "tcp", "-auth", str(auth)], **nada))
            for _ in range(100):
                if Path(f"/tmp/.X11-unix/X{n}").exists():
                    break
                time.sleep(0.05)
            env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "I3SOCK", "SESSION_MANAGER", "DESKTOP_STARTUP_ID", "AT_SPI_BUS_ADDRESS")}
            sock = d / "i3.sock"
            env.update(DISPLAY=f":{n}", XAUTHORITY=str(auth), I3SOCK=str(sock), XDG_SESSION_TYPE="x11")
            # Bus propio: si no, las apps ya abiertas abrirían su ventana en la pantalla del usuario.
            p = subprocess.Popen(["dbus-daemon", "--session", "--nofork", "--print-address=1"], env=env, text=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
            self.procs.append(p)
            env["DBUS_SESSION_BUS_ADDRESS"] = p.stdout.readline().strip()
            sock.unlink(missing_ok=True)
            (d / "i3.conf").write_text(I3.format(sock=sock))
            self.procs.append(subprocess.Popen(["i3", "-c", str(d / "i3.conf")], env=env, **nada))
            for _ in range(100):
                if sock.exists():
                    break
                time.sleep(0.05)
            self._teclado(env)
            self.env = env
            return dict(env)

    @staticmethod
    def _teclado(env):
        """El mismo teclado que el usuario, o el español: el que trae Xvfb es el americano y ahí «ñ» y las tildes van con apaños."""
        if not shutil.which("setxkbmap"):
            return
        try:
            r = subprocess.run(["setxkbmap", "-query"], capture_output=True, text=True, timeout=5).stdout if os.environ.get("DISPLAY") else ""
            v = dict(re.findall(r"^(layout|variant):\s*(\S+)", r, re.M))
            cual = ["-layout", v["layout"], *(["-variant", v["variant"]] if "variant" in v else [])] if v.get("layout", "us") != "us" else ["es"]
            subprocess.run(["setxkbmap", *cual], env=env, capture_output=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass

    def _cierra(self):
        for p in reversed(self.procs):
            if p.poll() is None:
                p.terminate()
        for p in self.procs:
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.kill()
        self.procs, self.env = [], None

    def cierra(self):
        with self.lock:
            self._cierra()


class EscritorioVirtual(Escritorio):
    """Los mismos ojos y manos, sobre la pantalla virtual."""
    def __init__(self, cfg, cancel, env):
        super().__init__(cfg, SinOverlay(), cancel, env)

    def monitores(self):
        return [(0, 0, ANCHO, ALTO)]

    def mover(self, x, y):
        from Xlib.ext import xtest
        self._sigue()
        xtest.fake_input(self.d, X.MotionNotify, x=int(x), y=int(y))
        self.d.sync()

    def _toma(self, x, y, w, h):
        im = self.raiz.get_image(x, y, w, h, X.ZPixmap, 0xffffffff)
        return Image.frombytes("RGB", (w, h), im.data, "raw", "BGRX")
