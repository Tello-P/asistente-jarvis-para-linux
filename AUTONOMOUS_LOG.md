# Registro del sprint autónomo

Rama `claude/focused-carson-whb6h3`. Cada línea: `[Commit] Qué se hizo | Impacto | Notas`.

- [`fix: entiende bien las duraciones y el volumen dichos de viva voz`] «1,5 horas» ponía 15 horas y «una hora y veinte minutos», 1 hora; ahora se leen enteras, con números en palabras | Temporizadores y volumen fiables y al instante, sin modelo | También «al máximo», «un poco», «activa el sonido», «es la una»
- [`fix: una orden escrita no mata el hilo de órdenes y un «si quieres» no autoriza`] «jarvis di voz» dejaba a Jarvis sin atender nada hasta reiniciarlo; «si quieres» o «dale al botón» contaban como permiso; «Yarvis, para» no paraba | Jarvis ya no se queda sordo y las confirmaciones exigen un sí claro | Un «sí, espera» no autoriza: la pregunta caduca como un no
- [`fix: «minimo» pregunta también al sobrescribir con cp, mv, tee o &> y al tocar sus propias claves`] En modo «minimo» se podía pisar un archivo con cp/mv/tee/&>, leer clave-voz o editar la configuración de permisos tras un cd, sin preguntar | Menos riesgo de perder datos o de que un modelo se dé permisos | Sigue los «cd» del comando; cp -n, --backup y destinos nuevos no preguntan
- [`perf: los comandos no llenan la memoria ni esperan a lo lanzado con &, y las aplicaciones se buscan en 1 ms`] «programa &» bloqueaba 3 min y luego lo mataba; una salida de 600 MB ocupaba 2,3 GB (ahora 27 MB); cada «abre…» releía todos los .desktop (28 → 0,8 ms, dos veces por orden) | Menos esperas y memoria; «abre code» elige la aplicación más parecida | Un nombre vacío ya no abre una aplicación al azar; «cuando» admite +1h30m
- [`perf: la nube reutiliza la conexión y los encargos comparten qué modelos están agotados`] Cada paso con Gemini o Groq abría una conexión TLS nueva, y cada encargo volvía a probar los modelos sin cuota (hasta 10 s por modelo) | Menos latencia por paso y ningún choque repetido con modelos agotados | Si el servidor ha cerrado la conexión guardada, se repite una vez; sin red no se duplica la espera. No medido contra Google
- [`feat: órdenes de terminal que se explican, «jarvis avisos quita N», «jarvis registro» y estado con el porqué`] «jarvis olvida» sin número, «di» vacío o sin memoria daban un volcado de Python; «estado» no decía si el micro estaba silenciado ni con qué piensa; lo guardado con Ollama caído no se indexaba hasta reiniciar | Diagnóstico más fácil y memoria completa | «memoria» ya no enseña recuerdos sustituidos; «doctor» sale con código 1 si algo falla
- [`feat: la configuración explica qué está mal y no deja a Jarvis sin arrancar por un valor`] Un error de TOML daba un volcado y «umbral = "0.5"» rompía Jarvis a mitad de uso; ahora dice qué opción, qué se espera y la más parecida | Ajustar Jarvis sin adivinar | Un valor que no sirve se avisa en el registro y se usa el de fábrica; el ejemplo queda vigilado por un test (decía 1600 px/s, son 3000)
- [`fix: lee bien en voz alta fechas, géneros, rangos, listas y nombres de archivo`] Decía «un de enero», «un noche», «doscientos canciones», «uno punto cero punto cero» por 1.000.000, pegaba mi_informe en «miinforme» y leía emojis y restos de markdown | Respuestas que se entienden de oído | El género va por terminaciones y listas: una palabra rara puede fallar
- [`fix: entiende «Jarvis, para» aunque los transcriptores lo escriban en ruso o con otro nombre`] Parakeet escribe en cirílico muchas órdenes cortas («Харвист пара») y el nombre sale como Harvis, Carvis o Harris; con 85 frases reales (5 voces sintéticas, modelos reales) las entendidas pasan de 42 a 57 | Las órdenes cortas y el «para» funcionan mucho más a menudo; «para» llega unos 250 ms antes | Medido con voces de Piper, no con la del usuario. Transcribir con los dos modelos a la vez se probó y es más lento en 4 núcleos (534 frente a 434 ms): descartado
- [`perf: con el micro en silencio no se ejecuta el detector de voz`] Dormido, Silero corría 6 veces por segundo aunque solo hubiera silencio (3,4 % de un núcleo de forma continua) | Casi 0 % en silencio digital (lo normal tras el cancelador de eco); sin cambios si hay ruido de fondo | Umbral de pico 20: medido que Silero ya no oye voz por debajo de 30
- [`perf: leer la pantalla por OCR tarda menos de la mitad`] Tesseract apenas usa más de un núcleo: ahora lee hasta 4 franjas a la vez, cortadas por filas sin texto (1920x1080: 4,26 → 1,70 s, mismo acierto 99,9 %) | «ver_pantalla» en programas sin accesibilidad responde antes | Además une las frases que Tesseract partía en dos (57 → 50 elementos para 50 líneas); usa hasta 4 núcleos durante ese rato
- [`perf: el panel no consume nada cuando no hay nada que animar`] Un reloj de 60 Hz corría siempre, también con el panel oculto (62 despertares/s → 1) | Menos consumo en reposo, sobre todo en portátil | Comprobado en una pantalla virtual: el texto largo sigue deslizándose y el halo sigue al ratón
- [`fix: huella de voz, papelera, desinstalador y avisos en días laborables`] Aprender la voz con frases de menos de 1 s guardaba una huella vacía y dejaba a Jarvis sin obedecer a nadie; la papelera podía mover un archivo dentro de otro; «deshaz» fallaba con el diario a medias; desinstalar dejaba ~1,7 GB de modelos | Menos formas de quedarse bloqueado | Nuevo repetir «laborables»; cada proceso de Claude guarda su propio registro de errores (antes se pisaban)
- [`perf: el navegador vuelve cuando la página está quieta, no antes ni 2,5 s después`] Un clic que pedía datos devolvía la página sin el resultado (0,46 s), y en webs que consultan sin parar cada acción costaba 2,5-3 s; ahora mira si cambia el contenido y si queda algo por llegar | Clic en webs con sondeo: 2,96 → 0,53 s; el resultado de un clic llega en la misma respuesta | Medido con Chromium real y páginas de prueba; el máximo de espera sigue siendo 2,5 s. Tests nuevos del navegador, que se saltan sin Chromium
- [`feat: más órdenes al instante: cerrar un programa, avisos pendientes, escritorio, hora, batería y otros reproductores`] 25 de 71 frases corrientes esperaban al modelo; «pasa de canción» no funcionaba nunca. Ahora 65 son instantáneas y el resto es ambiguo a propósito | De 2-5 s a respuesta inmediata en lo cotidiano | «Cierra X» mira el programa, no el título, y solo si hay una ventana. «Pausa la música» manda también en Spotify o VLC si está playerctl (opcional)
- [`docs: README al día y revisión estática en la integración continua`] Órdenes nuevas, «jarvis estado» y «registro», qué hace cada archivo; ruff (solo errores) y shellcheck en GitHub Actions | Los fallos tontos se ven antes | Sin reglas de estilo: el proyecto tiene el suyo
- [`fix: un encargo en segundo plano no abre programas en la pantalla del usuario`] «comando» heredaba la pantalla real, así que «gimp foto.png &» desde el fondo salía delante del usuario; ahora no tiene pantalla hasta que usa la suya, y se le dice cómo | El segundo plano no molesta | Además, si el lector de accesibilidad no arranca ya no se relanza en cada acción. Visto al probar la pantalla virtual de verdad
- [`fix: escribe las mayúsculas con tilde y la Ñ en cualquier teclado`] xdotool tecleaba «áéíóú» por «ÁÉÍÓÚ» (también en la pantalla del usuario) y «ñ» por «Ñ» con teclado americano; la pantalla virtual usa ahora el teclado del usuario | Formularios y documentos sin faltas | Comprobado letra a letra con una ventana real, en teclado español y americano. Tests de pantalla nuevos, que se saltan si faltan Xvfb, i3 o GTK
- [`perf: la memoria se precalienta al despertar a Jarvis`] La primera orden tras un rato esperaba hasta 4 s a que Ollama cargara el modelo de significados | La primera respuesta llega antes | En segundo plano; no hace nada si se usó hace menos de 5 minutos o no hay recuerdos. No medido con Ollama real
- [`fix: una aplicación colgada no desactiva la lectura de controles de las demás`] El descanso de 60 s del lector solo se aplica si el lector se cierra dos veces seguidas, no si un programa tarda | Más precisión en pantalla | Detectado al revisar los cambios de este mismo sprint
- [`fix: la contraseña de sudo se pide siempre en la pantalla del usuario`] Desde un encargo en segundo plano la ventana salía en la pantalla virtual, donde nadie la ve, y el encargo esperaba en vano | sudo funciona también en segundo plano | El comando sigue sin ver la contraseña

## Cierre

**Estado:** compila, arranca y pasa los tests (542; otros 9 de navegador y pantalla pasan aparte, donde hay Chromium, Xvfb, i3 y GTK). Nada se ha tocado en `main`.

### Mejoras, por lo que más se nota

| | Antes | Ahora |
|---|---|---|
| Órdenes cortas entendidas (85 frases, 5 voces sintéticas, modelos reales) | 37 | 57 |
| Frases corrientes resueltas sin modelo (71 probadas) | 47 | 65 |
| OCR de una pantalla 1920x1080 | 4,26 s | 1,70 s |
| Clic en una web que consulta sin parar | 2,96 s | 0,53 s |
| Buscar una aplicación (250 instaladas) | 28 ms | 0,8 ms |
| Memoria con un comando de 600 MB de salida | 2,3 GB | 27 MB |
| Detector de voz con el micro en silencio | 3,4 % de un núcleo | ~0 % |
| Despertares por segundo del panel oculto | 62 | 1 |

Fallos graves corregidos: `jarvis di voz` dejaba a Jarvis sin atender nada; «si quieres» contaba como permiso; «avísame en 1,5 horas» ponía 15; aprender la voz podía dejarle sin obedecer a nadie; un encargo de fondo podía abrir ventanas delante del usuario y pedir la contraseña donde nadie la ve; «ÁÉÍÓÚ» se tecleaba en minúscula.

### Qué revisar

1. **Permisos.** En modo `minimo` ahora pregunta también al sobrescribir con `cp`, `mv`, `tee` o `&>`, y al tocar `~/.config/jarvis`. Un «sí, espera» o «si puedes…» ya no autoriza.
2. **«Cierra X»** cierra ese programa sin preguntar si solo tiene una ventana (como ya hacía «cierra la ventana»).
3. **`config.toml`:** un valor del tipo equivocado se avisa en el registro y se usa el de fábrica, en vez de fallar más tarde.
4. **Web:** ha cambiado cómo se decide que una página está lista (`Navegador._quieta`). Probado con páginas locales, no con webs reales.
5. **Para estrenarlo:** `./instalar.sh` copia la versión nueva. No hay dependencias nuevas; `playerctl` es opcional.

### Sin comprobar

No había micro, altavoces, Claude, Gemini ni Ollama: la voz del usuario, Pocket TTS, el ahorro de latencia en la nube y el precalentado de la memoria están probados solo con dobles.

### Probado y descartado

- Parakeet y Canary a la vez: más lento en 4 núcleos (534 frente a 434 ms). Con 8 o más podría compensar.
- Acelerar la búsqueda en memoria: 9 ms con 20 000 turnos; no hace falta.

### Siguiente sprint

- Grabar 50 órdenes con la voz del usuario y medir el reconocimiento con ellas (falta sobre todo «sigue», «apágate» y «Firefox»).
- Tope del 100 % al subir el volumen poco a poco: hoy puede pasarse.
- Pasar los tests de pantalla y navegador también en GitHub Actions.
- Avisos mensuales y anuales (cumpleaños).
- Copia de seguridad periódica de `memoria.db`.
- `nucleo.py` ya pasa de 1400 líneas: separar la escucha y los turnos del control por socket.
- [`feat: las órdenes directas se cumplen sin confirmar`] «Apaga el ordenador», «cierra Firefox», «elimina ese archivo» o «envía el correo» ya no preguntan; se mira lo que ha dicho el usuario, no lo que escribe el modelo | Menos fricción a petición del usuario | Siguen preguntando los pagos, las contraseñas, sudo, lo irreversible y lo que el modelo decida por su cuenta; lo borrado va a la papelera; al apagar hay 3 s para decir «para»; «cierra X» cierra todas sus ventanas
- [`fix: el botón «Callar» deja de hablar sin parar la tarea ni bloquear lo siguiente`] Era una pausa: lo que Jarvis tuviera que decir después esperaba a «Seguir»; ahora corta la voz de esa respuesta y lo demás sigue | El botón hace lo que dice | Decir «calla» / «sigue» conserva la pausa. El resto de la respuesta se lee en el panel
