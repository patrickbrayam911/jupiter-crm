#!/usr/bin/env python3
"""Gera workflows/agente-whatsapp.json (workflow "Agente WhatsApp", passo 4b).
Uso: python3 infra/gerar-agente-whatsapp.py workflows/agente-whatsapp.json

O agente é o mesmo do simulador (4a): as regras e os prompts vêm de infra/gerar-qualificador.py.
Aqui só muda de onde vem a conversa (CRM) e para onde vai a resposta (rascunho no CRM).
- A cada 2 min: GET /api/respostas e pega UM lead (o mais antigo) que já recebeu o link da auditoria
  (abordagem-link) ou a mensagem da landing, sem rascunho pendente e com mensagem ainda não tratada.
- Lê a conversa (GET /api/leads/<id>/conversa), roda o agente e cria o rascunho "resposta"
  (expira_em quando oferece horários). Depois grava a qualificação (PATCH) e, se o lead pediu para parar,
  manda pediu_parar (sem rascunho de despedida).
- Só age com qualificacao_config.agente_ligado = true.
- Webhook de teste (POST /webhook/agente-whatsapp-teste, com o token dos webhooks): SÓ SIMULA.
  Lê a conversa real do lead_id, mostra a resposta que seria criada e não escreve nada no CRM nem no banco.
Regras do n8n: docs/N8N-REGRAS.md."""
import importlib.util, json, os, sys

_spec = importlib.util.spec_from_file_location("qlf", os.path.join(os.path.dirname(__file__), "gerar-qualificador.py"))
Q = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(Q)

PG = Q.PG
CRM = {"httpHeaderAuth": {"id": "crm-aragon-token-cred", "name": "CRM ARAGON Token"}}
WH = {"httpHeaderAuth": {"id": "auditoria-webhook-cred", "name": "Auditoria Webhook Token"}}
CRM_URL = "http://172.30.0.1:8090"

# No CRM, a 9ª mensagem do agente é recusada: com 7 enviadas, a 8ª já é a de encerramento (fim: true).
JS_PREPARAR = Q.JS_PREPARAR.replace("const MAX_AGENTE = 8;", "const MAX_AGENTE = 7;").replace("__CTX__", "$('Ler pedido').first().json")
JS_DECIDIR = Q.JS_DECIDIR.replace("const MAX_AGENTE = 8;", "const MAX_AGENTE = 7;")
assert "MAX_AGENTE = 7" in JS_DECIDIR

JS_GATILHO = r"""// Agendamento ou webhook de teste. O teste só simula.
const teste = 'headers' in $json;
let b = teste ? $json.body : {};
if (typeof b === 'string') { try { b = JSON.parse(b); } catch (e) { b = {}; } }
b = b || {};
return { json: {
  simular: teste,
  lead_id: teste ? String(b.lead_id || '').replace(/[^\w.-]/g, '').slice(0, 80) : '',
  texto_teste: teste ? String(b.texto || '').replace(/\s+/g, ' ').trim().slice(0, 600) : '',
  desde: Math.floor(Date.now() / 1000) - 7 * 86400,
} };"""

SQL_ESTADO = """SELECT c.agente_ligado, c.disponibilidade, c.faixa_minima, c.prazo_max_dias, c.servicos,
  (SELECT coalesce(jsonb_object_agg(lead_id, ultimo_t), '{}') FROM conversas_agente) AS vistos,
  (SELECT coalesce(jsonb_agg(DISTINCT x.lead_id), '[]') FROM (
     SELECT lead_id FROM abordagens WHERE tipo = 'link' AND estado IN ('rascunho', 'enviada')
     UNION SELECT lead_id FROM pedidos_landing WHERE lead_id IS NOT NULL) x) AS liberados
FROM qualificacao_config c;"""

JS_ESCOLHER = r"""// Um lead por execução: o mais antigo que pode ser respondido agora.
const g = $('Ler gatilho').first().json, st = $json;
const r0 = $('Buscar respostas').first().json;
const nada = resumo => ({ json: { seguir: false, resumo } });
let lista = null;
try { lista = JSON.parse(r0.data); } catch (e) { lista = null; }
if (g.simular) {
  if (!g.lead_id) return nada('Informe lead_id no corpo.');
  const r = (lista || []).find(x => x.lead_id === g.lead_id);
  return { json: { seguir: true, simular: true, lead_id: g.lead_id, t: r ? Number(r.t) : 0 } };
}
if (st.agente_ligado !== true) return nada('Agente desligado (qualificacao_config.agente_ligado = false).');
if (!Array.isArray(lista)) return nada('CRM não respondeu a /api/respostas: ' + String(r0.data || (r0.error && r0.error.message) || '').slice(0, 200));
const vistos = st.vistos || {}, liberados = new Set(st.liberados || []);
const r = lista.find(x => !x.rascunho_pendente && liberados.has(x.lead_id) && Number(x.t) > Number(vistos[x.lead_id] || 0));
if (!r) return nada(`Nada a responder (${lista.length} lead(s) na fila do CRM).`);
return { json: { seguir: true, simular: false, lead_id: r.lead_id, t: Number(r.t) } };"""

SQL_CONTEXTO = """SELECT
  (SELECT to_jsonb(ca) FROM conversas_agente ca WHERE ca.lead_id = $1) AS estado,
  (SELECT jsonb_build_object('token', a.token, 'nome', a.entrada->>'nome', 'categoria', a.entrada->>'categoria',
          'cidade', a.entrada->>'cidade', 'nota', a.nota, 'problemas', a.problemas,
          'tem_site', a.coleta->'site'->'tem_site')
     FROM auditorias a
    WHERE a.token = coalesce(
      (SELECT au.token FROM abordagens ab JOIN auditorias au ON au.id = ab.auditoria_id
        WHERE ab.lead_id = $1 AND ab.tipo = 'link' ORDER BY ab.id DESC LIMIT 1),
      (SELECT auditoria_token FROM pedidos_landing WHERE lead_id = $1 AND auditoria_token IS NOT NULL ORDER BY criado_em DESC LIMIT 1),
      (SELECT token FROM auditorias WHERE lead_id = $1 ORDER BY id DESC LIMIT 1))) AS auditoria,
  (SELECT coalesce(jsonb_agg(r.inicio), '[]') FROM reunioes r WHERE r.estado = 'confirmada' AND r.inicio > now()) AS ocupados,
  (SELECT google_agenda_id FROM qualificacao_config) AS google_agenda_id;"""

JS_LER_PEDIDO = r"""// Monta o mesmo pedido do simulador a partir da conversa do CRM.
const e = $('Escolher lead').first().json, st = $('Carregar estado').first().json, ctx = $json;
const falha = erro => ({ json: { autorizado: true, acao: '', erro_4b: erro } });
let cv = null;
try { cv = JSON.parse($('Ler conversa').first().json.data); } catch (err) { cv = null; }
if (!cv || !Array.isArray(cv.mensagens)) return falha('CRM não devolveu a conversa: ' + String($('Ler conversa').first().json.data || '').slice(0, 200));
if (!e.simular && cv.conversa_com !== 'boole') return falha('A conversa está com o Patrick.');
// Só a conversa do agente: a partir da 1ª mensagem que ele conta (o CRM diz quantas são). O que vem antes
// (conversa pessoal, testes antigos, um "pare" de outra época) não vai para a IA.
const todas = cv.mensagens;
// O CRM já entrega só a parte do agente (API-BOOLE, GET conversa). Reforço: se aparecer mensagem do Patrick
// no meio, começa depois dela; a do início (ele passou a conversa pelo botão) fica como contexto e não conta.
let ini = todas.length;
while (ini > 1 && todas[ini - 1].autor !== 'patrick') ini--;
if (ini === 1) ini = 0;
ini = Math.max(ini, todas.length - 20);
const ms = todas.slice(ini).map(m => ({ de: m.autor === 'lead' ? 'lead' : 'agente', antes: m.autor === 'patrick' || undefined, texto: (String(m.texto || '').trim() || '[mídia]').slice(0, 1000), t: Number(m.t) * 1000 }));
// Mensagens do lead depois da última nossa = o texto novo; o resto é o histórico.
let k = ms.length;
while (k > 0 && ms[k - 1].de === 'lead') k--;
let historico = ms.slice(0, k), novas = ms.slice(k);
const g = $('Ler gatilho').first().json;
if (g.texto_teste) { historico = ms; novas = [{ de: 'lead', texto: g.texto_teste }]; }
if (!novas.length) return falha('Sem mensagem nova do lead.');
// O histórico já começa quando a conversa passou para o BOOLE: todas as mensagens nossas nele contam
// para o limite (não depende do contador do CRM).
const est = ctx.estado || {};
const a = ctx.auditoria || { nome: cv.nome || '', problemas: [] };
return { json: {
  autorizado: true, acao: 'mensagem', texto: novas.map(m => m.texto).join(' ').slice(0, 1200),
  conversa: { id: e.lead_id, cenario: 'crm', auditoria_token: a.token || est.auditoria_token || '',
    mensagens: historico, dados: est.dados || { tem_site: a.tem_site === true ? true : a.tem_site === false ? false : null, ramo: a.categoria || null },
    classificacao: est.classificacao || 'coletando', motivo: est.motivo || '',
    fim: false,  // se a conversa voltou para o agente, ele continua de onde parou
    chamadas_ia: est.chamadas_ia || 0 },
  auditoria: a, servicos: st.servicos, disponibilidade: st.disponibilidade, faixa_minima: st.faixa_minima,
  prazo_max_dias: st.prazo_max_dias, ocupados: ctx.ocupados || [], nome_crm: cv.nome || '',
} };"""

JS_ACOES = r"""// O que mandar ao CRM: rascunho primeiro, depois a qualificação (ou o pedido de parar).
const f = $('Finalizar').first().json, e = $('Escolher lead').first().json, antes = $('Ler pedido').first().json.conversa;
const c = f.conversa, texto = (f.novas || [])[0] || '';
const parar = c.dados.pediu_parar === true;
let rascunho = null, patch = null;
if (parar) {
  patch = { pediu_parar: true, qualificacao: { classe: 'frio', motivo: 'Pediu para parar.', reuniao_em: null, retorno_em: null, fim: true } };
} else {
  const item = { lead_id: e.lead_id, tipo: 'resposta', texto,
    motivo: ('Agente: ' + c.classificacao + (c.motivo ? ' (' + c.motivo + ')' : '') + (c.fim ? '. Última mensagem do agente.' : '')).slice(0, 300) };
  // Ofereceu horários agora: o rascunho vence 1 h antes do primeiro horário (no máximo em 7 dias).
  const of = c.dados.horarios_oferecidos || [];
  if (!c.fim && of.length && of.map(h => h.iso).join() !== (antes.dados.horarios_oferecidos || []).map(h => h.iso).join()) {
    const lim = Math.min(Math.min(...of.map(h => Date.parse(h.iso))) - 3600e3, Date.now() + 7 * 86400e3 - 600e3);
    if (lim > Date.now() + 1800e3) item.expira_em = new Date(lim).toISOString();
  }
  rascunho = { itens: [item] };
  const q = c.classificacao === 'coletando' ? null : { classe: c.classificacao, motivo: (c.motivo || '').slice(0, 300),
    reuniao_em: f.reuniao ? f.reuniao.iso : null, retorno_em: null, fim: !!c.fim };
  if (q && (q.fim || q.reuniao_em || q.classe !== antes.classificacao || q.motivo !== antes.motivo)) patch = { qualificacao: q };
  else if (!q && c.fim) patch = { qualificacao: { classe: 'morno', motivo: (c.motivo || 'conversa encerrada pelo agente').slice(0, 300), reuniao_em: null, retorno_em: null, fim: true } };
}
return { json: { lead_id: e.lead_id, simular: e.simular, t: e.t, texto: parar ? '' : texto, rascunho, patch } };"""

JS_CONFERIR = r"""// Junta o que o CRM respondeu e decide o que gravar.
const m = $('Montar ações').first().json, f = $('Finalizar').first().json, c = f.conversa;
const ler = nome => {
  if (!$(nome).isExecuted) return null;
  const x = $(nome).first().json;
  let corpo = x.body !== undefined ? x.body : x.data;
  try { corpo = typeof corpo === 'string' ? JSON.parse(corpo) : corpo; } catch (err) {}
  return { status: x.statusCode || 0, corpo, erro: x.error ? String(x.error.message || x.error) : '' };
};
const r = ler('Criar rascunho'), p = ler('Atualizar lead');
const erros = [];
let rascunho_id = '';
if (r) {
  const criado = ((r.corpo && r.corpo.criados) || [])[0];
  if (criado && criado.id) rascunho_id = String(criado.id);
  else erros.push('rascunho: ' + (((r.corpo && r.corpo.erros) || [])[0]?.erro || (r.corpo && r.corpo.erro) || r.erro || ('HTTP ' + r.status)));
}
if (p && !(p.status >= 200 && p.status < 300)) erros.push('PATCH: ' + ((p.corpo && p.corpo.erro) || p.erro || ('HTTP ' + p.status)));
// A reunião só entra na agenda se a mensagem de confirmação virou rascunho.
const reuniao = f.reuniao && rascunho_id ? f.reuniao.iso : '';
return { json: { gravar: !m.simular, lead_id: m.lead_id, t: m.t, conversa: c, texto_lead: $('Ler pedido').first().json.texto,
  resposta: m.texto, rascunho_id, patch: m.patch, erro: erros.join('; '), reuniao } };"""

SQL_GRAVAR = """WITH up AS (
  INSERT INTO conversas_agente (lead_id, auditoria_token, dados, classificacao, motivo, fim, chamadas_ia, ultimo_t)
  VALUES ($1, nullif($2, ''), $3::jsonb, $4, $5, $6::boolean, $7::int, $8::bigint)
  ON CONFLICT (lead_id) DO UPDATE SET auditoria_token = EXCLUDED.auditoria_token, dados = EXCLUDED.dados,
    classificacao = EXCLUDED.classificacao, motivo = EXCLUDED.motivo, fim = EXCLUDED.fim,
    chamadas_ia = EXCLUDED.chamadas_ia, ultimo_t = EXCLUDED.ultimo_t, atualizada_em = now()
  RETURNING lead_id),
tu AS (
  INSERT INTO agente_turnos (lead_id, t, texto_lead, resposta, classificacao, rascunho_id, patch, erro)
  VALUES ($1, $8::bigint, $9, nullif($10, ''), $4, nullif($11, ''), nullif($12, '')::jsonb, nullif($13, ''))
  RETURNING id),
re AS (
  INSERT INTO reunioes (lead_id, inicio, fim, estado)
  SELECT $1, nullif($14, '')::timestamptz, nullif($14, '')::timestamptz + interval '30 minutes', 'confirmada'
  WHERE $14 <> ''
  ON CONFLICT DO NOTHING
  RETURNING id)
SELECT (SELECT count(*) FROM up) AS conversa, (SELECT id FROM tu) AS turno, (SELECT count(*) FROM re) AS reuniao,
  (SELECT id FROM re) AS reuniao_id;"""

JS_RESUMO = r"""// Saída final (é o que o webhook de teste devolve).
const ex = n => $(n).isExecuted;
const out = { ok: true };
if (ex('Escolher lead') && $('Escolher lead').first().json.seguir === false) return { json: { ...out, resumo: $('Escolher lead').first().json.resumo } };
const L = ex('Ler pedido') ? $('Ler pedido').first().json : {};
if (ex('Finalizar') && $('Finalizar').first().json.ok !== true) {
  return { json: { ok: false, lead_id: $('Escolher lead').first().json.lead_id, erro: L.erro_4b || $('Finalizar').first().json.erro } };
}
const m = $('Montar ações').first().json, c = $('Finalizar').first().json.conversa;
const k = ex('Conferir') ? $('Conferir').first().json : {};
return { json: { ok: !k.erro, simular: m.simular, lead_id: m.lead_id, lead_escreveu: L.texto, resposta: m.texto,
  classificacao: c.classificacao, motivo: c.motivo, fim: c.fim, rascunho: m.rascunho, patch: m.patch,
  rascunho_id: k.rascunho_id || '', erro: k.erro || '',
  google_ocupados: ex('Preparar turno') ? $('Preparar turno').first().json.google_ocupados : null,
  erro_google: ex('Preparar turno') ? $('Preparar turno').first().json.erro_google || '' : '',
  evento_google: ex('Guardar evento') ? ($('Guardar evento').first().json.google_evento_id || 'falhou: ' + String($('Criar evento').first().json.data || '').slice(0, 200)) : '',
  mensagens_agente_contadas: (L.conversa ? L.conversa.mensagens.filter(x => x.de === 'agente' && !x.antes).length : null) } };"""


def http(nome, pos, metodo, url, corpo=None):
    p = {"method": metodo, "url": url, "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth",
         "options": {"timeout": 60000, "response": {"response": {"fullResponse": True, "neverError": True, "responseFormat": "text", "outputPropertyName": "data"}}}}
    if corpo:
        p.update({"sendBody": True, "specifyBody": "json", "jsonBody": corpo})
    return Q.no(nome, "n8n-nodes-base.httpRequest", 4.2, pos, p, credentials=CRM, onError="continueRegularOutput", alwaysOutputData=True)


def no(*a, **k):
    n = Q.no(*a, **k)
    n["id"] = "agw-" + n["id"][4:]
    return n


def code(nome, pos, js):
    n = Q.code(nome, pos, js)
    n["id"] = "agw-" + n["id"][4:]
    return n


def se(nome, pos, expr):
    n = Q.se(nome, pos, expr)
    n["id"] = "agw-" + n["id"][4:]
    return n


def sql(nome, pos, query, params=None):
    n = Q.sql(nome, pos, query, params)
    n["id"] = "agw-" + n["id"][4:]
    return n


def gemini(*a, **k):
    n = Q.gemini(*a, **k)
    n["id"] = "agw-" + n["id"][4:]
    return n


def fix(n):
    n["id"] = "agw-" + n["id"][4:]
    return n


C = "$('Conferir').first().json"
CV = C + ".conversa"
M = "$('Montar ações').first().json"

nodes = [
    fix(Q.no("A cada 2 min", "n8n-nodes-base.scheduleTrigger", 1.2, [0, 0],
             {"rule": {"interval": [{"field": "cronExpression", "expression": "*/2 * * * *"}]}})),
    fix(Q.no("Webhook teste (só simula)", "n8n-nodes-base.webhook", 2, [0, 200],
             {"httpMethod": "POST", "path": "agente-whatsapp-teste", "authentication": "headerAuth",
              "responseMode": "lastNode", "responseData": "firstEntryJson", "options": {}},
             webhookId="boole-agente-whatsapp-teste", credentials=WH)),
    code("Ler gatilho", [220, 100], JS_GATILHO),
    http("Buscar respostas", [440, 100], "GET", "={{ '" + CRM_URL + "/api/respostas?desde=' + $json.desde }}"),
    sql("Carregar estado", [660, 100], SQL_ESTADO),
    code("Escolher lead", [880, 100], JS_ESCOLHER),
    se("Tem lead?", [1100, 100], "={{ $json.seguir === true }}"),
    http("Ler conversa", [1320, 0], "GET", "={{ '" + CRM_URL + "/api/leads/' + encodeURIComponent($json.lead_id) + '/conversa?n=40' }}"),
    sql("Carregar contexto", [1540, 0], SQL_CONTEXTO, "={{ [$('Escolher lead').first().json.lead_id] }}"),
    code("Ler pedido", [1760, 0], JS_LER_PEDIDO),
    se("Google ligado?", [1870, 150], Q.GOOGLE_LIGADO),
    fix(Q.google("Consultar Google Agenda", [1980, 250], "POST", Q.FREEBUSY_URL, Q.FREEBUSY_CORPO)),
    code("Preparar turno", [1980, 0], JS_PREPARAR),
    se("Precisa da IA?", [2200, 0], "={{ $json.precisa_ia === true }}"),
    gemini("Extrair dados", [2420, -100], "$json.prompt", 0.1),
    se("Extração falhou?", [2530, -250], "={{ !$json.candidates }}"),
    gemini("Extrair dados (reserva)", [2530, -400], "$('Preparar turno').first().json.prompt", 0.1, Q.GEMINI_RESERVA),
    code("Decidir próxima mensagem", [2640, -100], JS_DECIDIR),
    se("Precisa escrever?", [2860, -100], "={{ !!$json.prompt2 }}"),
    gemini("Escrever mensagem", [3080, -200], "$json.prompt2", 0.5),
    se("Escrita falhou?", [3190, -350], "={{ !$json.candidates }}"),
    gemini("Escrever mensagem (reserva)", [3190, -500], "$('Decidir próxima mensagem').first().json.prompt2", 0.5, Q.GEMINI_RESERVA),
    code("Finalizar", [3300, 0], Q.JS_FINALIZAR),
    se("Turno ok?", [3520, 0], "={{ $json.ok === true }}"),
    code("Montar ações", [3740, -100], JS_ACOES),
    se("Criar rascunho?", [3960, -100], "={{ $json.simular === false && !!$json.rascunho }}"),
    http("Criar rascunho", [4180, -200], "POST", CRM_URL + "/api/rascunhos", "={{ JSON.stringify(" + M + ".rascunho) }}"),
    se("Atualizar lead?", [4400, -100], "={{ " + M + ".simular === false && !!" + M + ".patch }}"),
    http("Atualizar lead", [4620, -200], "PATCH", "={{ '" + CRM_URL + "/api/leads/' + encodeURIComponent(" + M + ".lead_id) }}",
         "={{ JSON.stringify(" + M + ".patch) }}"),
    code("Conferir", [4840, -100], JS_CONFERIR),
    se("Gravar?", [5060, -100], "={{ $json.gravar === true }}"),
    sql("Gravar estado", [5280, -200], SQL_GRAVAR,
        "={{ [" + C + ".lead_id, " + CV + ".auditoria_token || '', JSON.stringify(" + CV + ".dados), " + CV + ".classificacao, "
        + CV + ".motivo || '', String(!!" + CV + ".fim), String(" + CV + ".chamadas_ia || 0), String(" + C + ".t || 0), "
        + C + ".texto_lead || '', " + C + ".resposta || '', " + C + ".rascunho_id || '', " + C + ".patch ? JSON.stringify(" + C
        + ".patch) : '', " + C + ".erro || '', " + C + ".reuniao || ''] }}"),
    se("Reunião nova?", [5390, -350], "={{ !!$json.reuniao_id && !!" + Q.GID + " }}"),
    code("Montar evento", [5500, -500], Q.JS_EVENTO.replace("__TITULO__", "''").replace("__LEAD__", "$('Ler pedido').first().json.nome_crm")
         .replace("__CRM__", "'Lead no CRM: ' + $('Escolher lead').first().json.lead_id")),
    fix(Q.google("Criar evento", [5720, -500], "POST", Q.EVENTO_URL, Q.EVENTO_CORPO)),
    sql("Guardar evento", [5940, -500], Q.SQL_EVENTO, Q.EVENTO_ID),
    code("Resumo", [5500, 100], JS_RESUMO),
]


def liga(*destinos):
    return {"main": [[{"node": d, "type": "main", "index": 0} for d in saida] for saida in destinos]}


connections = {
    "A cada 2 min": liga(["Ler gatilho"]),
    "Webhook teste (só simula)": liga(["Ler gatilho"]),
    "Ler gatilho": liga(["Buscar respostas"]),
    "Buscar respostas": liga(["Carregar estado"]),
    "Carregar estado": liga(["Escolher lead"]),
    "Escolher lead": liga(["Tem lead?"]),
    "Tem lead?": liga(["Ler conversa"], ["Resumo"]),
    "Ler conversa": liga(["Carregar contexto"]),
    "Carregar contexto": liga(["Ler pedido"]),
    "Ler pedido": liga(["Google ligado?"]),
    "Google ligado?": liga(["Consultar Google Agenda"], ["Preparar turno"]),
    "Consultar Google Agenda": liga(["Preparar turno"]),
    "Preparar turno": liga(["Precisa da IA?"]),
    "Precisa da IA?": liga(["Extrair dados"], ["Finalizar"]),
    "Extrair dados": liga(["Extração falhou?"]),
    "Extração falhou?": liga(["Extrair dados (reserva)"], ["Decidir próxima mensagem"]),
    "Extrair dados (reserva)": liga(["Decidir próxima mensagem"]),
    "Decidir próxima mensagem": liga(["Precisa escrever?"]),
    "Precisa escrever?": liga(["Escrever mensagem"], ["Finalizar"]),
    "Escrever mensagem": liga(["Escrita falhou?"]),
    "Escrita falhou?": liga(["Escrever mensagem (reserva)"], ["Finalizar"]),
    "Escrever mensagem (reserva)": liga(["Finalizar"]),
    "Finalizar": liga(["Turno ok?"]),
    "Turno ok?": liga(["Montar ações"], ["Resumo"]),
    "Montar ações": liga(["Criar rascunho?"]),
    "Criar rascunho?": liga(["Criar rascunho"], ["Atualizar lead?"]),
    "Criar rascunho": liga(["Atualizar lead?"]),
    "Atualizar lead?": liga(["Atualizar lead"], ["Conferir"]),
    "Atualizar lead": liga(["Conferir"]),
    "Conferir": liga(["Gravar?"]),
    "Gravar?": liga(["Gravar estado"], ["Resumo"]),
    "Gravar estado": liga(["Reunião nova?"]),
    "Reunião nova?": liga(["Montar evento"], ["Resumo"]),
    "Montar evento": liga(["Criar evento"]),
    "Criar evento": liga(["Guardar evento"]),
    "Guardar evento": liga(["Resumo"]),
}

wf = {"id": "boole-workflow-agente-whatsapp", "name": "Agente WhatsApp", "active": True,
      "nodes": nodes, "connections": connections, "settings": {"executionOrder": "v1"},
      "pinData": {}, "staticData": None, "tags": [], "meta": None}
json.dump(wf, open(sys.argv[1], "w"), ensure_ascii=False, indent=2)
print("ok", len(nodes), "nós")
