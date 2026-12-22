#!/usr/bin/env bash
# Testa um workflow do BOOLE no n8n de ponta a ponta, com uma resposta clara.
# Uso:
#   infra/testar-workflow.sh workflows/abordagem-morna.json abordagem          # importa, ativa e dispara POST /webhook/abordagem
#   infra/testar-workflow.sh workflows/auditoria.json auditoria '{"lead_id":"ChIJ..."}'
#   infra/testar-workflow.sh workflows/abordagem-morna.json                     # só confere, importa e ativa (não dispara)
#   METODO=GET infra/testar-workflow.sh workflows/painel.json 'painel?t=...'   # página GET (a query vai no caminho)
# Saída final: itens por nó e "RESULTADO: success" ou "RESULTADO: error" com o nó e a mensagem do erro.
# Atenção: success só quer dizer que nenhum nó deu erro. Confira os itens por nó e o resultado no banco.
# Regras do n8n deste servidor: docs/N8N-REGRAS.md
set -euo pipefail

ARQ="${1:?Uso: infra/testar-workflow.sh <workflow.json> [caminho-do-webhook] [corpo-json]}"
CAMINHO="${2:-}"
CORPO="${3:-{\}}"
METODO="${METODO:-POST}"
ROTA="${CAMINHO%%\?*}"   # caminho sem a query, para conferir o webhook registrado
DIR="$(cd "$(dirname "$0")" && pwd)"
PSQL_N8N=(docker exec boole-postgres psql -U boole -d n8n -tA -c)
URL_BASE="https://seu-servidor.example.ts.net:8443/webhook"

set -a; source "$DIR/.env"; set +a

echo "== 1. Conferindo armadilhas conhecidas em $ARQ"
jq empty "$ARQ" || { echo "ERRO: JSON inválido"; exit 1; }
WID="$(jq -r '.id // empty' "$ARQ")"
[ -n "$WID" ] || { echo "ERRO: o JSON não tem o campo id do workflow"; exit 1; }
falhas=0
if grep -q '\$env\.' "$ARQ"; then
  echo "ERRO: usa \$env (o n8n bloqueia: 'access to env vars denied'). Trechos:"; grep -o '\$env\.[A-Za-z_]*' "$ARQ" | sort | uniq -c; falhas=1
fi
if jq -e '[.nodes[] | select(.type=="n8n-nodes-base.cron")] | length > 0' "$ARQ" >/dev/null; then
  echo "ERRO: nó n8n-nodes-base.cron não existe no n8n 3.6.5. Use n8n-nodes-base.scheduleTrigger."; falhas=1
fi
sem_id="$(jq -r '.nodes[] | select(.type=="n8n-nodes-base.webhook" and ((.webhookId // "") == "")) | .name' "$ARQ")"
if [ -n "$sem_id" ]; then
  echo "ERRO: nó Webhook sem webhookId (o caminho fica errado e dá 404): $sem_id"; falhas=1
fi
creds_ok="$("${PSQL_N8N[@]}" "select id from credentials_entity")"
for c in $(jq -r '.nodes[] | .credentials // {} | to_entries[] | .value.id' "$ARQ" | sort -u); do
  grep -qx "$c" <<<"$creds_ok" || { echo "ERRO: credencial com id '$c' não existe no n8n. Existentes:"; echo "$creds_ok" | sed 's/^/  /'; falhas=1; }
done
[ "$falhas" = 0 ] || { echo "RESULTADO: error (armadilha conhecida; corrija antes de importar)"; exit 1; }
echo "ok"

echo "== 2. Importando, publicando e reiniciando o n8n"
docker cp "$ARQ" boole-n8n:/tmp/testar-workflow.json
docker exec boole-n8n n8n import:workflow --input=/tmp/testar-workflow.json >/dev/null
docker exec boole-n8n n8n publish:workflow --id="$WID" >/dev/null
docker restart boole-n8n >/dev/null
for _ in $(seq 1 60); do
  [ "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:5678/healthz || true)" = 200 ] && break; sleep 2
done
sleep 5
ativo="$("${PSQL_N8N[@]}" "select active from workflow_entity where id='$WID'")"
[ "$ativo" = t ] || { echo "RESULTADO: error (workflow $WID não ficou ativo; veja: docker logs --since 2m boole-n8n)"; exit 1; }
if [ -n "$CAMINHO" ]; then   # o n8n registra os webhooks alguns segundos depois de subir
  for _ in $(seq 1 30); do
    [ -n "$("${PSQL_N8N[@]}" "select 1 from webhook_entity where \"workflowId\"='$WID' and \"webhookPath\"='$ROTA'")" ] && break; sleep 2
  done
fi
echo "ok: $WID ativo. Webhooks registrados:"
"${PSQL_N8N[@]}" "select '  ' || method || ' /webhook/' || \"webhookPath\" from webhook_entity where \"workflowId\"='$WID'"

[ -n "$CAMINHO" ] || { echo "RESULTADO: success (importado e ativo; nada disparado)"; exit 0; }

echo "== 3. Disparando $METODO /webhook/$ROTA"
ultimo="$("${PSQL_N8N[@]}" "select coalesce(max(id),0) from execution_entity")"
if [ "$METODO" = GET ]; then
  resp="$(curl -s -m 60 -w '\nHTTP %{http_code}' "$URL_BASE/$CAMINHO")"
else
  resp="$(curl -s -m 60 -w '\nHTTP %{http_code}' -X POST -H 'Content-Type: application/json' \
    -H "X-Boole-Token: $AUDITORIA_WEBHOOK_TOKEN" -d "$CORPO" "$URL_BASE/$CAMINHO")"
fi
echo "$resp" | tail -c 400; echo
grep -q 'HTTP 2' <<<"$resp" || { echo "RESULTADO: error (o webhook não aceitou a chamada)"; exit 1; }

echo "== 4. Esperando a execução terminar (até 15 min)"
exe=""; status=""
for _ in $(seq 1 180); do
  linha="$("${PSQL_N8N[@]}" "select id || '|' || status from execution_entity where id > $ultimo and \"workflowId\"='$WID' order by id limit 1")"
  if [ -n "$linha" ]; then
    exe="${linha%%|*}"; status="${linha##*|}"
    case "$status" in running|new|waiting) ;; *) break ;; esac
  fi
  sleep 5
done
[ -n "$exe" ] || { echo "RESULTADO: error (nenhuma execução apareceu)"; exit 1; }
echo "execução $exe: $status"

"${PSQL_N8N[@]}" "select data from execution_data where \"executionId\"=$exe" | python3 -c '
import json, sys
a = json.load(sys.stdin)
memo = {}
def r(v):
    if isinstance(v, str) and v.isdigit() and int(v) < len(a):
        i = int(v)
        if i in memo: return memo[i]
        x = a[i]
        if isinstance(x, str): return x
        memo[i] = {} if isinstance(x, dict) else []
        out = {k: r(w) for k, w in x.items()} if isinstance(x, dict) else [r(w) for w in x]
        memo[i] = out
        return out
    if isinstance(v, dict): return {k: r(w) for k, w in v.items()}
    if isinstance(v, list): return [r(w) for w in v]
    return v
d = r("0") if a else {}
res = d.get("resultData", {}) if isinstance(d, dict) else {}
print("Itens que saíram de cada nó (vezes que rodou: itens por saída). Se um nó devolve 0, o fluxo parou ali:")
for no, runs in (res.get("runData") or {}).items():
    tot = []
    for run in runs:
        m = ((run.get("data") or {}).get("main")) or []
        tot.append([len(o or []) for o in m])
    soma = [sum(x[i] for x in tot if i < len(x)) for i in range(max((len(x) for x in tot), default=0))]
    print(f"  {no}: rodou {len(runs)}x, itens por saída {soma}")
err = res.get("error") or {}
if err:
    no = err.get("node")
    no = no.get("name") if isinstance(no, dict) else no
    print("nó com erro:", no or res.get("lastNodeExecuted"))
    print("mensagem:", err.get("message"))
    print("detalhe:", str(err.get("description") or "")[:500])
' || echo "(não consegui ler a execução; abra a execução $exe no editor do n8n)"
echo "RESULTADO: $status (execução $exe)"
[ "$status" = success ]
