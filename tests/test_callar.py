"""El botón «Callar»: se calla, pero la tarea no se para."""
import threading
import time
from types import SimpleNamespace as S

from jarvis.config import DEFECTO
from tests.test_conversacion import n  # noqa: F401
from tests.test_fondo import espera


class Voz:
    """Habla despacio, como la de verdad: bloquea hasta acabar o hasta que la callan."""
    pausada = hablando = activa = callado = False
    texto, fin, desde = "", 0, 0

    def __init__(self):
        self.dichas = []

    def decir(self, t):
        self.callado = False
        self.hablando = self.activa = True
        for x in [t] if isinstance(t, str) else t:
            if self.callado:
                break
            self.dichas.append(x)
            fin = time.time() + 5
            while not self.callado and time.time() < fin:
                time.sleep(0.01)
        self.hablando = self.activa = False

    def calla(self): self.callado = True
    def pausa(self): self.pausada = True
    def sigue(self): self.pausada = False


def prepara(n):  # noqa: F811
    n.voz, n.pronuncia, n.por_voz = Voz(), S(aprende=lambda t: t), 0
    n.cfg = {**n.cfg, "voz": dict(DEFECTO["voz"])}
    n.h, n.claude = S(actuado=False, lanzadas=[]), S(precalienta=lambda: None, pasos=[])
    threading.Thread(target=n.trabaja, daemon=True).start()


def test_la_tarea_sigue_y_no_vuelve_a_hablar(n):  # noqa: F811
    prepara(n)
    acaba, hecho = threading.Event(), []

    def procesa(t):
        if t == "otra":
            return "Ahora sí."
        n.habla("Voy a mirar los archivos que me pide. ")
        acaba.wait(5)
        n.habla("He encontrado tres archivos en total. ")
        hecho.append(n.cancel.is_set())
        return "Voy a mirar los archivos que me pide. He encontrado tres archivos en total."
    n.procesa = procesa
    n.cola.put("busca")
    espera(lambda: n.voz.dichas)
    assert n.atiende({"op": "enmudece"}) == {"texto": "Me callo"} and n.ocupado and not n.cancel.is_set()
    acaba.set()
    espera(lambda: not n.ocupado)
    assert hecho == [False] and len(n.voz.dichas) == 1      # terminó entera, y en silencio
    n.cola.put("otra")
    espera(lambda: n.voz.dichas[-1] == "Ahora sí.")         # lo siguiente vuelve a decirlo
    n.voz.calla()


def test_no_deja_la_cola_bloqueada(n):  # noqa: F811
    """Antes era una pausa: lo siguiente esperaba hasta que le dieran a «Seguir»."""
    prepara(n)
    n.procesa = lambda t: f"Respuesta a {t}"
    n.cola.put("uno"); n.cola.put("dos")
    espera(lambda: n.voz.dichas == ["Respuesta a uno"])
    n.pon_pausa(True)                   # también si estaba en pausa
    n.atiende({"op": "enmudece"})
    espera(lambda: n.voz.dichas[-1] == "Respuesta a dos")
    n.voz.calla(); espera(lambda: not n.ocupado)
    assert n.atiende({"op": "enmudece"}) == {"texto": "No estoy diciendo nada"}
