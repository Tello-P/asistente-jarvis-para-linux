"""Órdenes frecuentes resueltas al instante, sin modelo."""
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import papelera
from .avisos import CUANTO, NUMERO, dura, numero, segundos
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


def tal_cual(original, trozo):
    """El trozo ya normalizado, con las tildes y mayúsculas que tenía en la frase."""
    i = normaliza(original).rfind(trozo)
    return original[i:i + len(trozo)] if i >= 0 else trozo


def cuando(ts):
    """La hora de un aviso, para decirla: «a las 18:05», «el lunes 4 a las 9:00»."""
    if ts is None:
        return "la próxima vez que me encienda"
    l, h = time.localtime(ts), time.localtime()
    dia = "" if l[:3] == h[:3] else f"el {DIAS[l.tm_wday]} {l.tm_mday} " if ts - time.time() < 20 * 86400 else f"el {l.tm_mday} de {MESES[l.tm_mon - 1]} "
    return f"{dia}a la{'s' * (l.tm_hour != 1)} {time.strftime('%-H:%M', l)}"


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
                    r"|deshaz|recupera|crea|avisa\w*|recuerda\w*|cancela|para|deten|borra|pausa|sigue|siguiente|anterior|reproduce|olvida\w*|apunta|memoriza|aprende|mas volumen|menos volumen|escritorio|pantalla completa|apaga\w*|reinicia\w*|suspende)\b")
EQUIPO = r"(?:ordenador|pc|equipo|portatil|computadora|maquina|sistema)"


def intenta(texto, h):
    """Respuesta, o None si le toca al modelo. Con h=None solo dice si parece una acción inmediata."""
    if h is None:
        t = re.sub(r"^\W*(oye |hey )?(jarvis\W+)?", "", normaliza(texto))
        return bool(ACCION.match(t))
    original = texto.strip().strip("¿?¡!. ")
    t = re.sub(r"[¿?¡!]|(?<!\d)[.,]|[.,](?!\d)", "", normaliza(original)).strip()      # «1,5 horas» conserva la coma
    t = re.sub(r"^((oye|hey|vale|venga|bueno|pues|a ver|vamos a ver|[jyh]ar[vb]i[sz]|harvies|harris|cand[iy]s|candies|candice) )+", "", t)
    t = re.sub(r" (por favor|porfa)$|^(por favor|porfa) ", "", t)

    if m := re.fullmatch(r"(?:(?:me )?(?:puedes|podrias|quiero|quiero que|necesito que)(?: me)? )?(?:abre|abreme|abrime|abras|abrir|abrirme|me abres|lanza|inicia|ejecuta)(?: otra vez| de nuevo)?"
                         r"(?: (?:el|la|un|una))?(?: (?:programa|aplicacion|app)(?: de)?)? (.+?)(?: (?:ya|ahora|anda|venga|porfa))?", t):
        if not re.search(r"\by\b|\be\b", m[1]) and h.busca_app(m[1])[1] >= 0.85:
            def abre(o):
                r = o.usar("abrir", {"nombre": m[1]})[0]
                return "No he podido abrirlo." if r.startswith("Error") else ""
            return h.n.enseguida(original, f"Abrir {m[1]}", abre, f"Abro {m[1][0].upper() + m[1][1:]}.")
    if m := re.fullmatch(r"(?:pon|ponme|reproduce)(?: la)? (?:cancion|musica|algo)(?: de)? (.+?)(?: en (?:youtube|yutub)(?: music)?)?", t) \
            or re.fullmatch(r"(?:pon|ponme|reproduce) (.+) en (?:youtube|yutub)(?: music)?", t):
        return h.n.pon_musica(original[normaliza(original).find(m[1]):][:len(m[1])])
    if m := re.fullmatch(r"(pausa|para|quita|sigue|reanuda|continua)(?: con)? la (?:musica|cancion)|(siguiente|anterior) cancion|pasa(?: de| a la)?(?: la| siguiente)? cancion", t):
        accion = m[2] or {"pausa": "pausa", "para": "pausa", "quita": "cierra", None: "siguiente"}.get(m[1], "sigue")
        r = h.usar("musica", {"accion": accion}, directa=True)[0]
        return "No hay música puesta." if r.startswith("Error") else f"Suena {r}." if accion in ("siguiente", "anterior") else "Hecho."
    if m := re.fullmatch(r"(pon|ponme)(?: la| algo de)? musica|pon la siguiente", t):       # solo si ya había: lo demás, que lo piense el modelo
        r = h.usar("musica", {"accion": "sigue" if m[1] else "siguiente"}, directa=True)[0]
        return None if r.startswith("Error") else "Hecho." if m[1] else f"Suena {r}."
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
    if re.fullmatch(r"cierra ((la |esta )?ventana( actual)?|esto)", t):
        def cierra(o):
            o.ov.log("hace", "Cierro la ventana activa")      # orden directa: no pregunta
            o._i3msg("kill")
        return h.n.enseguida(original, "Cerrar la ventana", cierra, "Cerrada.")
    if m := re.fullmatch(r"cierra(?: el| la)? (.+)", t):
        if vs := h.busca_ventanas(m[1], programa=True):
            return h.n.enseguida(original, f"Cerrar {m[1]}", lambda o: o.cierra_ventanas(vs, m[1]), "Cerrado.")
    if m := re.fullmatch(rf"(apaga|apagame|reinicia|reiniciame|suspende)(?: ya)? (?:el |la |mi |este )?{EQUIPO}(?: ya| ahora)?", t):
        return h.n.energia({"apaga": "poweroff", "reini": "reboot", "suspe": "suspend"}[m[1][:5]])
    if m := re.fullmatch(r"(?:(?:ve|cambia|vete|pasa|llevame)(?:te)? al? (?:el )?)?(?:escritorio|espacio)(?: de trabajo)?(?: numero)? (\w+)", t):
        n = NUM.get(m[1], int(m[1]) if m[1].isdigit() else None)
        if n is not None:
            return h.n.enseguida(original, f"Escritorio {n}", i3(f"workspace number {n}"), f"Escritorio {n}.")
    if m := re.fullmatch(r"(?:mueve|manda|lleva|pasa) (?:esto|esta ventana|la ventana)(?: actual)? al? (?:el )?(?:(?:escritorio|espacio)(?: numero)? )?(\w+)", t):
        n = NUM.get(m[1], int(m[1]) if m[1].isdigit() else None)
        if n is not None:
            return h.n.enseguida(original, f"Mover la ventana al {n}", i3(f"move container to workspace number {n}"), f"Movida al {n}.")
    if m := re.fullmatch(r"(?:ve|cambia|vuelve|pasa|enfoca)(?:te)? (?:al? |el |la )*(.+)", t):
        if vs := h.busca_ventanas(m[1]):
            return h.n.enseguida(original, f"Ir a {m[1]}", lambda o: o.enfoca(vs[0], m[1]), "Aquí está.")
    if re.fullmatch(r"(abre|ensename) (el |la )?(ultim[oa]|lo ultimo)( archivo| descarga)?( que (he |has )?(descargue|descargaste|descargado|baje|bajado)| descargad[oa]| de descargas)?", t):
        return h.n.enseguida(original, "Abrir la última descarga", lambda o: o.abre_ultimo())
    if m := re.fullmatch(r"abre (?:la carpeta (?:de )?)?(descargas|documentos|imagenes|musica|videos|escritorio)", t):
        return h.n.enseguida(original, f"Abrir {m[1]}", lambda o: o.abre_carpeta(m[1]))
    if re.fullmatch(r"(haz|saca|toma)(me)? una captura( de pantalla| de la pantalla)?", t):
        return h.n.enseguida(original, "Hacer una captura", lambda o: o.foto())
    if re.fullmatch(r"bloquea( la pantalla| el (ordenador|pc|equipo))?", t):
        subprocess.Popen(["i3lock"] if shutil.which("i3lock") else ["loginctl", "lock-session"])
        return "Bloqueado."
    if re.fullmatch(r"deshaz(lo)?( lo ultimo| eso| lo que has hecho)?|recupera lo (ultimo|que has borrado)( que has borrado)?", t):
        return papelera.deshaz() or "No tengo nada que deshacer."
    if m := re.fullmatch(rf"(?:(?:pon|ponme|crea|inicia)(?:me)? )?(?:un |una )?(?:temporizador|cuenta atras|alarma)(?: de| en| para| dentro de| para dentro de)? {CUANTO}(?: para (?:que )?(.+))?", t) \
            or re.fullmatch(rf"(?:avisame|avisa)(?: en| dentro de) {CUANTO}()", t):
        if s := segundos(m[1]):
            h.n.avisos.pon(s, tal_cual(original, m[2]) if m[2] else "")
            return f"Le aviso en {dura(s)}."
    if m := re.fullmatch(rf"(?:avisame|recuerdame)(?: en| dentro de) {CUANTO}(?: de)?(?: que)? (?!y )(.+)", t) \
            or re.fullmatch(rf"(?:avisame|recuerdame)(?: de)?(?: que)? (?P<que>.+?)(?: en| dentro de) {CUANTO}", t):
        que, cuanto = (m["que"], m[2]) if "que" in m.re.groupindex else (m[2], m[1])
        if s := segundos(cuanto):
            h.n.avisos.pon(s, tal_cual(original, que))
            return f"Se lo recuerdo en {dura(s)}."
    if m := re.fullmatch(r"(?:quita|cancela|para|borra) (?:el|los|la|las) (temporizador(?:es)?|alarmas?|avisos?|recordatorios?)", t):
        if m[1].startswith(("temp", "alarm")):
            return "Quitado." if h.n.avisos.quita() else "No hay ninguno puesto."
        if len(h.n.avisos.lista()) > 1:
            return None                 # cuál de ellos: lo decide el modelo
        return "Quitado." if h.n.avisos.quita(todos=True) else "No hay ninguno puesto."
    if m := re.fullmatch(r"(cuanto|que) (le )?(queda|falta|tiempo queda)(( al| para el| del| de)? (temporizador|aviso|alarma))?", t):
        l = [a for a in h.n.avisos.lista() if a[1] and ("aviso" in t or not a[2])]
        if not l:
            return "No hay ninguno puesto." if m[4] else None
        d = dura(max(1, l[0][1] - time.time()))
        return f"Queda{'' if d.startswith('1 ') else 'n'} {d}."
    if re.fullmatch(r"(dime )?(que|cuales) (son )?(mis )?(avisos|recordatorios|alarmas|temporizadores)( tengo| hay)?( puestos| pendientes| programados)?( para hoy)?|(dime |lee |leeme )?mis (avisos|recordatorios)", t):
        hoy = time.localtime()[:3]
        l = [a for a in h.n.avisos.lista() if "para hoy" not in t or a[1] and time.localtime(a[1])[:3] == hoy]
        return f"{'Tiene uno' if len(l) == 1 else f'Tiene {len(l)}'}: " + "; ".join(f"{a[2].rstrip('.') or 'un temporizador'}, {cuando(a[1])}" for a in l[:5]) + "." if l else "No tiene ninguno."
    if re.fullmatch(r"(aprende|memoriza|registra) mi voz|solo hazme caso a mi", t):
        return h.n.aprende_voz()
    if re.fullmatch(r"olvida mi voz|haz caso a (todos|todo el mundo)", t):
        h.n.quien.olvida()
        return "De acuerdo, atenderé a cualquiera."
    if m := re.fullmatch(r"olvida como (?:se hace |hacer |hago )?(.+)", t):
        return "Olvidado; lo pensaré de nuevo." if h.n.recetas.olvida(m[1]) else "No tenía ninguna receta para eso."
    if re.fullmatch(r"((pon(la|lo)?|quita)( en| la)? )?pantalla completa", t):
        return h.n.enseguida(original, "Pantalla completa", i3("fullscreen toggle"), "Hecho.")
    if m := re.fullmatch(rf"(sube|baja)(?:me)?(?: (un poco|mucho))?(?: el)? volumen(?: (un poco|mucho)| (?:(un |al |a )?({NUMERO})(?: ?%| por ciento)?))?", t):
        n = min(round(numero(m[5])), 100) if m[5] else {"un poco": 5, "mucho": 25}.get(m[2] or m[3], 10)
        absoluto = m[4] in ("al ", "a ")
        _volumen(f"{n}%" if absoluto else f"{'+' if m[1] == 'sube' else '-'}{n}%")
        return f"Volumen al {n} %." if absoluto else "Volumen " + ("subido." if m[1] == "sube" else "bajado.")
    if m := re.fullmatch(r"(mas|menos) volumen", t):
        _volumen("+10%" if m[1] == "mas" else "-10%")
        return "Volumen " + ("subido." if m[1] == "mas" else "bajado.")
    if m := re.fullmatch(rf"(?:pon|ajusta|sube|baja)(?:me)?(?: el)? volumen (?:al? ({NUMERO})(?: ?%| por ciento)?|(al maximo|a tope|a la mitad))", t):
        n = {"al maximo": 100, "a tope": 100, "a la mitad": 50}.get(m[2]) or min(round(numero(m[1])), 100)
        _volumen(f"{n}%")
        return f"Volumen al {n} %."
    if re.fullmatch(r"(activa|pon|devuelve|vuelve a poner|recupera) el sonido|quita el silencio", t):
        subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"], timeout=5)
        return "Con sonido."
    if re.fullmatch(r"silencio|silencia(te)?|quita el sonido", t):
        subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1"], timeout=5)
        return "Silenciado."
    if re.fullmatch(r"(dime |me (puedes decir|dices) )?(que horas? (es|son|tienes)|la hora)( ahora)?( mismo)?", t):
        return time.strftime(f"{'Es la' if time.localtime().tm_hour == 1 else 'Son las'} %-H:%M, señor.")
    if re.fullmatch(r"(dime |me (puedes decir|dices) )?((a |en )?que (dia|fecha) (es|estamos)( hoy)?|que dia de la semana es( hoy)?|la fecha)( de hoy)?", t):
        l = time.localtime()
        return f"{DIAS[l.tm_wday].capitalize()}, {l.tm_mday} de {MESES[l.tm_mon - 1]} de {l.tm_year}."
    if re.fullmatch(r"(cuanta |como (?:va|esta) (?:de |la )?|que )?bateria( me)?( queda| tengo| hay)?", t):
        return _bateria()
    if m := re.match(r"(?:recuerda|acuerdate de|apunta|memoriza)(?: de)? que (.+)", t):
        if re.search(r"\b(a las? \d+|a las? (una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce)|manana|esta (tarde|noche)|el (lunes|martes|miercoles|jueves|viernes|sabado|domingo)|dentro de|en \d+ (minutos?|horas?))\b", t):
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
