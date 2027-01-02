"""Convierte un texto escrito en uno que se lee bien en voz alta: cifras, unidades, siglas,
direcciones y palabras extranjeras. En pantalla siempre se ve el texto original."""
import json
import re

from .config import DATOS

DICCIONARIO = {
    "firefox": "Fáirfox", "chrome": "Croum", "chromium": "Cróumium", "google": "Gúguel", "youtube": "Yutúb", "gmail": "Yiméil",
    "music": "Miúsic", "spotify": "Espótifai", "whatsapp": "Uatsap", "linux": "Línux", "github": "Guít jab", "git": "guit",
    "python": "Páiton", "netflix": "Nétflix", "windows": "Uíndous", "twitter": "Tuíter", "facebook": "Féisbuk", "steam": "Estím",
    "wifi": "uifi", "wi-fi": "uifi", "online": "onláin", "streaming": "estrímin", "email": "iméil", "e-mail": "iméil",
    "software": "sófuer", "hardware": "járduer", "claude": "Clod", "gemini": "Yéminai", "sonnet": "Sónet", "jarvis": "Yárvis",
    "docker": "Dóker", "javascript": "Yávascript", "excel": "Éxel", "powerpoint": "Páuerpoint", "outlook": "Áutluk",
    "amazon": "Ámazon", "discord": "Díscord", "reddit": "Rédit", "podcast": "pódcast", "playlist": "pléilist", "link": "linc",
    "bluetooth": "blutúz", "ctrl": "control", "router": "rúter", "backup": "bácap", "commit": "cómit", "vscode": "uve ese code", "bug": "bag",
}
SIGLAS = {"cpu": "cepeú", "gpu": "gepeú", "ram": "ram", "pdf": "pedeefe", "pdfs": "pedeefes", "usb": "u ese be", "url": "u erre ele", "ip": "i pe",
          "html": "hache te eme ele", "ssd": "ese ese de", "tv": "tele", "pc": "pecé", "ok": "oquéi", "dni": "deneí", "sql": "ese cu ele"}
LETRAS = dict(zip("bcdfghjklmnpqrstvwxyz", "be ce de efe ge hache jota ca ele eme ene pe cu erre ese te uve uve_doble equis i_griega zeta".split()))
UNIDADES = {"gb": "gigas", "gib": "gigas", "mb": "megas", "mib": "megas", "kb": "cas", "kib": "cas", "tb": "teras", "tib": "teras",
            "ghz": "gigahercios", "mhz": "megahercios", "hz": "hercios", "km": "kilómetros", "m": "metros", "cm": "centímetros", "mm": "milímetros",
            "kg": "kilos", "g": "gramos", "l": "litros", "ml": "mililitros", "ms": "milisegundos", "s": "segundos", "min": "minutos", "h": "horas",
            "w": "vatios", "v": "voltios", "€": "euros", "$": "dólares", "£": "libras", "°c": "grados", "ºc": "grados", "°": "grados", "%": "por ciento"}
SINGULAR = {"cas": "ca", "gigas": "giga", "megas": "mega", "teras": "tera", "kilos": "kilo", "dólares": "dólar", "por ciento": "por ciento"}
FEMENINO = {"libras", "horas"}
MESES = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
# Femeninas que no lo parecen y masculinas que acaban en «a».
ELLAS = re.compile(r"(?:.*(?:ci[oó]n|si[oó]n|dad|tad|tud|umbre|ciones|siones|dades|tades|tudes|umbres)|(?:mano|foto|moto|radio|noche|clase|tarde|parte|llave|clave|calle|serie|base|nube"
                   r"|frase|fase|fuente|web|api|torre|sede|especie|superficie|leche|gente|muerte|suerte|fiebre|nieve|nave)s?|vez|veces|im[aá]gen(?:es)?|[oó]rden(?:es)?|red(?:es)?|luz|luces|voz|voces"
                   r"|se[ñn]al(?:es)?|ley(?:es)?|flor(?:es)?|tesis|dosis|crisis|razones|raz[oó]n|habitaci[oó]n)")
ELLOS = re.compile(r"(?:d[ií]a|mapa|programa|problema|sistema|tema|idioma|planeta|clima|diagrama|esquema|poema|drama|teorema|fantasma|aroma|lema|dilema|s[ií]ntoma|panorama|telegrama"
                   r"|pijama|tranv[ií]a|gorila|atleta|futbolista|cura|cometa|kilograma|emblema|estratega|euro)s?")
# Tras ellas el número va suelto: «uno de enero», «uno o dos», y no «un de enero».
SUELTAS = set("de del o u y e ni a al en con sin por para que se si es son está están no ya más menos la las el los sobre hasta desde entre como pero porque ha han va van fue era"
              " cuando donde mientras aunque tras según".split())
_N = r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?"
_U = "|".join(sorted(map(re.escape, UNIDADES), key=len, reverse=True))
# F1 a F12, solas o pegadas a otra tecla («Ctrl+F6»); no «f5.6» ni «F16».
_F = r"(?:F[ -]?|f)(1[0-2]|[1-9])(?![\w°º]|[.,]\d)"
TECLA = re.compile(r"(?<![\w°º])" + _F)
NOTA = re.compile(r"\s*\[\[\s*voz\s*:(.*?)\]\]\s*", re.S | re.I)
APRENDIDO = DATOS / "pronunciacion.json"


def femenina(p):
    return bool(ELLAS.fullmatch(p) or re.search(r"as?$", p) and not ELLOS.fullmatch(p))


def letra(n, fem=False, ante_nombre=False):
    from num2words import num2words
    t = num2words(int(n), lang="es")
    if ante_nombre or fem:
        t = re.sub(r"veintiuno$", "veintiuna" if fem else "veintiún", t)
        t = re.sub(r"\buno$", "una" if fem else "un", t)
    return re.sub(r"cientos\b", "cientas", t).replace("quinientos", "quinientas") if fem else t


def numero(s, fem=False, ante_nombre=False):
    """«1.234,5», «4.20» o «0,05» en palabras."""
    miles = re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?", s)
    if miles:
        s = s.replace(".", "")
    ent, _, dec = s.replace(".", ",").partition(",")
    if not miles and (len(ent) > 9 or len(ent) == 9 and ent[0] in "6789" and not dec) or len(ent) > 1 and ent[0] == "0" and not dec:
        return " ".join(letra(c) for c in ent)              # teléfonos, códigos
    if not dec:
        return letra(ent, fem, ante_nombre)
    ceros = len(dec) - len(dec.lstrip("0"))
    return f"{letra(ent)} coma {'cero ' * ceros}{letra(dec) if dec.strip('0') else ''}".strip()


def _unidad(m):
    s, u = m[1], UNIDADES[m[2].lower()]
    if s == "1":
        u = SINGULAR.get(u, re.sub(r"(?<=[^s])e?s$", "", u) if u.endswith("es") and u[-3] in "rl" else u[:-1])
        return f"{'una' if u in ('libra', 'hora') else 'un'} {u}" if u != "por ciento" else "uno por ciento"
    return f"{numero(s, u in FEMENINO, True)} {u}"


def _ante(m):
    if "," in m[1] or m[2] in SUELTAS:
        return f"{numero(m[1])} {m[2]}"
    return f"{numero(m[1], femenina(m[2]), True)} {m[2]}"


def _fecha(d, m, a=""):
    return f"{letra(d)} de {MESES[int(m) - 1]}" + (f" de {letra(a)}" if a else "")


def _version(m):
    """«3.12.1» o una IP, por partes; «1.000.000» es un número."""
    partes = m[0].split(".")
    if len(partes[0]) < 4 and partes[0] != "0" and all(len(x) == 3 for x in partes[1:]) and (len(partes) == 3 or set(partes[1:]) == {"000"}):
        return m[0]
    return " punto ".join(letra(x) for x in partes)


def _rango(m):
    a, b = int(m[1]), int(m[2])
    return f"{m[1]} a {m[2]}" if max(a, b) < 100 or a < b else m[0]


FRACCION = {"1/2": "un medio", "1/3": "un tercio", "2/3": "dos tercios", "1/4": "un cuarto", "3/4": "tres cuartos"}


def cifras(t):
    t = re.sub(r"\b(\d{4})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b", r"\3/\2/\1", t)
    t = re.sub(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", lambda m: _fecha(*m.groups()) if 1 <= int(m[2]) <= 12 else m[0], t)
    t = re.sub(r"(?i)(?<=\b(?:el|al)\s)(\d{1,2})/(0?[1-9]|1[0-2])(?![\w/])", lambda m: _fecha(*m.groups()), t)
    t = re.sub(r"(?i)(?<=\bdel\s)(\d{1,2})/(0?[1-9]|1[0-2])(?![\w/])", lambda m: _fecha(*m.groups()), t)
    t = re.sub(r"(?<![\w/.,])\d/\d(?![\w/])", lambda m: FRACCION.get(m[0], m[0]), t)
    t = re.sub(r"\b([01]?\d|2[0-3]):([0-5]\d)(?::\d\d)?(?:\s*h\b)?", lambda m: letra(m[1], True) + (f" y {letra(m[2])}" if m[2] not in ("00",) else " en punto"), t)
    t = re.sub(r"\bv(?=\d)", "versión ", t)
    t = re.sub(r"\b\d+(?:\.\d+){2,}\b", _version, t)
    t = re.sub(r"(?<![\w/-])(?<!\d[.,])(\d{1,4})\s?[-–]\s?(\d{1,4})(?![\w/-])", _rango, t)
    t = re.sub(r"(?<![\w.,])(\d+)\s?[x×]\s?(?=\d)", r"\1 por ", t)        # 1920x1080
    t = re.sub(r"(?i)\bn\.?[º°]\s?(?=\d)", "número ", t)
    t = re.sub(r"\b([123])\.?ª", lambda m: ("primera", "segunda", "tercera")[int(m[1]) - 1], t)
    t = re.sub(r"\b(\d+)\.?ª", r"\1", t)
    t = re.sub(r"(?<![\w.,])[-−](?=\d)", "menos ", t)
    t = re.sub(rf"\b({_N})\s?([KMGTkmgt]i?[Bb])/s\b", lambda m: f"{numero(m[1])} {UNIDADES[m[2].lower()]} por segundo", t)
    t = re.sub(rf"\b({_N})\s?km/h\b", lambda m: f"{numero(m[1])} kilómetros por hora", t)
    t = re.sub(rf"[$€£](?={_N}\b)({_N})", lambda m: _unidad((lambda s, u: {1: s, 2: u})(m[1], m[0][0])), t)
    t = re.sub(rf"\b({_N})\s?({_U})(?![\w])", _unidad, t, flags=re.I)
    t = re.sub(r"\b(\d+)\.?[ºo°](?!\w)", lambda m: {"1": "primero", "2": "segundo", "3": "tercero"}.get(m[1], letra(m[1])), t)
    t = re.sub(rf"\b({_N})\s+([a-záéíóúñ]+)", _ante, t)
    return re.sub(rf"(?<![\w])({_N})(?![\w])", lambda m: numero(m[1]), t)


def _sigla(m):
    s = m[0]
    if s.lower() in SIGLAS:
        return SIGLAS[s.lower()]
    if len(s) <= 5 and not re.search("[AEIOUÁÉÍÓÚ]", s):
        return " ".join(LETRAS.get(c, c).replace("_", " ") for c in s.lower())
    return s


def teclas(t):
    """«F6» → «efe seis», «Alt-F4» → «Alt más efe cuatro», «F1-F12» → «efe uno a efe doce»."""
    t = re.sub(rf"({TECLA.pattern})\s?[-–]\s?(?={_F})", r"\1 a ", t)
    t = re.sub(rf"({TECLA.pattern})\s?/\s?(?={_F})", r"\1, ", t)
    t = re.sub(rf"(?<=[^\W\d])[-+](?={_F})", " más ", t)
    return TECLA.sub(lambda m: f"efe {letra(m[1])}", t)


class Pronuncia:
    """Diccionario propio + el del usuario ([pronunciacion]) + lo que el cerebro ha ido enseñando."""
    def __init__(self, usuario=None):
        self.fijas = {**DICCIONARIO, **{k.lower(): v for k, v in (usuario or {}).items()}}
        try:
            self.aprendidas = json.loads(APRENDIDO.read_text())
        except (OSError, ValueError):
            self.aprendidas = {}

    def aprende(self, texto):
        """Saca del texto la nota [[voz: palabra=como suena; ...]] y la guarda. Devuelve el texto limpio."""
        nuevas = {}
        for m in NOTA.finditer(texto):
            for par in re.split(r"[;,]", m[1]):
                a, _, b = (x.strip() for x in par.partition("="))
                if re.fullmatch(r"[\w.+-]{2,40}", a) and re.fullmatch(r"[a-záéíóúüñA-ZÁÉÍÓÚÜÑ ]{2,60}", b) and a.lower() not in self.fijas:
                    nuevas[a.lower()] = b
        if nuevas and any(self.aprendidas.get(k) != v for k, v in nuevas.items()):
            self.aprendidas.update(nuevas)
            APRENDIDO.write_text(json.dumps(self.aprendidas, ensure_ascii=False, indent=0))
        return NOTA.sub(" ", texto).strip()

    def __call__(self, t):
        t = teclas(NOTA.sub(" ", t))
        t = re.sub(r"\b([\w.+-]+)@([\w-]+(?:\.[\w-]+)+)", lambda m: f"{m[1]} arroba {m[2]}".replace(".", " punto "), t)
        t = re.sub(r"(?<!\w)(?:~|/home/\w+)?/([\w.áéíóúñ/-]+)", lambda m: ", ".join(p for p in m[1].split("/") if p), t)
        t = re.sub(r"\b[\wáéíóúñ-]+\.(pdf|txt|png|jpg|docx?|xlsx?|zip|py|toml|mp3|mp4)\b", lambda m: m[0].replace(".", " punto ").replace("_", " "), t, flags=re.I)
        t = re.sub(r"\bEE\. ?UU\.?", "Estados Unidos", t)
        t = cifras(t)
        dic = {**self.aprendidas, **self.fijas}
        t = re.sub(r"[\w][\w+-]*", lambda m: dic.get(m[0].lower(), m[0]), t)
        t = re.sub(r"\b[A-ZÑ]{2,5}s?\b", _sigla, t)
        t = t.replace("&", " y ").replace("+", " más ").replace("=", " igual a ")
        return re.sub(r"\s+", " ", t).strip()
