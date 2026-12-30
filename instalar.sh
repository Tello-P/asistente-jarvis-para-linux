#!/usr/bin/env bash
# Instala Jarvis para tu usuario en Arch/EndeavourOS. Se puede repetir.
set -euo pipefail
[ "$EUID" -ne 0 ] || { echo "Ejecútalo con tu usuario, sin sudo."; exit 1; }
ORIGEN="$(cd "$(dirname "$0")" && pwd)"
DATOS="$HOME/.local/share/jarvis"; APP="$DATOS/app"; CONF="$HOME/.config/jarvis"
paso() { printf '\n\033[1;36m== %s\033[0m\n' "$*"; }

paso "Paquetes del sistema"
sudo pacman -S --needed ollama uv xdotool tesseract tesseract-data-spa tesseract-data-eng \
  python-gobject python-cairo gtk3 at-spi2-core libpulse zenity xdg-utils \
  xorg-server-xvfb xorg-xauth dbus chromium ffmpeg \
  || { echo "Si pacman dice que falta un archivo, actualiza antes: sudo pacman -Syu"; exit 1; }

paso "Programa"
mkdir -p "$DATOS" "$CONF" "$HOME/.local/bin" "$HOME/.config/systemd/user"
chmod 700 "$DATOS"
rm -rf "$APP"; mkdir "$APP"; cp -r "$ORIGEN/jarvis" "$APP/"
[ -f "$CONF/config.toml" ] || cp "$ORIGEN/config.ejemplo.toml" "$CONF/config.toml"
[ -x "$DATOS/venv/bin/python" ] || uv venv --python 3.12 --python-preference only-managed "$DATOS/venv"
uv pip install --python "$DATOS/venv/bin/python" --torch-backend cpu -r "$ORIGEN/requisitos.txt"
# openWakeWord exige tflite, que no existe para Python 3.12; aquí se usa con ONNX.
uv pip install --python "$DATOS/venv/bin/python" --no-deps openwakeword==0.6.0
cat > "$HOME/.local/bin/jarvis" <<EOF
#!/bin/sh
export PYTHONPATH="$APP"
exec "$DATOS/venv/bin/python" -m jarvis "\$@"
EOF
chmod +x "$HOME/.local/bin/jarvis"

paso "Modelos de voz (~3,2 GB)"
PYTHONPATH="$APP" "$DATOS/venv/bin/python" -m jarvis.descargar

paso "Modelo local (~3 GB)"
sudo systemctl enable --now ollama
for _ in $(seq 30); do ollama list >/dev/null 2>&1 && break; sleep 1; done
ollama pull embeddinggemma
ollama pull qwen3:4b-instruct

paso "Servicio de usuario"
cat > "$HOME/.config/systemd/user/jarvis.service" <<EOF
[Unit]
Description=Jarvis
StartLimitIntervalSec=120
StartLimitBurst=5

[Service]
ExecStart=$HOME/.local/bin/jarvis demonio
Environment=PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin
Environment=PYTHONUNBUFFERED=1
Restart=on-failure
RestartSec=5
# Las aplicaciones que abra Jarvis siguen vivas si se reinicia.
KillMode=process
EOF
systemctl --user daemon-reload

paso "i3"
I3="$HOME/.config/i3/config"; [ -f "$I3" ] || I3="$HOME/.i3/config"
MOD="$(sed -nE 's/^[[:space:]]*set[[:space:]]+\$mod[[:space:]]+([^[:space:]]+).*/\1/p' "$I3" 2>/dev/null | head -1)"; MOD="${MOD:-Mod4}"
J="$HOME/.local/bin/jarvis"; ENTORNO="systemctl --user import-environment DISPLAY XAUTHORITY I3SOCK DBUS_SESSION_BUS_ADDRESS"
cat > "$CONF/i3.conf" <<EOF
# Navegador de Jarvis, si eliges donde = "escritorio": al 9 y sin quitarte el foco.
assign [class="JarvisFondo"] 9
no_focus [class="JarvisFondo"]
# Para que arranque con i3, quita la # de la línea siguiente:
#exec --no-startup-id $ENTORNO && systemctl --user restart jarvis
bindsym $MOD+F6 exec --no-startup-id $J silencio
bindsym $MOD+F7 exec --no-startup-id "systemctl --user is-active -q jarvis && $J cierra || { $ENTORNO; systemctl --user start jarvis; }"
bindsym $MOD+F8 exec --no-startup-id $J interrumpir
bindsym $MOD+F9 exec --no-startup-id $J no
bindsym $MOD+F10 exec --no-startup-id $J si
bindsym $MOD+F11 exec --no-startup-id $J escucha
bindsym $MOD+F12 exec --no-startup-id $J para
EOF
if [ -f "$I3" ] && ! grep -qF "jarvis/i3.conf" "$I3"; then
  read -rp "¿Añado una línea a $I3 para los atajos $MOD+F6..F12? [s/N] " r
  if [[ "$r" =~ ^[sS] ]]; then
    cp "$I3" "$I3.antes-de-jarvis"
    printf '\ninclude %s\n' "$CONF/i3.conf" >> "$I3"
    if i3 -C -c "$I3"; then i3-msg reload >/dev/null || true
    else cp "$I3.antes-de-jarvis" "$I3"; echo "Choca con tus atajos: he restaurado tu config. Edita $CONF/i3.conf y añade: include $CONF/i3.conf"; fi
  else echo "Para hacerlo tú: include $CONF/i3.conf"; fi
fi

[ -f "$I3" ] && grep -qF "jarvis/i3.conf" "$I3" && { i3-msg reload >/dev/null 2>&1 || true; }

paso "Gemini (opcional, gratis)"
if [ ! -s "$CONF/clave-nube" ]; then
  echo "Crea una clave en https://aistudio.google.com/apikey"
  echo "Con ella, tus órdenes y lo que Jarvis lea en pantalla se envían a Google. Intro = seguir solo en local."
  "$HOME/.local/bin/jarvis" clave || true
fi

paso "Comprobación"
"$HOME/.local/bin/jarvis" doctor || true
systemctl --user import-environment DISPLAY XAUTHORITY I3SOCK 2>/dev/null || true
systemctl --user restart jarvis
echo; echo "Listo. Di «hey Jarvis»."
command -v claude >/dev/null || [ -x "$HOME/.local/bin/claude" ] || echo "Para usar Claude: curl -fsSL https://claude.ai/install.sh | bash   y después: claude"
