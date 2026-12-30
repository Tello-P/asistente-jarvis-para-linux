"""Temporizadores y recordatorios dichos de forma sencilla («en diez minutos»). Los da el núcleo."""
import re
import time

NUM = {w: i for i, w in enumerate("cero un dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince".split())}
NUM.update(uno=1, una=1, veinte=20, veinticinco=25, treinta=30, cuarenta=40, cincuenta=50, media=0.5, medio=0.5)
UNIDAD = {"segundo": 1, "minuto": 60, "hora": 3600}
CUANTO = r"(\w+|\d+[.,]\d+) (segundo|minuto|hora)s?( y medi[ao]| y cuarto)?|(media hora)"


def segundos(m):
    """Segundos de una coincidencia de CUANTO, dada como (n, unidad, resto, media)."""
    n, u, resto, media = m
    if media:
        return 1800
    n = n.replace(",", ".")
    v = NUM.get(n, float(n) if re.fullmatch(r"\d+(\.\d+)?", n) else None)
    if v is None:
        return None
    return (v + (0.5 if resto and "medi" in resto else 0.25 if resto else 0)) * UNIDAD[u]


def dura(s):
    h, m = int(s // 3600), round(s % 3600 / 60)
    if s < 60:
        return f"{int(s)} segundo{'s' * (int(s) != 1)}"
    return " y ".join(filter(None, (h and f"{h} hora{'s' * (h != 1)}", m and f"{m} minuto{'s' * (m != 1)}")))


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
