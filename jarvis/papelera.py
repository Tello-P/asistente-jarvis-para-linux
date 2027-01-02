"""Borrar sin perder: lo que Jarvis borra va a la papelera del escritorio y se puede deshacer.

También es el `rm` que usan sus comandos (bin/rm)."""
import json
import os
import shutil
import sys
import time
from pathlib import Path
from urllib.parse import quote

BASE = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
PAPELERA = BASE / "Trash"
DIARIO = Path(os.environ.get("JARVIS_DATOS", Path.home() / ".local/share/jarvis")) / "deshacer.jsonl"
MAX_FUERA = 2 * 1024 ** 3               # de otro disco hay que copiar: hasta 2 GB


def apunta(tipo, datos):
    DIARIO.parent.mkdir(parents=True, exist_ok=True)
    with open(DIARIO, "a") as f:
        f.write(json.dumps({"ts": time.time(), "tipo": tipo, "datos": datos}, ensure_ascii=False) + "\n")


def _tamano(p):
    if p.is_symlink() or not p.is_dir():
        return p.lstat().st_size
    return sum(f.lstat().st_size for f in p.rglob("*") if not f.is_dir())


def intocable(ruta):
    """¿Es una carpeta que nunca hay que tirar? (raíz, sistema, la personal o sus superiores)"""
    p = Path(os.path.abspath(ruta))
    casa = Path.home()
    return len(p.parts) < 3 or p == casa or p in casa.parents or p == PAPELERA or p in PAPELERA.parents


def tira(rutas):
    """Mueve a la papelera. Devuelve los errores."""
    (PAPELERA / "files").mkdir(parents=True, exist_ok=True)
    (PAPELERA / "info").mkdir(parents=True, exist_ok=True)
    hechos, mal = [], []
    for r in rutas:
        p = Path(os.path.abspath(r))
        try:
            if not os.path.lexists(p):
                raise OSError("no existe")
            if intocable(p):
                raise OSError("me niego a borrar esa carpeta")
            if p.lstat().st_dev != (PAPELERA / "files").stat().st_dev and _tamano(p) > MAX_FUERA:
                raise OSError("está en otro disco y es demasiado grande para la papelera")
            n, i = p.name, 2
            while True:
                if os.path.lexists(PAPELERA / "files" / n):     # resto sin su ficha: moverlo encima lo metería dentro
                    n, i = f"{p.stem}.{i}{p.suffix}", i + 1
                    continue
                try:
                    f = os.open(PAPELERA / "info" / f"{n}.trashinfo", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                    break
                except FileExistsError:
                    n, i = f"{p.stem}.{i}{p.suffix}", i + 1
            with os.fdopen(f, "w") as g:
                g.write(f"[Trash Info]\nPath={quote(str(p))}\nDeletionDate={time.strftime('%Y-%m-%dT%H:%M:%S')}\n")
            try:
                shutil.move(str(p), str(PAPELERA / "files" / n))
            except OSError:
                if os.path.lexists(p):              # no se ha podido: fuera la ficha, que no señala a nada
                    (PAPELERA / "info" / f"{n}.trashinfo").unlink(missing_ok=True)
                raise
            hechos.append([str(p), n])
        except OSError as e:
            mal.append(f"{r}: {e.strerror or e}")
    if hechos:
        apunta("papelera", hechos)
    return mal


def deshaz():
    """Deshace lo último: recupera lo borrado o tira lo descargado. Devuelve qué ha hecho, o None."""
    try:
        lineas = DIARIO.read_text().splitlines()
    except OSError:
        return None
    while lineas:
        try:
            ultimo = json.loads(lineas[-1])
            break
        except ValueError:              # se apagó a mitad de escribirla
            lineas.pop()
    else:
        return None
    bien = []
    if ultimo["tipo"] == "papelera":
        for ruta, n in ultimo["datos"]:
            origen = PAPELERA / "files" / n
            if os.path.lexists(origen) and not os.path.lexists(ruta):
                Path(ruta).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(origen), ruta)
                (PAPELERA / "info" / f"{n}.trashinfo").unlink(missing_ok=True)
                bien.append(Path(ruta).name)
        r = f"He recuperado {', '.join(bien[:3])}{' y más' * (len(bien) > 3)}." if bien else "No he podido recuperarlo: ya no está en la papelera o hay otro con ese nombre."
    else:
        rutas = [x for x in ultimo["datos"] if os.path.lexists(x)]
        tira(rutas)
        lineas = DIARIO.read_text().splitlines()[:-1] if rutas else lineas
        r = f"He tirado {len(rutas)} archivo{'s' * (len(rutas) != 1)} descargado{'s' * (len(rutas) != 1)} a la papelera."
    DIARIO.write_text("".join(x + "\n" for x in lineas[:-1]))
    return r


def main():
    rutas, fin, forzar = [], False, False
    for a in sys.argv[1:]:
        if fin or not a.startswith("-") or a == "-":
            rutas.append(a)
        elif a == "--":
            fin = True
        elif "f" in a.lstrip("-") and not a.startswith("--") or a == "--force":
            forzar = True
    mal = tira(rutas)
    if forzar:
        mal = [m for m in mal if not m.endswith("no existe")]
    for m in mal:
        print("rm:", m, file=sys.stderr)
    sys.exit(bool(mal))


if __name__ == "__main__":
    main()
