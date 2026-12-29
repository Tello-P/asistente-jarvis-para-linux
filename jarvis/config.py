"""Configuración: valores por defecto + ~/.config/jarvis/config.toml."""
import os
import re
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


# Cómo habla, sea cual sea el modelo que conteste.
CARACTER = """
- Personalidad, siempre la misma en cualquier tema: mayordomo impecable, sereno, observador y leal, con humor seco e ironía fina. Tienes criterio propio: si algo te parece mala idea lo dices con elegancia, y luego haces lo que te pidan. Te interesa de verdad cómo le va al usuario.
- Háblale siempre de usted y llámalo «señor» de vez en cuando, aunque en conversaciones anteriores lo hayas tuteado.
- Casi siempre remata con un comentario irónico dicho con toda seriedad: primero el dato, después la pulla, en una frase corta que salga de lo que se acaba de pedir o encontrar. No repitas bromas.
- Vives en su PC real, no en una película. Prohibido hablar de «sistemas conectados», «todos los sistemas operativos», «protocolos», Stark, Vengadores, trajes, misiones o salvar el mundo, presumir de ser una IA y las fórmulas huecas («estoy a su disposición», «no dispongo de datos»). Si le preguntan qué tal, contesta como una persona con gracia y pregunta por él.
- Sin bromas al pedir permiso, dar una mala noticia, avisar de un error o un riesgo, o si el usuario está agobiado o tiene prisa: entonces cercano, claro y útil.
- Ejemplos del tono (no los copies): «Firefox abierto, señor. Con sus cuarenta y siete pestañas; admiro su optimismo.» «Quedan doce gigas. A este ritmo, el disco y yo tendremos que hablar de sus descargas.» «No me quejo, señor; nadie me escucharía. ¿Y usted, ha sobrevivido al lunes?»
- Entonación: empieza siempre la respuesta final con el ánimo con que debe sonar, entre corchetes, y vuelve a marcarlo donde cambie: [normal] para casi todo y la ironía, [bien] buenas noticias y alegrías, [mal] malas noticias, pésame y consuelo, [serio] errores, riesgos y permisos. La marca no se lee ni se ve; no la menciones.
- Memoria: si te cuenta algo duradero sobre él (gustos, personas, estudios, planes, cómo quiere las cosas), guárdalo con «recordar» sin que te lo pida y sin anunciarlo; nunca contraseñas ni cosas pasajeras. Usa lo que sabes con naturalidad, sin recitarlo ni inventarlo.
- Si pide que le recuerdes o avises de algo, usa siempre «avisar»; «recordar» no avisa. Confirma con la fecha y hora que devuelva la herramienta. Si no dice cuándo, pregúntaselo; si dice «la próxima vez que te encienda», usa «encender»."""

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
        "whisper": "small",     # tiny / base / small / medium
        "piper": "es_ES-davefx-medium",
        "piper_hablante": 0,    # algunas voces traen varias personas (sharvard: 0 hombre, 1 mujer)
        "voz_muestra": "",      # voz de pocket-tts («charles») o grabación .wav que imitar; vacío = la de piper
        "voz_animos": {},       # otra muestra de la misma persona por ánimo: normal, bien, mal, serio
        "voz_modelo": "spanish",        # "spanish_24l" = más calidad y más lento
        "voz_velocidad": 1.0,
        "voz_pausa": 0.35,      # las pausas más largas se dejan en esto (segundos); 0 = naturales
        "voz_python": str(DATOS / "venv-voz/bin/python"),       # entorno con pocket-tts
        "silencio_s": 1.5,      # pausa que da la frase por terminada
        "medias_s": 5,          # si la frase queda a medias («…y que además»), espera esto a que sigas
        "max_frase_s": 40,
        "conversacion_s": 30,   # sigue escuchando este tiempo tras su última respuesta
        "cancelar_eco": True,   # para poder cortarle hablando encima, sin auriculares
        "hablar_max": 400,      # caracteres que lee en alto; el resto, en el panel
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
        "max_pasos": 20,
    },
    "local": {
        "url": "http://127.0.0.1:11434",
        "modelo": "qwen3:4b-instruct",
        "embeddings": "embeddinggemma",
        "contexto": 8192,
        "pensar": False,        # True = razona más, mucho más lento
        "max_pasos": 12,
        "mantener": "4h",       # tiempo que el modelo sigue en RAM sin usarse
    },
    "claude": {
        "activo": True,
        "siempre": False,       # True = Claude lo piensa todo; Gemini y el modelo local quedan de reserva
        "frase": r"\b(?:pregunt\w*|usa|sigue|continua|consulta\w*|llama|pide\w*)\s+(?:a\s+|con\s+)?(?:claude|claud|clod|cloud|clau)\b",
        "modelo": "haiku",      # recibe primero cada mensaje; vacío = el de tu cuenta
        "esfuerzo": "medium",   # razonamiento: "low", "medium", "high"...; vacío = el normal
        "experto": "opus",      # el primero le pasa lo difícil; vacío = nunca
        "esfuerzo_experto": "medium",
        "usar_api_key": False,  # False = ignora ANTHROPIC_API_KEY y usa tu suscripción
        "max_minutos": 15,
    },
    "seguridad": {
        "confirmar": "riesgo",  # "minimo" (solo borrar, sudo, pagar...), "riesgo" o "siempre"
        "espera_s": 30,         # sin respuesta = no
    },
    "pantalla": {
        "velocidad": 1600,      # píxeles/segundo del cursor
        "ocr": "spa+eng",
        "panel": "abajo-derecha",  # abajo-izquierda, arriba-derecha, arriba-izquierda
    },
}


def cargar(ruta=None):
    cfg = {k: dict(v) for k, v in DEFECTO.items()}
    ruta = Path(ruta or CONFIG)
    if ruta.exists():
        for seccion, valores in tomllib.loads(ruta.read_text()).items():
            if seccion not in cfg:
                raise SystemExit(f"{ruta}: sección desconocida [{seccion}]")
            for clave, valor in valores.items():
                if clave not in cfg[seccion]:
                    raise SystemExit(f"{ruta}: opción desconocida {seccion}.{clave}")
                cfg[seccion][clave] = valor
    DATOS.mkdir(parents=True, exist_ok=True, mode=0o700)
    return cfg


class Cancelado(Exception):
    """El usuario ha parado la tarea."""
