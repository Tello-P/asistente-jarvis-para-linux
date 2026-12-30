"""Órdenes frecuentes resueltas al instante, sin modelo."""
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import papelera
from .avisos import CUANTO, dura, segundos
from .politica import normaliza

NUM = {w: i for i, w in enumerate("cero uno dos tres cuatro cinco seis siete ocho nueve diez".split())}
DIAS = "lunes martes miércoles jueves viernes sábado domingo".split()
ESTADO = (r"(y )?(como van?|que tal van?)( (la|las|el|los|lo|tu|tus|eso|con) .+| eso| todo)?|(y )?que (estas haciendo|haces|esta haciendo|tareas tienes|te queda)( ahora)?( mismo)?( en (segundo plano|la pantalla|mi pantalla))?"
          r"|por donde vas?|cuanto te (queda|falta)")
MESES = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()

# Órdenes sobre las tareas de fondo; no deben cortar lo que esté haciendo en primer plano.
CONTROL = r"(?:para|cancela|deten)(?: ya)? (?:(?:la|las|el|lo de|lo del|lo de la) )?(descargas?|tareas?|tarea de .+|todo|todas(?: las tareas)?|busqueda|segundo plano)"


def va_de(que, tarea):
    """¿Habla de ese encargo? Basta con que coincida el principio de una palabra: «descarga», «descargar»."""
    de = normaliza(f"{tarea.titulo} {tarea.orden}")
    return any(re.search(rf"\b{re.escape(p[:6])}", de) for p in que.split() if len(p) > 3)


def i3(orden):
    def f(h):
        r = h.usar("i3", {"orden": orden}, directa=True)[0]
        return "No he podido." if r.startswith("Error") else ""
    return f


def _volumen(cambio):
    subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"], timeout=5)
    subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", cambio], timeout=5)


def _bateria():
    for b in sorted(Path("/sys/class/power_supply").glob("BAT*")):
        est = {"Charging": "cargando", "Discharging": "descargando", "Full": "llena"}.get((b / "status").read_text().strip(), "enchufada")
        return f"Batería al {(b / 'capacity').read_text().strip()} %, {est}."
    return "No veo ninguna batería."


# Consultar la hora y poco más no cambia nada: no hace falta esperar a ver si el usuario sigue.
ACCION = re.compile(r"^(abre|abreme|lanza|inicia|cierra|ve|vete|cambia|vuelve|pasa|enfoca|llevame|mueve|manda|lleva|pon\w*|quita|sube|baja|ajusta|silenci\w+|bloquea|haz|saca|toma"
                    r"|deshaz|recupera|crea|avisa\w*|recuerda\w*|cancela|para|deten|borra|pausa|sigue|siguiente|anterior|reproduce|olvida\w*|apunta|memoriza|aprende)\b")


def intenta(texto, h):
    """Respuesta, o None si le toca al modelo. Con h=None solo dice si parece una acción inmediata."""
    if h is None:
        t = re.sub(r"^\W*(oye |hey )?(jarvis\W+)?", "", normaliza(texto))
        return bool(ACCION.match(t))
    original = texto.strip().strip("¿?¡!. ")
    t = re.sub(r"[¿?¡!.,]", "", normaliza(original)).strip()
    t = re.sub(r"^((oye|hey|vale|venga|bueno|pues|a ver|vamos a ver|[jyh]ar[vb]i[sz]|harvies|harris|cand[iy]s|candies|candice) )+", "", t)
    t = re.sub(r" (por favor|porfa)$|^(por favor|porfa) ", "", t)

    if m := re.fullmatch(r"(?:(?:me )?(?:puedes|podrias|quiero|quiero que|necesito que)(?: me)? )?(?:abre|abreme|abrime|abras|abrir|abrirme|lanza|inicia|ejecuta)"
                         r"(?: (?:el|la|un|una))?(?: (?:programa|aplicacion|app)(?: de)?)? (.+?)(?: (?:ya|ahora|anda|venga|porfa))?", t):
        if not re.search(r"\by\b|\be\b", m[1]) and h.busca_app(m[1])[1] >= 0.85:
            def abre(o):
                r = o.usar("abrir", {"nombre": m[1]})[0]
                return "No he podido abrirlo." if r.startswith("Error") else ""
            return h.n.enseguida(original, f"Abrir {m[1]}", abre, f"Abro {m[1][0].upper() + m[1][1:]}.")
    if m := re.fullmatch(r"(?:pon|ponme|reproduce)(?: la)? (?:cancion|musica|algo)(?: de)? (.+?)(?: en (?:youtube|yutub)(?: music)?)?", t) \
            or re.fullmatch(r"(?:pon|ponme|reproduce) (.+) en (?:youtube|yutub)(?: music)?", t):
        return h.n.pon_musica(original[normaliza(original).find(m[1]):][:len(m[1])])
    if m := re.fullmatch(r"(pausa|para|quita|sigue|reanuda|continua)(?: con)? la (?:musica|cancion)|(siguiente|anterior) cancion|pasa(?: de)? la? ?cancion", t):
        accion = m[2] or {"pausa": "pausa", "para": "pausa", "quita": "cierra", None: "siguiente"}.get(m[1], "sigue")
        r = h.usar("musica", {"accion": accion}, directa=True)[0]
        return "No hay música puesta." if r.startswith("Error") else f"Suena {r}." if accion in ("siguiente", "anterior") else "Hecho."
    if re.fullmatch(ESTADO, t):
        ts = h.n.tareas.activas()
        if (q := re.search(r" (?:(?:la|las|el|los|lo|con|de|del|tu|tus) )+(.+)$", t)) and q[1] not in ("eso", "todo", "tarea", "tareas"):
            suyas = [x for x in h.n.tareas.lista if not x.privada and va_de(q[1], x)]
            if not suyas:
                return None                     # «¿cómo va el Madrid?»: no es de los encargos, o lo ve el modelo
            ts = [x for x in suyas if x.activa]
            if not ts:
                return None
        return " ".join(f"{x.resumen()}." for x in ts) if ts else "No tengo nada en marcha."
    if m := re.fullmatch(CONTROL, t):
        ts = h.n.tareas.activas()
        if not ts:
            return "No tengo nada en marcha."
        if re.search(r"\btod[oa]s?\b|\btareas\b", t) or len(ts) == 1 and m[1] == "tarea":
            h.n.tareas.para_todas()
            return "Parado."
        elegidas = [x for x in ts if x.sitio == "fondo"] if m[1] == "segundo plano" else [x for x in ts if va_de(re.sub(r"^tarea de ", "", m[1]), x)]
        for x in elegidas:
            h.n.tareas.para(x)
        return "Parado." if elegidas else "¿Cuál paro? " + "; ".join(x.titulo for x in ts) + "."
    if re.fullmatch(r"(ensename|muestrame|dejame ver) (que haces|lo que haces|la pantalla virtual|tu pantalla)", t):
        return h.n.mira()
    if re.fullmatch(r"cierra (la |esta )?ventana", t):
        def cierra(o):
            o.ov.log("hace", "Cierro la ventana activa")      # orden directa: no pregunta
            o._i3msg("kill")
        return h.n.enseguida(original, "Cerrar la ventana", cierra, "Cerrada.")
    if m := re.fullmatch(r"(?:ve|cambia|vete|pasa|llevame)(?:te)? al? (?:el )?(?:escritorio|espacio)(?: de trabajo)?(?: numero)? (\w+)", t):
        n = NUM.get(m[1], int(m[1]) if m[1].isdigit() else None)
        if n is not None:
            return h.n.enseguida(original, f"Escritorio {n}", i3(f"workspace number {n}"), f"Escritorio {n}.")
    if m := re.fullmatch(r"(?:mueve|manda|lleva|pasa) (?:esto|esta ventana|la ventana)(?: actual)? al? (?:el )?(?:escritorio|espacio)(?: numero)? (\w+)", t):
        n = NUM.get(m[1], int(m[1]) if m[1].isdigit() else None)
        if n is not None:
            return h.n.enseguida(original, f"Mover la ventana al {n}", i3(f"move container to workspace number {n}"), f"Movida al {n}.")
    if m := re.fullmatch(r"(?:ve|cambia|vuelve|pasa|enfoca)(?:te)? (?:al? |el |la )*(.+)", t):
        if (v := h.busca_ventana(m[1])) is not None:
            return h.n.enseguida(original, f"Ir a {m[1]}", lambda o: o.enfoca(v, m[1]), "Aquí está.")
    if re.fullmatch(r"(abre|ensename) (el |la )?(ultim[oa]|lo ultimo)( archivo| descarga)?( que (he |has )?(descargue|descargaste|descargado|baje|bajado)| descargad[oa]| de descargas)?", t):
        return h.n.enseguida(original, "Abrir la última descarga", lambda o: o.abre_ultimo())
    if m := re.fullmatch(r"abre (?:la carpeta (?:de )?)?(descargas|documentos|imagenes|musica|videos|escritorio)", t):
        return h.n.enseguida(original, f"Abrir {m[1]}", lambda o: o.abre_carpeta(m[1]))
    if re.fullmatch(r"(haz|saca|toma)(me)? una captura( de pantalla| de la pantalla)?", t):
        return h.n.enseguida(original, "Hacer una captura", lambda o: o.foto())
    if re.fullmatch(r"bloquea( la pantalla| el (ordenador|pc|equipo))?", t):
        subprocess.Popen(["i3lock"] if shutil.which("i3lock") else ["loginctl", "lock-session"])
        return "Bloqueado."
    if re.fullmatch(r"deshaz( lo ultimo| eso| lo que has hecho)?|recupera lo (ultimo|que has borrado)( que has borrado)?", t):
        return papelera.deshaz() or "No tengo nada que deshacer."
    if m := re.fullmatch(rf"(?:pon|ponme|crea|inicia)(?:me)? (?:un temporizador|una cuenta atras|una alarma)(?: de| en| dentro de| para dentro de)? (?:{CUANTO})", t) \
            or re.fullmatch(rf"(?:avisame|avisa)(?: en| dentro de) (?:{CUANTO})", t):
        if s := segundos(m.groups()):
            h.n.avisos.pon(s)
            return f"Le aviso en {dura(s)}."
    if m := re.fullmatch(rf"(?:avisame|recuerdame)(?: en| dentro de) (?:{CUANTO})(?: de)?(?: que)? (.+)", t):
        if s := segundos(m.groups()[:4]):
            h.n.avisos.pon(s, original[normaliza(original).rfind(m[5]):] if m[5] in normaliza(original) else m[5])
            return f"Se lo recuerdo en {dura(s)}."
    if m := re.fullmatch(rf"(?:avisame|recuerdame)(?: de)?(?: que)? (.+?)(?: en| dentro de) (?:{CUANTO})", t):
        if s := segundos(m.groups()[1:5]):
            h.n.avisos.pon(s, m[1])
            return f"Se lo recuerdo en {dura(s)}."
    if m := re.fullmatch(r"(?:quita|cancela|para|borra) (?:el|los|la|las) (temporizador(?:es)?|alarmas?|avisos?|recordatorios?)", t):
        if m[1].startswith(("temp", "alarm")):
            return "Quitado." if h.n.avisos.quita() else "No hay ninguno puesto."
        if len(h.n.avisos.lista()) > 1:
            return None                 # cuál de ellos: lo decide el modelo
        return "Quitado." if h.n.avisos.quita(todos=True) else "No hay ninguno puesto."
    if re.fullmatch(r"(cuanto|que) (le )?(queda|falta|tiempo queda)( al| para el| del)? (temporizador|aviso)", t):
        l = [a for a in h.n.avisos.lista() if a[1] and ("aviso" in t or not a[2])]
        return f"Quedan {dura(max(1, l[0][1] - time.time()))}." if l else "No hay ninguno puesto."
    if re.fullmatch(r"(aprende|memoriza|registra) mi voz|solo hazme caso a mi", t):
        return h.n.aprende_voz()
    if re.fullmatch(r"olvida mi voz|haz caso a (todos|todo el mundo)", t):
        h.n.quien.olvida()
        return "De acuerdo, atenderé a cualquiera."
    if m := re.fullmatch(r"olvida como (?:se hace |hacer |hago )?(.+)", t):
        return "Olvidado; lo pensaré de nuevo." if h.n.recetas.olvida(m[1]) else "No tenía ninguna receta para eso."
    if re.fullmatch(r"(pon(la|lo)?|quita)( en| la)? pantalla completa", t):
        return h.n.enseguida(original, "Pantalla completa", i3("fullscreen toggle"), "Hecho.")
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
