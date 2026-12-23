#!/usr/bin/env bash
# Publica a landing no Cloudflare Pages com o número de WhatsApp do .env (LANDING_WHATSAPP).
# O número fica fora do git. Uso: publicar-landing.sh [--so-montar PASTA]
set -euo pipefail
INFRA="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ZAP="${LANDING_WHATSAPP:-$(sed -n 's/^LANDING_WHATSAPP=//p' "$INFRA/.env" 2>/dev/null | tail -1 | sed "s/ *#.*//" | tr -d "\"' ")}"
[[ "$ZAP" =~ ^55[0-9]{10,11}$ ]] || { echo "Defina LANDING_WHATSAPP em $INFRA/.env (55 + DDD + número)." >&2; exit 1; }
if [[ "${1:-}" == "--so-montar" ]]; then SAIDA="${2:?informe a pasta}"; mkdir -p "$SAIDA"
else SAIDA="$(mktemp -d)"; trap 'rm -rf "$SAIDA"' EXIT; fi
cp -R "$INFRA/../landing/." "$SAIDA/"
sed -i "s/{{WHATSAPP}}/$ZAP/g" "$SAIDA/index.html" "$SAIDA/privacidade.html"
if grep -q '{{WHATSAPP}}' "$SAIDA/index.html" "$SAIDA/privacidade.html"; then echo "O número não foi preenchido." >&2; exit 1; fi
[[ "${1:-}" == "--so-montar" ]] && { echo "Landing montada em $SAIDA"; exit 0; }
cd "$INFRA/.."
WRANGLER_HIDE_BANNER=true npx wrangler pages deploy "$SAIDA" --project-name sua-landing --branch main
