"""Capa visual (GTK3, Python del sistema). Recibe JSON por stdin.

Usa ventanas recortadas (XShape), así que no hace falta compositor. Los clics la
atraviesan: nunca estorba al ratón.
"""
import ctypes
import json
import math
import sys
import time

import cairo
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GdkX11, GLib, Gtk, Pango, PangoCairo  # noqa: E402

COLOR = {"escuchando": "#6fb8e8", "pensando": "#d9b36c", "actuando": "#7fc98f", "hablando": "#7fc98f",
         "confirmar": "#f0a35e", "claude": "#d9b36c", "listo": "#8b94a4", "error": "#f07a6a", "pausa": "#e8d36b"}
FONDO, BORDE, TEXTO, TENUE = "#12151b", "#262c38", "#e9ebef", "#8b94a4"
ANCHO, MARGEN, RADIO = 380, 16, 14
LINEAS, CPS = 5, 16     # alto fijo de la respuesta y caracteres por segundo al leer en voz alta


def rgb(h):
    return tuple(int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))


def sin_sombra(ventana):
    """Los compositores (picom) dibujan la sombra del cuadrado entero, no de la forma
    recortada, y se ve un cuadro negro. Con esta propiedad no se la ponen."""
    try:
        x = ctypes.CDLL("libX11.so.6")
        x.XOpenDisplay.restype = ctypes.c_void_p
        x.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x.XInternAtom.restype = ctypes.c_ulong
        x.XChangeProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
                                      ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
        x.XCloseDisplay.argtypes = [ctypes.c_void_p]
        Gdk.Display.get_default().sync()        # la ventana ya tiene que existir en el servidor
        d = x.XOpenDisplay(None)
        if d:
            x.XChangeProperty(d, GdkX11.X11Window.get_xid(ventana), x.XInternAtom(d, b"_GTK_FRAME_EXTENTS", 0),
                              6, 32, 0, (ctypes.c_ulong * 4)(), 4)      # 6 = XA_CARDINAL
            x.XCloseDisplay(d)
    except (OSError, AttributeError) as e:
        print("sombra:", e, file=sys.stderr, flush=True)


class Capa(Gtk.Window):
    """Ventana flotante, sin foco y transparente a los clics."""
    def __init__(self, w, h):
        super().__init__(type=Gtk.WindowType.POPUP)
        if self.get_screen().is_composited() and self.get_screen().get_rgba_visual():
            self.set_visual(self.get_screen().get_rgba_visual())
        self.set_accept_focus(False)
        self.set_app_paintable(True)
        self.set_default_size(w, h)
        self.resize(w, h)
        self.connect("draw", lambda _, cr: self.pintar(cr) or True)
        self.realize()
        self.get_window().input_shape_combine_region(cairo.Region(), 0, 0)
        sin_sombra(self.get_window())

    def recorta(self, w, h, dibuja):
        s = cairo.ImageSurface(cairo.FORMAT_A1, w, h)
        cr = cairo.Context(s)
        cr.set_source_rgba(1, 1, 1, 1)
        dibuja(cr)
        self.get_window().shape_combine_region(Gdk.cairo_region_create_from_surface(s), 0, 0)


class Halo(Capa):
    R = 26

    def __init__(self):
        self.color = COLOR["actuando"]
        super().__init__(self.R * 2, self.R * 2)
        self.pulso = 0
        self.forma(self.R - 3)

    def forma(self, r):
        def d(cr):
            cr.set_line_width(4)
            cr.arc(self.R, self.R, r, 0, 2 * math.pi)
            cr.stroke()
        self.recorta(self.R * 2, self.R * 2, d)

    def pintar(self, cr):
        cr.set_source_rgb(*rgb(self.color))
        cr.paint()

    def seguir(self):
        _, x, y = Gdk.Display.get_default().get_default_seat().get_pointer().get_position()
        self.move(x - self.R, y - self.R)
        if self.pulso:
            self.pulso -= 1
            self.forma(8 + (self.R - 11) * (1 - self.pulso / 12))


class Marca(Capa):
    """Recuadro alrededor de lo que se va a usar, con etiqueta."""
    def __init__(self):
        self.texto = ""
        super().__init__(10, 10)

    def poner(self, x, y, w, h, texto, color):
        self.color, self.texto = color, texto[:50]
        g, alto = 3, 24
        lay = self.create_pango_layout(self.texto)
        lay.set_font_description(Pango.FontDescription("Sans Bold 10"))
        tw = lay.get_pixel_size()[0] + 14 if texto else 0
        self.lay = lay
        W, H = int(max(w + 2 * g, tw)), int(h + 2 * g + alto)
        self.arriba = y - g - alto >= 0
        dy = alto if self.arriba else 0
        self.ty = 0 if self.arriba else int(h + 2 * g)
        self.resize(W, H)
        self.move(int(x - g), int(y - g - dy))

        def d(cr):
            cr.set_line_width(g)
            cr.rectangle(g / 2, dy + g / 2, w + g, h + g)
            cr.stroke()
            cr.rectangle(0, self.ty, tw, alto)
            cr.fill()
        self.recorta(W, H, d)
        self.show()
        self.queue_draw()

    def pintar(self, cr):
        cr.set_source_rgb(*rgb(self.color))
        cr.paint()
        if self.texto:
            cr.set_source_rgb(0.06, 0.07, 0.09)
            cr.move_to(7, self.ty + 3)
            PangoCairo.show_layout(cr, self.lay)


def redondo(cr, x, y, w, h, r):
    cr.new_sub_path()
    for cx, cy, a in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0), (x + r, y + h - r, 90), (x + r, y + r, 180)):
        cr.arc(cx, cy, r, math.radians(a), math.radians(a + 90))
    cr.close_path()


class Panel(Capa):
    """Una línea en reposo; crece con lo que hace, las tareas de fondo y las preguntas."""
    def __init__(self, esquina, al_pulsar):
        self.estado, self.titulo = "listo", ""
        self.dice = self.detalle = ""
        self.tareas, self.pregunta, self.activo = [], None, False
        self.botones, self.al_pulsar = [], al_pulsar
        self.largo, self.desliz, self.t_dice = None, 0, 0   # (layout, alto visible) si no cabe
        self.pausado, self.sordo = False, False
        self.w, self.h = ANCHO, 44
        super().__init__(ANCHO, 44)
        self.suave = self.get_visual() == self.get_screen().get_rgba_visual() and self.get_screen().is_composited()
        self.esquina = esquina
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.connect("button-press-event", self.pulsa)

    def pulsa(self, _, e):
        for cual, x, y, w, h in self.botones:
            if x <= e.x <= x + w and y <= e.y <= y + h:
                self.al_pulsar(cual)
        return True

    def disena(self, fuente, t, ancho, lineas=1):
        lay = self.create_pango_layout(t)
        lay.set_font_description(Pango.FontDescription(fuente))
        lay.set_width(int(ancho * Pango.SCALE))
        lay.set_wrap(Pango.WrapMode.WORD_CHAR)
        if lineas:
            lay.set_height(-lineas)
            lay.set_ellipsize(Pango.EllipsizeMode.END)
        return lay

    def piezas(self):
        """[(x, y, layout, color)], barras, botones y tamaño, de arriba abajo."""
        P, barras, bot = [], [], []
        util, y = ANCHO - 2 * MARGEN, 13
        lista = list(self.tareas)
        if self.activo:
            principal = self.pregunta["motivo"] if self.pregunta else self.dice if self.estado in ("hablando", "listo", "pausa") and self.dice else self.titulo
            habla = bool(self.dice) and principal == self.dice
            lay = self.disena("Noto Sans 11", principal or " ", util - 20, 0 if habla else LINEAS)
            tw, th = lay.get_pixel_size()
            self.largo = None
            if habla and lay.get_line_count() > LINEAS:     # no cabe: ventana fija y el texto se desliza
                r = lay.get_line_readonly(LINEAS - 1).get_extents()[1]
                alto = lay.index_to_pos(lay.get_line_readonly(LINEAS - 1).start_index).y + r.height
                th = math.ceil(alto / Pango.SCALE)
                self.largo = (lay, th)
            P.append((MARGEN + 20, y, lay, TEXTO))
            self.punto = y + min(th, 22) / 2
            y += th
            extra = "" if self.pregunta or self.estado in ("hablando", "listo", "escuchando", "pausa") else self.detalle
            if extra:
                lay = self.disena("Noto Sans 9", extra, util - 20, 2)
                P.append((MARGEN + 20, y + 4, lay, TENUE))
                y += 4 + lay.get_pixel_size()[1]
            if self.pregunta:
                lay = self.disena("Monospace 9", self.pregunta["detalle"], util - 22, 6)
                h = lay.get_pixel_size()[1]
                bot.append(("", MARGEN, y + 10, util, h + 16))
                P.append((MARGEN + 11, y + 18, lay, "#cfd5df"))
                y += 26 + h
                mitad = (util - 8) / 2
                for k, (cual, t) in enumerate((("si", "Sí, hazlo"), ("no", "No"))):
                    x = MARGEN + k * (mitad + 8)
                    bot.append((cual, x, y + 10, mitad, 34))
                    lay = self.disena("Noto Sans 10", t, mitad)
                    lw, lh = lay.get_pixel_size()
                    P.append((x + (mitad - lw) / 2, y + 10 + (34 - lh) / 2, lay, FONDO if cual == "si" else TEXTO))
                y += 44
            hablando = not self.pregunta and self.estado in ("hablando", "pausa")
            if hablando:
                for k, (cual, t) in enumerate((("sigue", "Seguir") if self.pausado else ("enmudece", "Callar"), ("termina", "Cerrar"))):
                    x = ANCHO - MARGEN - 148 + k * 78
                    bot.append((cual, x, y + 8, 70, 26))
                    lay = self.disena("Noto Sans 9", t, 70)
                    lw, lh = lay.get_pixel_size()
                    P.append((x + (70 - lw) / 2, y + 8 + (26 - lh) / 2, lay, TEXTO))
                y += 34
            ancho = ANCHO if lista or self.pregunta or extra or hablando or th > 26 else int(max(150, tw + 20 + 2 * MARGEN))
        else:
            ancho = ANCHO
        if lista and self.activo:
            barras.append(("linea", y + 12, 0))
            y += 22
        for t in lista[:4]:
            der = f"{t['hecho']} de {t['total']}" if t["total"] else ""
            lay = self.disena("Noto Sans 10", t["titulo"], util - 90)
            P.append((MARGEN, y, lay, TEXTO))
            if der:
                l2 = self.disena("Noto Sans 9", der, 90)
                P.append((ANCHO - MARGEN - l2.get_pixel_size()[0], y + 1, l2, TENUE))
            y += lay.get_pixel_size()[1]
            if t["total"]:
                barras.append(("barra", y + 6, min(t["hecho"] / t["total"], 1)))
                y += 11
            elif t["texto"]:
                lay = self.disena("Noto Sans 9", t["texto"], util)
                P.append((MARGEN, y + 1, lay, TENUE))
                y += 1 + lay.get_pixel_size()[1]
            y += 9
        if lista:
            y -= 9
        return P, barras, bot, ancho, int(y + 13)

    def coloca(self):
        P, barras, bot, w, h = self.dibujo = self.piezas()
        self.w, self.h = w, h
        self.botones = [b for b in bot if b[0]]
        d = Gdk.Display.get_default()
        g = (d.get_primary_monitor() or d.get_monitor(0)).get_workarea()
        x = g.x + (16 if "izquierda" in self.esquina else g.width - w - 16)
        y = g.y + (16 if "arriba" in self.esquina else g.height - h - 40)
        self.resize(w, h)
        self.move(x, y)
        if not self.suave:
            self.recorta(w, h, lambda cr: (redondo(cr, 0, 0, w, h, RADIO), cr.fill()))
        # Solo los botones reciben clics; el resto se atraviesa.
        reg = cairo.Region([cairo.RectangleInt(int(a), int(b), int(c), int(e)) for _, a, b, c, e in ([] if self.sordo else self.botones)])
        self.get_window().input_shape_combine_region(reg, 0, 0)
        self.queue_draw()

    def pintar(self, cr):
        if not hasattr(self, "dibujo"):
            return
        P, barras, bot, w, h = self.dibujo
        if self.suave:
            cr.set_operator(cairo.OPERATOR_SOURCE)
            cr.set_source_rgba(0, 0, 0, 0)
            cr.paint()
            cr.set_operator(cairo.OPERATOR_OVER)
        redondo(cr, 0.5, 0.5, w - 1, h - 1, RADIO)
        cr.set_source_rgb(*rgb(FONDO))
        cr.fill_preserve()
        cr.set_line_width(1)
        cr.set_source_rgb(*rgb(BORDE))
        cr.stroke()
        if self.activo:
            cr.set_source_rgb(*rgb(COLOR.get(self.estado, TENUE)))
            cr.arc(MARGEN + 5, self.punto, 4.5, 0, 2 * math.pi)
            cr.fill()
        for tipo, y, f in barras:
            cr.set_source_rgb(*rgb(BORDE))
            if tipo == "linea":
                cr.rectangle(MARGEN, y, w - 2 * MARGEN, 1)
                cr.fill()
                continue
            redondo(cr, MARGEN, y, w - 2 * MARGEN, 3, 1.5)
            cr.fill()
            if f:
                cr.set_source_rgb(*rgb("#6fb8e8"))
                redondo(cr, MARGEN, y, max(3, (w - 2 * MARGEN) * f), 3, 1.5)
                cr.fill()
        for cual, x, y, a, b in bot:
            cr.set_source_rgb(*rgb({"si": TEXTO, "": "#1a1e26"}.get(cual, "#262c38")))
            redondo(cr, x, y, a, b, 8)
            cr.fill()
        for x, y, lay, color in P:
            cr.set_source_rgb(*rgb(color))
            cr.save()
            if self.largo and lay is self.largo[0]:
                cr.rectangle(x, y, w - x, self.largo[1])
                cr.clip()
                y -= self.desliz
            cr.move_to(x, y)
            PangoCairo.show_layout(cr, lay)
            cr.restore()

    def resto(self):
        """Segundos que faltan para terminar de leer lo que se dice."""
        return max(0, len(self.dice) / CPS - (time.monotonic() - self.t_dice)) if self.dice else 0

    def pon_dice(self, texto):
        if not self.dice or not texto.startswith(self.dice[:20]) and not self.dice.startswith(texto[:20]):
            self.t_dice, self.desliz = time.monotonic(), 0
        self.dice = texto

    def desliza(self):
        """Acerca el texto, poco a poco, a la línea que se va leyendo."""
        if not (self.largo and self.activo):
            return
        lay, alto = self.largo
        leido = self.dice[:int((time.monotonic() - self.t_dice) * CPS)]
        y = lay.index_to_pos(len(leido.encode())).y / Pango.SCALE
        meta = max(0, min(y - alto * 2 / LINEAS, lay.get_pixel_size()[1] - alto))
        if abs(meta - self.desliz) > 0.5:
            self.desliz += (meta - self.desliz) * 0.08
            self.queue_draw()


class App:
    def __init__(self, esquina):
        self.panel = Panel(esquina, lambda cual: print(json.dumps({"boton": cual}), flush=True))
        self.halo, self.marca = Halo(), Marca()
        self.trabaja = False
        self.visible = False
        self.oculto = False
        self.t_marca = self.t_fin = 0
        self.animando = False
        GLib.timeout_add(1000, self.encima)
        GLib.io_add_watch(sys.stdin.fileno(), GLib.IO_IN | GLib.IO_HUP, self.leer)
        self.buf = b""

    def leer(self, fd, cond):
        import os
        datos = os.read(fd, 65536)
        if not datos:
            Gtk.main_quit()
            return False
        self.buf += datos
        *lineas, self.buf = self.buf.split(b"\n")
        for linea in lineas:
            try:
                self.orden(json.loads(linea))
            except Exception as e:
                print("overlay:", e, file=sys.stderr, flush=True)
        return True

    def tic(self):
        if self.con_halo():
            self.halo.seguir()
        if not self.oculto:
            self.panel.desliza()
        self.animando = self.se_mueve()
        return self.animando

    def se_mueve(self):
        """¿Hay algo que animar? Si no, el reloj de 60 veces por segundo se para: dormido, el panel no gasta nada."""
        return self.con_halo() or bool(self.panel.largo and self.panel.activo and not self.oculto)

    def con_halo(self):
        """El cursor se señala mientras Jarvis pueda moverlo, aunque esté hablando de otra cosa."""
        return not self.oculto and (self.visible and self.trabaja or any(t.get("raton") for t in self.panel.tareas))

    def encima(self):
        for v in (self.marca, self.halo, self.panel):
            if v.get_visible():
                v.get_window().raise_()
        return True

    def refresca(self):
        p = self.panel
        p.activo = self.visible
        ver = (self.visible or p.tareas) and not self.oculto
        if ver:
            p.coloca()
            p.show()
        else:
            p.hide()
        if self.con_halo():
            self.halo.seguir()
            self.halo.show()
            self.halo.queue_draw()
        else:
            self.halo.hide()
        if self.oculto:
            self.marca.hide()
        if not self.animando and self.se_mueve():
            self.animando = True
            GLib.timeout_add(16, self.tic)

    def dormir(self):
        self.t_fin = 0
        self.visible = False
        self.panel.dice = ""
        self.refresca()
        return False

    def oye_clics(self):
        self.panel.sordo = False
        self.refresca()
        return False

    def quita_marca(self):
        self.t_marca = 0
        self.marca.hide()
        return False

    def orden(self, m):
        op = m["op"]
        p = self.panel
        if op == "estado":
            p.estado, p.titulo = m["estado"], m["texto"]
            self.halo.color = COLOR.get(m["estado"], COLOR["actuando"])
            self.trabaja = m["estado"] in ("actuando", "claude", "pensando")
            if m["estado"] in ("escuchando", "pensando", "claude"):
                p.dice = ""
            if self.t_fin:
                GLib.source_remove(self.t_fin)
                self.t_fin = 0
            self.visible = True
            if m["estado"] == "listo":
                p.detalle = ""
                self.t_fin = GLib.timeout_add(int(max(m.get("ms", 7000), p.resto() * 1000 + 3000)), self.dormir)
            self.refresca()
        elif op == "log":
            if m["tipo"] == "dice":
                p.pon_dice(m["texto"][:6000])
            elif m["tipo"] == "error":
                p.detalle = m["texto"][:160]
            else:
                p.detalle = (f"«{m['texto'][:160]}»" if m["tipo"] == "oye" else m["texto"][:160]).split("\n")[0]
            self.refresca()
        elif op == "vivo":              # texto que se está generando ahora mismo
            if m["tipo"] == "dice":
                p.pon_dice(m["texto"][:6000])
            else:
                p.detalle = m["texto"][-160:].replace("\n", " ")
            self.refresca()
        elif op == "tareas":
            p.tareas = m["lista"]
            self.refresca()
        elif op == "pregunta":
            p.pregunta = {"motivo": m["motivo"][0].upper() + m["motivo"][1:], "detalle": m["detalle"][:900]} if m.get("detalle") else None
            self.refresca()
        elif op == "marca":
            if self.t_marca:
                GLib.source_remove(self.t_marca)
            self.marca.poner(*m["rect"], m.get("texto", ""), self.halo.color)
            self.t_marca = GLib.timeout_add(m.get("ms", 1800), self.quita_marca)
        elif op == "pausado":
            p.pausado = m["valor"]
            self.refresca()
        elif op == "clic":
            self.halo.pulso = 12
            p.sordo = True              # el clic es de Jarvis: que no pulse sus propios botones
            self.refresca()
            GLib.timeout_add(700, self.oye_clics)
            Gdk.Display.get_default().sync()
            print(json.dumps({"ok": 1}), flush=True)
        elif op in ("ocultar", "mostrar"):
            self.oculto = op == "ocultar"
            self.refresca()
            Gdk.Display.get_default().sync()
            print(json.dumps({"ok": 1}), flush=True)


if __name__ == "__main__":
    App(sys.argv[1] if len(sys.argv) > 1 else "abajo-derecha")
    Gtk.main()
