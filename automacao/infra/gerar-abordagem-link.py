#!/usr/bin/env python3
"""Gera workflows/abordagem-link.json (workflow "Link da auditoria"). Uso: python3 infra/gerar-abordagem-link.py workflows/abordagem-link.json
Edite aqui (código legível) e gere o JSON, em vez de editar o JSON à mão. Regras: docs/N8N-REGRAS.md."""
import json, sys

PG = {"postgres": {"id": "boole-postgres-cred", "name": "BOOLE Postgres (auditorias)"}}
CRM = {"httpHeaderAuth": {"id": "crm-aragon-token-cred", "name": "CRM ARAGON Token"}}
WH = {"httpHeaderAuth": {"id": "auditoria-webhook-cred", "name": "Auditoria Webhook Token"}}
LOOP = "Um lead por vez"

SQL_PENDENTES = """SELECT a.id AS abordagem_id, a.lead_id, a.estado, au.token
FROM abordagens a
JOIN auditorias au ON au.id = a.auditoria_id
WHERE a.tipo = 'primeiro'
  AND a.estado IN ('rascunho', 'enviada')
  AND NOT EXISTS (SELECT 1 FROM abordagens l WHERE l.lead_id = a.lead_id AND l.tipo = 'link')
ORDER BY a.id;"""

JS_FILTRAR = r"""// A consulta sempre devolve pelo menos um item (alwaysOutputData). Sem pendentes, encerra aqui.
return $input.all().filter(i => i.json && i.json.lead_id);"""

JS_DECIDIR = r"""// Roda uma vez por lead. $json é a resposta de GET /api/leads/<id>.
const LINK = 'https://seu-servidor.example.ts.net:8443/webhook/auditoria/';
const p = $('""" + LOOP + r"""').item.json;
const lead = $json || {};
const status = String(lead.status || '');
const marcarEnviada = p.estado === 'rascunho' && status !== '' && status !== 'novo';
const criarLink = status === 'respondeu' && lead.bloqueado !== true;
return { json: {
  abordagem_id: p.abordagem_id,
  lead_id: p.lead_id,
  token: p.token,
  status_crm: status || '(sem resposta do CRM)',
  marcar_enviada: marcarEnviada ? 'sim' : 'nao',
  criar_link: criarLink,
  texto: `Que bom que respondeu! Aqui está a análise que fiz do perfil de vocês no Google: ${LINK}${p.token}. Os pontos que mais pesam estão logo no começo. Se quiser, te explico em poucos minutos como eu resolveria.`,
  motivo: 'Lead respondeu ao primeiro contato. Leia a resposta antes de aprovar: se pediu para parar ou não tem interesse, descarte.',
  rascunho_id: '',
  estado: 'rascunho',
} };"""

JS_CONFERIR = r"""// Resposta do POST /api/rascunhos: {criados: [...], erros: [{lead_id, erro}]}.
const m = $('Decidir').item.json;
const r = $json || {};
const criado = (r.criados || [])[0];
if (criado && criado.id) return { json: { ...m, rascunho_id: String(criado.id) } };
const erro = ((r.erros || [])[0] || {}).erro || r.erro || (r.error && r.error.message) || 'resposta inesperada do CRM';
return { json: { ...m, estado: 'pulado', texto: '', motivo: ('CRM recusou o rascunho do link: ' + erro).slice(0, 300) } };"""

SQL_MARCAR = """UPDATE abordagens SET estado = 'enviada'
WHERE id = $1::bigint AND estado = 'rascunho' AND $2 = 'sim'
RETURNING id;"""

SQL_GRAVAR = """INSERT INTO abordagens (lead_id, auditoria_id, rascunho_id, tipo, estado, motivo, texto)
VALUES ($1, (SELECT id FROM auditorias WHERE token = NULLIF($2, '')), NULLIF($3, ''), 'link', $4, $5, NULLIF($6, ''))
ON CONFLICT DO NOTHING
RETURNING id;"""


def no(nome, tipo, versao, pos, params, **extra):
    n = {"parameters": params, "name": nome, "type": tipo, "typeVersion": versao, "position": pos,
         "id": "abl-" + "".join(ch for ch in nome.lower() if ch.isalnum())[:30]}
    n.update(extra)
    return n


def se(nome, pos, expr):
    return no(nome, "n8n-nodes-base.if", 2, pos, {
        "conditions": {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose"},
                       "conditions": [{"id": "c1", "leftValue": expr, "rightValue": "",
                                       "operator": {"type": "boolean", "operation": "true", "singleValue": True}}],
                       "combinator": "and"},
        "options": {}})


nodes = [
    no("Webhook POST Link", "n8n-nodes-base.webhook", 2, [0, 0],
       {"httpMethod": "POST", "path": "abordagem-link", "authentication": "headerAuth",
        "responseMode": "onReceived", "options": {}},
       webhookId="boole-abordagem-link-post", credentials=WH),
    no("A cada 15 min (seg-sex 8h-19h)", "n8n-nodes-base.scheduleTrigger", 1.2, [0, 200],
       {"rule": {"interval": [{"field": "cronExpression", "expression": "*/15 8-19 * * 1-5"}]}}),
    no("Buscar primeiros contatos sem link", "n8n-nodes-base.postgres", 2.5, [250, 100],
       {"operation": "executeQuery", "query": SQL_PENDENTES, "options": {}},
       credentials=PG, executeOnce=True, alwaysOutputData=True),
    no("Filtrar pendentes", "n8n-nodes-base.code", 2, [500, 100], {"jsCode": JS_FILTRAR}),
    no(LOOP, "n8n-nodes-base.splitInBatches", 3, [750, 100], {"batchSize": 1, "options": {}}),
    no("Consultar lead no CRM", "n8n-nodes-base.httpRequest", 4.2, [1000, 200],
       {"method": "GET",
        "url": "={{ 'http://172.30.0.1:8090/api/leads/' + encodeURIComponent($json.lead_id) }}",
        "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth",
        "options": {"timeout": 60000, "response": {"response": {"neverError": True}}}},
       credentials=CRM, onError="continueRegularOutput"),
    no("Decidir", "n8n-nodes-base.code", 2, [1250, 200], {"mode": "runOnceForEachItem", "jsCode": JS_DECIDIR}),
    no("Marcar primeiro contato como enviado", "n8n-nodes-base.postgres", 2.5, [1500, 200],
       {"operation": "executeQuery", "query": SQL_MARCAR,
        "options": {"queryReplacement": "={{ [$json.abordagem_id, $json.marcar_enviada] }}"}},
       credentials=PG, alwaysOutputData=True),
    se("Lead respondeu?", [1750, 200], "={{ $('Decidir').item.json.criar_link === true }}"),
    no("Criar rascunho com o link", "n8n-nodes-base.httpRequest", 4.2, [2000, 100],
       {"method": "POST", "url": "http://172.30.0.1:8090/api/rascunhos",
        "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth",
        "sendBody": True, "specifyBody": "json",
        "jsonBody": "={{ JSON.stringify({ itens: [{ lead_id: $('Decidir').item.json.lead_id, tipo: 'resposta', texto: $('Decidir').item.json.texto, motivo: $('Decidir').item.json.motivo }] }) }}",
        "options": {"timeout": 60000, "response": {"response": {"neverError": True}}}},
       credentials=CRM, onError="continueRegularOutput"),
    no("Conferir rascunho", "n8n-nodes-base.code", 2, [2250, 100], {"mode": "runOnceForEachItem", "jsCode": JS_CONFERIR}),
    no("Gravar link", "n8n-nodes-base.postgres", 2.5, [2500, 100],
       {"operation": "executeQuery", "query": SQL_GRAVAR,
        "options": {"queryReplacement": "={{ [$json.lead_id, $json.token, $json.rascunho_id, $json.estado, $json.motivo, $json.texto] }}"}},
       credentials=PG, alwaysOutputData=True),
]


def liga(*destinos):
    return {"main": [[{"node": d, "type": "main", "index": 0} for d in saida] for saida in destinos]}


connections = {
    "Webhook POST Link": liga(["Buscar primeiros contatos sem link"]),
    "A cada 15 min (seg-sex 8h-19h)": liga(["Buscar primeiros contatos sem link"]),
    "Buscar primeiros contatos sem link": liga(["Filtrar pendentes"]),
    "Filtrar pendentes": liga([LOOP]),
    LOOP: liga([], ["Consultar lead no CRM"]),          # saída 0 = done, 1 = loop
    "Consultar lead no CRM": liga(["Decidir"]),
    "Decidir": liga(["Marcar primeiro contato como enviado"]),
    "Marcar primeiro contato como enviado": liga(["Lead respondeu?"]),
    "Lead respondeu?": liga(["Criar rascunho com o link"], [LOOP]),
    "Criar rascunho com o link": liga(["Conferir rascunho"]),
    "Conferir rascunho": liga(["Gravar link"]),
    "Gravar link": liga([LOOP]),
}

wf = {"id": "boole-workflow-abordagem-link", "name": "Link da auditoria", "active": True,
      "nodes": nodes, "connections": connections, "settings": {"executionOrder": "v1"},
      "pinData": {}, "staticData": None, "tags": [], "meta": None}
json.dump(wf, open(sys.argv[1], "w"), ensure_ascii=False, indent=2)
print("ok", len(nodes), "nós")
