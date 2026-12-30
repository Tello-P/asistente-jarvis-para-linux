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
jarvis avisos          lista los recordatorios programados
jarvis olvida N        borra el recuerdo N
jarvis micro           prueba el micro y la palabra clave
jarvis entrena         aprende a reconocer tu voz, también de lejos
jarvis clave           guarda la clave de la API en la nube (Gemini...)
jarvis clave-voz       guarda la clave del transcriptor externo (opcional)
jarvis doctor          comprueba todo y mide la velocidad"""


def main():
    a = sys.argv[1:]
    op = a[0] if a else ""
    if op == "demonio":
        from .nucleo import Nucleo
        Nucleo().sirve()
    elif op in ("di", "escucha", "para", "calla", "sigue", "cierra", "si", "no", "estado", "mira", "navegador", "interrumpir", "silencio"):
        from .cliente import pide
        try:
            r = pide({"op": op, "texto": " ".join(a[1:])}, espera=1800)
        except (FileNotFoundError, ConnectionRefusedError):
            sys.exit("Jarvis no está en marcha: systemctl --user start jarvis")
        print(r.get("texto") or r.get("error", ""))
        sys.exit("error" in r)
    elif op == "avisos":
        import sqlite3
        from .config import DATOS
        from .herramientas import fecha
        for i, t, c, r in sqlite3.connect(DATOS / "memoria.db").execute("SELECT id,texto,cuando,repetir FROM avisos ORDER BY cuando"):
            print(f"{i:5}  {fecha(c)} {r}  {t}")
    elif op in ("memoria", "olvida"):
        import sqlite3
        from .config import DATOS
        db = sqlite3.connect(DATOS / "memoria.db")
        if op == "memoria":
            for i, t, ts in db.execute("SELECT id,texto,ts FROM memoria WHERE tipo='recuerdo' ORDER BY id"):
                print(f"{i:5}  {time.strftime('%d/%m/%Y', time.localtime(ts))}  {t}")
        else:
            with db:
                n = db.execute("DELETE FROM memoria WHERE id=? AND tipo='recuerdo'", (int(a[1]),)).rowcount
            print("Olvidado" if n else "No existe")
    elif op == "clave-voz":
        import getpass
        import os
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
        print(USO)
        sys.exit(op not in ("", "-h", "--help", "ayuda"))


main()
