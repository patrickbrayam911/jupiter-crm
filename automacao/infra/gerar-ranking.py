#!/usr/bin/env python3
"""Gera workflows/ranking.json (workflow "Ranking de nichos", Passo 5b).
Uso: python3 infra/gerar-ranking.py workflows/ranking.json Regras: docs/N8N-REGRAS.md.

Segunda às 8h (ou POST /webhook/ranking com X-Boole-Token, para teste): lê os leads do CRM (só leitura),
calcula por nicho as taxas das últimas 8 semanas e grava em ranking_nichos. Não muda nada sozinho:
o painel só mostra a sugestão."""
import importlib.util, json, os, sys

_spec = importlib.util.spec_from_file_location("painel", os.path.join(os.path.dirname(__file__), "gerar-painel.py"))
painel = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(painel)
PG, CRM, CRM_URL = painel.PG, painel.CRM, painel.CRM_URL
WH = {"httpHeaderAuth": {"id": "auditoria-webhook-cred", "name": "Auditoria Webhook Token"}}

SQL_CLASSES = "SELECT coalesce(jsonb_object_agg(lead_id, classificacao), '{}') AS classes FROM conversas_agente;"

# Nota = pontos / (abordados + 10) x 100. Pontos: resposta 1, quente ou reunião +2, fechado +2.
# O +10 no divisor puxa para baixo a nota de nicho com pouca amostra, e nicho com menos de 10 abordados
# fica sempre depois dos outros (amostra pequena: 1 lead que fechou não vira o nicho da semana).
JS_CALCULAR = painel.JS_NICHO + r"""
const classes = $('Ler classificações').first().json.classes || {};
let leads = null;
try { leads = JSON.parse($json.data); } catch (e) { leads = null; }
if (!Array.isArray(leads)) throw new Error('O CRM não devolveu a lista de leads: ' + String($json.data || $json.error || '').slice(0, 200));
const desde = Date.now() / 1000 - 56 * 86400;
const por = {};
for (const l of leads) {
  if (!l.ultimo_contato || l.ultimo_contato < desde || nivel(l) < 1) continue;
  const k = nicho(l), n = nivel(l), c = classes[l.id];
  const x = por[k] ||= { nicho: k, abordados: 0, responderam: 0, quentes_reuniao: 0, fechados: 0, horas: [] };
  x.abordados++;
  if (n >= 2 || c) x.responderam++;
  if (n >= 3 || c === 'quente') x.quentes_reuniao++;
  if (n >= 5) x.fechados++;
  if (l.resposta_tratada && l.resposta_tratada > l.ultimo_contato) x.horas.push((l.resposta_tratada - l.ultimo_contato) / 3600);
}
const linhas = Object.values(por).map(x => ({
  nicho: x.nicho, abordados: x.abordados, responderam: x.responderam, quentes_reuniao: x.quentes_reuniao, fechados: x.fechados,
  horas_resposta: x.horas.length ? Math.round(x.horas.reduce((a, b) => a + b, 0) / x.horas.length * 10) / 10 : null,
  nota: Math.round((x.responderam + 2 * x.quentes_reuniao + 2 * x.fechados) / (x.abordados + 10) * 1000) / 10,
})).sort((a, b) => (b.abordados >= 10) - (a.abordados >= 10) || b.nota - a.nota || b.abordados - a.abordados).map((x, i) => ({ ...x, posicao: i + 1 }));
if (!linhas.length) throw new Error('Nenhum lead abordado nas últimas 8 semanas: nada para ranquear.');
return [{ json: { linhas } }];
"""

SQL_GRAVAR = """INSERT INTO ranking_nichos (semana, nicho, posicao, abordados, responderam, quentes_reuniao, fechados, horas_resposta, nota)
SELECT date_trunc('week', now())::date, x.nicho, x.posicao, x.abordados, x.responderam, x.quentes_reuniao, x.fechados, x.horas_resposta, x.nota
FROM jsonb_to_recordset($1::jsonb) AS x(nicho text, posicao int, abordados int, responderam int, quentes_reuniao int,
                                        fechados int, horas_resposta numeric, nota numeric)
ON CONFLICT (semana, nicho) DO UPDATE SET posicao = EXCLUDED.posicao, abordados = EXCLUDED.abordados,
  responderam = EXCLUDED.responderam, quentes_reuniao = EXCLUDED.quentes_reuniao, fechados = EXCLUDED.fechados,
  horas_resposta = EXCLUDED.horas_resposta, nota = EXCLUDED.nota, criado_em = now()
RETURNING nicho, posicao, nota;"""


def no(nome, tipo, versao, pos, params, **extra):
    n = {"parameters": params, "name": nome, "type": tipo, "typeVersion": versao, "position": pos,
         "id": "rnk-" + "".join(ch for ch in nome.lower() if ch.isalnum())[:30]}
    n.update(extra)
    return n


nodes = [
    no("Segunda 08h", "n8n-nodes-base.scheduleTrigger", 1.2, [0, 0],
       {"rule": {"interval": [{"field": "cronExpression", "expression": "0 8 * * 1"}]}}),
    no("Webhook teste", "n8n-nodes-base.webhook", 2, [0, 200],
       {"httpMethod": "POST", "path": "ranking", "authentication": "headerAuth",
        "responseMode": "lastNode", "responseData": "allEntries", "options": {}},
       webhookId="boole-ranking-teste", credentials=WH),
    no("Ler classificações", "n8n-nodes-base.postgres", 2.5, [250, 100],
       {"operation": "executeQuery", "query": SQL_CLASSES, "options": {}},
       credentials=PG, executeOnce=True, alwaysOutputData=True),
    no("Buscar leads no CRM", "n8n-nodes-base.httpRequest", 4.2, [500, 100], {
        "method": "GET", "url": CRM_URL + "/api/leads", "authentication": "genericCredentialType",
        "genericAuthType": "httpHeaderAuth",
        "options": {"timeout": 30000, "response": {"response": {"fullResponse": False, "responseFormat": "text", "outputPropertyName": "data"}}}},
       credentials=CRM),
    no("Calcular ranking", "n8n-nodes-base.code", 2, [750, 100], {"jsCode": JS_CALCULAR}),
    no("Gravar ranking", "n8n-nodes-base.postgres", 2.5, [1000, 100],
       {"operation": "executeQuery", "query": SQL_GRAVAR,
        "options": {"queryReplacement": "={{ [JSON.stringify($json.linhas)] }}"}},
       credentials=PG),
]


def liga(*destinos):
    return {"main": [[{"node": d, "type": "main", "index": 0} for d in saida] for saida in destinos]}


connections = {
    "Segunda 08h": liga(["Ler classificações"]),
    "Webhook teste": liga(["Ler classificações"]),
    "Ler classificações": liga(["Buscar leads no CRM"]),
    "Buscar leads no CRM": liga(["Calcular ranking"]),
    "Calcular ranking": liga(["Gravar ranking"]),
}

if __name__ == "__main__":
    wf = {"id": "boole-workflow-ranking", "name": "Ranking de nichos", "active": True,
          "nodes": nodes, "connections": connections, "settings": {"executionOrder": "v1", "timezone": "America/Sao_Paulo"},
          "pinData": {}, "staticData": None, "tags": [], "meta": None}
    json.dump(wf, open(sys.argv[1], "w"), ensure_ascii=False, indent=2)
    print("ok", len(nodes), "nós")
