"""Recetas: lo que Jarvis ha hecho dos veces igual para la misma orden, a la tercera lo
repite sin pensar. Comprueba cada paso en pantalla y, si algo no cuadra, vuelve a pensar."""
import json
import re
import time

from .politica import normaliza

VALEN = {"abrir", "clic", "escribir", "tecla", "scroll", "i3"}
MIRAR = {"ver_pantalla", "captura", "ventanas", "buscar_memoria", "pasos", "esperar"}
# Pide información o depende del momento: hay que pensarlo cada vez.
NO = re.compile(r"\?|¿|\b(que|quien|cual|cuanto|cuando|como|dime|lee|leeme|resume|busca|explica|hoy|ahora|manana|ayer|hora|fecha|nuev[oa]s?|ultim[oa]s?"
                r"|esto|eso|esta|ese|esa|aqui|ahi|otr[oa]|mismo|siguiente|anterior|envia\w*|manda\w*|borra\w*|elimina\w*|paga\w*|compra\w*)\b")


class Recetas:
    def __init__(self, mem):
        self.mem = mem
        with mem.lock, mem.db:
            mem.db.execute("CREATE TABLE IF NOT EXISTS recetas(clave TEXT PRIMARY KEY, pasos TEXT NOT NULL, veces INTEGER NOT NULL, ts REAL)")

    @staticmethod
    def clave(orden):
        t = re.sub(r"[^\w\s?¿]", " ", normaliza(orden))
        t = re.sub(r"\b(jarvis|por favor|porfa|oye|hey)\b", " ", t)
        return " ".join(t.split())

    def apunta(self, orden, diario):
        """diario: [(herramienta, argumentos)] de una orden terminada bien."""
        c = self.clave(orden)
        pasos = [[n, a] for n, a in diario if n not in MIRAR]
        if not c or NO.search(c) or not pasos or len(pasos) > 15 or any(n not in VALEN for n, _ in pasos):
            return
        pasos = json.dumps(pasos, ensure_ascii=False, sort_keys=True)
        with self.mem.lock, self.mem.db:
            f = self.mem.db.execute("SELECT pasos,veces FROM recetas WHERE clave=?", (c,)).fetchone()
            self.mem.db.execute("INSERT OR REPLACE INTO recetas VALUES(?,?,?,?)", (c, pasos, f[1] + 1 if f and f[0] == pasos else 1, time.time()))

    def busca(self, orden):
        with self.mem.lock:
            f = self.mem.db.execute("SELECT pasos FROM recetas WHERE clave=? AND veces>=2", (self.clave(orden),)).fetchone()
        return json.loads(f[0]) if f else None

    def olvida(self, orden):
        with self.mem.lock, self.mem.db:
            return self.mem.db.execute("DELETE FROM recetas WHERE clave=?", (self.clave(orden),)).rowcount > 0

    def sigue(self, pasos, h):
        """Repite los pasos. Devuelve (terminado, [lo que sí ha hecho])."""
        hechos = []
        for nombre, args in pasos:
            args = dict(args)
            objetivo = args.pop("elemento", None)
            if objetivo:
                i = None
                for _ in range(8):          # la ventana puede tardar en pintarse
                    h.usar("ver_pantalla", {})
                    iguales = [k for k, e in enumerate(h.els, 1) if [e["tipo"], e["nombre"]] == objetivo]
                    if len(iguales) == 1:
                        i = iguales[0]
                        break
                    if h.cancel.wait(0.25):
                        break
                if i is None:
                    return False, hechos
                args["id"] = i
            r = h.usar(nombre, args)[0]
            if r.startswith(("Error", "Aviso")) or r == h.NO:
                return False, hechos
            hechos.append(f"{nombre} {json.dumps(args, ensure_ascii=False)}")
        return True, hechos
