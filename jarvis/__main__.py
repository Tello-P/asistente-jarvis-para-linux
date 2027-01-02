import difflib
import os
import sys
import time

USO = """jarvis demonio         arranca el asistente (lo hace systemd)
jarvis di "texto"      orden escrita
jarvis escucha         escucha sin palabra clave
jarvis para            parada de emergencia
jarvis calla | sigue   pausa la voz y la reanuda donde iba
jarvis silencio [si|no]      no te oye hasta que lo quites, ni al reiniciar
jarvis interrumpir [si|no]   que la voz pueda cortarle o no (sin nada, cambia)
jarvis cierra          apaga Jarvis (systemctl --user start jarvis lo abre)
jarvis si | no         responde a una confirmación
jarvis estado          qué está haciendo, también en segundo plano
jarvis mira            foto de su pantalla virtual
jarvis navegador [web] abre su navegador para que inicies sesión
jarvis memoria         lista los recuerdos
jarvis avisos [quita N]      lista los recordatorios programados, o quita uno
jarvis olvida N        borra el recuerdo N
jarvis micro           prueba el micro y la palabra clave
jarvis entrena         aprende a reconocer tu voz, también de lejos
jarvis clave           guarda la clave de la API en la nube (Gemini...)
jarvis clave-voz       guarda la clave del transcriptor externo (opcional)
jarvis registro        lo que va haciendo, en vivo
jarvis doctor          comprueba todo y mide la velocidad"""
ORDENES = sorted({l.split()[1] for l in USO.splitlines()} | {"sigue", "no"})


def manda(op, texto="", espera=1800):
    """Se lo pide al demonio. Lanza ConnectionError si no está en marcha."""
    from .cliente import pide
    try:
        return pide({"op": op, "texto": texto}, espera=espera)
    except (FileNotFoundError, ConnectionRefusedError):
        raise ConnectionError from None
    except TimeoutError:
        sys.exit("Jarvis está en marcha pero no contesta: systemctl --user restart jarvis")


def base():
    """La memoria, para leerla sin el demonio; None si aún no existe."""
    import sqlite3

    from .config import DATOS
    f = DATOS / "memoria.db"
    return sqlite3.connect(f) if f.exists() else None


def numero(a, uso):
    if len(a) != 1 or not a[0].isdigit():
        sys.exit(f"Falta el número: jarvis {uso}")
    return a[0]


def quita(op, n, sql):
    """Por el demonio, que lo tiene en memoria; si está apagado, directamente en el archivo."""
    try:
        return manda(op, n, 10).get("texto")
    except ConnectionError:
        db = base()
        if not db:
            return "No existe"
        with db:
            bien = db.execute(sql, (int(n),)).rowcount
            db.execute("DELETE FROM enlaces WHERE memoria NOT IN (SELECT id FROM memoria)")
        return ("Olvidado" if op == "olvida" else "Quitado") if bien else "No existe"


def main():
    a = sys.argv[1:]
    op = a[0] if a else ""
    if op == "demonio":
        from .nucleo import Nucleo
        Nucleo().sirve()
    elif op in ("di", "escucha", "para", "calla", "sigue", "cierra", "si", "no", "estado", "mira", "navegador", "interrumpir", "silencio"):
        texto = " ".join(a[1:]).strip()
        if op == "di" and not texto:
            sys.exit('Falta la orden: jarvis di "abre Firefox"')
        try:
            r = manda(op, texto)
        except ConnectionError:
            sys.exit("Jarvis no está en marcha: systemctl --user start jarvis")
        if "error" in r:
            sys.exit(r["error"])
        print(r.get("texto", ""))
    elif op == "avisos":
        from .herramientas import fecha
        if a[1:2] == ["quita"]:
            print(quita("quita_aviso", numero(a[2:], "avisos quita N"), "DELETE FROM avisos WHERE id=?"))
            return
        db = base()
        filas = db.execute("SELECT id,texto,cuando,repetir FROM avisos ORDER BY cuando").fetchall() if db else []
        for i, t, c, r in filas:
            print(f"{i:5}  {fecha(c)} {r}  {t or '(temporizador)'}")
        if not filas:
            print("No hay ninguno")
    elif op == "memoria":
        db = base()
        filas = db.execute("SELECT id,texto,ts FROM memoria WHERE tipo='recuerdo' AND vigente=1 ORDER BY id").fetchall() if db else []
        for i, t, ts in filas:
            print(f"{i:5}  {time.strftime('%d/%m/%Y', time.localtime(ts))}  {t}")
        if not filas:
            print("Aún no recuerdo nada")
    elif op == "olvida":
        print(quita("olvida", numero(a[1:], "olvida N   (los números, en «jarvis memoria»)"), "DELETE FROM memoria WHERE id=? AND tipo='recuerdo'"))
    elif op == "registro":
        os.execvp("journalctl", ["journalctl", "--user", "-u", "jarvis", "-n", "50", "-f"])
    elif op == "clave-voz":
        import getpass
        from .voz import CLAVE_VOZ
        k = getpass.getpass("Pega la clave del transcriptor externo (vacío = borrarla): ").strip()
        CLAVE_VOZ.unlink(missing_ok=True)
        if k:
            with os.fdopen(os.open(CLAVE_VOZ, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                f.write(k + "\n")
        print("Guardado. Falta poner nube_url en [voz]; mira el README")
    elif op == "clave":
        import getpass
        from .nube import guarda_clave
        guarda_clave(getpass.getpass("Pega la clave (no se verá; vacío = borrarla): ").strip())
        print("Guardado. Compruébalo con: jarvis doctor")
    elif op == "entrena":
        from .entrena import main as entrena
        entrena()
    elif op == "micro":
        from .config import cargar
        from .voz import prueba_micro
        prueba_micro(cargar()["voz"])
    elif op == "doctor":
        from .doctor import main as doctor
        doctor()
    else:
        if op in ("", "-h", "--help", "ayuda"):
            print(USO)
            return
        parecida = difflib.get_close_matches(op, ORDENES, 1)
        sys.exit(f"No conozco «{op}»." + (f" ¿Querías decir «jarvis {parecida[0]}»?" if parecida else "") + " Con «jarvis» a secas salen todas.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)

