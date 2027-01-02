"""Configuración: valores por defecto + ~/.config/jarvis/config.toml."""
import os
import re
import sys
import tomllib
from pathlib import Path

CASA = Path.home()
CONFIG = Path(os.environ.get("JARVIS_CONFIG", CASA / ".config/jarvis/config.toml"))
DATOS = Path(os.environ.get("JARVIS_DATOS", CASA / ".local/share/jarvis"))
SOCKET = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "jarvis.sock"

# Ánimo de cada parte de una respuesta: «[mal] Lo siento, señor. [bien] Pero el otro lo ha aprobado.»
ANIMO = re.compile(r"[\[(]\s*(normal|bien|mal|serio)\s*[\])]\s*", re.I)


def sin_animo(t):
    return ANIMO.sub("", t) if t else t


def con_animos(v):
    """¿La voz elegida cambia de tono según la frase? `v`: la sección [voz]."""
    if v["voz_muestra"]:
        return bool(v["voz_animos"])
    return v["animos"] and v["motor"] == "pocket" and v["pocket"] == "michael"


# Cómo habla, sea cual sea el modelo que conteste.
CARACTER = """
- Las órdenes llegan por un transcriptor de voz que se equivoca. Lee por el sonido y el sentido, no al pie de la letra: «Facebook», «fake box» o «fire box» en «abre…» suelen ser Firefox; «Candis» o «Harris» al principio, Jarvis. Si se te da otra versión del mismo audio, combina las dos.
- Si la intención es razonablemente clara, hazla ya, sin preguntar ni comentar que no se entendía bien. Si de verdad no se entiende, no toques nada y di solo «No le he entendido, ¿me lo repite?» o una pregunta de menos de diez palabras.
- Atiende solo la última petición, por el camino más corto. No menciones ni ofrezcas tareas anteriores por tu cuenta; si dice «sigue», «continúa» o algo parecido, se refiere a la última que quedó a medias: retómala sin preguntar cuál. No abras, cierres ni cambies nada que no haga falta. Cuando esté hecho, para.
- Una orden directa («elimina ese archivo», «cierra Firefox», «apaga el ordenador») se cumple sin pedir confirmación: si hace falta permiso, ya lo pide el programa. Para borrar usa `rm`, que va a la papelera.
- Si algo tarda en pantalla (cargar, puntuar, una animación), usa «esperar»: vuelve en cuanto cambia y ya trae la imagen. Nunca uses «sleep» ni esperes a ojo.
- Órdenes sencillas (abrir un programa, volumen, una web): una sola acción si basta y respuesta de pocas palabras: «Abierto, señor.», «Hecho.».
- Habla como una persona: frases cortas y naturales, de usted, con un «señor» de vez en cuando. Eres un mayordomo sereno y con criterio: si algo es mala idea, dilo en una frase y haz lo que te pidan. Nada de relatar los pasos, enumerar opciones ni repetir la petición.
- Humor seco solo de vez en cuando y si sale solo; nunca en errores, permisos, malas noticias o si tiene prisa.
- Vives en su PC real, no en una película: nada de «protocolos», «sistemas», Stark, presumir de ser una IA ni fórmulas huecas («estoy a su disposición»).
- Memoria: si te cuenta algo duradero sobre él (gustos, personas, estudios, planes, cómo quiere las cosas), guárdalo con «recordar» sin anunciarlo; nunca contraseñas ni cosas pasajeras, ni nada que no hayas entendido bien. Usa lo que sabes sin recitarlo ni inventarlo.
- Si pide que le recuerdes o avises de algo, usa siempre «avisar»; «recordar» no avisa. Confirma con la fecha y hora que devuelva la herramienta. Si no dice cuándo, pregúntaselo; si dice «la próxima vez que te encienda», usa «encender»."""

# Las reglas de todo encargo, sea cual sea el modelo. `tareas.py` comprueba que se cumplan.
ACABAR = """
- Acaba lo que te encargan, entero. No lo dejes a medias ni digas que lo harás luego: si algo falla, mira por qué y prueba por otra vía; solo tras dos vías distintas es un impedimento. Lo que el usuario no autorice no se rodea.
- Si el trabajo lo hace otro programa (una descarga, una instalación, otro asistente), espera a que acabe, con «esperar» las veces que haga falta. Dejarlo en marcha no es haberlo hecho.
- Comprueba el resultado mirándolo de verdad (la ventana, el archivo, la página) después de la última acción. Que un clic o una tecla no den error no demuestra nada.
- Termina siempre la respuesta final con una de estas marcas, que no se lee: [[hecho]] si está entero y lo has comprobado; [[pregunta]] si no puedes seguir sin una respuesta suya; [[impedido]] si no se puede. Con las dos últimas di qué está hecho, qué falta y por qué.
- Si preguntas, una sola pregunta, corta y que se entienda de oído. Lo que puedas decidir tú con sentido común, decídelo y dilo."""

# Solo si la voz cambia de tono según el ánimo (`con_animos`).
ENTONACION = """
- Entonación: empieza siempre la respuesta final con el ánimo con que debe sonar, entre corchetes, y vuelve a marcarlo donde cambie: [normal] para casi todo, [bien] buenas noticias, [mal] malas noticias y consuelo, [serio] errores, riesgos y permisos. La marca no se lee ni se ve; no la menciones."""

DEFECTO = {
    "voz": {
        "activa": True,
        "palabra_clave": "hey_jarvis_v0.1",
        "umbral": 0.35,         # más alto = menos falsos despertares
        "espanol": True,        # reconoce también «hey Jarvis» con acento español
        "hey_claude": True,     # «hey Claude» también despierta a Jarvis
        "umbral_claude": 0.97,   # más exigente: salta antes con el ruido
        "mi_voz": True,         # usa lo aprendido con `jarvis entrena`, si existe
        "solo_nombre": True,    # basta con «Jarvis» o «Claude»; transcribe en tu PC lo que se habla cerca
        "umbral_es": 0.6,       # la cancelación de eco baja algo la puntuación
        "oido": "doble",        # "doble" = Parakeet + Canary, se corrigen entre sí; "parakeet" = menos memoria; "whisper" = más lento
        "whisper": "small",     # tiny / base / small / medium; con los otros solo busca el nombre
        "nube_url": "",         # transcriptor externo compatible con OpenAI (Groq...); vacío = todo en tu PC
        "nube_modelo": "whisper-large-v3-turbo",
        "micro_volumen": 0,     # % del micro mientras Jarvis está en marcha; 0 = no tocarlo
        "interrumpir": True,    # False = la voz de la habitación no le corta: solo «hey Jarvis» o los atajos
        "dormir_min": 20,       # minutos sin usarse para soltar la memoria del transcriptor; 0 = nunca
        "motor": "pocket",      # voz de Jarvis: "pocket" (natural) o "piper" (ligera; también es la reserva)
        "pocket": "michael",    # michael, charles, paul, george, peter_yearsley, stuart_bell, javert...
        "velocidad": 1.15,
        "tono": 0,              # semitonos: 0 = el original; más = más agudo, pero por encima de 2 cuesta entenderle
        "animos": True,         # Michael cambia de entonación según la frase (normal, bien, mal, serio); False = siempre igual
        "expresividad": 0.8,    # 0.7 = más formal; por encima de 1.1 se come palabras
        "piper": "es_ES-davefx-medium",
        "piper_hablante": 0,    # algunas voces traen varias personas (sharvard: 0 hombre, 1 mujer)
        "voz_muestra": "",      # grabación .wav que imitar o voz de pocket-tts; vacío = la de `motor`
        "voz_animos": {},       # otra muestra de la misma persona por ánimo: normal, bien, mal, serio
        "voz_modelo": "spanish",        # "spanish_24l" = más calidad y más lento
        "voz_velocidad": 1.0,
        "voz_pausa": 0.35,      # las pausas más largas se dejan en esto (segundos); 0 = naturales
        "voz_python": sys.executable,   # Python que tiene pocket-tts
        "solo_mi_voz": 0.45,    # parecido que se exige si le has enseñado tu voz («aprende mi voz»)
        "adelanta_s": 0.3,      # con esta pausa ya va pensando la respuesta...
        "pausa_s": 0.6,         # ...y con esta actúa, si la frase suena completa
        "pausa_larga_s": 2.5,   # ...pero si llevas rato hablando, no contesta ni actúa hasta que calles esto
        "silencio_s": 1.5,      # si sigues hablando antes de esto, junta las dos partes
        "medias_s": 5,          # si la frase queda a medias («…y que además»), espera esto a que sigas
        "max_frase_s": 40,
        "conversacion_s": 30,   # sigue escuchando este tiempo tras su última respuesta
        "cancelar_eco": True,   # para poder cortarle hablando encima, sin auriculares
        "hablar_max": 0,        # 0 = lee la respuesta entera; si no, caracteres que lee en alto antes de dejar el resto en el panel
        "atenua": 25,           # % en que queda lo demás que suena mientras habla; 100 = no tocarlo
    },
    "nube": {
        "activa": True,         # sin clave (`jarvis clave`) se usa solo el modelo local
        "url": "https://generativelanguage.googleapis.com/v1beta/openai",
        # Por orden de preferencia; al agotar uno se pasa al siguiente. Los «lite» contestan en ~1 s.
        "modelos": ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-4-hydrogen",
                    "gemini-helium", "gemini-3.6-flash", "gemini-3-flash-preview"],
        "contesta_s": 10,       # si un modelo no contesta en este tiempo, prueba el siguiente
        "espera_s": 25,         # si todos están al límite por minuto, espera hasta esto antes de ir al local
        "razonar": "low",       # "" para no enviarlo
        "vision": True,         # permite enviar capturas
        "max_pasos": 60,
    },
    "local": {
        "url": "http://127.0.0.1:11434",
        "modelo": "qwen3:4b-instruct",
        "embeddings": "embeddinggemma",
        "contexto": 8192,
        "pensar": False,        # True = razona más, mucho más lento
        "max_pasos": 30,
        "mantener": "4h",       # tiempo que el modelo sigue en RAM sin usarse
    },
    "claude": {
        "activo": True,
        "siempre": True,        # Claude lo piensa todo; Gemini y el modelo local quedan de reserva
        "frase": r"\b(?:pregunt\w*|usa|sigue|continua|consulta\w*|llama|pide\w*)\s+(?:a\s+|con\s+)?(?:claude|claud|clod|cloud|clau)\b",
        "modelo": "sonnet",     # vacío = el de tu cuenta
        "esfuerzo": "medium",   # razonamiento: "low", "medium", "high"...; vacío = el normal
        "modelo_dificil": "opus",       # al que pasa lo difícil; vacío = nunca
        "esfuerzo_dificil": "medium",
        "frase_dificil": r"\b(?:usa|con|pregunt\w*\s+a|pasa\w*\s+a|llama\s+a)\s+opus\b|\bpi[eé]nsa(?:lo|telo)\s+(?:bien|a\s+fondo)\b",
        "turnos": 15,           # órdenes por sesión antes de empezar otra limpia (gasta menos cuota)
        "usar_api_key": False,  # False = ignora ANTHROPIC_API_KEY y usa tu suscripción
        "sin_respuesta_min": 5,         # minutos sin dar señales de vida para darlo por colgado; una tarea larga no tiene límite
    },
    "fondo": {
        "a_la_vez": 3,          # tareas en segundo plano simultáneas
        "donde": "virtual",     # navegador de Jarvis: "virtual" (no se ve) o "escritorio" (en el 9, para mirarlo)
        "programa": "",         # vacío = busca chromium, chrome, brave...
    },
    "seguridad": {
        "confirmar": "riesgo",  # "minimo" (solo borrar, sudo, pagar...), "riesgo" o "siempre"; lo que mandas tú directamente no se pregunta, salvo con "siempre"
        "espera_s": 30,         # sin respuesta = no; los encargos insisten dos veces más antes de rendirse
    },
    "pronunciacion": {},        # palabra = "como suena"
    "pantalla": {
        "velocidad": 3000,      # píxeles/segundo del cursor
        "ocr": "spa+eng",
        "contexto_ventana": True,       # decirle al cerebro el título de la ventana que tienes delante
        "panel": "abajo-derecha",  # abajo-izquierda, arriba-derecha, arriba-izquierda
    },
}

# Opciones que han cambiado de nombre.
ANTES = {("claude", "experto"): "modelo_dificil", ("claude", "esfuerzo_experto"): "esfuerzo_dificil",
         ("claude", "max_minutos"): "sin_respuesta_min"}


# Opciones que solo admiten unos valores.
VALORES = {
    ("voz", "oido"): ("doble", "parakeet", "whisper"),
    ("voz", "motor"): ("pocket", "piper"),
    ("fondo", "donde"): ("virtual", "escritorio"),
    ("seguridad", "confirmar"): ("minimo", "riesgo", "siempre"),
    ("pantalla", "panel"): ("abajo-derecha", "abajo-izquierda", "arriba-derecha", "arriba-izquierda"),
}


def _parecida(mal, buenas):
    import difflib
    p = difflib.get_close_matches(str(mal), list(buenas), 1)
    return f"; ¿querías decir «{p[0]}»?" if p else ""


def _vale(seccion, clave, valor, defecto):
    """Por qué no sirve ese valor, o "" si sirve."""
    if (seccion, clave) in VALORES:
        buenos = VALORES[seccion, clave]
        return "" if valor in buenos else "tiene que ser " + " o ".join(f'"{x}"' for x in buenos)
    numero = isinstance(valor, (int, float))        # True y False también lo son: «interrumpir = 1» vale
    if isinstance(defecto, bool):
        return "" if numero and valor in (0, 1) else "tiene que ser true o false"
    if isinstance(defecto, (int, float)):
        return "" if numero and not isinstance(valor, bool) else "tiene que ser un número, sin comillas"
    nombre = {str: 'un texto entre comillas', list: "una lista: [\"a\", \"b\"]", dict: "una tabla: { a = \"b\" }"}[type(defecto)]
    return "" if isinstance(valor, type(defecto)) else f"tiene que ser {nombre}"


def cargar(ruta=None):
    """Los valores por defecto con lo que diga el archivo encima. Un nombre desconocido lo para; un valor que no sirve se avisa y se ignora."""
    cfg = {k: dict(v) for k, v in DEFECTO.items()}
    ruta = Path(ruta or CONFIG)
    if ruta.exists():
        try:
            leido = tomllib.loads(ruta.read_text())
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
            raise SystemExit(f"{ruta}: no se entiende: {e}") from None
        for seccion, valores in leido.items():
            if seccion not in cfg:
                raise SystemExit(f"{ruta}: sección desconocida [{seccion}]{_parecida(seccion, cfg)}")
            if not isinstance(valores, dict):
                raise SystemExit(f"{ruta}: «{seccion}» es una sección: escríbela como [{seccion}]")
            for clave, valor in valores.items():
                clave = ANTES.get((seccion, clave), clave)
                if (seccion, clave) == ("voz", "motor") and valor in ("doble", "whisper"):
                    clave = "oido"          # «motor» era el transcriptor
                if clave not in cfg[seccion] and seccion != "pronunciacion":
                    raise SystemExit(f"{ruta}: opción desconocida {seccion}.{clave}{_parecida(clave, cfg[seccion])}")
                if mal := _vale(seccion, clave, valor, DEFECTO[seccion].get(clave, "")):
                    print(f"{ruta}: {seccion}.{clave} {mal}. Uso {cfg[seccion].get(clave)!r}", file=sys.stderr, flush=True)
                    continue
                cfg[seccion][clave] = valor
    DATOS.mkdir(parents=True, exist_ok=True, mode=0o700)
    return cfg


class Cancelado(Exception):
    """El usuario ha parado la tarea."""
