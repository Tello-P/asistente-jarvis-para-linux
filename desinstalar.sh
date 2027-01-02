#!/usr/bin/env bash
# Quita Jarvis. La memoria solo se borra si lo confirmas.
set -uo pipefail
systemctl --user disable --now jarvis 2>/dev/null
rm -f "$HOME/.config/systemd/user/jarvis.service" "$HOME/.local/bin/jarvis"
systemctl --user daemon-reload
for c in "$HOME/.config/i3/config" "$HOME/.i3/config"; do [ -f "$c" ] && sed -i '\#^include .*jarvis/i3.conf$#d' "$c"; done
D="$HOME/.local/share/jarvis"
rm -rf "$D/app" "$D/venv" "$D/voces" "$D/whisper" "$D/oww" "$D/parakeet" "$D/canary" "$D/quien"
read -rp "¿Borro también la memoria y la configuración? [s/N] " r
[[ "$r" =~ ^[sS] ]] && rm -rf "$D" "$HOME/.config/jarvis"
echo "Hecho. Modelos de Ollama: ollama rm qwen3:4b-instruct embeddinggemma"
