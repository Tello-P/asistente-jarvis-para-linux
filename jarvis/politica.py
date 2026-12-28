"""Qué acciones necesitan confirmación. Cada función devuelve el motivo o None.

Lista blanca: solo pasa sin preguntar lo que se sabe inofensivo. Es una red de
seguridad para errores del modelo, no una jaula contra un programa malicioso.
"""
import re
import shlex
import unicodedata


def normaliza(s):
    s = unicodedata.normalize("NFD", (s or "").lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


LECTURA = set("""ls cat head tail wc grep rg pwd whoami id date cal uptime uname free df du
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
