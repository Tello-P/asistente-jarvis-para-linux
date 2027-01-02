# Jarvis

Asistente de voz para Arch/EndeavourOS con i3 (X11). Le hablas y maneja el PC: abre programas, navega, gestiona archivos, recuerda cosas y te avisa.

- **Oye** en tu PC: dos transcriptores a la vez (Parakeet y Canary) y Whisper para reconocer su nombre.
- **Piensa** con Claude, Gemini (gratis) o un modelo local. Si uno falla o no hay internet, sigue el siguiente.
- **Habla** con una voz local, y muestra en un panel lo que oye y lo que hace.

## Empezar

```bash
./instalar.sh                    # se puede repetir
systemctl --user start jarvis    # o $mod+F7
```

Di «hey Jarvis, abre Firefox». Si algo falla: `jarvis doctor`.

Lo que le digas mal transcrito es la causa más habitual de que haga cosas raras. Mira [Si no te entiende](#si-no-te-entiende).

## Atajos

| Atajo | |
|---|---|
| `$mod+F6` | silencia tu micro para Jarvis, o lo vuelve a abrir. Se queda así aunque lo reinicies |
| `$mod+F7` | enciende o apaga Jarvis |
| `$mod+F8` | activa o desactiva que la voz le interrumpa (modo charla) |
| `$mod+F9` / `$mod+F10` | no / sí a una confirmación |
| `$mod+F11` | escuchar sin decir «hey Jarvis» |
| `$mod+F12` | **parada de emergencia** (también: mover el ratón con fuerza mientras lo mueve él) |

No arranca con la sesión. Si lo quieres así, quita la `#` de la línea `exec` en `~/.config/jarvis/i3.conf`.

## Qué decirle

| Di | Qué pasa |
|---|---|
| «hey Jarvis», «hey Claude» o solo «Jarvis, …» | te escucha |
| «abre Firefox», «cierra Firefox», «escritorio 3», «sube un poco el volumen», «qué hora es» | al instante, sin modelo |
| «recuerda que…», «olvida lo de…» | memoria permanente |
| «ve a Firefox», «mueve la ventana al 3», «abre la última descarga», «haz una captura», «bloquea» | al instante |
| «avísame en una hora y veinte», «temporizador de 10 minutos para la pasta» | temporizador |
| «¿qué avisos tengo?», «¿cuánto queda?» | los avisos pendientes |
| «recuérdame a las seis que…» | te avisa en voz alta; si estaba apagado, al encenderse |
| «calla» / «sigue» | pausa la voz y la reanuda donde iba |
| «para», «espera» | suelta el ratón y quita lo que esperaba turno en pantalla. Lo de segundo plano sigue |
| «no, en el otro campo» | se queda quieto, y sigue con la corrección sin repetir lo hecho |
| «sigue», «continúa con…» (tras pararlo) | retoma la última tarea donde la dejó, sin empezar de nuevo |
| «gracias», «eso es todo» | cierra el micro |
| «deshaz lo último» | recupera lo que Jarvis borró o tira lo que descargó |
| «aprende mi voz» / «olvida mi voz» | solo te hace caso a ti («para» lo atiende de cualquiera) |
| «… en segundo plano», «… mientras sigo con esto» | trabaja en su propia pantalla y navegador, sin tocar tu ratón, y avisa al acabar |
| «pon la canción…», «pausa la música», «siguiente canción» | YouTube Music de fondo. Pausar y pasar de canción vale también para Spotify, VLC… si instalas `playerctl` |
| «¿cómo va?», «¿qué estás haciendo?», «¿cómo va lo de la descarga?» | te cuenta qué hace cada encargado |
| «para la descarga», «para todo», «enséñame qué haces» | control de los encargos; lo último enseña su pantalla virtual |
| «usa Opus…», «piénsalo bien» | lo resuelve Opus; Sonnet también se lo pasa si se le resiste |
| «modo charla» / «quita el modo charla» | igual que `$mod+F8` |
| «apágate» | cierra Jarvis, no el PC |
| «en local, …» | esa orden la piensa el modelo local y no queda en el historial |
| «pregunta a Claude…», «sigue con Claude…» | se lo pasa a Claude aunque no sea el principal |

Tras responder, el micro sigue abierto 30 s para que contestes sin repetir su nombre.

**Botón «Callar»** del panel: Jarvis deja de hablar y lo que falte lo lees en el panel. Lo que esté haciendo sigue y el micro también. Para pausar la voz y reanudarla donde iba, di «calla» y «sigue».

**Botón «Cerrar»** del panel: Jarvis se calla y deja de escucharte hasta que lo llames («hey Jarvis»). No se apaga y los encargos siguen. Para apagarlo, `$mod+F7` o «apágate».

**Si hablas largo** puedes parar a pensar: a partir de unas 12 palabras no contesta ni actúa hasta que calles 2,5 s (`pausa_larga_s`), y si sigues lo junta todo. Las órdenes cortas no esperan.

**Modo charla.** Para hablar con alguien en la habitación. Mientras Jarvis trabaja o habla ignora las voces, y al terminar cierra el micro, salvo que te haya hecho una pregunta. Diciendo «hey Jarvis» le cortas igualmente. Para que arranque así: `interrumpir = false`.

**Micro silenciado** (`$mod+F6`). No te oye en absoluto, ni «hey Jarvis», hasta que vuelvas a pulsarlo. Sigue hablando y dando los avisos; a sus preguntas contesta con `$mod+F9` y `$mod+F10`.

**Esperas.** Cuando algo tarda en pantalla, Jarvis la vigila cinco veces por segundo y sigue en cuanto cambia, sin esperar un tiempo fijo.

**Recetas.** Si una orden se resuelve dos veces con los mismos pasos en pantalla, a la tercera la repite sin pensar. Si algo ha cambiado, vuelve a pensarla. «Olvida cómo se hace…» la borra.

## Quién hace qué

El Jarvis con el que hablas es el **coordinador**: no toca nada, reparte. Cada cosa la hace otro Jarvis, un **encargado**, y mientras tanto puedes seguir hablando, pedir más cosas o preguntar cómo va.

| | Dónde trabaja | Cuántos a la vez |
|---|---|---|
| En pantalla | en tu escritorio, con tu ratón y tu teclado | uno; los demás esperan turno, por orden |
| Segundo plano | en su pantalla virtual y su navegador | hasta `a_la_vez` (3) |

- Lo instantáneo que toca la pantalla («abre Firefox», «escritorio 3») también espera turno si hay un encargado usándola. El volumen, la hora o los avisos, no.
- Si agarras el ratón mientras lo mueve, te lo deja y vacía la cola de pantalla.
- `$mod+F12` lo para todo, también el segundo plano.
- Lo que digas «en local» lo hace un encargado solo con el modelo local; el coordinador no ve de qué va.

**Acabar lo que empieza.** Un encargo solo termina de tres formas, y siempre te lo dice:

- **Hecho**: entero, y comprobado mirando cómo ha quedado. Si no lo ha mirado, el programa se lo devuelve para que lo haga; si aun así no puede comprobarlo, lo avisa.
- **Pregunta**: no puede seguir sin ti. Te la lee entera, deja el micro abierto 2 minutos y, si no contestas, la repite a los 2 minutos y medio y a los 10.
- **Impedido**: ha probado dos vías y no se puede. Dice qué falta y por qué; con «sigue» lo retoma.

Si lo que iba a decirte ha esperado más de 10 segundos (estabas hablando, había otro aviso delante…), antes de decirlo comprueba que siga siendo cierto: lo actualiza, o lo descarta si ya no hace falta. En ese repaso solo mira, no toca nada, y lo descartado queda en el panel. Si no puede comprobarlo, te dice de hace cuánto es.

Si mueves el ratón y lo suelta, si algo falla o si se apaga con algo a medias, también lo dice, y al encenderse te pregunta si sigue. No hay límite de tiempo: si Claude se queda colgado 5 minutos (`sin_respuesta_min`), retoma la tarea donde iba.

## Segundo plano

Tiene una pantalla virtual, que no se ve, y un navegador propio. Para que entre en webs con cuenta, inicia sesión tú una vez y cierra la ventana al acabar:

```bash
jarvis navegador https://music.youtube.com
```

No puede usar así tu navegador ya abierto. `jarvis mira` enseña lo que tiene delante.

## Quién piensa

| | Cómo se activa |
|---|---|
| Claude | instala Claude Code, ejecuta `claude` una vez para entrar en tu cuenta. Usa Sonnet con esfuerzo medio y pasa a Opus lo muy difícil |
| Gemini | clave gratuita de <https://aistudio.google.com/apikey> y `jarvis clave`. Al llegar al límite de un modelo pasa al siguiente |
| Modelo local | Ollama con `qwen3:4b-instruct`. Es la última reserva: más lento y torpe |

Sirve cualquier API compatible con OpenAI: mira `[nube]` en `config.ejemplo.toml`.

## Si no te entiende

1. **Volumen del micro.** Demasiado alto satura y deforma la voz; es peor que quedarse corto. Con `micro_volumen = 80` Jarvis lo ajusta mientras está encendido y luego lo deja como estaba. `jarvis micro` enseña el volumen: hablando normal, el pico no debería llegar a 32767.
2. **Distancia.** Lo que más se nota. Cualquier micro de auriculares o de solapa gana al interno del portátil. Para usar otro, arranca con la variable `PULSE_SOURCE` (nombres: `pactl list short sources`).
3. **Tu voz.** `jarvis entrena` aprende en unos minutos cómo dices «hey Jarvis». Sirve para que se despierte, no para que transcriba mejor.
4. **Transcriptor externo** (opcional). Groq ofrece Whisper grande, gratis hasta 100 frases al día. Crea la clave en <https://console.groq.com/keys>, ejecuta `jarvis clave-voz` y pon `nube_url = "https://api.groq.com/openai/v1"` en `[voz]`. Si falla o se agota, sigue con los de tu PC.

No se despierta: baja `umbral_es` (0.4) o `umbral` (0.2, pronunciación inglesa). Se despierta solo: súbelos (0.9 y 0.6).

## Seguridad y privacidad

- Actúa con tu usuario. `confirmar` en `[seguridad]` decide cuándo pregunta: `"minimo"` (sudo, borrar o sobrescribir, apagar, contraseñas y pagos), `"riesgo"` (además, comandos que no sean de lectura, cerrar ventanas, enviar mensajes) o `"siempre"`. **Una orden directa no se pregunta**: «apaga el ordenador», «cierra Firefox», «elimina ese archivo», «envía el correo» (salvo con `"siempre"`). Se sigue preguntando lo que no has mandado tú, los pagos, las contraseñas, `sudo` y lo que no se puede deshacer. Al apagar tienes 3 s para decir «para». Sin respuesta en 30 s es que no; en un encargo insiste dos veces más (3 minutos en total).
- `sudo` abre una ventana de contraseña que ni Jarvis ni Claude ven.
- Lo que borran sus comandos con `rm` va a la papelera. Con `sudo rm` o `/usr/bin/rm` se destruye.
- La huella de tu voz no sale del PC. Es para que no obedezca a la tele, no una contraseña: una grabación tuya podría engañarla.
- El navegador de Jarvis guarda las sesiones que inicies en él: entra solo donde quieras que actúe.
- Es una red contra errores, no una jaula: un botón sin texto reconocible puede escaparse.
- Tu voz se transcribe en tu PC y no se guarda. **Con el transcriptor externo**, el audio de cada frase dirigida a Jarvis se envía a ese servicio, incluidas las que empiecen por «en local».
- A Claude o Gemini les llega tu petición, los recuerdos, la conversación de los últimos 20 minutos y lo que lean: ventanas, capturas y salidas de comandos.
- La memoria está sin cifrar en `memoria.db`, solo legible por tu usuario.

## Ajustes

Edita `config.toml` y reinicia con `systemctl --user restart jarvis`. Todas las opciones, explicadas, en [`config.ejemplo.toml`](config.ejemplo.toml).

| Instalación | Configuración | Datos |
|---|---|---|
| normal | `~/.config/jarvis/` | `~/.local/share/jarvis/` |
| en otro disco | donde diga `JARVIS_CONFIG` | donde diga `JARVIS_DATOS` |

Para la segunda, exporta esas dos variables en el lanzador `~/.local/bin/jarvis`.

- **Se corta solo al hablar:** `$mod+F8`, baja los altavoces o usa auriculares. Si el sonido va mal, `cancelar_eco = false`.
- **La voz no se entiende:** baja `tono` (0 = el original) o `velocidad`. Si dice mal una palabra, añádela en `[pronunciacion]`.
- **Entonación:** Michael cambia de tono según lo que dice (normal, buena noticia, mala noticia, serio); con `animos = false` habla siempre igual. Las referencias están en `jarvis/animos/`, hechas a partir de la voz p360 de [VCTK](https://datashare.ed.ac.uk/handle/10283/3443) (CC BY 4.0).
- **Otra voz:** cambia `pocket`, o usa `voz_muestra`, que imita una grabación. Usa solo voces que tengas permiso para imitar.
- **Chrome/Chromium:** ciérralo y pide a Jarvis que lo abra, para que lea sus controles. Si ya estaba abierto usa OCR, menos preciso.
- **Memoria RAM:** Jarvis ocupa unos 3 GB con los transcriptores cargados. `oido = "parakeet"` gasta 1 GB menos y falla algo más. A los 20 minutos sin uso suelta los transcriptores (`dormir_min`).

`jarvis` sin argumentos lista todas las órdenes de terminal. `jarvis estado` dice qué hace, si oye y con qué piensa; `jarvis registro`, lo que va pasando en vivo. Si un valor de `config.toml` no sirve, el registro dice cuál y se usa el de fábrica.

## Desarrollo

Para los tests hacen falta `pytest` y `pytest-timeout`. Los del navegador y el OCR se saltan si no hay Chromium con pantalla o Tesseract.

```bash
PYTHONPATH=. python -m pytest tests          # con pytest-xdist, añade «-n 6»
```

| Archivo | |
|---|---|
| `nucleo.py` | une todo: escucha, turnos, interrupciones y órdenes |
| `voz.py` | micro, palabra clave, transcripción y habla |
| `claude.py`, `nube.py`, `local.py` | los tres cerebros (`red.py`: la conexión con las API) |
| `rapidas.py`, `recetas.py` | órdenes sin modelo |
| `tareas.py` | los encargos: turnos, parar, corregir y retomar |
| `virtual.py`, `navegador.py` | segundo plano |
| `herramientas.py`, `escritorio.py` | lo que sabe hacer en el PC |
| `politica.py` | qué necesita permiso |
| `memoria.py`, `avisos.py` | recuerdos, conversación y recordatorios |
| `habla.py` | cómo se lee un texto en voz alta |
| `config.py` | valores por defecto y carácter |
