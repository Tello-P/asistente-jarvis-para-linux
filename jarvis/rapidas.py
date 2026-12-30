"""Órdenes frecuentes resueltas al instante, sin modelo."""
import re
import subprocess
import time
from pathlib import Path

from .politica import normaliza

NUM = {w: i for i, w in enumerate("cero uno dos tres cuatro cinco seis siete ocho nueve diez".split())}
DIAS = "lunes martes miércoles jueves viernes sábado domingo".split()
MESES = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()

# Órdenes sobre las tareas de fondo; no deben cortar lo que esté haciendo en primer plano.
CONTROL = r"(?:para|cancela|deten)(?: ya)? (?:(?:la|las|el|lo de|lo del|lo de la) )?(descargas?|tareas?|tarea de .+|todo|todas(?: las tareas)?|busqueda|segundo plano)"


def _volumen(cambio):
    subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"], timeout=5)
    subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", cambio], timeout=5)


def _bateria():
    for b in sorted(Path("/sys/class/power_supply").glob("BAT*")):
        est = {"Charging": "cargando", "Discharging": "descargando", "Full": "llena"}.get((b / "status").read_text().strip(), "enchufada")
        return f"Batería al {(b / 'capacity').read_text().strip()} %, {est}."
    return "No veo ninguna batería."


def intenta(texto, h):
    """Respuesta, o None si le toca al modelo."""
    original = texto.strip().strip("¿?¡!. ")
    t = re.sub(r"[¿?¡!.,]", "", normaliza(original)).strip()
    t = re.sub(r"^(oye |hey )?jarvis ", "", t)
    t = re.sub(r" (por favor|porfa)$|^(por favor|porfa) ", "", t)

    if m := re.fullmatch(r"(?:abre|abreme|lanza|inicia)(?: (?:el|la|un|una))? (.+)", t):
        if not re.search(r"\by\b|\be\b", m[1]) and h.busca_app(m[1])[1] >= 0.85:
            r = h.usar("abrir", {"nombre": m[1]})[0]
            return "No he podido abrirlo." if r.startswith("Error") else f"Abro {original[-len(m[1]):]}."
    if m := re.fullmatch(r"(?:pon|ponme|reproduce)(?: la)? (?:cancion|musica|algo)(?: de)? (.+?)(?: en (?:youtube|yutub)(?: music)?)?", t) \
            or re.fullmatch(r"(?:pon|ponme|reproduce) (.+) en (?:youtube|yutub)(?: music)?", t):
        return h.n.pon_musica(original[normaliza(original).find(m[1]):][:len(m[1])])
    if m := re.fullmatch(r"(pausa|para|quita|sigue|reanuda|continua)(?: con)? la (?:musica|cancion)|(siguiente|anterior) cancion|pasa(?: de)? la? ?cancion", t):
        accion = m[2] or {"pausa": "pausa", "para": "pausa", "quita": "cierra", None: "siguiente"}.get(m[1], "sigue")
        r = h.usar("musica", {"accion": accion})[0]
        return "No hay música puesta." if r.startswith("Error") else f"Suena {r}." if accion in ("siguiente", "anterior") else "Hecho."
    if re.fullmatch(r"(y )?(como van?|que tal van?)( (la|las|el|lo|tu|tus) \w+| eso| todo)?|que (estas haciendo|tareas tienes|te queda)( en segundo plano)?", t):
        ts = h.n.tareas.activas()
        return " ".join(f"{x.resumen()}." for x in ts) if ts else "No tengo nada en marcha."
    if m := re.fullmatch(CONTROL, t):
        ts = h.n.tareas.activas()
        if not ts:
            return "No tengo nada en marcha."
        if re.search(r"tod[oa]s?|tareas", t) or len(ts) == 1:
            h.n.tareas.para_todas()
            return "Parado."
        elegidas = [x for x in ts if normaliza(m[1])[:6] in normaliza(f"{x.titulo} {x.orden}")]
        for x in elegidas:
            h.n.tareas.para(x)
        return "Parado." if elegidas else "¿Cuál paro? " + "; ".join(x.titulo for x in ts) + "."
    if re.fullmatch(r"(ensename|muestrame|dejame ver) (que haces|lo que haces|la pantalla virtual|tu pantalla)", t):
        return h.n.mira()
    if re.fullmatch(r"cierra (la |esta )?ventana", t):
        h.ov.log("hace", "Cierro la ventana activa")      # orden directa: no pregunta
        h._i3msg("kill")
        return "Cerrada."
    if m := re.fullmatch(r"(?:ve|cambia|vete|pasa|llevame)(?:te)? al? (?:el )?(?:escritorio|espacio)(?: de trabajo)?(?: numero)? (\w+)", t):
        n = NUM.get(m[1], int(m[1]) if m[1].isdigit() else None)
        if n is not None:
            h.usar("i3", {"orden": f"workspace number {n}"})
            return f"Escritorio {n}."
    if re.fullmatch(r"(pon(la|lo)?|quita)( en| la)? pantalla completa", t):
        h.usar("i3", {"orden": "fullscreen toggle"})
        return "Hecho."
    if m := re.fullmatch(r"(sube|baja)(?:me)?(?: el)? volumen(?: (?:un |al |a )?(\d+)(?: ?%| por ciento)?)?", t):
        n = min(int(m[2] or 10), 100)
        absoluto = bool(re.search(r" (al|a) \d", t))
        _volumen(f"{n}%" if absoluto else f"{'+' if m[1] == 'sube' else '-'}{n}%")
        return f"Volumen al {n} %." if absoluto else "Volumen " + ("subido." if m[1] == "sube" else "bajado.")
    if m := re.fullmatch(r"(?:pon|ajusta)(?: el)? volumen al? (\d+)(?: ?%| por ciento)?", t):
        _volumen(f"{min(int(m[1]), 100)}%")
        return f"Volumen al {min(int(m[1]), 100)} %."
    if re.fullmatch(r"silencio|silencia(te)?|quita el sonido", t):
        subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1"], timeout=5)
        return "Silenciado."
    if re.fullmatch(r"(dime )?(que horas? (es|son)|la hora)", t):
        return time.strftime("Son las %-H:%M.")
    if re.fullmatch(r"(dime )?(que (dia|fecha) es( hoy)?|que dia es hoy|la fecha)", t):
        l = time.localtime()
        return f"{DIAS[l.tm_wday].capitalize()}, {l.tm_mday} de {MESES[l.tm_mon - 1]} de {l.tm_year}."
    if re.fullmatch(r"(cuanta |como va la |que )?bateria( me)?( queda| tengo| hay)?", t):
        return _bateria()
    if m := re.match(r"(?:recuerda|acuerdate de|apunta|memoriza)(?: de)? que (.+)", t):
        dato = original[re.search(r"\bque\b", original, re.I).end():].strip()
        h.usar("recordar", {"texto": dato[0].upper() + dato[1:]})
        return "Lo recordaré."
    if m := re.match(r"olvi[dsz]a(?:te|lo)?(?: de)?(?: que| lo de)? (.+)", t):
        r = h.usar("olvidar", {"consulta": m[1]})[0]
        return "Olvidado." if r.startswith("Olvidado") else "Lo dejo como está." if r.startswith("No borrado") else "No tengo ningún recuerdo sobre eso."
    if re.fullmatch(r"(nada|dejalo|olvidalo|para|cancela|callate)", t):
        return ""
    return None
