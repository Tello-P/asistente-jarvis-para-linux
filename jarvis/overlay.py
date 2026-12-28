"""Capa visual (GTK3, Python del sistema). Recibe JSON por stdin.

Usa ventanas recortadas (XShape), así que no hace falta compositor. Los clics la
atraviesan: nunca estorba al ratón.
"""
import json
import math
import sys
from collections import deque

import cairo
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo  # noqa: E402

COLOR = {"escuchando": "#5ec8f2", "pensando": "#e0a84e", "actuando": "#7fc98f", "hablando": "#c79bf0",
         "confirmar": "#f2705e", "claude": "#d97757", "listo": "#8a93a6"}
ICONO = {"oye": "TÚ", "piensa": "PIENSA", "hace": "HACE", "dice": "DICE", "error": "ERROR", "claude": "CLAUDE"}
ANCHO, ALTO = 460, 250


def rgb(h):
    return tuple(int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))


class Capa(Gtk.Window):
    """Ventana flotante, sin foco y transparente a los clics."""
    def __init__(self, w, h):
        super().__init__(type=Gtk.WindowType.POPUP)
        self.set_accept_focus(False)
        self.set_app_paintable(True)
        self.set_default_size(w, h)
        self.resize(w, h)
        self.connect("draw", lambda _, cr: self.pintar(cr) or True)
        self.realize()
        self.get_window().input_shape_combine_region(cairo.Region(), 0, 0)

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


class Panel(Capa):
    def __init__(self, esquina):
        self.estado, self.titulo = "listo", "Listo"
        self.lineas = deque(maxlen=12)
        self.vivo = None
        super().__init__(ANCHO, ALTO)
        self.esquina = esquina

    def colocar(self):
        d = Gdk.Display.get_default()
        g = (d.get_primary_monitor() or d.get_monitor(0)).get_workarea()
        x = g.x + (16 if "izquierda" in self.esquina else g.width - ANCHO - 16)
        y = g.y + (16 if "arriba" in self.esquina else g.height - ALTO - 40)
        self.move(x, y)

    def pintar(self, cr):
        c = rgb(COLOR.get(self.estado, "#8a93a6"))
        cr.set_source_rgb(0.075, 0.086, 0.11)
        cr.paint()
        cr.set_source_rgb(*c)
        cr.rectangle(0, 0, ANCHO, 3)
        cr.fill()
        cr.arc(20, 23, 6, 0, 2 * math.pi)
        cr.fill()
        self.texto(cr, 36, 13, "Sans Bold 11", self.titulo, c, ANCHO - 50, 1)
        y = ALTO - 10
        lineas = list(self.lineas) + ([self.vivo] if self.vivo else [])
        for n, (tipo, t) in enumerate(reversed(lineas)):
            lay = self.disena("Sans 10", t, ANCHO - 90, 7 if n == 0 else 2)
            h = lay.get_pixel_size()[1]
            if y - h < 40:
                break
            y -= h
            col = rgb("#f2705e") if tipo == "error" else (0.55, 0.59, 0.66)
            self.texto(cr, 12, y + 2, "Sans Bold 7", ICONO.get(tipo, tipo.upper()), col, 62, 1)
            cr.set_source_rgb(*((0.93, 0.94, 0.96) if n == 0 else (0.66, 0.69, 0.75)))
            cr.move_to(74, y)
            PangoCairo.show_layout(cr, lay)
            y -= 6

    def disena(self, fuente, t, ancho, lineas):
        lay = self.create_pango_layout(t)
        lay.set_font_description(Pango.FontDescription(fuente))
        lay.set_width(ancho * Pango.SCALE)
        lay.set_wrap(Pango.WrapMode.WORD_CHAR)
        lay.set_height(-lineas)
        lay.set_ellipsize(Pango.EllipsizeMode.END)
        return lay

    def texto(self, cr, x, y, fuente, t, color, ancho, lineas):
        cr.set_source_rgb(*color)
        cr.move_to(x, y)
        PangoCairo.show_layout(cr, self.disena(fuente, t, ancho, lineas))


class App:
    def __init__(self, esquina):
        self.panel, self.halo, self.marca = Panel(esquina), Halo(), Marca()
        self.visible = False
        self.oculto = False
        self.t_marca = self.t_fin = 0
        GLib.timeout_add(16, self.tic)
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
        if self.visible and not self.oculto:
            self.halo.seguir()
        return True

    def encima(self):
        for v in (self.marca, self.halo, self.panel):
            if v.get_visible():
                v.get_window().raise_()
        return True

    def refresca(self):
        if self.oculto or not self.visible:
            for v in (self.panel, self.halo, self.marca):
                v.hide()
        else:
            self.panel.colocar()
            self.panel.show()
            self.halo.seguir()
            self.halo.show()
        self.panel.queue_draw()
        self.halo.queue_draw()

    def dormir(self):
        self.t_fin = 0
        self.visible = False
        self.refresca()
        return False

    def quita_marca(self):
        self.t_marca = 0
        self.marca.hide()
        return False

    def orden(self, m):
        op = m["op"]
        if op == "estado":
            self.panel.estado, self.panel.titulo = m["estado"], m["texto"]
            self.halo.color = COLOR.get(m["estado"], COLOR["actuando"])
            if self.t_fin:
                GLib.source_remove(self.t_fin)
                self.t_fin = 0
            self.visible = True
            if m["estado"] == "listo":
                self.t_fin = GLib.timeout_add(int(m.get("ms", 9000)), self.dormir)
            self.refresca()
        elif op == "log":
            self.panel.vivo = None
            self.panel.lineas.append((m["tipo"], m["texto"][:1500]))
            self.panel.queue_draw()
        elif op == "vivo":          # texto que se está generando ahora mismo
            self.panel.vivo = (m["tipo"], m["texto"][-600:])
            self.panel.queue_draw()
        elif op == "marca":
            if self.t_marca:
                GLib.source_remove(self.t_marca)
            self.marca.poner(*m["rect"], m.get("texto", ""), self.halo.color)
            self.t_marca = GLib.timeout_add(m.get("ms", 1800), self.quita_marca)
        elif op == "clic":
            self.halo.pulso = 12
        elif op in ("ocultar", "mostrar"):
            self.oculto = op == "ocultar"
            self.refresca()
            Gdk.Display.get_default().sync()
            print("ok", flush=True)


if __name__ == "__main__":
    App(sys.argv[1] if len(sys.argv) > 1 else "abajo-derecha")
    Gtk.main()
