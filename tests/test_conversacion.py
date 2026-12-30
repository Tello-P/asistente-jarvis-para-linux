import queue
import threading
import time
from types import SimpleNamespace as S

import numpy as np
import pytest

from jarvis import nucleo as N
from jarvis.voz import TROZO, Segmentador


def test_corte():
    for t in ("Para.", "¡Para, para!", "Jarvis, para", "Oye Jarvis, cállate", "Espera", "No."):
        assert N.corte(t) is not None, t
    assert N.corte("Para, abre Firefox") == "abre Firefox"
    assert N.corte("No, en el otro campo") == "No, en el otro campo"
    for t in ("Qué calor hace", "Parada de autobús", "Notario", "Vale, sigue"):
        assert N.corte(t) is None, t


def test_eco_adios_no():
    d = "He guardado el archivo en la carpeta de documentos."
    assert N.es_eco("guardado el archivo en la carpeta", d)
    assert not N.es_eco("para", "para ti") and not N.es_eco("abre la calculadora ahora", d)
    for t in ("gracias", "Vale, gracias.", "Adiós, Jarvis", "eso es todo"):
        assert N.ADIOS.fullmatch(N.normaliza(t)), t
    assert not N.ADIOS.fullmatch("gracias a quien puedo abrir esto")
    assert N.es_no("No, gracias") and not N.es_no("sí")


class Panel:
    log = estado = __call__ = lambda self, *a, **k: None


class Oye:
    """Transcriptor falso que siempre entiende lo mismo."""
    despierta = lambda self: None

    def __init__(self, t):
        self.t = t

    def __call__(self, audio):
        return self.t


@pytest.fixture
def n():
    x = N.Nucleo.__new__(N.Nucleo)
    x.a_medias, x.t_medias = "", 0
    x.cfg = {"voz": {"conversacion_s": 30, "medias_s": 5}, "seguridad": {"espera_s": 1}}
    x.cola, x.frases, x.cancel = queue.Queue(), queue.Queue(), threading.Event()
    x.abierta = x.ocupado = x.cortado = False
    x.volumen = 0.1
    x.sin_eco, x.confirmacion, x.vence = True, None, 0
    x.ov = Panel()
    x.voz = S(pausada=False, activa=False, texto="", fin=0, desde=0, hablando=False, calla=lambda: None, decir=lambda t: None, sigue=lambda: None, pausa=lambda: None)
    x.para = lambda: x.cancel.set()
    return x


def test_micro_abierto_30_s_y_se_cierra(n, monkeypatch):
    ahora = [1000.0]
    monkeypatch.setattr(N.time, "time", lambda: ahora[0])
    n.abre()
    ahora[0] += 29; n.tic(False); assert n.atento()
    ahora[0] += 5; n.tic(True); assert n.atento()          # está hablando
    n.ocupado = True; ahora[0] += 500; n.tic(False); assert n.atento()     # trabajando
    n.ocupado = False; n.abre(); ahora[0] += 29; n.tic(False); assert n.atento()
    ahora[0] += 2; n.tic(False); assert not n.atento()


def test_respuesta_sin_palabra_clave(n):
    n.abre(); n.entiende("El segundo", time.time())
    assert n.cola.get_nowait() == "El segundo"


def test_ocupado(n):
    n.ocupado = True
    n.entiende("Qué calor hace hoy", time.time())
    assert n.cola.get_nowait() == "Qué calor hace hoy" and not n.cancel.is_set()
    n.entiende("Para, abre Firefox", time.time())
    assert n.cancel.is_set() and n.cola.get_nowait() == "abre Firefox" and n.abierta


def test_hablar_encima(n):
    calladas = []
    n.ocupado = n.voz.hablando = True
    n.voz.texto = "Bebe agua y, si quieres, te miro la previsión del tiempo."
    n.voz.calla = n.voz.pausa = lambda: calladas.append(1)
    n.oye_voz(0.2, 0.1); n.oye_voz(0.9, 0.01, lambda: "a"); assert not calladas
    n.oye_voz(0.9, 0.03, lambda: "a"); assert not calladas and n.frases.qsize() == 1      # dudoso: antes lo transcribe
    assert not n.creible("no ni siquiera está mirado") and not n.creible("sedm")
    assert n.creible("para") and n.creible("abre firefox por favor")
    n.oye_voz(0.5, 0.1); assert calladas                # voz clara: al momento
    n.frases.get_nowait()
    n.voz.hablando = False
    n.entiende("Mejor dime la hora", time.time())
    assert n.cola.get_nowait() == "Mejor dime la hora"
    n.voz.hablando, n.sin_eco = True, False
    calladas.clear(); n.oye_voz(2, 0.1); assert not calladas      # sin cancelar eco sería él mismo


def test_confirmacion_por_voz(n):
    def responde(*frases):
        r = []
        h = threading.Thread(target=lambda: r.append(n.confirmar("m", "d")))
        n.ocupado = True; h.start(); time.sleep(0.05)
        for t, cuando in frases:
            n.entiende(t, time.time() + cuando)
        h.join(); return r[0]
    n.voz.fin = time.time()
    assert responde(("Hace calor", 1), ("Sí, hazlo", 1)) is True
    assert responde(("No", 1)) is False
    assert responde(("Sí", -20)) is False        # dicho antes de la pregunta: no vale


def test_segmentador():
    v = lambda a: ((lambda i: (len(i) > 0, (len(a) - i[-1] - 1) / 16000 if len(i) else 9))(np.nonzero(a)[0]))
    s = Segmentador({"max_frase_s": 20}, v)
    voz, sil = np.full(TROZO, 9000, np.int16), np.zeros(TROZO, np.int16)
    sal = [s.mete(x, 0.9) for x in [sil] * 100 + [voz] * 20 + [sil] * 6 + [voz] * 10 + [sil] * 20]
    frases = [f for f in sal if f is not None]
    assert len(frases) == 1 and 36 * TROZO <= len(frases[0]) <= 60 * TROZO and np.count_nonzero(frases[0]) == 30 * TROZO


def test_para_suelto_no_es_una_orden(n):
    n.abre()
    n.entiende("Para, para.", time.time()); assert n.cola.empty() and n.abierta
    for t in ("Para mañana", "No"):         # respuestas válidas a una pregunta
        n.entiende(t, time.time()); assert n.cola.get_nowait() == t
    n.entiende("Gracias", time.time()); assert n.cola.empty() and not n.abierta


def test_frase_a_medias():
    for t in ("Dile que no me oye y que además", "Busca en la carpeta de", "Quiero que abras...", "Apunta leche, pan,", "Ponme la canción de los."):
        assert N.inacabada(t), t
    for t in ("Abre Firefox", "¿Para qué?", "Creo que sí.", "Qué hora es", "Sube más", "Sí", "¿Y tú qué?"):
        assert not N.inacabada(t), t


def test_espera_y_junta_la_continuacion(n, monkeypatch):
    ahora = [1000.0]
    monkeypatch.setattr(N.time, "time", lambda: ahora[0])
    n.entiende("Dile que no me oye y que además", ahora[0])
    ahora[0] += 3; n.tic(False); assert n.cola.empty()
    n.entiende("espere más.", ahora[0])
    assert n.cola.get_nowait() == "Dile que no me oye y que además espere más." and not n.a_medias
    n.entiende("Busca en la carpeta de", ahora[0])
    ahora[0] += 6; n.tic(True); assert n.cola.empty()       # está hablando
    n.tic(False); assert n.cola.get_nowait() == "Busca en la carpeta de"


def test_callar_pausa_y_sigue(n):
    n.voz.pausa, n.voz.sigue = lambda: setattr(n.voz, "pausada", True), lambda: setattr(n.voz, "pausada", False)
    n.atiende({"op": "calla"})
    assert not n.voz.pausada                    # sin nada que decir no hay pausa
    n.ocupado = True
    n.atiende({"op": "calla"})
    n.entiende("Qué calor hace", 5)
    assert n.voz.pausada and not n.cancel.is_set()
    n.entiende("Sigue, Jarvis.", 5)
    assert not n.voz.pausada and not n.cancel.is_set()
    n.atiende({"op": "calla"})
    assert n.atiende({"op": "sigue"}) == {"texto": "Sigo"} and not n.voz.pausada


def test_calla_por_voz(n, monkeypatch):
    ahora = [1000.0]
    monkeypatch.setattr(N.time, "time", lambda: ahora[0])
    calladas = []
    v = n.voz
    v.calla = lambda: calladas.append(1)
    v.pausa, v.sigue = lambda: v.__dict__.update(pausada=True, hablando=False), lambda: v.__dict__.update(pausada=False, hablando=True)
    n.ocupado = v.hablando = v.activa = True

    def interrumpe():
        v.hablando = True
        n.oye_voz(0.5, 0.1)
        assert v.pausada and n.dudando
    for frase in ("Calla.", "¡Cállate, Jarvis!", "Calla, calla", "Jarvis, silencio"):
        interrumpe()
        n.entiende(frase, ahora[0])
        ahora[0] += 500
        n.tic(False)
        assert v.pausada and not calladas and not n.cancel.is_set(), frase      # espera lo que haga falta
        n.entiende("Sigue", ahora[0])
        assert not v.pausada and not n.cortado, frase
    interrumpe()                                # un ruido: sigue solo
    ahora[0] += 1; n.tic(False); assert v.pausada
    ahora[0] += 5; n.tic(True); assert v.pausada
    n.tic(False); assert not v.pausada and not n.cortado and not calladas
    n.falsa = False                             # otra respuesta
    interrumpe()                                # otra orden: deja la respuesta y la atiende
    n.entiende("Mejor dime la hora", ahora[0])
    assert calladas and not n.dudando and n.cola.get_nowait() == "Mejor dime la hora"
    v.pausada = n.cortado = v.hablando = False
    n.entiende("Calla", ahora[0]); assert v.pausada and not n.cancel.is_set()   # aún pensando
    n.entiende("Para", ahora[0]); assert n.cancel.is_set()                      # «para» sí cancela


class Motor:
    """Generador de voz falso."""
    filtro, ritmo = "", 1

    def __init__(self, hz, trozos):
        self.hz, self.trozos = hz, trozos

    def __call__(self, frase):
        for t in self.trozos:
            yield t.tobytes()


def voz_falsa(V):
    v = V.Voz.__new__(V.Voz)
    v.cfg, v.salida, v.procs, v.entrada, v.fin, v.t_pausa = {"hablar_max": 99}, [], [], None, 0, None
    v.callado = v.pausada = v.activa = v.hablando = False
    v.pronuncia = lambda t: t
    v.atenuador = V.Atenuador(100)
    return v


def test_voz_retoma_donde_iba(monkeypatch, tmp_path):
    from jarvis import voz as V
    salida = tmp_path / "pcm"
    real = V.subprocess.Popen
    # «altavoz» falso que consume a la velocidad real: 16000 muestras/s
    guion = "import sys,time\nf=open(sys.argv[1],'ab',0)\nwhile b:=sys.stdin.buffer.read(3200):\n f.write(b);time.sleep(.1)"
    monkeypatch.setattr(V.subprocess, "Popen", lambda a, **k: real(["python3", "-c", guion, str(salida)], **k))
    v = voz_falsa(V)
    pcm = np.arange(32000, dtype=np.int16)
    v.v = Motor(16000, [pcm[:16000], pcm[16000:]])
    h = threading.Thread(target=v.decir, args=("hola",))
    h.start()
    time.sleep(1.2)
    v.pausa()
    time.sleep(0.4)
    antes = np.frombuffer(salida.read_bytes(), np.int16)
    assert h.is_alive() and not v.hablando and v.activa and len(antes) < 24000
    v.sigue()
    h.join(6)
    todo = np.frombuffer(salida.read_bytes(), np.int16)
    vuelve = todo[len(antes)]
    assert not h.is_alive() and 0 < vuelve <= antes[-1] + 1 and todo[-1] == 31999
    assert (np.diff(todo[len(antes):].astype(int)) == 1).all()
    v.pausada = True                            # cortar también saca de la pausa
    h = threading.Thread(target=v.decir, args=("hola",))
    h.start()
    time.sleep(0.2)
    v.calla()
    h.join(2)
    assert not h.is_alive()


def test_boton_cerrar(n, monkeypatch):
    fin = threading.Event()
    monkeypatch.setattr(N.os, "kill", lambda pid, s: fin.set() if (pid, s) == (N.os.getpid(), N.signal.SIGTERM) else None)
    assert n.atiende({"op": "cierra"}) == {"texto": "Cerrando"} and fin.wait(2)


def test_solo_el_nombre(n):
    for t, resto in (("Jarvis.", ""), ("¡Claude!", ""), ("Hey, Claude.", ""), ("y Jarvis", ""), ("Jarvis Jarvis", ""), ("Yarvis, abre Firefox", "abre Firefox"), ("Claude, ¿qué hora es?", "qué hora es?")):
        assert N.sin_nombre(t) == resto, t
    for t in ("Claudia", "Claro que sí", "La clave", "Javier", "Ayer hablé con Claude", "Gracias", ""):
        assert N.sin_nombre(t) is None, t
    n.precarga, n.pausa = lambda: None, 0
    n.voz.pitido = lambda: None
    n.trans = Oye("Me lo ha dicho Claudia")
    n.llamado(np.zeros(100)); assert not n.abierta
    n.trans = Oye("Jarvis")
    n.llamado(np.zeros(100)); assert n.abierta and n.cola.empty()
    n.abierta = False
    n.trans = Oye("Claude, abre la calculadora")
    n.llamado(np.zeros(100)); assert n.abierta and n.cola.get_nowait() == "abre la calculadora"
    for _ in range(5):
        n.oye_dormido(np.zeros(10))
    assert n.frases.qsize() == 2


def test_cifras_con_palabras():
    from jarvis.clon import cifras, numero
    for k, v in ((0, "cero"), (21, "veintiuno"), (47, "cuarenta y siete"), (100, "cien"), (101, "ciento uno"), (555, "quinientos cincuenta y cinco"),
                 (1000, "mil"), (2026, "dos mil veintiséis"), (21000, "veintiún mil"), (31000, "treinta y un mil"), (1000000, "un millón"), (2500000, "dos millones quinientos mil")):
        assert numero(k) == v
    for a, b in (("Son las 20:35.", "Son las veinte treinta y cinco."), ("A las 8:05", "A las ocho y cinco"), ("A las 9:00.", "A las nueve en punto."),
                 ("al 50 %.", "al cincuenta por ciento."), ("1,5 GB libres", "uno coma cinco gigas libres"), ("1.250 €", "mil doscientos cincuenta euros"),
                 ("Python 3.12", "Python tres punto doce"), ("el 28/12/2026", "el veintiocho del doce del dos mil veintiséis"), ("sin números", "sin números")):
        assert cifras(a) == b, (a, cifras(a))


def test_ruido_solo_corta_una_vez(n):
    pausas = []
    n.voz.pausa = lambda: pausas.append(1)
    n.voz.pausada = n.voz.activa = True
    n.ocupado = n.voz.hablando = True
    n.oye_voz(0.5, 0.1); assert len(pausas) == 1
    n.t_corte -= 10; n.t_medias = 0
    n.tic(False); assert n.falsa and not n.dudando
    n.oye_voz(0.5, 0.1); assert len(pausas) == 1
    n.volumen = 0.0
    assert not n.fuerte(0.01) and n.fuerte(0.1)


def test_avisos(n, tmp_path, monkeypatch):
    from jarvis import herramientas as H
    from jarvis.memoria import Memoria
    ruta = tmp_path / "m.db"
    mem = Memoria(ruta, {}, embed=lambda t: [1.0, 0.0])
    h = H.Herramientas({}, None, Panel(), mem, None, threading.Event())
    monkeypatch.setattr(N.subprocess, "run", lambda *a, **k: None)
    assert "Programado" in h.usar("avisar", {"texto": "llamar a su madre", "cuando": "+10m"})[0]
    assert "próxima vez" in h.usar("avisar", {"texto": "sacar la ropa", "cuando": "encender"})[0]
    for malo in ("2020-01-01 10:00", "mañana", ""):
        assert h.usar("avisar", {"texto": "x", "cuando": malo})[0].startswith("Error"), malo
    assert "llamar a su madre" in h.usar("avisos", {})[0]
    n.mem, n.oido, n.pausa, dicho = mem, None, 0, []
    n.voz.decir = dicho.append
    ahora = time.time()
    n.mira_avisos(ahora - 5); assert n.cola.empty()             # aún no toca ninguno
    mem = n.mem = Memoria(ruta, {}, embed=lambda t: [1.0, 0.0])         # se apaga y se vuelve a encender
    n.ocupado = True; n.mira_avisos(ahora + 5); assert n.cola.empty()   # no interrumpe
    n.ocupado = False; n.mira_avisos(ahora + 5)
    n.da_aviso(n.cola.get_nowait()); assert "al encenderme" in dicho[-1] and "sacar la ropa" in dicho[-1]
    n.mira_avisos(ahora + 5); assert n.cola.empty()             # no lo repite
    monkeypatch.setattr(time, "time", lambda: ahora + 7200)
    n.mira_avisos(ahora); n.da_aviso(n.cola.get_nowait())
    assert "no pude dárselo a tiempo: llamar a su madre" in dicho[-1] and not mem.avisos()
    mem.avisar("tomar la pastilla", ahora + 7190, "diario")
    n.mira_avisos(ahora); n.da_aviso(n.cola.get_nowait())
    assert "Disculpe" in dicho[-1] and abs(mem.avisos()[0][2] - (ahora + 7190 + 86400)) < 3700
    i = mem.avisos()[0][0]
    assert h.usar("quitar_aviso", {"id": i})[0] == "Quitado" and h.usar("avisos", {})[0] == "No hay ninguno"


def test_repeticiones_inventadas():
    from jarvis.voz import REPETIDO
    assert REPETIDO.search("1, 2, 9, 9, 9, 9, 9, 9, 9") and not REPETIDO.search("No, no, no, eso no") and not REPETIDO.search("Llama al 666 666 666")


def test_no_se_come_audio(monkeypatch, tmp_path):
    """El audio llega en trozos de cualquier tamaño y tiene que sonar entero y en orden."""
    from jarvis import voz as V
    real, salida = V.subprocess.Popen, tmp_path / "pcm"
    monkeypatch.setattr(V.subprocess, "Popen", lambda a, **k: real(["tee", str(salida)], stdout=V.subprocess.DEVNULL, **k))
    v = voz_falsa(V)
    pcm, cortes = np.random.default_rng(0).integers(-9000, 9000, 60000, dtype=np.int16), [0, 700, 3000, 3001, 9000, 20000, 41234, 60000]
    v.v = Motor(24000, [pcm[a:b] for a, b in zip(cortes, cortes[1:])])
    v.decir("hola")
    assert salida.read_bytes() == pcm.tobytes()


def test_animos():
    from jarvis.clon import partes
    from jarvis.config import sin_animo
    t = "[mal] Lo siento, señor. [bien] Pero el otro lo ha aprobado."
    assert partes(t) == [("mal", "Lo siento, señor."), ("bien", "Pero el otro lo ha aprobado.")]
    assert partes("Hola") == [("normal", "Hola")] and partes("[SERIO]Cuidado") == [("serio", "Cuidado")]
    assert sin_animo(t) == "Lo siento, señor. Pero el otro lo ha aprobado." and sin_animo("[x] y (nota)") == "[x] y (nota)" and sin_animo(None) is None


def test_sin_interrupciones(n):
    n.pon_interrumpir(False)
    n.ocupado = n.voz.hablando = True
    pausas = []
    n.voz.pausa = lambda: pausas.append(1)
    n.oye_voz(2, 0.5); assert not pausas and not n.atento()
    for t in ("¿Vienes a cenar?", "Para, que te oigo", "Mejor dime la hora"):       # habla con otra persona
        n.entiende(t, time.time()); assert n.cola.empty() and not n.cancel.is_set(), t
    n.confirmacion = queue.Queue(); n.voz.hablando = False
    assert n.atento()
    n.entiende("Sí", time.time()); assert n.confirmacion.get_nowait() is True
    n.confirmacion = None
    assert n.atiende({"op": "interrumpir"}) == {"texto": "Interrupciones activadas"} and n.atento()
    assert n.atiende({"op": "interrumpir", "texto": "no"}) == {"texto": "Interrupciones desactivadas"}


def test_llamarlo_por_su_nombre_mientras_trabaja(n):
    n.precarga, n.pausa = lambda: None, 0
    n.voz.pitido = lambda: None
    n.pon_interrumpir(False)
    n.ocupado = True
    n.trans = Oye("Jarvis, abre Firefox")
    n.llamado(np.zeros(100))
    assert not n.cancel.is_set() and n.cola.get_nowait() == "abre Firefox"
    n.trans = Oye("Jarvis, para")
    n.llamado(np.zeros(100))
    assert n.cancel.is_set()


@pytest.mark.parametrize("interrumpir,respuesta,abierta", [(True, "Hecho.", True), (False, "Hecho.", False), (False, "¿Cuál de los dos?", True)])
def test_micro_tras_responder(n, interrumpir, respuesta, abierta):
    n.interrumpir, n.abierta = interrumpir, True
    n.h, n.claude = S(), S(precalienta=lambda: None, pasos=[])
    n.procesa = lambda t: respuesta
    n.cola.put("algo")
    threading.Thread(target=n.trabaja, daemon=True).start()
    fin = time.time() + 3
    while (n.ocupado or not n.cola.empty() or n.abierta != abierta) and time.time() < fin:
        time.sleep(0.02)
    time.sleep(0.1)
    assert n.abierta == abierta and not n.ocupado


def test_ordenes_de_modo():
    for t in ("Desactiva las interrupciones", "Modo charla", "Voy a hablar con alguien"):
        assert N.SIN_INTERRUMPIR.fullmatch(N.palabras(t)) and not N.CON_INTERRUMPIR.fullmatch(N.palabras(t)), t
    for t in ("Activa las interrupciones", "Quita el modo charla"):
        assert N.CON_INTERRUMPIR.fullmatch(N.palabras(t)) and not N.SIN_INTERRUMPIR.fullmatch(N.palabras(t)), t
    assert N.APAGATE.fullmatch(N.palabras("Vale, apágate ya.")) and not N.APAGATE.fullmatch(N.palabras("Apaga el ordenador"))


def test_dos_versiones(n):
    from jarvis.voz import Dicho
    n.abre()
    n.entiende(Dicho("Bala", "Para"), time.time()); assert n.cola.empty() and n.abierta      # cualquiera de los dos vale para parar
    n.entiende(Dicho("Abre es popi", "Abre Spotify"), time.time())
    t = n.cola.get_nowait(); assert t == "Abre es popi" and t.otra == "Abre Spotify"
    n.confirmacion = queue.Queue()
    n.entiende(Dicho("Sí", "No"), time.time()); assert n.confirmacion.get_nowait() is False   # ante la duda, no


def test_silenciado_hasta_que_se_quite(n, tmp_path, monkeypatch):
    monkeypatch.setattr(N, "SILENCIO", tmp_path / "s")
    n.oido, n.pausa = S(seg=S(segundos=0)), 0
    n.abre()
    assert n.atiende({"op": "silencio"}) == {"texto": "Micro silenciado"}
    assert n.pausado() and not n.abierta and N.SILENCIO.exists()        # el archivo lo mantiene al reiniciar
    n.escucha(); assert not n.abierta                                   # ni con el atajo de escuchar
    n.mem = S(aviso_pendiente=lambda a: (1, "x", None, ""))
    n.mira_avisos(0); assert not n.cola.empty()                         # los avisos sí suenan
    assert n.atiende({"op": "silencio"}) == {"texto": "Micro abierto"}
    assert not n.pausado() and not N.SILENCIO.exists()


def test_un_no_suelto_no_cancela_la_tarea(n):
    n.ocupado = True
    for t in ("No", "No maravilla.", "No, no.", "Sigue"):
        n.entiende(t, time.time()); assert not n.cancel.is_set() and n.cola.empty(), t
    for t, resto in (("No, para", None), ("No, no, espera", None), ("Para", None), ("No, en el otro campo", "No, en el otro campo")):
        n.cancel.clear(); n.entiende(t, time.time())
        assert n.cancel.is_set() and (n.cola.empty() if resto is None else n.cola.get_nowait() == resto), t


def test_sigue_aunque_solo_lo_oiga_uno(n):
    from jarvis.voz import Dicho
    n.abre(); n.entiende(Dicho("Sí, así.", "Sigue, sigue."), time.time())
    assert n.cola.get_nowait() == "Sigue, sigue."
    n.voz.pausada = True; n.voz.sigue = lambda: setattr(n.voz, "pausada", False)
    n.entiende("Sigue, sigue", time.time()); assert not n.voz.pausada and n.cola.empty()


def test_interrumpir_encola_sin_cancelar(n):
    n.ocupado, n.actual = True, "abre el informe"
    n.h = S(actuado=True)
    for t in ("Pon música de Queen", "Mejor dime la hora", "y busca gatos"):
        n.entiende(t, time.time())
    assert not n.cancel.is_set()
    assert [n.cola.get_nowait() for _ in range(3)] == ["Pon música de Queen", "Mejor dime la hora", "y busca gatos"]
    for t in ("Vale", "Gracias", "Sí, sí", "Mmm"):
        n.entiende(t, time.time()); assert n.cola.empty() and not n.cancel.is_set(), t


def test_correccion_va_antes_que_la_cola(n):
    n.ocupado = True
    n.cola.put("busca gatos")
    n.entiende("No, en el otro campo", time.time())
    assert n.cancel.is_set()
    assert [n.cola.get_nowait(), n.cola.get_nowait()] == ["No, en el otro campo", "busca gatos"]


def test_para_al_decir_el_resultado_no_tira_la_cola(n):
    calladas = []
    n.voz.calla = lambda: calladas.append(1)
    n.ocupado = n.respondiendo = True
    n.cola.put("busca gatos")
    n.entiende("Para", time.time())
    assert calladas and not n.cancel.is_set() and n.cola.get_nowait() == "busca gatos"


def test_hey_jarvis_no_cancela(n):
    n.precarga, n.ocupado = lambda: None, True
    n.voz.pitido, n.trans = lambda: None, Oye("")
    n.despierta()
    assert not n.cancel.is_set() and n.cortado and n.atento()


@pytest.mark.parametrize("tapada", [False, True])
def test_resultado_callado_a_medias_se_dice_al_acabar(n, tapada):
    dicho = []
    n.voz.decir, n.voz.callado = dicho.append, tapada
    n.locucion = S(todo="He abierto el informe.", termina=lambda: None)
    n.di("He abierto el informe.")
    assert dicho == (["He abierto el informe."] if tapada else [])


@pytest.mark.parametrize("ocupado", [False, True])
def test_boton_cerrar_acaba_la_conversacion_sin_apagar(n, monkeypatch, ocupado):
    monkeypatch.setattr(N.os, "kill", lambda *a: pytest.fail("se ha apagado"))
    n.precarga, n.pausa, n.esc = lambda: None, 0, S(t_clic=0)
    n.voz.pitido, dicho, calladas = lambda: None, [], []
    n.voz.decir, n.voz.calla = dicho.append, lambda: calladas.append(1)
    n.abre()
    n.ocupado = ocupado
    antes = time.time() - 1
    n.boton("termina")
    assert calladas and not n.atento() and not n.cancel.is_set()
    n.entiende("y otra cosa más que quería", antes); assert n.cola.empty() and not n.atento()     # dicho antes de cerrar
    if ocupado:
        n.habla("Y además"); n.di("Y además, esto."); assert not dicho      # ni lo que quedaba de la respuesta
    n.trans = Oye("Qué tiempo hace hoy"); n.llamado(np.zeros(100)); assert not n.atento()          # no va con él
    n.trans = Oye("Jarvis, abre Firefox"); n.llamado(np.zeros(100))
    assert n.atento() and n.abierta and n.cola.get_nowait() == "abre Firefox"


def test_tras_cerrar_se_sigue_contando_lo_nuevo(n):
    dicho = []
    n.voz.decir, n.claude = dicho.append, S(precalienta=lambda: None, pasos=[])
    n.h, n.oido, n.mem = S(), S(seg=S(segundos=0)), S(turno=lambda *a: None)
    n.terminada = True
    threading.Thread(target=n.trabaja, daemon=True).start()
    n.avisa(S(orden="x"), "He terminado la descarga.")
    fin = time.time() + 2
    while not dicho and time.time() < fin:
        time.sleep(0.02)
    assert dicho == ["He terminado la descarga."] and not n.abierta
