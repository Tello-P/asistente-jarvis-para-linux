"""Memoria permanente en SQLite: recuerdos + toda la conversación.

Para encontrar lo que hace falta combina tres señales: el significado (embeddings, con el
índice en RAM), las palabras (FTS5) y una red de enlaces entre recuerdos y las cosas que
nombran (personas, webs, carpetas...): lo nombrado activa lo que está conectado."""
import json
import queue
import re
import sqlite3
import threading
import time
import urllib.request
from collections import OrderedDict, defaultdict
from datetime import datetime, timedelta

import numpy as np

from .politica import normaliza

ESQUEMA = """
CREATE TABLE IF NOT EXISTS memoria(
  id INTEGER PRIMARY KEY, tipo TEXT NOT NULL, rol TEXT, texto TEXT NOT NULL, ts REAL NOT NULL, vec BLOB);
CREATE VIRTUAL TABLE IF NOT EXISTS memoria_fts USING fts5(texto, content='memoria', content_rowid='id',
  tokenize='unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS m_ai AFTER INSERT ON memoria BEGIN
  INSERT INTO memoria_fts(rowid,texto) VALUES(new.id,new.texto); END;
CREATE TRIGGER IF NOT EXISTS m_ad AFTER DELETE ON memoria BEGIN
  INSERT INTO memoria_fts(memoria_fts,rowid,texto) VALUES('delete',old.id,old.texto); END;
CREATE TABLE IF NOT EXISTS nodos(id INTEGER PRIMARY KEY, clave TEXT UNIQUE NOT NULL, nombre TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS enlaces(memoria INTEGER, nodo INTEGER, PRIMARY KEY(memoria, nodo));
CREATE TABLE IF NOT EXISTS avisos(
  id INTEGER PRIMARY KEY, texto TEXT NOT NULL, cuando REAL, repetir TEXT NOT NULL DEFAULT '', creado REAL NOT NULL);
"""
VACIAS = set("el la los las un una de del que y a en es mi me tu te se lo al con por para cual como cuando donde qué".split())



WEB = re.compile(r"(?:https?://)?((?:[\w-]+\.)+[a-z]{2,})(?:/\S*)?", re.I)
RUTA = re.compile(r"(?<!\w)(?:~|/home/\w+)/[\w./áéíóúñ-]+", re.I)
NOMBRE = re.compile(r"\b[A-ZÁÉÍÓÚÑ][\wáéíóúüñ]+(?:\s+(?:de\s+(?:la\s+)?)?[A-ZÁÉÍÓÚÑ][\wáéíóúüñ]+)*")
MIO = re.compile(r"\bmi(?:s)?\s+([a-záéíóúñ]{3,})", re.I)
CORRIENTE = set("abre cierra pon busca dime cuando donde como que quien cual por para jarvis si no hola gracias hecho listo son esta este"
                " esto hoy ayer lunes martes miercoles jueves viernes sabado domingo el la los las un una en tu mi su he ha hay"
                " claro vale bien descarga escribe pregunta usa abro volumen escritorio he".split())
# Datos de los que solo hay uno: el nuevo sustituye al viejo.
UNICO = re.compile(r"^((?:mi|mis|el|la|los|las)\s+.+?\s+(?:se llaman?|viven?|estan?|cumplen?))\b"
                   r"|^(vivo en|trabajo en|estudio en|estudio|me llamo|cumplo|prefiero que)\b"
                   r"|^((?:mi|la|el)\s+(?:\w+\s+){0,4}?(?:cumpleanos|correo|email|telefono|movil|direccion|edad|talla|matricula|\w+\s+favorit[oa])(?:\s+de\s+\w+)*\s+es)\b")


def clave_unica(texto):
    m = UNICO.match(normaliza(texto).strip())
    return next(filter(None, m.groups())) if m else None


def cosas(texto):
    """Lo que nombra un texto: {clave: nombre}. Sin modelo: nombres propios, webs, carpetas y «mi X»."""
    res = {}
    for m in WEB.finditer(texto):
        res[m[1].lower().removeprefix("www.")] = m[1].lower().removeprefix("www.")
    for m in RUTA.finditer(texto):
        res[m[0].rstrip("./")] = m[0].rstrip("./")
    limpio = RUTA.sub(" ", WEB.sub(" ", texto))
    for m in NOMBRE.finditer(limpio):
        n = m[0]
        while n and normaliza(n.split()[0]) in CORRIENTE:       # mayúscula de principio de frase
            n = " ".join(n.split()[1:])
        if len(n) > 2:
            res[normaliza(n)] = n
    for m in MIO.finditer(limpio):
        res[normaliza(m[1])] = m[1]
    return res


class Indice:
    """Vectores en RAM: buscar es una sola multiplicación."""
    def __init__(self):
        self.ids, self.pos, self.m, self.n = [], {}, None, 0

    def pon(self, i, v):
        if self.m is None:
            self.m = np.zeros((256, len(v)), np.float32)
        if len(v) != self.m.shape[1]:
            return
        if i in self.pos:
            self.m[self.pos[i]] = v
            return
        if self.n == len(self.m):
            self.m = np.concatenate([self.m, np.zeros_like(self.m)])
        self.m[self.n] = v
        self.pos[i] = self.n
        self.ids.append(i)
        self.n += 1

    def quita(self, i):
        k = self.pos.pop(i, None)
        if k is not None:
            self.m[k] = 0

    def cerca(self, v, n):
        if not self.n or len(v) != self.m.shape[1]:
            return []
        s = self.m[:self.n] @ v
        k = np.argpartition(-s, min(n, self.n - 1))[:n]
        return [(self.ids[j], float(s[j])) for j in k]


class Memoria:
    ESPERA = 5                          # segundos sin molestar a Ollama tras un fallo

    def __init__(self, ruta, cfg_local, embed=None):
        self.cfg = cfg_local
        self.db = sqlite3.connect(ruta, check_same_thread=False)
        self.lock = threading.RLock()
        viejos = []                     # avisos de una versión con menos columnas
        cols = [f[1] for f in self.db.execute("PRAGMA table_info(avisos)")]
        if cols and "creado" not in cols:
            viejos = self.db.execute("SELECT texto,cuando FROM avisos").fetchall()
            self.db.execute("DROP TABLE avisos")
        self.db.executescript(ESQUEMA)
        self.db.executemany("INSERT INTO avisos(texto,cuando,creado) VALUES(?,?,?)", [(*v, time.time()) for v in viejos])
        if "vigente" not in [f[1] for f in self.db.execute("PRAGMA table_info(memoria)")]:
            self.db.execute("ALTER TABLE memoria ADD COLUMN vigente INTEGER NOT NULL DEFAULT 1")
        self.db.commit()
        self._embed_fn = embed or self._ollama
        self.t_embed = 0.0              # cuándo contestó por última vez
        self.sin_embed = 0.0            # hasta cuándo no se intenta (Ollama caído)
        self.recientes = OrderedDict()  # vectores de las últimas consultas
        self.indice = Indice()
        for i, v in self.db.execute("SELECT id,vec FROM memoria WHERE vec IS NOT NULL AND vigente=1"):
            self.indice.pon(i, np.frombuffer(v, np.float32))
        self.nodos = {k: (i, n) for i, k, n in self.db.execute("SELECT id,clave,nombre FROM nodos")}
        self.de_nodo, self.de_mem = defaultdict(set), defaultdict(set)
        for m, n in self.db.execute("SELECT memoria,nodo FROM enlaces"):
            self._une(m, n)
        for i, t in self.db.execute("SELECT id,texto FROM memoria WHERE id NOT IN (SELECT memoria FROM enlaces) ORDER BY id DESC LIMIT 5000").fetchall():
            self._enlaza(i, t)          # recuerdos de versiones anteriores
        self.db.commit()
        self.cola, self.fallidos = queue.Queue(), []     # por indexar, y lo que no se pudo porque Ollama no estaba
        for (i,) in self.db.execute("SELECT id FROM memoria WHERE vec IS NULL").fetchall():
            self.cola.put(i)
        threading.Thread(target=self._indexar, daemon=True).start()

    def _une(self, mem, nodo):
        self.de_nodo[nodo].add(mem)
        self.de_mem[mem].add(nodo)

    def _enlaza(self, mem, texto):
        for clave, nombre in cosas(texto).items():
            if clave not in self.nodos:
                self.nodos[clave] = (self.db.execute("INSERT INTO nodos(clave,nombre) VALUES(?,?)", (clave, nombre)).lastrowid, nombre)
            nodo = self.nodos[clave][0]
            self.db.execute("INSERT OR IGNORE INTO enlaces VALUES(?,?)", (mem, nodo))
            self._une(mem, nodo)

    def _activa(self, consulta, puntos):
        """Reparte activación por la red: de lo nombrado, y de lo ya encontrado, a lo conectado."""
        t = f" {re.sub(r'[^\w./~-]+', ' ', normaliza(consulta))} "
        calor = defaultdict(float)
        for clave, (nodo, _) in self.nodos.items():
            if f" {clave} " in t:
                calor[nodo] += 1.0
        for i, p in sorted(puntos.items(), key=lambda x: -x[1])[:5]:
            for nodo in self.de_mem.get(i, ()):
                calor[nodo] += 0.35 * min(p, 1)
        res = defaultdict(float)
        for _ in range(2):
            sig = defaultdict(float)
            for nodo, c in calor.items():
                mems = self.de_nodo[nodo]
                parte = c / (1 + len(mems)) ** 0.5      # lo que sale en todas partes dice poco
                for m in sorted(mems)[-60:]:
                    res[m] += parte
                    for otro in self.de_mem[m]:
                        if otro != nodo:
                            sig[otro] += 0.3 * parte / len(self.de_mem[m])
            calor = sig
        return res

    def _ollama(self, texto):
        req = urllib.request.Request(
            self.cfg["url"] + "/api/embed",
            json.dumps({"model": self.cfg["embeddings"], "input": texto, "keep_alive": self.cfg["mantener"]}).encode(),
            {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=4 if "query:" in texto[:40] else 30) as r:
            return json.load(r)["embeddings"][0]

    def _vector(self, texto, consulta=False):
        pre = "task: search result | query: " if consulta else "title: none | text: "
        v = np.asarray(self._embed_fn(pre + texto[:2000]), dtype=np.float32)
        self.t_embed = time.time()
        return v / (np.linalg.norm(v) or 1)

    def _indexar(self):
        while True:
            i = self.cola.get()
            try:
                with self.lock:
                    fila = self.db.execute("SELECT texto FROM memoria WHERE id=?", (i,)).fetchone()
                if fila:
                    v = self._vector(fila[0])
                    with self.lock, self.db:
                        self.db.execute("UPDATE memoria SET vec=? WHERE id=?", (v.tobytes(), i))
                        if self.db.execute("SELECT 1 FROM memoria WHERE id=? AND vigente=1", (i,)).fetchone():     # puede haberse olvidado entretanto
                            self.indice.pon(i, v)
                    while self.fallidos:            # Ollama ha vuelto: lo que quedó pendiente
                        self.cola.put(self.fallidos.pop())
            except Exception:
                self.fallidos.append(i)
                time.sleep(self.ESPERA)
            finally:
                self.cola.task_done()

    def guardar(self, texto, tipo="recuerdo", rol=None):
        texto = texto.strip()
        if not texto:
            return None
        with self.lock, self.db:
            if tipo == "recuerdo":
                f = self.db.execute("SELECT id FROM memoria WHERE tipo='recuerdo' AND texto=?", (texto,)).fetchone()
                if f:
                    self.db.execute("UPDATE memoria SET vigente=1, ts=? WHERE id=?", (time.time(), f[0]))
                    return f[0]
                clave = clave_unica(texto)
                if clave:
                    for v, t in self.db.execute("SELECT id,texto FROM memoria WHERE tipo='recuerdo' AND vigente=1").fetchall():
                        if clave_unica(t) == clave:
                            self._jubila(v)
            i = self.db.execute("INSERT INTO memoria(tipo,rol,texto,ts) VALUES(?,?,?,?)",
                                (tipo, rol, texto, time.time())).lastrowid
            self._enlaza(i, texto)
        self.cola.put(i)
        return i

    def turno(self, usuario, respuesta):
        self.guardar(usuario, "turno", "usuario")
        self.guardar(respuesta, "turno", "jarvis")

    def _jubila(self, i):
        """Un dato que ya no es cierto: se conserva, pero no se usa."""
        self.db.execute("UPDATE memoria SET vigente=0 WHERE id=?", (i,))
        self.indice.quita(i)

    def sustituye(self, viejo, texto):
        with self.lock, self.db:
            self._jubila(viejo)
        return self.guardar(texto)

    def calienta(self):
        """Mientras el usuario empieza a hablar: que Ollama tenga ya cargado el modelo cuando haya que buscar."""
        if self.indice.n and time.time() - self.t_embed > 300 and time.time() > self.sin_embed:
            def f():
                try:
                    self._vector("hola", True)
                except Exception:
                    self.sin_embed = time.time() + 30
            threading.Thread(target=f, daemon=True).start()

    def _consulta(self, texto):
        """Vector de la consulta, o None si no se puede calcular."""
        if texto in self.recientes:
            self.recientes.move_to_end(texto)
            return self.recientes[texto]
        if not self.indice.n or time.time() < self.sin_embed:
            return None
        try:
            v = self._vector(texto, True)
        except Exception:               # sin embeddings quedan las palabras y los enlaces
            self.sin_embed = time.time() + 30
            return None
        self.recientes[texto] = v
        if len(self.recientes) > 50:
            self.recientes.popitem(last=False)
        return v

    def buscar(self, consulta, n=6, tipo=None, excluir=()):
        """Devuelve [(id, tipo, rol, texto, ts, puntos)] por relevancia."""
        puntos = defaultdict(float)
        palabras = [p for p in re.findall(r"\w+", consulta.lower()) if p not in VACIAS and len(p) > 2]
        v = self._consulta(consulta)
        with self.lock:
            if palabras:
                q = " OR ".join(f'"{p}"' for p in palabras)
                for pos, (i,) in enumerate(self.db.execute(
                        "SELECT rowid FROM memoria_fts WHERE memoria_fts MATCH ? ORDER BY bm25(memoria_fts) LIMIT 30", (q,))):
                    puntos[i] += 0.25 / (1 + pos * 0.3)
            if v is not None:
                for i, s in self.indice.cerca(v, 40):
                    if s > 0.35:
                        puntos[i] += s
            for i, a in self._activa(consulta, puntos).items():
                puntos[i] += min(0.6 * a, 0.5)
            res = []
            for i, p in sorted(puntos.items(), key=lambda x: -x[1])[:200]:
                f = self.db.execute("SELECT id,tipo,rol,texto,ts FROM memoria WHERE id=? AND vigente=1", (i,)).fetchone()
                if f and i not in excluir and (not tipo or f[1] == tipo):
                    res.append((*f, p + (0.1 if f[1] == "recuerdo" else 0)))
        return sorted(res, key=lambda r: -r[5])[:n]

    def ficha(self, limite=700):
        """Lo que conviene saber siempre del usuario: sus recuerdos más nuevos. [(id, texto)]"""
        res = []
        for i, t, _ in reversed(self.recuerdos()):
            limite -= len(t)
            if limite < 0:
                break
            res.append((i, t))
        return res[::-1]

    def desde(self, i):
        with self.lock:
            return self.db.execute("SELECT id,rol,texto FROM memoria WHERE tipo='turno' AND id>? ORDER BY id", (i,)).fetchall()

    def ultimo(self):
        with self.lock:
            return self.db.execute("SELECT COALESCE(MAX(id),0) FROM memoria").fetchone()[0]

    def ultimos(self, n=6, hace=None):
        """Los últimos turnos; con `hace`, solo los de esos segundos."""
        with self.lock:
            f = self.db.execute("SELECT id,rol,texto FROM memoria WHERE tipo='turno' AND ts>=? ORDER BY id DESC LIMIT ?",
                                (time.time() - hace if hace else 0, n)).fetchall()
        return f[::-1]

    def recuerdos(self):
        with self.lock:
            return self.db.execute("SELECT id,texto,ts FROM memoria WHERE tipo='recuerdo' AND vigente=1 ORDER BY id").fetchall()

    # ---- avisos ----  (cuando = NULL: la próxima vez que se encienda)
    def avisar(self, texto, cuando, repetir=""):
        with self.lock, self.db:
            return self.db.execute("INSERT INTO avisos(texto,cuando,repetir,creado) VALUES(?,?,?,?)", (texto.strip(), cuando, repetir, time.time())).lastrowid

    def avisos(self):
        with self.lock:
            return self.db.execute("SELECT id,texto,cuando,repetir FROM avisos ORDER BY cuando IS NOT NULL, cuando").fetchall()

    def aviso_pendiente(self, arranque):
        """El primero que ya toca: (id, texto, cuando, repetir) o None."""
        with self.lock:
            return self.db.execute("SELECT id,texto,cuando,repetir FROM avisos WHERE cuando<=? OR (cuando IS NULL AND creado<?) ORDER BY cuando LIMIT 1",
                                   (time.time(), arranque)).fetchone()

    def aviso_dado(self, i):
        """Lo quita o, si se repite, lo pasa a la próxima vez."""
        with self.lock, self.db:
            f = self.db.execute("SELECT cuando,repetir FROM avisos WHERE id=?", (i,)).fetchone()
            dias = {"diario": 1, "laborables": 1, "semanal": 7}.get(f[1]) if f and f[0] else None
            if not dias:
                return self.db.execute("DELETE FROM avisos WHERE id=?", (i,)).rowcount > 0
            t = datetime.fromtimestamp(f[0])
            while t.timestamp() <= time.time() or f[1] == "laborables" and t.weekday() > 4:
                t += timedelta(days=dias)
            self.db.execute("UPDATE avisos SET cuando=? WHERE id=?", (t.timestamp(), i))
            return True

    def quita_aviso(self, i):
        with self.lock, self.db:
            return self.db.execute("DELETE FROM avisos WHERE id=?", (i,)).rowcount > 0

    def olvidar(self, i, tipo=None):
        """Lo borra del todo. Con `tipo`, solo si es de esa clase."""
        with self.lock, self.db:
            if tipo and not self.db.execute("SELECT 1 FROM memoria WHERE id=? AND tipo=?", (i, tipo)).fetchone():
                return False
            self.indice.quita(i)
            for nodo in self.de_mem.pop(i, ()):
                self.de_nodo[nodo].discard(i)
            self.db.execute("DELETE FROM enlaces WHERE memoria=?", (i,))
            return self.db.execute("DELETE FROM memoria WHERE id=?", (i,)).rowcount > 0
