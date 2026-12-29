"""Órdenes frecuentes resueltas al instante, sin modelo."""
import re
import subprocess
import time
from pathlib import Path

from .politica import normaliza

NUM = {w: i for i, w in enumerate("cero uno dos tres cuatro cinco seis siete ocho nueve diez".split())}
DIAS = "lunes martes miércoles jueves viernes sábado domingo".split()
MESES = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()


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
    t = re.sub(r"^((oye|hey|vale|venga|bueno|pues|a ver|vamos a ver|[jyh]ar[vb]i[sz]|harvies|harris|cand[iy]s|candies|candice) )+", "", t)
    t = re.sub(r" (por favor|porfa)$|^(por favor|porfa) ", "", t)

    if m := re.fullmatch(r"(?:(?:me )?(?:puedes|podrias|quiero|quiero que|necesito que)(?: me)? )?(?:abre|abreme|abrime|abras|abrir|abrirme|lanza|inicia|ejecuta)"
                         r"(?: (?:el|la|un|una))?(?: (?:programa|aplicacion|app)(?: de)?)? (.+?)(?: (?:ya|ahora|anda|venga|porfa))?", t):
        if not re.search(r"\by\b|\be\b", m[1]) and h.busca_app(m[1])[1] >= 0.85:
            r = h.usar("abrir", {"nombre": m[1]})[0]
            return "No he podido abrirlo." if r.startswith("Error") else f"Abro {m[1][0].upper() + m[1][1:]}."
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
        return time.strftime("Son las %-H:%M, señor.")
    if re.fullmatch(r"(dime )?(que (dia|fecha) es( hoy)?|que dia es hoy|la fecha)", t):
        l = time.localtime()
        return f"{DIAS[l.tm_wday].capitalize()}, {l.tm_mday} de {MESES[l.tm_mon - 1]} de {l.tm_year}."
    if re.fullmatch(r"(cuanta |como va la |que )?bateria( me)?( queda| tengo| hay)?", t):
        return _bateria()
    if m := re.match(r"(?:recuerda|acuerdate de|apunta|memoriza)(?: de)? que (.+)", t):
        if re.search(r"\b(a las? \d+|a las? (una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce)|manana|esta (tarde|noche)|dentro de|en \d+ (minutos?|horas?))\b", t):
            return None             # quizá quiere un aviso: lo decide el modelo
        dato = original[re.search(r"\bque\b", original, re.I).end():].strip()
        h.usar("recordar", {"texto": dato[0].upper() + dato[1:]})
        return "Lo recordaré, señor."
    if m := re.match(r"olvi[dsz]a(?:te|lo)?(?: de)?(?: que| lo de)? (.+)", t):
        r = h.usar("olvidar", {"consulta": m[1]})[0]
        return "Olvidado." if r.startswith("Olvidado") else "Lo dejo como está." if r.startswith("No borrado") else "No tengo ningún recuerdo sobre eso."
    if re.fullmatch(r"(nada|dejalo|olvidalo|para|cancela|callate)", t):
        return ""
    return None
