"""Configuración: valores por defecto + ~/.config/jarvis/config.toml."""
import os
import tomllib
from pathlib import Path

CASA = Path.home()
CONFIG = Path(os.environ.get("JARVIS_CONFIG", CASA / ".config/jarvis/config.toml"))
DATOS = Path(os.environ.get("JARVIS_DATOS", CASA / ".local/share/jarvis"))
SOCKET = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "jarvis.sock"

DEFECTO = {
    "voz": {
        "activa": True,
        "palabra_clave": "hey_jarvis_v0.1",
        "umbral": 0.35,         # más alto = menos falsos despertares
        "espanol": True,        # reconoce también «hey Jarvis» con acento español
        "umbral_es": 0.6,       # la cancelación de eco baja algo la puntuación
        "oido": "parakeet",     # "parakeet" (rápido y preciso) o "whisper"
        "whisper": "small",     # tiny / base / small / medium
        "dormir_min": 20,       # minutos sin usarse para soltar la memoria del transcriptor; 0 = nunca
        "motor": "pocket",      # voz de Jarvis: "pocket" (natural) o "piper" (ligera; también es la reserva)
        "pocket": "charles",    # charles, paul, george, peter_yearsley, stuart_bell, javert, michael...
        "velocidad": 1.25,
        "tono": 5,              # semitonos: más = más agudo
        "expresividad": 1.0,    # 0.7 = más formal; por encima de 1.1 se come palabras
        "piper": "es_ES-davefx-medium",
        "solo_mi_voz": 0.45,    # parecido que se exige si le has enseñado tu voz («aprende mi voz»)
        "adelanta_s": 0.3,      # con esta pausa ya va pensando la respuesta...
        "pausa_s": 0.6,         # ...y con esta actúa, si la frase suena completa
        "silencio_s": 1.5,      # si sigues hablando antes de esto, junta las dos partes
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
        "siempre": True,        # Claude lo piensa todo; Gemini y el modelo local quedan de reserva
        "frase": r"\b(?:pregunt\w*|usa|sigue|continua|consulta\w*|llama|pide\w*)\s+(?:a\s+|con\s+)?(?:claude|claud|clod|cloud|clau)\b",
        "modelo": "sonnet",     # vacío = el de tu cuenta
        "esfuerzo": "medium",   # razonamiento: "low", "medium", "high"...; vacío = el normal
        "modelo_dificil": "opus",       # al que pasa lo difícil; vacío = nunca
        "esfuerzo_dificil": "medium",
        "frase_dificil": r"\b(?:usa|con|pregunt\w*\s+a|pasa\w*\s+a|llama\s+a)\s+opus\b|\bpi[eé]nsa(?:lo|telo)\s+(?:bien|a\s+fondo)\b",
        "turnos": 15,           # órdenes por sesión antes de empezar otra limpia (gasta menos cuota)
        "usar_api_key": False,  # False = ignora ANTHROPIC_API_KEY y usa tu suscripción
        "max_minutos": 15,
    },
    "fondo": {
        "a_la_vez": 3,          # tareas en segundo plano simultáneas
        "donde": "virtual",     # navegador de Jarvis: "virtual" (no se ve) o "escritorio" (en el 9, para mirarlo)
        "programa": "",         # vacío = busca chromium, chrome, brave...
    },
    "seguridad": {
        "confirmar": "riesgo",  # "minimo" (solo borrar, sudo, pagar...), "riesgo" o "siempre"
        "espera_s": 30,         # sin respuesta = no
    },
    "pronunciacion": {},        # palabra = "como suena"
    "pantalla": {
        "velocidad": 3000,      # píxeles/segundo del cursor
        "ocr": "spa+eng",
        "contexto_ventana": True,       # decirle al cerebro el título de la ventana que tienes delante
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
                if clave not in cfg[seccion] and seccion != "pronunciacion":
                    raise SystemExit(f"{ruta}: opción desconocida {seccion}.{clave}")
                cfg[seccion][clave] = valor
    DATOS.mkdir(parents=True, exist_ok=True, mode=0o700)
    return cfg


class Cancelado(Exception):
    """El usuario ha parado la tarea."""
