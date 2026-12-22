#!/usr/bin/env bash
# Painel JUPITER como serviço do usuário no Linux (systemd --user).
# Sobe o painel junto com a sua sessão e o reinicia se ele cair. Só local: 127.0.0.1:8090.
#
#   scripts/painel-servico.sh instalar    cria, habilita e inicia o serviço
#   scripts/painel-servico.sh status      mostra se está rodando
#   scripts/painel-servico.sh logs        últimas linhas do log (Ctrl+C para sair com -f)
#   scripts/painel-servico.sh reiniciar   reinicia (use depois de atualizar o código)
#   scripts/painel-servico.sh remover     para e remove o serviço
#
# No macOS use o Prospeccao.command. O motor e a Evolution são containers Docker com
# "restart: unless-stopped": eles voltam sozinhos quando o Docker sobe.
set -euo pipefail

NOME="jupiter-painel"
RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIDADE="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/$NOME.service"
PY="$(command -v python3 || true)"

precisa_systemd() {
  if ! command -v systemctl >/dev/null || ! systemctl --user show-environment >/dev/null 2>&1; then
    echo "Este sistema não tem systemd de usuário. Rode o painel à mão: python3 painel/server.py --sem-navegador" >&2
    exit 1
  fi
}

case "${1:-}" in
  instalar)
    precisa_systemd
    [ -n "$PY" ] || { echo "python3 não encontrado." >&2; exit 1; }
    if curl -s -m 2 http://127.0.0.1:8090/api/status >/dev/null 2>&1 && ! systemctl --user is-active --quiet "$NOME"; then
      echo "Já há um painel rodando na porta 8090 fora do serviço. Feche-o (Ctrl+C no terminal dele) e rode de novo." >&2
      exit 1
    fi
    mkdir -p "$(dirname "$UNIDADE")"
    cat > "$UNIDADE" <<EOF
[Unit]
Description=JUPITER - painel CRM de prospecção (http://localhost:8090)
After=network-online.target

[Service]
Type=simple
WorkingDirectory=$RAIZ
ExecStart=$PY $RAIZ/painel/server.py --sem-navegador
Restart=on-failure
RestartSec=5
Environment=PYTHONUNBUFFERED=1
EnvironmentFile=-%h/.config/aragon/boole.env

[Install]
WantedBy=default.target
EOF
    systemctl --user daemon-reload
    systemctl --user enable --now "$NOME"
    echo "Serviço instalado. Painel em http://localhost:8090 (sobe junto com a sua sessão)."
    ;;
  status)
    precisa_systemd
    systemctl --user status "$NOME" --no-pager || true
    ;;
  logs)
    precisa_systemd
    journalctl --user -u "$NOME" -n 50 --no-pager "${@:2}"
    ;;
  reiniciar)
    precisa_systemd
    systemctl --user restart "$NOME"
    echo "Painel reiniciado."
    ;;
  remover)
    precisa_systemd
    systemctl --user disable --now "$NOME" 2>/dev/null || true
    rm -f "$UNIDADE"
    systemctl --user daemon-reload
    echo "Serviço removido. Para rodar à mão: python3 painel/server.py --sem-navegador"
    ;;
  *)
    sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
    exit 1
    ;;
esac
