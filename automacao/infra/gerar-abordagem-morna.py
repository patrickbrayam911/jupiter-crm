#!/usr/bin/env python3
"""Gera workflows/abordagem-morna.json (workflow "Abordagem do dia"). Uso: python3 infra/gerar-abordagem-morna.py workflows/abordagem-morna.json
Edite aqui (código legível) e gere o JSON, em vez de editar o JSON à mão."""
import json, sys

PG = {"postgres": {"id": "boole-postgres-cred", "name": "BOOLE Postgres (auditorias)"}}
CRM = {"httpHeaderAuth": {"id": "crm-aragon-token-cred", "name": "CRM ARAGON Token"}}
WH = {"httpHeaderAuth": {"id": "auditoria-webhook-cred", "name": "Auditoria Webhook Token"}}
LOOP = "Processar um lead por vez"

SQL_INICIO = """SELECT
  c.por_dia,
  c.simular,
  (SELECT count(*)::int FROM abordagens
     WHERE tipo = 'primeiro' AND estado IN ('simulado', 'rascunho') AND criada_em::date = CURRENT_DATE) AS hoje,
  COALESCE((SELECT json_agg(DISTINCT lead_id) FROM abordagens
     WHERE tipo = 'primeiro'
       AND (estado IN ('rascunho', 'enviada')
            OR (estado = 'simulado' AND c.simular)
            OR (estado = 'pulado' AND motivo LIKE 'auditoria incompleta%' AND criada_em >= NOW() - INTERVAL '7 days'))), '[]'::json) AS ja_tratados,
  COALESCE((SELECT json_agg(x) FROM (
     SELECT DISTINCT ON (lead_id) id, lead_id, token, nota, problemas, completa
     FROM auditorias
     WHERE lead_id IS NOT NULL AND criada_em >= NOW() - INTERVAL '7 days'
     ORDER BY lead_id, criada_em DESC) x WHERE x.completa), '[]'::json) AS auditorias
FROM abordagem_config c
LIMIT 1;"""

JS_SELECIONAR = r"""// Roda uma vez para todos os candidatos. Saída: um item por lead que ainda pode ser abordado.
const cfg = $('Ler configuração e histórico').first().json;
const porDia = Math.min(15, Math.max(1, Number(cfg.por_dia) || 10));
if (porDia - Number(cfg.hoje || 0) <= 0) return [];
const jaTratados = new Set((cfg.ja_tratados || []).map(String));
const auditorias = {};
for (const a of (cfg.auditorias || [])) auditorias[String(a.lead_id)] = a;
const vistos = new Set();
const saida = [];
for (const item of $('Buscar candidatos no CRM').all()) {
  const l = item.json || {};
  const id = String(l.id || '');
  if (!id || jaTratados.has(id) || vistos.has(id)) continue;
  vistos.add(id);
  saida.push({ json: {
    lead_id: id,
    nome: String(l.nome || ''),
    cidade: String(l.cidade || ''),
    indice: saida.length,
    por_dia: porDia,
    simular: cfg.simular !== false,
    auditoria: auditorias[id] || null,
  } });
}
return saida;"""

JS_MONTAR = r"""// Roda uma vez por lead. Monta o primeiro contato por modelo fixo (briefing 02b), sem IA.
const LINK = 'https://seu-servidor.example.ts.net:8443/webhook/auditoria/';
const lead = $('""" + LOOP + r"""').item.json;

let a = lead.auditoria;
let motivoPulo = '';
if (!a) {
  const r = $json || {};
  if (r.ok && r.coleta && r.coleta.completa === true) {
    a = { token: r.token, nota: r.nota, problemas: r.problemas };
  } else if (r.ok) {
    motivoPulo = 'auditoria incompleta (alguma fonte não verificada)';
  } else {
    motivoPulo = 'falha ao gerar auditoria: ' + String((r.error && (r.error.message || r.error)) || r.message || 'sem resposta').slice(0, 150);
  }
}

const problemas = a ? (typeof a.problemas === 'string' ? JSON.parse(a.problemas) : (a.problemas || [])) : [];
const titulo = String((problemas[0] && problemas[0].titulo) || '').trim();
const fixos = {
  'Sem site próprio': 'não encontrei um site de vocês',
  'Nenhuma avaliação no Google': 'o perfil de vocês ainda não tem avaliações',
  'Sem nota no Google Maps': 'o perfil de vocês ainda não tem avaliações',
  'Só 1 avaliação no Google': 'o perfil de vocês tem só 1 avaliação',
  'Instagram não aparece no seu perfil do Google': 'o Instagram de vocês não aparece no perfil do Google',
  'WhatsApp ou telefone não visível': 'não achei um jeito rápido de chamar vocês pelo site',
  'Site sem cadeado de segurança (HTTPS)': 'o site de vocês aparece como "não seguro" no navegador',
};
let gancho = fixos[titulo] || '';
let m;
if (!gancho && (m = titulo.match(/^Só (\d+) avaliações no Google$/))) gancho = `o perfil de vocês tem só ${m[1]} avaliações`;
if (!gancho && (m = titulo.match(/^Nota (\d+(?:[.,]\d+)?) no Google Maps$/))) gancho = `a nota de vocês no Google está em ${m[1].replace('.', ',')}`;
if (!gancho && /^Site lento no celular \(\d+ de 100\)$/.test(titulo)) gancho = 'o site de vocês demora para abrir no celular';

let nome = String(lead.nome || '').split(/\s[-|]\s|,|\|/)[0].trim();
// Nome todo em maiúsculas parece grito no WhatsApp: passa para "Nome Próprio" (preposições em minúsculas).
if (/[A-ZÀ-Ý]{4}/.test(nome) && nome === nome.toUpperCase()) {
  const menores = new Set(['e', 'de', 'da', 'do', 'das', 'dos', 'em']);
  nome = nome.toLowerCase().split(/\s+/).map((p, i) => (i > 0 && menores.has(p)) ? p : p.charAt(0).toUpperCase() + p.slice(1)).join(' ');
}
// Corta a cauda longa: "X Advocacia e Consultoria Jurídica" vira "X Advocacia".
nome = nome.split(/\s+e\s+(?:consultoria|assessoria)\b/i)[0].trim();
const genericos = new Set(['advocacia', 'clínica', 'clinica', 'barbearia', 'escritório', 'escritorio', 'salão', 'salao']);
const saudacao = nome && !genericos.has(nome.toLowerCase()) ? `${nome}, tudo bem?` : 'Olá, tudo bem?';
const cidade = String(lead.cidade || '').trim();
const modelo = (Number(lead.indice || 0) % 3) + 1;
const modelos = [
  `${saudacao} Aqui é o Patrick, dono da ASTRO, de ${cidade}. Fiz uma análise rápida da presença de vocês no Google e ${gancho}. Montei um resumo com o que eu mudaria primeiro. Posso te mandar? Se não interessar, é só avisar que não mando mais.`,
  `${saudacao} Sou o Patrick, da ASTRO, aqui de ${cidade}. Crio sites e automações com IA para negócios da região. Olhando o perfil de vocês no Google, ${gancho}. Preparei uma análise gratuita com os pontos que mais pesam. Quer que eu envie? Se não fizer sentido, é só falar.`,
  `${saudacao} Aqui é o Patrick, da ASTRO, de ${cidade}. Vi vocês no Google Maps e ${gancho}. Separei uma análise curta, sem custo, com o que dá para melhorar. Posso te mandar por aqui? Se não for o momento, avisa que eu não insisto.`,
];
const texto = modelos[modelo - 1].replace(/\s+/g, ' ').trim();

if (!motivoPulo && !a) motivoPulo = 'sem auditoria';
if (!motivoPulo && !gancho) motivoPulo = `gancho não mapeado: ${titulo || '(sem problemas)'}`;
if (!motivoPulo && !cidade) motivoPulo = 'lead sem cidade';
if (!motivoPulo && (texto.length > 450 || /https?:\/\/|\b\d+\/10\b|[{}]/i.test(texto))) motivoPulo = 'texto reprovado na validação';

const nota = a ? String(Number(a.nota)).replace('.', ',') : '';
const titulos = problemas.map(p => p.titulo).join('; ');
const estado = motivoPulo ? 'pulado' : (lead.simular ? 'simulado' : 'rascunho');
return { json: {
  lead_id: lead.lead_id,
  auditoria_token: a ? String(a.token || '') : '',
  texto: motivoPulo ? '' : texto,
  modelo,
  estado,
  motivo: motivoPulo || `${LINK}${a.token} · Auditoria ${nota}/10 · ${titulos}`.slice(0, 300),
  rascunho_id: '',
} };"""

JS_CONFERIR = r"""// Resposta do POST /api/rascunhos: {criados: [...], erros: [{lead_id, erro}]}.
const m = $('Montar mensagem').item.json;
const r = $json || {};
const criado = (r.criados || [])[0];
if (criado && criado.id) return { json: { ...m, rascunho_id: String(criado.id) } };
const erro = ((r.erros || [])[0] || {}).erro || r.erro || (r.error && r.error.message) || 'resposta inesperada do CRM';
return { json: { ...m, estado: 'pulado', motivo: ('CRM recusou o rascunho: ' + erro).slice(0, 300) } };"""

SQL_GRAVAR = """INSERT INTO abordagens (lead_id, auditoria_id, rascunho_id, tipo, estado, motivo, texto)
VALUES ($1, (SELECT id FROM auditorias WHERE token = NULLIF($2, '')), NULLIF($3, ''), 'primeiro', $4, $5, NULLIF($6, ''))
ON CONFLICT DO NOTHING
RETURNING id;"""


def no(nome, tipo, versao, pos, params, **extra):
    n = {"parameters": params, "name": nome, "type": tipo, "typeVersion": versao, "position": pos,
         "id": "abm-" + "".join(ch for ch in nome.lower() if ch.isalnum())[:30]}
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
    no("Webhook POST Abordagem", "n8n-nodes-base.webhook", 2, [0, 0],
       {"httpMethod": "POST", "path": "abordagem", "authentication": "headerAuth",
        "responseMode": "onReceived", "options": {}},
       webhookId="boole-abordagem-post", credentials=WH),
    no("Execução manual", "n8n-nodes-base.manualTrigger", 1, [0, 200], {}),
    no("Seg-sex 08h", "n8n-nodes-base.scheduleTrigger", 1.2, [0, 400],
       {"rule": {"interval": [{"field": "cronExpression", "expression": "0 8 * * 1-5"}]}}),
    no("Ler configuração e histórico", "n8n-nodes-base.postgres", 2.5, [250, 200],
       {"operation": "executeQuery", "query": SQL_INICIO, "options": {}},
       credentials=PG, executeOnce=True, alwaysOutputData=True),
    no("Buscar candidatos no CRM", "n8n-nodes-base.httpRequest", 4.2, [500, 200],
       {"method": "GET", "url": "http://172.30.0.1:8090/api/candidatos?tipo=primeiro&n=30",
        "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth",
        "options": {"timeout": 60000}},
       credentials=CRM, executeOnce=True),
    no("Selecionar candidatos", "n8n-nodes-base.code", 2, [750, 200], {"jsCode": JS_SELECIONAR}),
    no(LOOP, "n8n-nodes-base.splitInBatches", 3, [1000, 200], {"batchSize": 1, "options": {}}),
    no("Contar abordagens de hoje", "n8n-nodes-base.postgres", 2.5, [1250, 300],
       {"operation": "executeQuery",
        "query": "SELECT count(*)::int AS hoje FROM abordagens WHERE tipo = 'primeiro' AND estado IN ('simulado', 'rascunho') AND criada_em::date = CURRENT_DATE;",
        "options": {}},
       credentials=PG, alwaysOutputData=True),
    se("Ainda há vaga hoje?", [1500, 300], "={{ Number($json.hoje) < Number($('" + LOOP + "').item.json.por_dia) }}"),
    se("Já tem auditoria completa?", [1750, 300], "={{ Boolean($('" + LOOP + "').item.json.auditoria) }}"),
    no("Gerar auditoria", "n8n-nodes-base.httpRequest", 4.2, [2000, 450],
       {"method": "POST", "url": "http://127.0.0.1:5678/webhook/auditoria",
        "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth",
        "sendBody": True, "specifyBody": "json",
        "jsonBody": "={{ JSON.stringify({ lead_id: $('" + LOOP + "').item.json.lead_id }) }}",
        "options": {"timeout": 180000, "response": {"response": {"neverError": True}}}},
       credentials=WH, onError="continueRegularOutput"),
    no("Montar mensagem", "n8n-nodes-base.code", 2, [2250, 300], {"mode": "runOnceForEachItem", "jsCode": JS_MONTAR}),
    se("Criar rascunho no CRM?", [2500, 300], "={{ $json.estado === 'rascunho' }}"),
    no("Criar rascunho", "n8n-nodes-base.httpRequest", 4.2, [2750, 200],
       {"method": "POST", "url": "http://172.30.0.1:8090/api/rascunhos",
        "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth",
        "sendBody": True, "specifyBody": "json",
        "jsonBody": "={{ JSON.stringify({ itens: [{ lead_id: $json.lead_id, tipo: 'primeiro', texto: $json.texto, motivo: $json.motivo }] }) }}",
        "options": {"timeout": 60000, "response": {"response": {"neverError": True}}}},
       credentials=CRM, onError="continueRegularOutput"),
    no("Conferir rascunho", "n8n-nodes-base.code", 2, [3000, 200], {"mode": "runOnceForEachItem", "jsCode": JS_CONFERIR}),
    no("Gravar abordagem", "n8n-nodes-base.postgres", 2.5, [3250, 300],
       {"operation": "executeQuery", "query": SQL_GRAVAR,
        "options": {"queryReplacement": "={{ [$json.lead_id, $json.auditoria_token, $json.rascunho_id, $json.estado, $json.motivo, $json.texto] }}"}},
       credentials=PG, alwaysOutputData=True),
]


def liga(*destinos):
    return {"main": [[{"node": d, "type": "main", "index": 0} for d in saida] for saida in destinos]}


connections = {
    "Webhook POST Abordagem": liga(["Ler configuração e histórico"]),
    "Execução manual": liga(["Ler configuração e histórico"]),
    "Seg-sex 08h": liga(["Ler configuração e histórico"]),
    "Ler configuração e histórico": liga(["Buscar candidatos no CRM"]),
    "Buscar candidatos no CRM": liga(["Selecionar candidatos"]),
    "Selecionar candidatos": liga([LOOP]),
    LOOP: liga([], ["Contar abordagens de hoje"]),            # saída 0 = done, 1 = loop
    "Contar abordagens de hoje": liga(["Ainda há vaga hoje?"]),
    "Ainda há vaga hoje?": liga(["Já tem auditoria completa?"], []),   # sem vaga: encerra
    "Já tem auditoria completa?": liga(["Montar mensagem"], ["Gerar auditoria"]),
    "Gerar auditoria": liga(["Montar mensagem"]),
    "Montar mensagem": liga(["Criar rascunho no CRM?"]),
    "Criar rascunho no CRM?": liga(["Criar rascunho"], ["Gravar abordagem"]),
    "Criar rascunho": liga(["Conferir rascunho"]),
    "Conferir rascunho": liga(["Gravar abordagem"]),
    "Gravar abordagem": liga([LOOP]),
}

wf = {"id": "boole-workflow-abordagem-morna", "name": "Abordagem do dia", "active": True,
      "nodes": nodes, "connections": connections, "settings": {"executionOrder": "v1"},
      "pinData": {}, "staticData": None, "tags": [], "meta": None}
json.dump(wf, open(sys.argv[1], "w"), ensure_ascii=False, indent=2)
print("ok", len(nodes), "nós")
