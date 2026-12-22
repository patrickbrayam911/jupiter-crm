#!/usr/bin/env python3
"""Gera workflows/landing.json (workflow "Landing"). Uso: python3 infra/gerar-landing.py workflows/landing.json
Edite aqui (código legível) e gere o JSON. Regras: docs/N8N-REGRAS.md."""
import json, sys

PG = {"postgres": {"id": "boole-postgres-cred", "name": "BOOLE Postgres (auditorias)"}}
CRM = {"httpHeaderAuth": {"id": "crm-aragon-token-cred", "name": "CRM ARAGON Token"}}
WH = {"httpHeaderAuth": {"id": "auditoria-webhook-cred", "name": "Auditoria Webhook Token"}}
ORIGENS = "https://sua-landing.pages.dev"
SCRAPER = "http://gmaps-scraper:8080/api/v1/jobs"
CRM_URL = "http://172.30.0.1:8090"
NUNCA_ERRO = {"timeout": 60000, "response": {"response": {"neverError": True}}}

JS_VALIDAR = r"""// Valida o formulário. A página manda JSON como text/plain (evita preflight de CORS).
const h = $json.headers || {};
let b = $json.body;
if (typeof b === 'string') { try { b = JSON.parse(b); } catch (e) { b = {}; } }
if (b && typeof b === 'object' && Object.keys(b).length === 1 && Object.values(b)[0] === '') {
  try { b = JSON.parse(Object.keys(b)[0]); } catch (e) {}
}
b = b || {};
const limpa = (v, max) => String(v || '').replace(/\s+/g, ' ').trim().slice(0, max);
const nome = limpa(b.nome, 120), cidade = limpa(b.cidade, 80), ramo = limpa(b.ramo, 80);
const site = limpa(b.site, 200), instagram = limpa(b.instagram, 120);
// De onde veio o visitante (?origem= no link da página, ex.: post). Só letras, números e hífen.
const origem = String(b.origem || '').toLowerCase().replace(/[^a-z0-9-]/g, '').slice(0, 20);
let fone = String(b.whatsapp || '').replace(/\D/g, '');
if ((fone.length === 12 || fone.length === 13) && fone.startsWith('55')) fone = fone.slice(2);
let erro = '';
if (nome.length < 2) erro = 'Informe o nome do seu negócio.';
else if (cidade.length < 2) erro = 'Informe a cidade.';
else if (fone.length < 10 || fone.length > 11) erro = 'Informe um WhatsApp com DDD.';
else if (b.consentimento !== true) erro = 'Para gerar a análise, marque a autorização.';
else if (!b.turnstile) erro = 'Confirme que você não é um robô.';
const ip = String(h['cf-connecting-ip'] || h['x-forwarded-for'] || '').split(',')[0].trim();
return { json: { valido: !erro, erro, nome, cidade, ramo, site, instagram, origem, whatsapp: fone, turnstile: String(b.turnstile || ''), ip } };"""

SQL_LIMITES = """SELECT c.turnstile_secret, c.limite_dia,
  (SELECT count(*) FROM pedidos_landing
    WHERE criado_em >= (date_trunc('day', now() AT TIME ZONE 'America/Sao_Paulo') AT TIME ZONE 'America/Sao_Paulo'))::int AS total_hoje,
  (SELECT count(*) FROM pedidos_landing
    WHERE whatsapp = $1 AND estado <> 'erro' AND criado_em > now() - interval '24 hours')::int AS do_numero
FROM landing_config c;"""

JS_DECIDIR = r"""const p = $('Validar pedido').first().json;
const lim = $('Conferir limites').first().json;
const ts = $json || {};
let erro = '';
if (ts.success !== true) erro = 'Não conseguimos confirmar que você não é um robô. Recarregue a página e tente de novo.';
else if (Number(lim.do_numero) > 0) erro = 'Já geramos uma análise para este WhatsApp nas últimas 24 horas. Se não recebeu, fale com a gente pelo WhatsApp.';
else if (Number(lim.total_hoje) >= Number(lim.limite_dia)) erro = 'Hoje atingimos o limite de análises gratuitas. Volte amanhã ou fale com a gente pelo WhatsApp.';
const pedido = require('crypto').randomBytes(12).toString('hex');
return { json: { ...p, aceito: !erro, erro, pedido } };"""

SQL_INSERIR = """INSERT INTO pedidos_landing (id, whatsapp, nome, cidade, ip, origem)
VALUES ($1, $2, $3, $4, NULLIF($5, ''), $6)
RETURNING id;"""

JS_LER_MAPS = r"""// Lê o CSV do gmaps-scraper e pega o primeiro resultado.
const p = $('Decidir').first().json;
const csv = String(($json && ($json.data || $json.body)) || '');
function linhas(t) {
  const out = []; let campo = '', linha = [], aspas = false;
  for (let i = 0; i < t.length; i++) {
    const c = t[i];
    if (aspas) {
      if (c === '"' && t[i + 1] === '"') { campo += '"'; i++; }
      else if (c === '"') aspas = false;
      else campo += c;
    } else if (c === '"') aspas = true;
    else if (c === ',') { linha.push(campo); campo = ''; }
    else if (c === '\n') { linha.push(campo); out.push(linha); linha = []; campo = ''; }
    else if (c !== '\r') campo += c;
  }
  if (campo || linha.length) { linha.push(campo); out.push(linha); }
  return out;
}
const t = linhas(csv);
// Só aceita um resultado cujo título tenha ao menos metade das palavras do nome pedido.
const VAZIAS = new Set(['de', 'da', 'do', 'das', 'dos', 'e', 'a', 'o', 'em', 'the', 'ltda', 'me', 'eireli']);
const palavras = s => String(s || '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '')
  .split(/[^a-z0-9]+/).filter(w => w.length > 1 && !VAZIAS.has(w));
const pedidas = palavras(p.nome);
let m = null, melhor = 0;
if (t.length > 1 && t[0].includes('title') && pedidas.length) {
  const cab = t[0];
  for (const r of t.slice(1)) {
    const linha = Object.fromEntries(cab.map((k, i) => [k, r[i] || '']));
    const titulo = new Set(palavras(linha.title));
    const nota = pedidas.filter(w => titulo.has(w)).length / pedidas.length;
    if (nota > melhor) { melhor = nota; m = linha; }
  }
}
const achou = !!(m && m.title && melhor >= 0.5);
// "Não tenho", "nenhum", "-" e parecidos não são nome de negócio: a mensagem não os usa.
const letras = String(p.nome || '').replace(/[^A-Za-zÀ-ÿ]/g, '').length;
const vago = /^(n[aã]o\s+(tenho|sei|possuo|tem)|nenhum[a]?|sem\s+nome|ainda\s+n[aã]o|n\/?a|teste|x+)[.!]*$/i.test(String(p.nome || '').trim());
const nome_ok = achou || (letras >= 3 && !vago);
return { json: {
  maps_encontrado: achou, nome_ok,
  entrada: {
    nome: achou ? m.title : p.nome,
    cidade: p.cidade,
    categoria: p.ramo || (achou ? m.category : ''),
    site: p.site || (achou ? m.website : ''),
    maps: achou ? m.link : '',
    instagram: p.instagram,
    whatsapp: p.whatsapp,
    nota: achou ? Number(m.review_rating || 0) : '',
    avaliacoes: achou ? Number(m.review_count || 0) : '',
  },
} };"""

JS_CONFERIR_AUDITORIA = r"""const r = $json || {};
const ok = r.ok === true && !!r.token;
return { json: { ok, token: r.token || '', link: r.link || '', nota: r.nota, problemas: r.problemas || [],
  erro: ok ? '' : String(r.mensagem || r.erro || (r.error && r.error.message) || 'auditoria falhou').slice(0, 300) } };"""

JS_CONFERIR_LEAD = r"""// POST /api/leads: 201 com id; 409 com lead_id (número já cadastrado) ou erro de bloqueado.
const r = $json || {};
const erro = String(r.erro || r.error || '');
const bloqueado = /bloquead/i.test(erro);
const lead_id = bloqueado ? '' : String(r.id || r.lead_id || '');
return { json: { lead_id, bloqueado, novo: !!r.id, erro_lead: lead_id ? '' : (erro || 'lead não criado').slice(0, 200) } };"""

JS_CONFERIR_RASCUNHO = r"""const r = $json || {};
const c = (r.criados || [])[0];
const erro = c && c.id ? '' : String(((r.erros || [])[0] || {}).erro || r.erro || 'rascunho não criado').slice(0, 200);
return { json: { rascunho_id: c && c.id ? String(c.id) : '', erro_rascunho: erro } };"""

TEXTO_RASCUNHO = ("'Oi, tudo bem? Aqui é o Patrick, da ASTRO. Vi que você pediu ' + ($('Ler resultado do Maps').first().json.nome_ok ? 'a análise do ' + $('Ler resultado do Maps').first().json.entrada.nome : 'uma análise') + "
                  "' pela nossa página. Conseguiu ver o resultado? Fica aqui de novo: ' + $('Conferir auditoria').first().json.link + "
                  "'. Se quiser, te explico em poucos minutos o que eu faria primeiro.'")
MOTIVO_RASCUNHO = ("'Pediu a auditoria pela landing page · ' + $('Conferir auditoria').first().json.link + "
                   "' · Auditoria ' + $('Conferir auditoria').first().json.nota + '/10'")

SQL_ABORDAGEM = """INSERT INTO abordagens (lead_id, auditoria_id, rascunho_id, tipo, estado, motivo, texto)
VALUES ($1, (SELECT id FROM auditorias WHERE token = $2), NULLIF($3, ''), 'primeiro', CASE WHEN $3 = '' THEN 'pulado' ELSE 'rascunho' END, $4, $5)
ON CONFLICT DO NOTHING
RETURNING id;"""

SQL_PRONTO = """UPDATE pedidos_landing
SET estado = 'pronto', auditoria_token = $2, lead_id = NULLIF($3, ''), maps_encontrado = $4::boolean, erro = NULLIF($5, '')
WHERE id = $1
RETURNING id;"""

SQL_ERRO = """UPDATE pedidos_landing SET estado = 'erro', erro = $2 WHERE id = $1 RETURNING id;"""

SQL_STATUS = """SELECT count(*)::int AS achou, max(estado) AS estado, max(auditoria_token) AS token
FROM pedidos_landing WHERE id = $1;"""


def no(nome, tipo, versao, pos, params, **extra):
    n = {"parameters": params, "name": nome, "type": tipo, "typeVersion": versao, "position": pos,
         "id": "lnd-" + "".join(ch for ch in nome.lower() if ch.isalnum())[:30]}
    n.update(extra)
    return n


def se(nome, pos, expr):
    return no(nome, "n8n-nodes-base.if", 2, pos, {
        "conditions": {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose"},
                       "conditions": [{"id": "c1", "leftValue": expr, "rightValue": "",
                                       "operator": {"type": "boolean", "operation": "true", "singleValue": True}}],
                       "combinator": "and"},
        "options": {}})


def code(nome, pos, js):
    return no(nome, "n8n-nodes-base.code", 2, pos, {"jsCode": js})


def sql(nome, pos, query, params=None, **extra):
    opts = {"queryReplacement": params} if params else {}
    return no(nome, "n8n-nodes-base.postgres", 2.5, pos, {"operation": "executeQuery", "query": query, "options": opts},
              credentials=PG, alwaysOutputData=True, **extra)


def responder(nome, pos, corpo):
    return no(nome, "n8n-nodes-base.respondToWebhook", 1.1, pos,
              {"respondWith": "json", "responseBody": corpo,
               "options": {"responseHeaders": {"entries": [{"name": "Cache-Control", "value": "no-store"}]}}})


def http(nome, pos, metodo, url, corpo=None, cred=None, timeout=60000, texto=False):
    opts = {"timeout": timeout, "response": {"response": {"neverError": True}}}
    if texto:
        opts["response"]["response"]["responseFormat"] = "text"
    p = {"method": metodo, "url": url, "options": opts}
    if cred:
        p.update({"authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth"})
    if corpo:
        p.update({"sendBody": True, "specifyBody": "json", "jsonBody": corpo})
    extra = {"credentials": cred} if cred else {}
    return no(nome, "n8n-nodes-base.httpRequest", 4.2, pos, p, onError="continueRegularOutput", **extra)


A = "$('Decidir').first().json"
nodes = [
    # --- pedido (resposta imediata) ---
    no("Webhook POST Landing", "n8n-nodes-base.webhook", 2, [0, 0],
       {"httpMethod": "POST", "path": "landing", "responseMode": "responseNode",
        "options": {"allowedOrigins": ORIGENS}}, webhookId="boole-landing-post"),
    code("Validar pedido", [220, 0], JS_VALIDAR),
    se("Formulário válido?", [440, 0], "={{ $json.valido === true }}"),
    sql("Conferir limites", [660, -100], SQL_LIMITES, "={{ [$json.whatsapp] }}"),
    no("Conferir anti-robô", "n8n-nodes-base.httpRequest", 4.2, [880, -100],
       {"method": "POST", "url": "https://challenges.cloudflare.com/turnstile/v0/siteverify",
        "sendBody": True, "contentType": "form-urlencoded",
        "bodyParameters": {"parameters": [
            {"name": "secret", "value": "={{ $json.turnstile_secret }}"},
            {"name": "response", "value": "={{ $('Validar pedido').first().json.turnstile }}"},
            {"name": "remoteip", "value": "={{ $('Validar pedido').first().json.ip }}"}]},
        "options": NUNCA_ERRO}, onError="continueRegularOutput"),
    code("Decidir", [1100, -100], JS_DECIDIR),
    se("Pedido aceito?", [1320, -100], "={{ $json.aceito === true }}"),
    sql("Gravar pedido", [1540, -200], SQL_INSERIR,
        "={{ [$json.pedido, $json.whatsapp, $json.nome, $json.cidade, $json.ip, $json.origem] }}"),
    responder("Responder aceito", [1760, -200], "={{ JSON.stringify({ ok: true, pedido: " + A + ".pedido }) }}"),
    responder("Responder recusado", [1540, 100],
              "={{ JSON.stringify({ ok: false, erro: $json.erro || 'Não foi possível registrar o pedido.' }) }}"),
    # --- trabalho em segundo plano ---
    http("Criar busca no Maps", [1980, -200], "POST", SCRAPER,
         "={{ JSON.stringify({ name: 'boole-landing-' + " + A + ".pedido, keywords: [" + A + ".nome + ' ' + " + A
         + ".cidade], lang: 'pt', depth: 1, zoom: 15, max_time: 180 }) }}"),
    no("Esperar 10s", "n8n-nodes-base.wait", 1.1, [2200, -200], {"amount": 10}, webhookId="boole-landing-espera"),
    http("Consultar busca", [2420, -200], "GET",
         "={{ '" + SCRAPER + "/' + ($('Criar busca no Maps').first().json.id || 'sem-id') }}"),
    se("Busca terminou?", [2640, -200],
       "={{ ['ok', 'failed'].includes($json.Status) || !$('Criar busca no Maps').first().json.id || $runIndex >= 17 }}"),
    http("Baixar resultado", [2860, -300], "GET",
         "={{ '" + SCRAPER + "/' + ($('Criar busca no Maps').first().json.id || 'sem-id') + '/download' }}", texto=True),
    code("Ler resultado do Maps", [3080, -300], JS_LER_MAPS),
    http("Gerar auditoria", [3300, -300], "POST", "http://127.0.0.1:5678/webhook/auditoria",
         "={{ JSON.stringify($json.entrada) }}", cred=WH, timeout=180000),
    code("Conferir auditoria", [3520, -300], JS_CONFERIR_AUDITORIA),
    se("Auditoria pronta?", [3740, -300], "={{ $json.ok === true }}"),
    sql("Marcar erro", [3960, -100], SQL_ERRO, "={{ [" + A + ".pedido, $json.erro] }}"),
    http("Criar lead no CRM", [3960, -400], "POST", CRM_URL + "/api/leads",
         "={{ JSON.stringify({ nome: $('Ler resultado do Maps').first().json.entrada.nome, whatsapp: " + A
         + ".whatsapp, origem: 'landing', categoria: $('Ler resultado do Maps').first().json.entrada.categoria, cidade: "
         + A + ".cidade, obs: 'Pediu a auditoria pela landing page: ' + $json.link }) }}", cred=CRM),
    code("Conferir lead", [4180, -400], JS_CONFERIR_LEAD),
    se("Tem lead?", [4400, -400], "={{ !!$json.lead_id }}"),
    http("Gravar nota no lead", [4620, -500], "PATCH",
         "={{ '" + CRM_URL + "/api/leads/' + encodeURIComponent($json.lead_id) }}",
         "={{ JSON.stringify({ auditoria: { nota: $('Conferir auditoria').first().json.nota, link: $('Conferir auditoria').first().json.link, gerada_em: new Date().toISOString(), resumo: ($('Conferir auditoria').first().json.problemas || []).map(p => p.titulo).join('; ').slice(0, 500) } }) }}",
         cred=CRM),
    http("Criar rascunho", [4840, -500], "POST", CRM_URL + "/api/rascunhos",
         "={{ JSON.stringify({ itens: [{ lead_id: $('Conferir lead').first().json.lead_id, tipo: 'resposta', texto: "
         + TEXTO_RASCUNHO + ", motivo: (" + MOTIVO_RASCUNHO + ").slice(0, 300) }] }) }}", cred=CRM),
    code("Conferir rascunho", [5060, -500], JS_CONFERIR_RASCUNHO),
    sql("Gravar abordagem", [5280, -500], SQL_ABORDAGEM,
        "={{ [$('Conferir lead').first().json.lead_id, $('Conferir auditoria').first().json.token, $json.rascunho_id, "
        "('Landing · ' + ($json.erro_rascunho || $('Conferir auditoria').first().json.link)).slice(0, 300), " + TEXTO_RASCUNHO + "] }}"),
    sql("Marcar pronto", [5500, -400], SQL_PRONTO,
        "={{ [" + A + ".pedido, $('Conferir auditoria').first().json.token, $('Conferir lead').first().json.lead_id, "
        "String($('Ler resultado do Maps').first().json.maps_encontrado), "
        "[$('Conferir lead').first().json.erro_lead, $('Conferir rascunho').isExecuted ? $('Conferir rascunho').first().json.erro_rascunho : ''].filter(Boolean).join(' | ')] }}",
        executeOnce=True),
    # --- andamento (a página consulta a cada 5 s) ---
    no("Webhook GET Andamento", "n8n-nodes-base.webhook", 2, [0, 600],
       {"httpMethod": "GET", "path": "landing-status", "responseMode": "responseNode",
        "options": {"allowedOrigins": ORIGENS}}, webhookId="boole-landing-status"),
    sql("Ler pedido", [220, 600], SQL_STATUS, "={{ [String($json.query.pedido || '').slice(0, 40)] }}"),
    responder("Responder andamento", [440, 600],
              "={{ JSON.stringify($json.achou ? { estado: $json.estado, link: $json.token ? 'https://seu-servidor.example.ts.net:8443/webhook/auditoria/' + $json.token : '' } : { estado: 'erro' }) }}"),
]


def liga(*destinos):
    return {"main": [[{"node": d, "type": "main", "index": 0} for d in saida] for saida in destinos]}


connections = {
    "Webhook POST Landing": liga(["Validar pedido"]),
    "Validar pedido": liga(["Formulário válido?"]),
    "Formulário válido?": liga(["Conferir limites"], ["Responder recusado"]),
    "Conferir limites": liga(["Conferir anti-robô"]),
    "Conferir anti-robô": liga(["Decidir"]),
    "Decidir": liga(["Pedido aceito?"]),
    "Pedido aceito?": liga(["Gravar pedido"], ["Responder recusado"]),
    "Gravar pedido": liga(["Responder aceito"]),
    "Responder aceito": liga(["Criar busca no Maps"]),
    "Criar busca no Maps": liga(["Esperar 10s"]),
    "Esperar 10s": liga(["Consultar busca"]),
    "Consultar busca": liga(["Busca terminou?"]),
    "Busca terminou?": liga(["Baixar resultado"], ["Esperar 10s"]),
    "Baixar resultado": liga(["Ler resultado do Maps"]),
    "Ler resultado do Maps": liga(["Gerar auditoria"]),
    "Gerar auditoria": liga(["Conferir auditoria"]),
    "Conferir auditoria": liga(["Auditoria pronta?"]),
    "Auditoria pronta?": liga(["Criar lead no CRM"], ["Marcar erro"]),
    "Criar lead no CRM": liga(["Conferir lead"]),
    "Conferir lead": liga(["Tem lead?"]),
    "Tem lead?": liga(["Gravar nota no lead"], ["Marcar pronto"]),
    "Gravar nota no lead": liga(["Criar rascunho"]),
    "Criar rascunho": liga(["Conferir rascunho"]),
    "Conferir rascunho": liga(["Gravar abordagem"]),
    "Gravar abordagem": liga(["Marcar pronto"]),
    "Webhook GET Andamento": liga(["Ler pedido"]),
    "Ler pedido": liga(["Responder andamento"]),
}

wf = {"id": "boole-workflow-landing", "name": "Landing", "active": True,
      "nodes": nodes, "connections": connections, "settings": {"executionOrder": "v1"},
      "pinData": {}, "staticData": None, "tags": [], "meta": None}
json.dump(wf, open(sys.argv[1], "w"), ensure_ascii=False, indent=2)
print("ok", len(nodes), "nós")
