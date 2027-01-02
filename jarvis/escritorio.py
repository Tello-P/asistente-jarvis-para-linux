"""Ojos y manos: ventanas, capturas, OCR, ratón y teclado en X11."""
import io
import json
import math
import os
import re
import select
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import mss
import numpy as np
from PIL import Image
from Xlib import X, display
from Xlib.ext import xtest

from .config import Cancelado, sin_animo

AQUI = Path(__file__).parent
PY_SISTEMA = os.environ.get("JARVIS_PY_SISTEMA", "/usr/bin/python3")


class Overlay:
    def __init__(self, esquina, al_boton=None):
        self.esquina, self.al_boton, self.p = esquina, al_boton, None
        self.lock, self.visto = threading.Lock(), threading.Event()
        self._arranca()

    def _arranca(self):
        self.p = subprocess.Popen([PY_SISTEMA, str(AQUI / "overlay.py"), self.esquina],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        threading.Thread(target=self._lee, args=(self.p,), daemon=True).start()

    def _lee(self, p):
        for linea in p.stdout:
            try:
                m = json.loads(linea)
            except ValueError:
                continue
            if "ok" in m:
                self.visto.set()
            elif "boton" in m and self.al_boton:
                self.al_boton(m["boton"])

    def __call__(self, op, espera=False, **datos):
        if isinstance(datos.get("texto"), str):
            datos["texto"] = sin_animo(datos["texto"])
        with self.lock:
            for _ in range(2):
                try:
                    self.visto.clear()
                    self.p.stdin.write(json.dumps({"op": op, **datos}).encode() + b"\n")
                    self.p.stdin.flush()
                    if espera:
                        self.visto.wait(2)
                    return
                except (BrokenPipeError, OSError):
                    self._arranca()

    def estado(self, estado, texto, **k):
        self("estado", estado=estado, texto=texto, **k)

    def log(self, tipo, texto):
        print(f"[{tipo}] {sin_animo(texto)}", file=sys.stderr, flush=True)
        self("log", tipo=tipo, texto=texto)


# xdotool escribe en minúscula las mayúsculas que no tienen tecla propia («Á» sale «á», y «Ñ» si el teclado no es español).
MAYUSCULA_RARA = re.compile(r"[À-ÖØ-Þ]+")


def trozos_de_teclado(texto):
    """El texto en trozos de hasta 25 letras, con las mayúsculas acentuadas aparte."""
    return re.findall(r"[À-ÖØ-Þ]{1,25}|[^À-ÖØ-Þ]{1,25}", texto)


def bandas(gris, n):
    """Parte una imagen en hasta `n` franjas [(arriba, abajo)] de alto parecido, cortando solo por filas sin texto."""
    alto = gris.height
    if n < 2 or alto < 800:
        return [(0, alto)]
    a = np.asarray(gris, np.int16)
    libre = (abs(np.diff(a, axis=1)) > 24).sum(axis=1) <= 12      # algún borde vertical sí puede cruzarla
    cortes, margen = [0], alto // (3 * n)
    for k in range(1, n):
        y = alto * k // n
        c = np.nonzero(libre[y - margen:y + margen])[0]
        if len(c):
            cortes.append(int(y - margen + c[np.argmin(abs(c - margen))]))
    return list(zip(cortes, [*cortes[1:], alto], strict=True))


class Escritorio:
    abre_x = threading.Lock()

    def __init__(self, cfg, overlay, cancel, env=None):
        """env: variables de otra pantalla (la virtual); None = la del usuario."""
        self.cfg, self.ov, self.cancel, self.env = cfg, overlay, cancel, env
        with self.abre_x:               # Xlib busca la clave en el entorno del proceso
            antes = os.environ.get("XAUTHORITY")
            try:
                if env:
                    os.environ["XAUTHORITY"] = env["XAUTHORITY"]
                self.d = display.Display(env and env["DISPLAY"])
            finally:
                if env:
                    os.environ.pop("XAUTHORITY", None)
                    if antes is not None:
                        os.environ["XAUTHORITY"] = antes
        self.raiz = self.d.screen().root
        self.acc, self.sin_acc = None, 0.0      # lector de controles, y hasta cuándo no se intenta porque no arranca

    # ---- ventanas ----
    def _prop(self, w, nombre):
        p = w.get_full_property(self.d.intern_atom(nombre), X.AnyPropertyType)
        return p.value if p else None

    def activa(self):
        """{'id','clase','titulo','pid','rect'} de la ventana con foco, o None."""
        try:
            v = self._prop(self.raiz, "_NET_ACTIVE_WINDOW")
            if v is None or not len(v) or not v[0]:
                return None
            w = self.d.create_resource_object("window", int(v[0]))
            g = w.get_geometry()
            pos = self.raiz.translate_coords(w, 0, 0)
            tit = self._prop(w, "_NET_WM_NAME") or w.get_wm_name() or b""
            pid = self._prop(w, "_NET_WM_PID")
            return {"id": int(v[0]), "clase": " ".join(w.get_wm_class() or ()),
                    "titulo": tit.decode(errors="replace") if isinstance(tit, bytes) else str(tit),
                    "pid": int(pid[0]) if pid is not None and len(pid) else 0,
                    "rect": [pos.x, pos.y, g.width, g.height]}
        except Exception:
            return None

    def monitores(self):
        with mss.MSS() as s:
            return [(m["left"], m["top"], m["width"], m["height"]) for m in s.monitors[1:]]

    def monitor(self):
        """Monitor de la ventana activa (o del ratón)."""
        a = self.activa()
        x, y = (a["rect"][0] + a["rect"][2] // 2, a["rect"][1] + a["rect"][3] // 2) if a else self.raton()
        ms = self.monitores()
        return next((m for m in ms if m[0] <= x < m[0] + m[2] and m[1] <= y < m[1] + m[3]), ms[0])

    # ---- ver ----
    def captura(self, rect):
        g = self.raiz.get_geometry()
        x, y = max(0, rect[0]), max(0, rect[1])
        w, h = min(rect[0] + rect[2], g.width) - x, min(rect[1] + rect[3], g.height) - y
        if w < 1 or h < 1:
            raise ValueError("zona fuera de la pantalla")
        self.ov("ocultar", espera=True)
        if not self.env:
            time.sleep(0.12)        # deja que las ventanas de debajo se repinten
        try:
            return self._toma(x, y, w, h), (x, y)
        finally:
            self.ov("mostrar", espera=True)

    def _toma(self, x, y, w, h):
        with mss.MSS() as s:
            t = s.grab({"left": x, "top": y, "width": w, "height": h})
        return Image.frombytes("RGB", t.size, t.bgra, "raw", "BGRX")

    def _tesseract(self, img):
        b = io.BytesIO()
        img.save(b, "PPM")              # sin comprimir: se tarda menos en escribirla y en leerla
        r = subprocess.run(["tesseract", "-", "-", "-l", self.cfg["ocr"], "--psm", "11", "tsv"],
                           input=b.getvalue(), capture_output=True, timeout=60, env={**os.environ, "OMP_THREAD_LIMIT": "1"})
        if r.returncode:
            raise RuntimeError("OCR: " + r.stderr.decode(errors="replace")[-200:])
        return r.stdout.decode(errors="replace")

    def ocr(self, rect):
        img, (ox, oy) = self.captura(rect)
        f = 2 if img.width <= 2000 else 1
        gris = img.convert("L").resize((img.width * f, img.height * f), Image.LANCZOS)
        lineas = {}
        cortes = bandas(gris, min(4, os.cpu_count() or 1))
        with ThreadPoolExecutor(len(cortes)) as ex:         # tesseract apenas usa más de un núcleo: una banda en cada uno
            leidas = list(ex.map(lambda c: self._tesseract(gris.crop((0, c[0], gris.width, c[1]))), cortes))
        for (arriba, _), tsv in zip(cortes, leidas, strict=True):
            for fila in tsv.splitlines()[1:]:
                c = fila.split("\t")
                if len(c) < 12 or not c[11].strip() or float(c[10]) < 40:
                    continue
                x, y, w, h = (int(int(v) / f) for v in (c[6], int(c[7]) + arriba, c[8], c[9]))
                lineas.setdefault((arriba, *c[1:5]), []).append([x + ox, y + oy, w, h, c[11].strip()])
        def junto(a, b):
            """¿Siguen siendo el mismo texto? Un hueco mayor que una letra, o un borde leído como [ ] |, separa controles."""
            hueco = b[0] - (a[0] + a[2])
            return hueco <= max(b[3], 8) and b[4][0] not in "[|(" and a[4][-1] not in "]|"
        res = []
        for ps in lineas.values():
            grupo = []
            for p in ps:            # separa columnas que tesseract junta en una línea
                if grupo and not junto(grupo[-1], p):
                    res.append(grupo)
                    grupo = []
                grupo.append(p)
            res.append(grupo)
        enteros = []                # y al revés: une los trozos en que a veces parte una frase
        for g in sorted(res, key=lambda g: (g[0][0], g[0][1])):
            for e in enteros:
                u, p = e[-1], g[0]
                if abs(u[1] + u[3] / 2 - p[1] - p[3] / 2) < max(u[3], p[3]) * 0.4 and p[0] >= u[0] + u[2] / 2 and junto(u, p):
                    e += g
                    break
            else:
                enteros.append(list(g))
        res = enteros
        out = []
        for g in res:
            t = " ".join(p[4] for p in g)
            if sum(ch.isalnum() for ch in t) < 2:
                continue
            x, y = min(p[0] for p in g), min(p[1] for p in g)
            out.append({"tipo": "texto", "nombre": t[:160], "valor": "", "foco": False, "rect": [
                x, y, max(p[0] + p[2] for p in g) - x, max(p[1] + p[3] for p in g) - y]})
        return sorted(out, key=lambda e: (e["rect"][1] // 12, e["rect"][0]))

    def _accesible(self, v):
        if time.time() < self.sin_acc:
            return []
        muertes = 0
        for _ in range(2):
            try:
                if not self.acc or self.acc.poll() is not None:
                    self.acc = subprocess.Popen([PY_SISTEMA, str(AQUI / "accesible.py")], env=self.env,
                                                stdin=subprocess.PIPE, stdout=subprocess.PIPE)
                self.acc.stdin.write(json.dumps({"pid": v["pid"], "titulo": v["titulo"]}).encode() + b"\n")
                self.acc.stdin.flush()
                if select.select([self.acc.stdout], [], [], 6)[0]:
                    if linea := self.acc.stdout.readline():
                        return json.loads(linea)
                    muertes += 1
                else:
                    self.acc.kill()             # un programa colgado: los demás pueden ir bien
            except OSError:
                muertes += 1
            except ValueError:
                pass
            self.acc = None
        if muertes == 2:
            self.sin_acc = time.time() + 60     # no hay manera (falta at-spi2-core…): mientras, OCR sin perder el tiempo
        return []

    def elementos(self):
        """(ventana, lista de elementos). AT-SPI y, si da poco, también OCR."""
        v = self.activa()
        rect = v["rect"] if v else self.monitor()
        x, y, w, h = rect
        els = [e for e in (self._accesible(v) if v else [])
               if x <= e["rect"][0] + e["rect"][2] / 2 <= x + w and y <= e["rect"][1] + e["rect"][3] / 2 <= y + h]
        # Con controles de verdad no hace falta OCR (1-2 s); si faltara algo queda «captura».
        if sum(e["tipo"] in ("botón", "campo", "enlace", "casilla", "pestaña", "menú") and bool(e["nombre"] or e["valor"]) for e in els) < 2:
            for o in self.ocr(rect):
                cx, cy = o["rect"][0] + o["rect"][2] / 2, o["rect"][1] + o["rect"][3] / 2
                if not any(e["rect"][0] <= cx <= e["rect"][0] + e["rect"][2] and
                           e["rect"][1] <= cy <= e["rect"][1] + e["rect"][3] for e in els):
                    els.append(o)
        return v, els

    # ---- manos ----
    def _sigue(self):
        if self.cancel.is_set():
            raise Cancelado()

    def raton(self):
        p = self.raiz.query_pointer()
        return p.root_x, p.root_y

    def mover(self, x, y):
        g = self.raiz.get_geometry()
        x, y = min(max(int(x), 0), g.width - 1), min(max(int(y), 0), g.height - 1)
        x0, y0 = self.raton()
        dist = math.hypot(x - x0, y - y0)
        if dist < 2:
            return
        dur = min(max(dist / self.cfg["velocidad"], 0.12), 0.6)
        t0 = time.monotonic()
        previo = (x0, y0)
        while True:
            self._sigue()
            # Si el usuario agarra el ratón, manda él.
            real = self.raton()
            if math.hypot(real[0] - previo[0], real[1] - previo[1]) > 60:
                self.cancel.set()
                raise Cancelado()
            t = min((time.monotonic() - t0) / dur, 1)
            s = t * t * (3 - 2 * t)
            previo = (round(x0 + (x - x0) * s), round(y0 + (y - y0) * s))
            xtest.fake_input(self.d, X.MotionNotify, x=previo[0], y=previo[1])
            self.d.sync()
            if t >= 1:
                return
            time.sleep(0.012)

    t_clic = 0.0                    # último clic dado por Jarvis

    def _boton(self, n, veces=1):
        for _ in range(veces):
            self.t_clic = time.time()
            xtest.fake_input(self.d, X.ButtonPress, n)
            self.d.sync()
            time.sleep(0.03)
            xtest.fake_input(self.d, X.ButtonRelease, n)
            self.d.sync()
            time.sleep(0.05)

    def clic(self, x, y, boton="izquierdo", doble=False):
        self.mover(x, y)
        time.sleep(0.05)
        self._sigue()
        self.ov("clic", espera=True)
        self._boton({"izquierdo": 1, "medio": 2, "derecho": 3}[boton], 2 if doble else 1)

    def arrastrar(self, x1, y1, x2, y2):
        self.mover(x1, y1)
        self.ov("clic", espera=True)
        xtest.fake_input(self.d, X.ButtonPress, 1)
        self.d.sync()
        try:
            time.sleep(0.1)
            self.mover(x2, y2)
            time.sleep(0.1)
        finally:
            xtest.fake_input(self.d, X.ButtonRelease, 1)
            self.d.sync()

    def scroll(self, direccion, n=5):
        for _ in range(min(int(n), 40)):
            self._sigue()
            self._boton({"arriba": 4, "abajo": 5, "izquierda": 6, "derecha": 7}[direccion])

    def escribir(self, texto):
        for t in trozos_de_teclado(texto):      # por trozos, para poder parar
            self._sigue()
            if MAYUSCULA_RARA.fullmatch(t):
                self._xdotool("key", "--clearmodifiers", "--delay", "14", "--", *(f"shift+U{ord(c):04X}" for c in t))
            else:
                self._xdotool("type", "--clearmodifiers", "--delay", "14", "--", t)

    def tecla(self, combo):
        self._sigue()
        self._xdotool("key", "--clearmodifiers", "--", *combo.split())

    def _xdotool(self, *a):
        r = subprocess.run(["xdotool", *a], env=self.env, capture_output=True, text=True, timeout=30)
        if r.returncode or "No such key" in r.stderr:
            raise ValueError(r.stderr.strip()[:200] or "xdotool ha fallado")
