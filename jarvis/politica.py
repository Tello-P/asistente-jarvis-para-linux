"""Qué acciones necesitan confirmación. Cada función devuelve el motivo o None.

Lista blanca: solo pasa sin preguntar lo que se sabe inofensivo. Es una red de
seguridad para errores del modelo, no una jaula contra un programa malicioso.
"""
import glob
import os
import re
import shlex
import unicodedata


def normaliza(s):
    s = unicodedata.normalize("NFD", (s or "").lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


LECTURA = set("""cd ls cat head tail wc grep rg pwd whoami id date cal uptime uname free df du
lsblk lscpu lsusb lspci sensors ps pgrep file stat which echo printf basename dirname realpath
cut tr nproc acpi fastfetch neofetch pstree lsof ss find locate xrandr""".split())

# Programas con subcomandos: solo estos son de lectura.
SUBCOMANDOS = {
    "git": {"status", "log", "diff", "show"},
    "systemctl": {"status", "is-active", "is-enabled", "list-units", "list-timers"},
    "pacman": {"-Q", "-Qs", "-Qi", "-Ql", "-Qe", "-Qu", "-Ss", "-Si"},
    "pactl": {"list", "info", "get-sink-volume", "get-sink-mute"},
    "ip": {"a", "addr", "route"},
    "nmcli": {"device"},
    "flatpak": {"list", "info"},
}
ARG_PELIGROSO = re.compile(
    r"^(-delete|-exec\w*|-ok\w*|-fprint\w*|-fls|--output(=.*)?|--ext-diff|--textconv|--pre(=.*)?|--hostname-bin.*|-K|--kill"
    r"|--off|--output=.*|disconnect|connect|delete|modify|set|down|up|add|del|flush|change|replace)$")
SECRETO = re.compile(
    r"\.ssh|\.gnupg|shadow|\.env\b|credential|password|passwd|contrase|token|secret|\.pem\b|id_rsa|id_ed25519"
    r"|\.netrc|logins\.json|key4\.db|cookies|keyring|\.claude|/environ\b|history|clave|\.config/jarvis", re.I)


def riesgo_comando(cmd):
    if SECRETO.search(cmd):
        return "puede leer datos secretos"
    if re.search(r"[;&<>`$(){}\n\\]", re.sub(r"&&|2>/dev/null|2>&1", " ", cmd)):
        return "usa funciones avanzadas de la shell"
    cmd = re.sub(r"2>/dev/null|2>&1", " ", cmd)
    for parte in re.split(r"&&|\|\|?", cmd):
        try:
            palabras = shlex.split(parte)
        except ValueError:
            return "no se entiende el comando"
        if not palabras:
            return "no se entiende el comando"
        prog, args = palabras[0], palabras[1:]
        if any(ARG_PELIGROSO.match(a) for a in args):
            return "puede modificar cosas"
        if prog in ("rg", "lsof") or prog == "grep" and any(re.match(r"-\w*[rR]|--(deref|rec)|-d", a) for a in args):
            return "lee muchos archivos a la vez"
        if any(re.search(r"[*?\[]", a) and re.search(r"(^|/)\.", a) for a in args) and prog != "find":
            return "lee archivos ocultos"
        if prog == "ss" and any(re.match(r"-\w*K", a) for a in args):
            return "corta conexiones"
        if prog in LECTURA:
            if prog == "date" and any(not a.startswith("+") for a in args):
                return "cambia la hora"
            if prog == "xrandr" and args:
                return "cambia la pantalla"
            continue
        if prog in SUBCOMANDOS and args and args[0] in SUBCOMANDOS[prog]:
            continue
        return "puede modificar el sistema"
    return None


I3_LIBRE = {"workspace", "focus", "move", "fullscreen", "floating", "layout", "split", "resize", "scratchpad"}


def riesgo_i3(orden):
    for parte in re.split(r"[;,]", re.sub(r"\[[^\]]*\]", " ", orden)):
        verbo = parte.split()[0].lower() if parte.split() else ""
        if verbo == "kill":
            return "cierra una ventana"
        if verbo not in I3_LIBRE:
            return "orden de i3 poco habitual"
    return None


CLIC = re.compile(
    r"\b(compra\w*|pagar?|pago|pedido|suscri\w+|envia\w*|publica\w*|elimina\w*|borra\w*|vacia\w*|formatea\w*|desinstala\w*"
    r"|transferi\w+|acepto|autoriza\w*|cerrar sesion|apagar|reiniciar|buy|pay|order|purchase|checkout|send|submit|post|tweet"
    r"|delete|remove|erase|format|uninstall|authorize|sign out|log ?out|confirm\w*|permitir|allow|sobrescribir|overwrite)\b")
TERMINAL = re.compile(r"term|kitty|alacritty|konsole|urxvt|tilix|ghostty|\bst\b|guake|foot", re.I)
MENSAJERIA = re.compile(r"whatsapp|telegram|discord|slack|signal|gmail|outlook|correo|mail|teams|messenger|instagram|mensaje|chat", re.I)
ENTER = {"return", "enter", "kp_enter"}


def riesgo_clic(etiqueta):
    m = CLIC.search(normaliza(etiqueta))
    return f"pulsa «{etiqueta[:60]}»" if m else None


def riesgo_teclado(clase, titulo, tecla=None, texto=""):
    """tecla: combinación xdotool. texto: lo que se va a escribir."""
    if TERMINAL.search(clase or ""):
        return "escribe en una terminal"
    if tecla:
        partes = {p.lower() for p in re.split(r"[+\s]", tecla)}
        if partes & {"super", "super_l", "super_r", "mod4", "alt", "alt_l", "mod1"} and partes & (ENTER | {"d", "q", "e"}):
            return "atajo del gestor de ventanas"
        intro = bool(partes & ENTER)
        if "shift" in partes and "delete" in partes:
            return "borrado permanente"
    else:
        intro = "\n" in texto or "\r" in texto
    if intro and MENSAJERIA.search(f"{clase} {titulo}"):
        return "puede enviar un mensaje"
    return None


# ---- confirmar = "minimo": actúa sin preguntar salvo en lo que no tiene vuelta atrás ----
_P = r"(?<![\w.-])"             # principio de palabra; vale /bin/rm, no vale --rm
_F = r"(?![\w.-])"
# «su» también es una palabra española («de su fuente»): solo cuenta donde puede ser un comando.
ADMIN = re.compile(_P + r"(sudo|doas|pkexec|run0)" + _F + "|" + _P + r"su\s+(-|root\b)"
                   + r"|(?:^|[;&|(`\n\"'/]|\b(?:exec|env|command|nohup|setsid|then|do|else)\s)\s*su(?=$|[\s;&|)\"'`])")
BORRA = re.compile(
    _P + r"(rm|rmdir|unlink|shred|srm|truncate|dd|wipefs|fdisk|parted|mkfs[.\w]*|trash[\w-]*)" + _F
    + r"|\bgio\s+trash\b|\s--?delete\b|--remove-source-files|\brmtree\b|\bos\.(remove|unlink|rmdir)\b|\.unlink\(|\bunlinkSync\b"
    + r"|\bgit\b.*\b(clean|reset\s+--hard|checkout\s+(--|\.)|restore|branch\s+-D|stash\s+(drop|clear))"
    + r"|\bgit\b.*\bpush\b.*(\s-f\b|--force|--delete|\s\+\w)|\bcrontab\s+-r\b"
    + r"|\b(uninstall|prune)\b|\bdrop\s+(table|database)\b|\bdelete\s+from\b", re.I)
APAGA = re.compile(_P + r"(poweroff|reboot|shutdown|halt)" + _F + r"|\bi3-msg\b.*\bexit\b|\bloginctl\s+(terminate|kill)", re.I)
CREDENCIAL = re.compile(
    r"\.ssh\b|\.gnupg|/shadow\b|\.env\b|credential|id_rsa|id_ed25519|\.pem\b|\.netrc|logins\.json|key4\.db|cookies|keyring"
    r"|/environ\b|\bclave-(nube|voz)\b|\.password-store|\.kdbx", re.I)
PROPIO = re.compile(r"\bjarvis\s+si\b|jarvis\.sock|jarvis\S*/(config\.toml|politica\.py)|\.config/jarvis\b", re.I)
REDIRIGE = re.compile(r"(?<![>=-])>\|?\s*(?![>&(])(\"[^\"]+\"|'[^']+'|[^\s;&|<>]+)")
COMPRA = re.compile(r"\b(compra\w*|pagar?|pago|pedido|suscri\w+|transferi\w+|buy|pay|order|purchase|checkout|subscribe)\b")
BORRA_CLIC = re.compile(r"\b(elimina\w*|borra\w*|vacia\w*|formatea\w*|desinstala\w*|sobrescribir|delete|remove|erase|format|uninstall|overwrite"
                        r"|apagar|reiniciar|shut ?down|restart)\b")


def _ruta(ruta, base="~"):
    return os.path.join(os.path.expanduser(base), os.path.expanduser(os.path.expandvars(ruta.strip("\"'"))))


def _existe(ruta, base="~"):
    r = _ruta(ruta, base)
    return not r.startswith("/dev/") and os.path.isfile(r)


def _pisa(cmd):
    """¿Escribe encima de un archivo que ya existe? Sigue los «cd», mira los «>» y los destinos de cp, mv, install y tee."""
    base = "~"
    for parte in re.split(r"&&|\|\|?|;|\n", cmd):
        if any(_existe(m[1], base) for m in REDIRIGE.finditer(parte)):
            return True
        try:
            palabras = shlex.split(parte)
        except ValueError:
            continue
        while palabras and re.fullmatch(r"\w+=.*|command|env|nohup|nice|time|then|do|else|\(", palabras[0], re.S):
            palabras = palabras[1:]
        if not palabras:
            continue
        prog, args = os.path.basename(palabras[0]), palabras[1:]
        rutas, opciones = [a for a in args if not a.startswith("-")], [a for a in args if a.startswith("-")]
        if prog == "cd":
            base = _ruta(rutas[0], base) if rutas else "~"
        elif prog == "tee":
            if not any(re.match(r"-\w*a|--append", o) for o in opciones) and any(_existe(x, base) for x in rutas):
                return True
        elif prog in ("cp", "mv", "install") and len(rutas) > 1:
            if any(re.match(r"-[a-zA-Z]*[nib]|--(no-clobber|interactive|backup)", o) for o in opciones):
                continue
            *origenes, destino = rutas
            if os.path.isdir(_ruta(destino, base)):
                origenes = [y for x in origenes for y in glob.glob(_ruta(x, base)) or [x]]
                if any(_existe(os.path.join(_ruta(destino, base), os.path.basename(x.rstrip("/")))) for x in origenes):
                    return True
            elif _existe(destino, base):
                return True
    return False


def minimo_comando(cmd):
    if not cmd.strip():
        return "no se entiende el comando"
    # También sin comillas ni barras: r''m y \rm son rm.
    for c in (cmd, re.sub(r"['\"\\]", "", cmd)):
        if ADMIN.search(c):
            return "necesita permisos de administrador"
        if BORRA.search(c):
            return "borra o destruye datos"
        if APAGA.search(c):
            return "apaga el equipo o cierra la sesión"
        if CREDENCIAL.search(c):
            return "toca contraseñas o claves"
        if PROPIO.search(c):
            return "cambia los permisos de Jarvis"
    if any(_existe(m[1]) for m in REDIRIGE.finditer(cmd)) or _pisa(cmd):
        return "sobrescribe un archivo"
    return None


def minimo_i3(orden):
    if re.search(r"(^|[;,\]])\s*exit\b", orden):
        return "cierra la sesión"
    return minimo_comando(orden)


def minimo_clic(etiqueta):
    e = normaliza(etiqueta)
    return f"pulsa «{etiqueta[:60]}»" if COMPRA.search(e) or BORRA_CLIC.search(e) else None


def minimo_teclado(clase, titulo, tecla=None, texto=""):
    if tecla:
        partes = {p.lower() for p in re.split(r"[+\s]", tecla)}
        return "borrado permanente" if "shift" in partes and "delete" in partes else None
    return minimo_comando(texto) if texto.strip() and TERMINAL.search(clase or "") else None


# ---- órdenes directas: lo que el usuario ha pedido con sus palabras no se le vuelve a preguntar ----
def _ordena(verbos):
    """El verbo mandando algo: al principio o tras una coma o «y». No vale «cómo borrar», «no borres» ni «el botón que borra»."""
    return re.compile(r"(?:^|[,.;:!?¡¿]|\b(?:y|luego|despues|entonces)\b)[\s,.;:!?¡¿]*(?:(?:oye|hey|jarvis|vale|venga|bueno|pues|ahora|por favor|luego|despues)[\s,]+)*"
                      r"(?:(?:me )?(?:puedes|podrias|quiero|quiero que|necesito que)(?: me)? )?(?:me )?(?:" + verbos + r")(?:me)?(?:l[oae]s?)?\b")


PIDE = {
    "borrar": _ordena(r"borr(?:a|ar|es)|elimin(?:a|ar|es)|suprim(?:e|ir|as)|(?:tira|manda|mueve|echa)\w*\b.{0,60}\ba la (?:papelera|basura)"),
    "cerrar": _ordena(r"cierr(?:a|es)|cerrar|mat(?:a|ar|es)"),
    "apagar": _ordena(r"apag(?:a|ar|ues)"),
    "reiniciar": _ordena(r"reinici(?:a|ar|es)"),
    "enviar": _ordena(r"envi(?:a|ar|es)|mand(?:a|ar|es)|public(?:a|ar)|publiques"),
}
NIEGA = re.compile(r"\b(?:no|sin|nunca|ni|antes de)\s+(?:me |lo |la |los |las |se )*(?:borr|elimin|suprim|tir|cerr|cierr|mat|apag|reinici|envi|mand|public)")
SIN_VUELTA = re.compile(r"definitiv|permanent|para siempre|forever|vaciar|empty|formate|format\b|cuenta\b|account")
_CLIC = {"borrar": r"elimina\w*|borra\w*|delete|remove|suprimir|papelera|trash", "cerrar": r"cerrar(?! sesion)|close|quit|salir", "apagar": r"apagar|shut ?down|power off",
         "reiniciar": r"reiniciar|restart|reboot", "enviar": r"envia\w*|publica\w*|send|post|submit|tweet"}


def _a_la_papelera(cmd):
    """¿Solo borra con el `rm` de Jarvis, que va a la papelera y se puede deshacer?"""
    if re.search(r"[|<>`$(){}\\&]", cmd.replace("&&", ";")):
        return False
    borra = False
    for parte in re.split(r"&&|;|\n", cmd):
        try:
            p = shlex.split(parte)
        except ValueError:
            return False
        if p and (p[0] == "rm" or p[:2] == ["gio", "trash"]):
            borra = True
        elif p and p[0] not in ("cd", "ls", "echo"):
            return False
    return borra


def directa(dicha, que, valor):
    """¿Es justo lo que ha mandado el usuario? dicha: sus palabras literales, nunca las de un modelo. Pagar, las contraseñas,
    sudo y lo que no se puede deshacer se preguntan siempre."""
    t = normaliza(dicha).strip()
    if not t or not valor or NIEGA.search(t):
        return False
    pide = {k for k, r in PIDE.items() if r.search(t)}
    if que == "clic":
        e = normaliza(valor)
        return not COMPRA.search(e) and not SIN_VUELTA.search(e) and any(re.search(rf"\b(?:{_CLIC[k]})\b", e) for k in pide)
    if que == "intro":
        return "enviar" in pide
    if que == "i3":
        verbos = [(x.split() or [""])[0].lower() for x in re.split(r"[;,]", re.sub(r"\[[^\]]*\]", " ", valor))]
        return "cerrar" in pide and "kill" in verbos and all(v in I3_LIBRE | {"kill"} for v in verbos)
    if que != "comando" or CREDENCIAL.search(valor) or PROPIO.search(valor):
        return False
    c = valor.strip()
    if m := re.fullmatch(r"systemctl (poweroff|reboot)|(poweroff|reboot)|shutdown (?:-[hP] )?now|shutdown (-r) now", c):
        return ("reiniciar" if (m[1] or m[2]) == "reboot" or m[3] else "apagar") in pide
    if m := re.fullmatch(r"(?:pkill|killall)(?: -(?:15|TERM|x|f|i))* ['\"]?([\w.-]{3,})['\"]?", c):
        return "cerrar" in pide and re.search(rf"\b{re.escape(normaliza(m[1]))}\b", t) is not None
    return "borrar" in pide and _a_la_papelera(c)
