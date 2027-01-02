# Registro del sprint autónomo

Rama `claude/focused-carson-whb6h3`. Cada línea: `[Commit] Qué se hizo | Impacto | Notas`.

- [`fix: entiende bien las duraciones y el volumen dichos de viva voz`] «1,5 horas» ponía 15 horas y «una hora y veinte minutos», 1 hora; ahora se leen enteras, con números en palabras | Temporizadores y volumen fiables y al instante, sin modelo | También «al máximo», «un poco», «activa el sonido», «es la una»
- [`fix: una orden escrita no mata el hilo de órdenes y un «si quieres» no autoriza`] «jarvis di voz» dejaba a Jarvis sin atender nada hasta reiniciarlo; «si quieres» o «dale al botón» contaban como permiso; «Yarvis, para» no paraba | Jarvis ya no se queda sordo y las confirmaciones exigen un sí claro | Un «sí, espera» no autoriza: la pregunta caduca como un no
- [`fix: «minimo» pregunta también al sobrescribir con cp, mv, tee o &> y al tocar sus propias claves`] En modo «minimo» se podía pisar un archivo con cp/mv/tee/&>, leer clave-voz o editar la configuración de permisos tras un cd, sin preguntar | Menos riesgo de perder datos o de que un modelo se dé permisos | Sigue los «cd» del comando; cp -n, --backup y destinos nuevos no preguntan
