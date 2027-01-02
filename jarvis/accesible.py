"""Lee los controles de la ventana activa por AT-SPI (Python del sistema).
Una petición JSON por línea en stdin, una respuesta por línea en stdout."""
import json
import sys
import time
from collections import deque

import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402

R = Atspi.Role
INTERACTIVO = {
    R.PUSH_BUTTON: "botón", R.TOGGLE_BUTTON: "botón", R.CHECK_BOX: "casilla", R.RADIO_BUTTON: "opción",
    R.ENTRY: "campo", R.PASSWORD_TEXT: "contraseña", R.COMBO_BOX: "desplegable", R.LINK: "enlace",
    R.MENU: "menú", R.MENU_ITEM: "menú", R.CHECK_MENU_ITEM: "menú", R.RADIO_MENU_ITEM: "menú",
    R.PAGE_TAB: "pestaña", R.LIST_ITEM: "elemento", R.TREE_ITEM: "elemento", R.TABLE_CELL: "celda",
    R.SLIDER: "deslizador", R.SPIN_BUTTON: "campo", R.ICON: "icono", R.TEXT: "campo",
}
LEIBLE = {R.LABEL: "texto", R.HEADING: "título", R.PARAGRAPH: "texto", R.STATIC: "texto"}


def ventana(pid, titulo):
    activa = None
    esc = Atspi.get_desktop(0)
    for i in range(esc.get_child_count()):
        try:
            app = esc.get_child_at_index(i)
            mio = app.get_process_id() == pid
            for j in range(app.get_child_count()):
                v = app.get_child_at_index(j)
                if mio and v.get_name() == titulo:
                    return v
                if mio and v.get_state_set().contains(Atspi.StateType.ACTIVE):
                    activa = v
        except Exception:
            continue
    return activa


def recorre(raiz, maximo, limite):
    fin, res, cola = time.time() + limite, [], deque([raiz])
    while cola and len(res) < maximo and time.time() < fin:
        n = cola.popleft()
        try:
            est = n.get_state_set()
            rol = n.get_role()
            if n is not raiz and not est.contains(Atspi.StateType.SHOWING):
                continue
            tipo = INTERACTIVO.get(rol) or LEIBLE.get(rol)
            if tipo:
                nombre = (n.get_name() or "").strip()
                valor = ""
                if tipo == "campo" and n.get_text_iface():
                    valor = Atspi.Text.get_text(n, 0, 80).strip()
                if tipo != "contraseña" and not nombre and not valor:
                    nombre = (n.get_description() or "").strip()
                c = n.get_component_iface()
                e = c.get_extents(Atspi.CoordType.SCREEN) if c else None
                if e and e.width > 1 and e.height > 1 and (nombre or valor or tipo in ("campo", "contraseña")):
                    res.append({"tipo": tipo, "nombre": nombre[:120], "valor": valor,
                                "rect": [e.x, e.y, e.width, e.height],
                                "foco": est.contains(Atspi.StateType.FOCUSED)})
            hijos = min(n.get_child_count(), 300)
            cola.extend(filter(None, (n.get_child_at_index(k) for k in range(hijos))))
        except Exception:
            continue
    return res


Atspi.init()
Atspi.set_timeout(400, 1500)
for linea in sys.stdin:
    try:
        p = json.loads(linea)
        v = ventana(p["pid"], p["titulo"])
        r = recorre(v, p.get("max", 150), 2.0) if v else []
    except Exception as e:
        print("accesible:", e, file=sys.stderr, flush=True)
        r = []
    print(json.dumps(r), flush=True)
