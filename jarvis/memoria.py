"""Memoria permanente en SQLite: recuerdos + toda la conversación, con búsqueda
semántica (embeddings) y por palabras (FTS5)."""
import json
import queue
import re
import sqlite3
import threading
import time
import urllib.request

from datetime import datetime, timedelta

import numpy as np

ESQUEMA = """
CREATE TABLE IF NOT EXISTS memoria(
  id INTEGER PRIMARY KEY, tipo TEXT NOT NULL, rol TEXT, texto TEXT NOT NULL, ts REAL NOT NULL, vec BLOB);
CREATE VIRTUAL TABLE IF NOT EXISTS memoria_fts USING fts5(texto, content='memoria', content_rowid='id',
  tokenize='unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS m_ai AFTER INSERT ON memoria BEGIN
  INSERT INTO memoria_fts(rowid,texto) VALUES(new.id,new.texto); END;
CREATE TRIGGER IF NOT EXISTS m_ad AFTER DELETE ON memoria BEGIN
  INSERT INTO memoria_fts(memoria_fts,rowid,texto) VALUES('delete',old.id,old.texto); END;
CREATE TABLE IF NOT EXISTS avisos(
  id INTEGER PRIMARY KEY, texto TEXT NOT NULL, cuando REAL, repetir TEXT NOT NULL DEFAULT '', creado REAL NOT NULL);
"""
VACIAS = set("el la los las un una de del que y a en es mi me tu te se lo al con por para cual como cuando donde qué".split())


class Memoria:
    def __init__(self, ruta, cfg_local, embed=None):
        self.cfg = cfg_local
        self.db = sqlite3.connect(ruta, check_same_thread=False)
        self.lock = threading.RLock()
        self.db.executescript(ESQUEMA)
        self.db.commit()
        self._embed_fn = embed or self._ollama
        self.cola = queue.Queue()
        for (i,) in self.db.execute("SELECT id FROM memoria WHERE vec IS NULL").fetchall():
            self.cola.put(i)
        threading.Thread(target=self._indexar, daemon=True).start()

    def _ollama(self, texto):
        req = urllib.request.Request(
            self.cfg["url"] + "/api/embed",
            json.dumps({"model": self.cfg["embeddings"], "input": texto, "keep_alive": self.cfg["mantener"]}).encode(),
            {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)["embeddings"][0]

    def _vector(self, texto, consulta=False):
        pre = "task: search result | query: " if consulta else "title: none | text: "
        v = np.asarray(self._embed_fn(pre + texto[:2000]), dtype=np.float32)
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
            except Exception:
                time.sleep(5)       # Ollama caído: queda para el próximo arranque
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
                    return f[0]
            i = self.db.execute("INSERT INTO memoria(tipo,rol,texto,ts) VALUES(?,?,?,?)",
                                (tipo, rol, texto, time.time())).lastrowid
        self.cola.put(i)
        return i

    def turno(self, usuario, respuesta):
        self.guardar(usuario, "turno", "usuario")
        self.guardar(respuesta, "turno", "jarvis")

    def buscar(self, consulta, n=6, tipo=None, excluir=()):
        """Devuelve [(id, tipo, rol, texto, ts, puntos)] por relevancia."""
        puntos = {}
        filtro, par = (" AND m.tipo=?", [tipo]) if tipo else ("", [])
        palabras = [p for p in re.findall(r"\w+", consulta.lower()) if p not in VACIAS and len(p) > 2]
        with self.lock:
            if palabras:
                q = " OR ".join(f'"{p}"' for p in palabras)
                for pos, (i,) in enumerate(self.db.execute(
                        "SELECT m.id FROM memoria_fts f JOIN memoria m ON m.id=f.rowid "
                        f"WHERE memoria_fts MATCH ?{filtro} ORDER BY bm25(memoria_fts) LIMIT 20", [q] + par)):
                    puntos[i] = 0.25 / (1 + pos * 0.3)
            filas = self.db.execute(f"SELECT m.id, m.vec FROM memoria m WHERE m.vec IS NOT NULL{filtro}", par).fetchall()
        if filas:
            try:
                v = self._vector(consulta, True)
                mat = np.frombuffer(b"".join(f[1] for f in filas), dtype=np.float32).reshape(len(filas), -1)
                for (i, _), s in zip(filas, mat @ v):
                    if s > 0.35:
                        puntos[i] = puntos.get(i, 0) + float(s)
            except Exception:
                pass                # sin embeddings queda la búsqueda por palabras
        res = []
        with self.lock:
            for i, p in puntos.items():
                if i in excluir:
                    continue
                f = self.db.execute("SELECT id,tipo,rol,texto,ts FROM memoria WHERE id=?", (i,)).fetchone()
                if f:
                    res.append((*f, p + (0.1 if f[1] == "recuerdo" else 0)))
        return sorted(res, key=lambda r: -r[5])[:n]

    def ultimos(self, n=6, hace=None):
        """Los últimos turnos; con `hace`, solo los de esos segundos."""
        with self.lock:
            f = self.db.execute("SELECT id,rol,texto FROM memoria WHERE tipo='turno' AND ts>=? ORDER BY id DESC LIMIT ?",
                                (time.time() - hace if hace else 0, n)).fetchall()
        return f[::-1]

    def recuerdos(self):
        with self.lock:
            return self.db.execute("SELECT id,texto,ts FROM memoria WHERE tipo='recuerdo' ORDER BY id").fetchall()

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
            dias = {"diario": 1, "semanal": 7}.get(f[1]) if f and f[0] else None
            if not dias:
                return self.db.execute("DELETE FROM avisos WHERE id=?", (i,)).rowcount > 0
            t = datetime.fromtimestamp(f[0])
            while t.timestamp() <= time.time():
                t += timedelta(days=dias)
            self.db.execute("UPDATE avisos SET cuando=? WHERE id=?", (t.timestamp(), i))
            return True

    def quita_aviso(self, i):
        with self.lock, self.db:
            return self.db.execute("DELETE FROM avisos WHERE id=?", (i,)).rowcount > 0

    def olvidar(self, i):
        with self.lock, self.db:
            return self.db.execute("DELETE FROM memoria WHERE id=?", (i,)).rowcount > 0
