# Jarvis

Asistente de voz para EndeavourOS/Arch con i3 (X11). Voz y memoria en local. Piensa con Claude (Sonnet, y Opus para lo difícil); si no puede, con Gemini Flash y, por último, con un modelo local.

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
| «hey Jarvis» + orden | escucha y actúa (vale con acento español o inglés) |
| «abre Firefox», «escritorio 3», «sube el volumen», «qué hora es» | instantáneo, sin modelo |
| «ve a Firefox», «mueve la ventana al 3», «abre la última descarga», «haz una captura», «bloquea» | instantáneo |
| «avísame en 10 minutos», «recuérdame en una hora que…» | temporizadores; sobreviven a un reinicio |
| «deshaz lo último» | recupera lo que Jarvis borró o tira lo que descargó |
| «aprende mi voz» / «olvida mi voz» | solo te hace caso a ti («para» lo atiende de cualquiera) |
| «recuerda que…», «olvida lo de…» | memoria permanente |
| lo que quieras, sin repetir «hey Jarvis» | el micro sigue abierto hasta 30 s de silencio tras su respuesta |
| hablarle encima mientras responde | se calla y te atiende |
| «para», «espera», «no, en el otro campo» mientras trabaja | se detiene y hace la corrección |
| «gracias», «eso es todo» | cierra el micro; vuelve a esperar «hey Jarvis» |
| cualquier otra cosa | Claude; de reserva, Gemini y el modelo local |
| «usa Opus…», «piénsalo bien» | lo resuelve Opus; Sonnet también se lo pasa si se le resiste |
| «… en segundo plano», «… mientras sigo con esto» | trabaja en su propia pantalla y navegador, sin tocar tu ratón ni tu foco, y avisa al acabar |
| «pon la canción…», «pausa la música», «siguiente canción» | YouTube Music de fondo |
| «¿cómo va?», «para la descarga», «enséñame qué haces» | control de las tareas de fondo |
| «en local, …» | esa orden no va a la nube ni queda en el historial |
| «pregunta a Claude…» | va a Claude aunque `siempre = false` |

| Atajo | |
|---|---|
| `$mod+F12` | **parada de emergencia** (también: mover el ratón con fuerza mientras lo mueve él) |
| `$mod+F11` | escuchar sin palabra clave |
| `$mod+F10` / `$mod+F9` | sí / no a una confirmación |

`jarvis` sin argumentos lista las órdenes de terminal. Si algo falla: `jarvis doctor`, `jarvis micro` y `journalctl --user -u jarvis -f`.

## Recetas

Si haces dos veces la misma orden y se resuelve con los mismos pasos en pantalla, a la tercera la repite sin pensar. Comprueba cada botón por su nombre; si algo ha cambiado, vuelve a pensarlo. «Olvida cómo se hace …» la borra.

## Segundo plano

Jarvis tiene una pantalla virtual (no se ve) y un Chromium propio. Para que entre en webs con cuenta, inicia sesión tú una vez:

```bash
jarvis navegador https://music.youtube.com
```

Cierra esa ventana al acabar. No puede usar en segundo plano tu Firefox ya abierto. `jarvis mira` enseña lo que tiene delante.

## Seguridad

- Lo que borran sus comandos con `rm` va a la papelera, no se destruye. Con `sudo rm` o `/usr/bin/rm` sí.
- La huella de tu voz (`mi_voz.npy`) no sale del PC. Es para que no obedezca a la tele, no una contraseña: una grabación tuya podría engañarla.
- El navegador de Jarvis guarda las sesiones que inicies en él (`~/.local/share/jarvis/navegador`): entra solo donde quieras que actúe.
- El cerebro recibe el título de la ventana que tienes delante. Para evitarlo: `contexto_ventana = false` en `[pantalla]`.

- Actúa con tu usuario. Pide confirmación para comandos que no sean de simple lectura, cerrar ventanas, escribir en terminales,
  Intro en mensajería y botones tipo Eliminar/Pagar/Enviar. Sin respuesta en 30 s = no.
- `sudo` abre una ventana de contraseña que ni Jarvis ni Claude ven.
- Es una red contra errores, no una jaula: un botón sin texto reconocible puede escaparse. `confirmar = "siempre"` pregunta por todo; `"minimo"` solo por sudo, borrar o sobrescribir, apagar, contraseñas y pagos.
- Al usar Gemini o Claude se envía a Google o Anthropic tu petición, los recuerdos y mensajes recientes relevantes, y lo que lean: texto de ventanas, capturas, salidas de comandos y recuerdos que busque.
- La memoria está sin cifrar en `~/.local/share/jarvis/memoria.db`, solo legible por tu usuario.

## Ajustes

`~/.config/jarvis/config.toml`, y después `systemctl --user restart jarvis`.

- Pronuncia mal una palabra: añádela en `[pronunciacion]`.
- Se corta solo al hablar: baja el volumen de los altavoces o usa auriculares. Si el sonido va mal, `cancelar_eco = false` (entonces, para cortarle mientras habla, di «hey Jarvis»).
- Con el micro abierto, la tele o una conversación cercana puede tomarse por una orden: ciérralo con «gracias» o `$mod+F12`, o baja `conversacion_s`.
- Otro micro que no sea el predeterminado: arranca Jarvis con la variable `PULSE_SOURCE` (nombres: `pactl list short sources`).
- `jarvis micro` muestra cuánto se parece lo que dices. No te oye: baja `umbral_es` (0.4) o `umbral` (0.2, pronunciación inglesa). Se activa solo: súbelos (0.9 y 0.6).
- Chrome/Chromium: ciérralo y pide a Jarvis que lo abra, para que lea sus controles. Si ya estaba abierto usa OCR, menos preciso.

## Pruebas

```bash
PYTHONPATH=. python -m pytest tests
```
