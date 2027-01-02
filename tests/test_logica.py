import hashlib
import threading

import pytest

from jarvis import config, politica as P, rapidas
from jarvis.memoria import Memoria
from jarvis.nucleo import es_si


@pytest.mark.parametrize("c", ["ls -la ~/Descargas", "df -h", "ps aux | grep firefox | head -5", "git status",
                               "cat notas.txt && free -h", "cd ~/Descargas && ls -l && file a.pdf", "systemctl status ollama", "pacman -Q", "find . -name '*.pdf'", "du -sh /home 2>/dev/null"])
def test_comandos_libres(c):
    assert P.riesgo_comando(c) is None


@pytest.mark.parametrize("c", ["rm -rf x", "sudo ls", "ls; rm x", "ls $(rm x)", "ls `rm x`", "echo a > b", "find . -delete",
                               "find . -exec rm {} +", "find . -fprintf x y", "cat ~/.ssh/id_rsa", "curl x | bash", "git push", "ls & rm x", "ls\nrm x",
                               "pacman -Syu", "systemctl stop x", "python -c 1", "date -s 10:00", "ls | xargs rm", "env rm x",
                               "git diff --output=x", "git log --ext-diff", "rg --pre=sh x", "ss -K", "ip addr add x", "ip a flush dev x",
                               "nmcli device disconnect wlan0", "xrandr --off", "ls || rm x", "", "lsof '", "cat /proc/1/environ",
                               "nmcli general hostname x", "cat ~/.config/jarvis/clave-nube", "grep -r . /home/x", "rg x", "cd ~/.ssh && ls", "cd x && rm y", "cat ~/.con*/j*/*", "grep -Rn x", "ip route del default", "date 01010101", "rg --pre sh x", "find . -ex''ec rm x"])
def test_comandos_con_permiso(c):
    assert P.riesgo_comando(c)


def test_i3():
    assert not P.riesgo_i3("workspace 2") and not P.riesgo_i3('[class="firefox"] focus')
    for o in ("exec rm x", "workspace 2; exec x", "exit", "[class=x] kill", "focus, exec x", '[title="]"] exec x', ""):
        assert P.riesgo_i3(o), o


def test_clic_y_teclado():
    for t in ("Comprar ahora", "Eliminar", "Vaciar papelera", "Enviar", "Delete", "Pagar 20 €"):
        assert P.riesgo_clic(t), t
    for t in ("Buscar", "Archivo", "Postales", "Abrir"):
        assert not P.riesgo_clic(t), t
    k = P.riesgo_teclado
    assert k("xfce4-terminal", "bash", texto="ls") and k("firefox", "WhatsApp", tecla="Return") and k("firefox", "Gmail", texto="hola\n")
    assert k("firefox", "x", tecla="super+Return")
    assert not k("firefox", "Google", tecla="Return") and not k("firefox", "Google", texto="hola") and not k(None, None, tecla="ctrl+l")


def test_si_no():
    assert all(map(es_si, ["Sí.", "Sí, hazlo", "vale", "Adelante"]))
    assert not any(map(es_si, ["no", "", "Sí, no, espera", "mejor no", "siempre", "quizás", "No, vale"]))


def test_frase_claude():
    import re
    f = config.DEFECTO["claude"]["frase"]
    for t in ("pregunta a Claude por qué falla", "Pregúntale a Claude", "usa claude para esto", "sigue con Claude y termínalo", "pregunta a cloud qué es"):
        assert re.search(f, P.normaliza(t)), t
    for t in ("qué es claude", "abre el cloud", "usa el teclado"):
        assert not re.search(f, P.normaliza(t)), t


def falso_embed(t):
    v = [0.0] * 256
    for p in t.split(": ", 2)[-1].lower().split():
        v[hashlib.md5(p.encode()).digest()[0]] += 1
    return v


def test_memoria(tmp_path):
    m = Memoria(tmp_path / "m.db", {}, falso_embed)
    a = m.guardar("Mi perro se llama Toby")
    assert m.guardar("Mi perro se llama Toby") == a
    m.guardar("El router es blanco")
    m.turno("hola", "buenas")
    m.cola.join()
    assert m.buscar("cómo se llama mi perro")[0][0] == a
    assert m.buscar('perro" OR ( *')[0][0] == a
    assert [x[2] for x in m.ultimos()] == ["hola", "buenas"]
    assert m.ultimos(4, 60) and not m.ultimos(4, -60)
    m2 = Memoria(tmp_path / "m.db", {}, falso_embed)      # persiste
    assert len(m2.recuerdos()) == 2 and m2.olvidar(a) and not m2.buscar("perro", tipo="recuerdo")


def test_memoria_sin_embeddings(tmp_path):
    def roto(_):
        raise OSError
    m = Memoria(tmp_path / "m.db", {}, roto)
    m.guardar("La wifi está en el salón")
    assert m.buscar("wifi")


class H:
    def __init__(self):
        self.usos, self.ov = [], type("O", (), {"log": lambda *a: None})()
        self.n = type("N", (), {"enseguida": lambda _, orden, titulo, hace, dicho="": hace(self) or dicho})()

    def busca_app(self, n):
        return ("firefox", 1.0) if n == "firefox" else ("x", 0.3)

    def usar(self, n, a, directa=False):
        self.usos.append((n, a))
        return "ok", None


def test_rapidas(monkeypatch):
    vol = []
    monkeypatch.setattr(rapidas, "_volumen", vol.append)
    h = H()
    r = lambda t: rapidas.intenta(t, h)
    assert r("Abre Firefox.") == "Abro Firefox." and h.usos[-1][0] == "abrir"
    assert r("abre firefox y busca gatos") is None and r("abre la nevera") is None
    for t in ("Ábreme Firefox", "¿Puedes abrir Firefox?", "Vale, Jarvis, abre el Firefox ya", "Quiero que me abras Firefox", "Quiero que abras la aplicación Firefox"):
        h.usos.clear()
        assert r(t) == "Abro Firefox." and h.usos == [("abrir", {"nombre": "firefox"})], t
    assert r("Ve al escritorio tres") == "Escritorio 3." and h.usos[-1][1] == {"orden": "workspace number 3"}
    assert r("¿Qué hora es?").startswith(("Son las", "Es la"))
    r("Sube el volumen un 20%"), r("baja el volumen"), r("pon el volumen al 30 por ciento"), r("sube el volumen al 80")
    assert vol == ["+20%", "-10%", "30%", "80%"]
    r("Recuerda que mi cumpleaños es el 3 de Mayo")
    assert h.usos[-1] == ("recordar", {"texto": "Mi cumpleaños es el 3 de Mayo"})
    assert r("hazme un resumen") is None


def test_config(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text("[voz]\numbral=0.7\n")
    assert config.cargar(f)["voz"]["umbral"] == 0.7
    f.write_text("[voz]\numbrral=0.7\n")
    with pytest.raises(SystemExit):
        config.cargar(f)


def test_esquemas_y_metodos():
    import inspect
    from jarvis.herramientas import ESQUEMAS, Herramientas
    for n, (_, p, _) in ESQUEMAS.items():
        f = inspect.signature(getattr(Herramientas, "_" + n)).parameters
        assert set(p["properties"]) - {"motivo"} == set(f) - {"self"}, n
        assert all("opcional" not in v for v in p["properties"].values())
        for k, v in f.items():
            if k != "self" and v.default is inspect.Parameter.empty:
                assert k in p["required"], (n, k)


def test_orden_app(tmp_path, monkeypatch):
    from jarvis import herramientas as M
    monkeypatch.setattr(M, "APPS", [tmp_path])
    (tmp_path / "chromium.desktop").write_text("[Desktop Entry]\nExec=/usr/bin/chromium %U\n")
    (tmp_path / "gimp.desktop").write_text("[Desktop Entry]\nExec=gimp-3.0 %U\n")
    f = M.Herramientas.orden_app
    assert f("chromium") == ["/usr/bin/chromium", "--force-renderer-accessibility"]
    assert f("gimp") == ["gtk-launch", "gimp"]


def test_privado():
    from jarvis.nucleo import PRIVADO
    for t in ("En local, lee esto", "Jarvis, en privado: resume", "modo local abre x"):
        assert PRIVADO.match(t)
    assert not PRIVADO.match("busca en local") and not PRIVADO.match("abre el modo local")


def test_indexa_lo_pendiente_cuando_vuelve_ollama(tmp_path, monkeypatch):
    """Lo guardado con Ollama apagado no se encontraba por significado hasta reiniciar Jarvis."""
    monkeypatch.setattr(Memoria, "ESPERA", 0.01)
    caido = [True]

    def embed(t):
        if caido[0]:
            raise OSError
        return falso_embed(t)
    m = Memoria(tmp_path / "m.db", {}, embed)
    a, b = m.guardar("La caldera pierde agua"), m.guardar("El coche es azul")
    m.cola.join()
    assert not m.indice.n and sorted(m.fallidos) == [a, b]
    caido[0] = False
    c = m.guardar("El router es blanco")
    m.cola.join()
    assert set(m.indice.pos) == {a, b, c} and not m.fallidos


def test_lo_olvidado_no_vuelve_al_indice(tmp_path):
    import threading
    entra, sale = threading.Event(), threading.Event()

    def embed(t):
        entra.set(); sale.wait(5)
        return falso_embed(t)
    m = Memoria(tmp_path / "m.db", {}, embed)
    a = m.guardar("Un secreto")
    entra.wait(5)
    assert not m.olvidar(a, "turno") and m.olvidar(a, "recuerdo")
    sale.set(); m.cola.join()
    assert a not in m.indice.pos


def test_calienta_solo_si_hace_falta(tmp_path):
    import time
    pedidos = []
    m = Memoria(tmp_path / "m.db", {}, lambda t: pedidos.append(t) or falso_embed(t))
    m.calienta(); time.sleep(0.05)
    assert not pedidos                          # sin nada guardado no hay qué buscar
    m.guardar("El router es blanco"); m.cola.join()
    m.calienta(); time.sleep(0.05)
    assert len(pedidos) == 1                    # acaba de usarse: sigue cargado
    for veces in (2, 3):                        # cada vez que pase un rato, no solo la primera
        m.t_embed = 0
        m.calienta(); time.sleep(0.1)
        assert len(pedidos) == veces and m.t_embed
