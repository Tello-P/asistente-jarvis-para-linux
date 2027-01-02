"""Temporizadores y recordatorios dichos de forma sencilla («en diez minutos»). Los da el núcleo."""
import re
import time

_UNIDADES = ("cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciseis diecisiete dieciocho diecinueve "
             "veinte veintiuno veintidos veintitres veinticuatro veinticinco veintiseis veintisiete veintiocho veintinueve").split()
NUM = {w: i for i, w in enumerate(_UNIDADES)}
NUM.update(un=1, una=1, veintiun=21, veintiuna=21)
_DECENAS = {w: 10 * i for i, w in enumerate("treinta cuarenta cincuenta sesenta setenta ochenta noventa".split(), 3)}
_SUELTO = "|".join(sorted(NUM, key=len, reverse=True))
# Un número en cifras o en palabras, hasta cien. Sin grupos, para poder meterlo en otras expresiones.
NUMERO = rf"(?:\d+(?:[.,]\d+)?|(?:{'|'.join(_DECENAS)})(?: y (?:una?|uno|dos|tres|cuatro|cinco|seis|siete|ocho|nueve))?|cien|(?:{_SUELTO}))(?!\w)"
UNIDAD = {"segundo": 1, "minuto": 60, "hora": 3600}
_MEDIDA = rf"(?:{NUMERO} (?:segundo|minuto|hora)s?|media hora|(?:un )?cuarto de hora|tres cuartos de hora)(?!\w)"
# «una hora y veinte»: el número suelto son minutos, si detrás no viene el nombre de otra cosa.
_RESTO = rf"(?: y)? {_MEDIDA}| y (?:media|medio|cuarto)(?!\w)(?! hora)| y {NUMERO}(?=$| (?:de|que) | \w+r(?:me|le|lo|la|los|las)?(?: |$))"
CUANTO = rf"({_MEDIDA}(?:{_RESTO})*)"


def numero(t):
    """Valor de un NUMERO ya sin tildes ni mayúsculas, o None."""
    if re.fullmatch(r"\d+(?:[.,]\d+)?", t):
        return float(t.replace(",", "."))
    decena, _, resto = t.partition(" y ")
    if decena in _DECENAS:
        return _DECENAS[decena] + NUM.get(resto, 0)
    return 100 if t == "cien" else NUM.get(t)


def segundos(t):
    """Segundos de una coincidencia de CUANTO: «una hora y veinte minutos»."""
    total, u = 0, "minuto"
    t = re.sub(r"\b(?:un )?cuarto de hora\b", "15 minutos", re.sub(r"\btres cuartos de hora\b", "45 minutos", t))
    for m in re.finditer(rf"media hora|(?:y )?(medi[ao]|cuarto)\b|({NUMERO})(?: (segundo|minuto|hora)s?\b)?", t):
        if m[0] == "media hora":
            total += 1800
        elif m[1]:
            total += (0.25 if m[1] == "cuarto" else 0.5) * UNIDAD[u]
        else:
            u = m[3] or "minuto"
            total += numero(m[2]) * UNIDAD[u]
    return total


def dura(s):
    """Una duración para decirla en voz alta. Los segundos solo cuentan por debajo de diez minutos."""
    s = round(s) if s < 600 else round(s / 60) * 60
    partes = [(s // 3600, "hora"), (s % 3600 // 60, "minuto"), (s % 60, "segundo")]
    return " y ".join(f"{n} {que}{'s' * (n != 1)}" for n, que in partes if n) or "0 segundos"


class Avisos:
    """Un temporizador es un aviso sin texto; comparten tabla con los recordatorios del modelo."""
    def __init__(self, mem):
        self.mem = mem

    def pon(self, s, texto=""):
        return self.mem.avisar(texto, time.time() + s)

    def lista(self):
        """[(id, cuándo, texto)] por orden."""
        return [(i, cuando, texto) for i, texto, cuando, _ in self.mem.avisos()]

    def quita(self, todos=False):
        """Quita los temporizadores; con `todos`, también los recordatorios."""
        return sum(self.mem.quita_aviso(i) for i, _, texto in self.lista() if todos or not texto)
