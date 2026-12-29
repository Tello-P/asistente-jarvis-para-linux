# Jarvis

Asistente de voz para EndeavourOS/Arch con i3 (X11). Voz y memoria en local. Piensa con Gemini Flash (nivel gratuito) y, si no hay clave, cuota o internet, con un modelo local.

## Instalar

```bash
./instalar.sh
```

## Gemini (gratis)

Crea una clave en <https://aistudio.google.com/apikey> y guárdala:

```bash
jarvis clave
```

Si un modelo llega a su límite (por minuto, tokens o día), pasa solo al siguiente de la lista `modelos` y vuelve al preferido cuando se renueva. Tus límites: <https://aistudio.google.com/rate-limit>.

La clave queda en `~/.config/jarvis/clave-nube`, solo legible por tu usuario. Sirve cualquier API compatible con OpenAI: mira `[nube]` en `config.ejemplo.toml`.

## Claude (opcional)

Instala Claude Code y ejecuta `claude` una vez para entrar en tu cuenta.

## Usar

| Di | Qué pasa |
|---|---|
| «hey Jarvis» o «hey Claude» + orden | escucha y actúa (vale con acento español o inglés) |
| «abre Firefox», «escritorio 3», «sube el volumen», «qué hora es» | instantáneo, sin modelo |
| «recuerda que…», «olvida lo de…» | memoria permanente |
| lo que quieras, sin repetir «hey Jarvis» | el micro sigue abierto hasta 30 s de silencio tras su respuesta |
| hablarle encima mientras responde | se calla y te atiende |
| «para», «espera», «no, en el otro campo» mientras trabaja | se detiene y hace la corrección |
| «gracias», «eso es todo» | cierra el micro; vuelve a esperar «hey Jarvis» |
| cualquier otra cosa | Gemini; de reserva, el modelo local (o Claude primero, con `siempre = true` en `[claude]`) |
| «en local, …» | esa orden no va a la nube ni queda en el historial |
| «pregunta a Claude…», «usa Claude para…» | lo resuelve Claude con tu cuenta |
| «sigue con Claude…» | continúa la última conversación con Claude |

| Atajo | |
|---|---|
| `$mod+F12` | **parada de emergencia** (también: mover el ratón con fuerza mientras lo mueve él) |
| `$mod+F11` | escuchar sin palabra clave |
| `$mod+F10` / `$mod+F9` | sí / no a una confirmación |

`jarvis` sin argumentos lista las órdenes de terminal. Si algo falla: `jarvis doctor`, `jarvis micro` y `journalctl --user -u jarvis -f`.

## Seguridad

- Actúa con tu usuario. Pide confirmación para comandos que no sean de simple lectura, cerrar ventanas, escribir en terminales,
  Intro en mensajería y botones tipo Eliminar/Pagar/Enviar. Sin respuesta en 30 s = no.
- `sudo` abre una ventana de contraseña que ni Jarvis ni Claude ven.
- Es una red contra errores, no una jaula: un botón sin texto reconocible puede escaparse. `confirmar = "siempre"` pregunta por todo; `"minimo"` solo por sudo, borrar o sobrescribir, apagar, contraseñas y pagos.
- Al usar Gemini o Claude se envía a Google o Anthropic tu petición, los recuerdos y mensajes recientes relevantes, y lo que lean: texto de ventanas, capturas, salidas de comandos y recuerdos que busque.
- La memoria está sin cifrar en `~/.local/share/jarvis/memoria.db`, solo legible por tu usuario.

## Ajustes

`~/.config/jarvis/config.toml`, y después `systemctl --user restart jarvis`.

- Se corta solo al hablar: baja el volumen de los altavoces o usa auriculares. Si el sonido va mal, `cancelar_eco = false` (entonces, para cortarle mientras habla, di «hey Jarvis»).
- Con el micro abierto, la tele o una conversación cercana puede tomarse por una orden: ciérralo con «gracias» o `$mod+F12`, o baja `conversacion_s`.
- Otro micro que no sea el predeterminado: arranca Jarvis con la variable `PULSE_SOURCE` (nombres: `pactl list short sources`).
- «Recuérdame a las seis que llame a casa» o «avísame cuando te encienda de…»: lo dice en voz alta a su hora y, si estaba apagado, al encenderse. `jarvis avisos` los lista.
- El panel tiene dos botones: **Callar** pausa la voz sin parar la tarea (se convierte en **Seguir**; también vale decir «calla» y «sigue») y **Cerrar** apaga Jarvis (`systemctl --user start jarvis` lo abre). También valen `jarvis calla`, `jarvis sigue` y `jarvis cierra`.
- También se despierta con «Jarvis» o «Claude» a secas, incluso seguido de la orden («Jarvis, abre Firefox»). Para eso transcribe en tu PC lo que se habla cerca, sin guardarlo; `solo_nombre = false` lo quita.
- `voz_muestra` hace que hable imitando una grabación. Usa solo voces que tengas permiso para imitar.
- `jarvis entrena` aprende tu voz en unos minutos, también de lejos. Las grabaciones no salen de tu PC.
- `jarvis micro` muestra cuánto se parece lo que dices. No te oye: baja `umbral_es` (0.4) o `umbral` (0.2, pronunciación inglesa). Se activa solo: súbelos (0.9 y 0.6).
- Chrome/Chromium: ciérralo y pide a Jarvis que lo abra, para que lea sus controles. Si ya estaba abierto usa OCR, menos preciso.

## Pruebas

```bash
PYTHONPATH=. python -m pytest tests
```
