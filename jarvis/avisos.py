"""Temporizadores y recordatorios. Sobreviven a un reinicio."""
import re
import threading
import time
from types import SimpleNamespace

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
    def __init__(self, mem, avisa):
        self.mem, self.avisa, self.nuevo = mem, avisa, threading.Event()
        with mem.lock, mem.db:
            mem.db.execute("CREATE TABLE IF NOT EXISTS avisos(id INTEGER PRIMARY KEY, cuando REAL NOT NULL, texto TEXT NOT NULL)")

    def arranca(self):
        threading.Thread(target=self._bucle, daemon=True).start()

    def pon(self, s, texto=""):
        with self.mem.lock, self.mem.db:
            self.mem.db.execute("INSERT INTO avisos(cuando,texto) VALUES(?,?)", (time.time() + s, texto))
        self.nuevo.set()

    def quita(self):
        with self.mem.lock, self.mem.db:
            return self.mem.db.execute("DELETE FROM avisos").rowcount

    def lista(self):
        with self.mem.lock:
            return self.mem.db.execute("SELECT id,cuando,texto FROM avisos ORDER BY cuando").fetchall()

    def vencidos(self):
        for i, cuando, texto in self.lista():
            if cuando <= time.time():
                with self.mem.lock, self.mem.db:
                    self.mem.db.execute("DELETE FROM avisos WHERE id=?", (i,))
                tarde = " Debía haberle avisado antes." if time.time() - cuando > 120 else ""
                self.avisa(SimpleNamespace(orden=f"aviso: {texto or 'temporizador'}", titulo="Aviso"),
                           (f"Señor, le recuerdo: {texto}." if texto else "Señor, ha terminado el temporizador.") + tarde)

    def _bucle(self):
        while True:
            self.vencidos()
            prox = self.lista()
            self.nuevo.wait(min(60, max(0.1, prox[0][1] - time.time())) if prox else 60)
            self.nuevo.clear()
