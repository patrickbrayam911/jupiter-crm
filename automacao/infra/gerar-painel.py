#!/usr/bin/env python3
"""Gera workflows/painel.json (workflow "Painel", Passo 5a).
Uso: python3 infra/gerar-painel.py workflows/painel.json Regras: docs/N8N-REGRAS.md.

GET /webhook/painel?t=<painel_config.token>: página só com números agregados (nada de nome, telefone ou conversa).
Sem token válido: 403, e o CRM nem é consultado."""
import json, sys

PG = {"postgres": {"id": "boole-postgres-cred", "name": "BOOLE Postgres (auditorias)"}}
CRM = {"httpHeaderAuth": {"id": "crm-aragon-token-cred", "name": "CRM ARAGON Token"}}
CRM_URL = "http://172.30.0.1:8090"

# Uma linha: autorização + tudo que vem do BOOLE (ids de lead por etapa; o cruzamento com o CRM é no Code).
SQL_DADOS = """SELECT (c.token <> '' AND c.token = $1) AS autorizado,
  (SELECT coalesce(jsonb_agg(DISTINCT x), '[]') FROM (
     SELECT lead_id AS x FROM auditorias WHERE lead_id IS NOT NULL
     UNION SELECT lead_id FROM pedidos_landing WHERE lead_id IS NOT NULL AND auditoria_token IS NOT NULL) u) AS auditados,
  (SELECT coalesce(jsonb_agg(DISTINCT lead_id), '[]') FROM abordagens WHERE tipo = 'primeiro' AND estado = 'enviada') AS abordados_boole,
  (SELECT coalesce(jsonb_object_agg(lead_id, classificacao), '{}') FROM conversas_agente) AS classes,
  (SELECT coalesce(jsonb_agg(lead_id), '[]') FROM abordagens
    WHERE tipo = 'primeiro' AND estado = 'rascunho' AND criada_em < now() - interval '2 days') AS rascunhos_velhos,
  (SELECT jsonb_build_object(
     'auditorias', (SELECT count(*) FROM auditorias WHERE criada_em > now() - interval '7 days'),
     'abordagens', (SELECT count(*) FROM abordagens WHERE criada_em > now() - interval '7 days'),
     'pedidos_landing', (SELECT count(*) FROM pedidos_landing WHERE criado_em > now() - interval '7 days'),
     'leads_agente', (SELECT count(DISTINCT lead_id) FROM agente_turnos WHERE criado_em > now() - interval '7 days'),
     'turnos_agente', (SELECT count(*) FROM agente_turnos WHERE criado_em > now() - interval '7 days'),
     'reunioes', (SELECT count(*) FROM reunioes WHERE lead_id IS NOT NULL AND criada_em > now() - interval '7 days'))) AS semana,
  (SELECT coalesce(sum(chamadas_ia), 0) FROM conversas_agente)::int AS ia_agente,
  (SELECT coalesce(jsonb_agg(jsonb_build_object('inicio', inicio, 'google', google_evento_id IS NOT NULL) ORDER BY inicio), '[]')
     FROM reunioes WHERE lead_id IS NOT NULL AND estado = 'confirmada' AND inicio > now()) AS proximas,
  (SELECT coalesce(jsonb_agg(to_jsonb(r) - 'criado_em' ORDER BY r.posicao), '[]') FROM ranking_nichos r
     WHERE r.semana = (SELECT max(semana) FROM ranking_nichos)) AS ranking,
  (SELECT coalesce(jsonb_agg(jsonb_build_object('nicho', nicho, 'foco', foco, 'card', card, 'instagram', instagram,
      'linkedin', linkedin, 'numeros_fora', numeros_fora, 'nota_dono', nota_dono, 'semana', semana) ORDER BY criado_em DESC), '[]')
     FROM posts_rascunho WHERE semana = (SELECT max(semana) FROM posts_rascunho)) AS posts,
  (SELECT count(*) FROM pedidos_landing WHERE origem = 'post')::int AS pedidos_post
FROM painel_config c;"""

# Nicho e nível do funil: usados também pelo ranking (infra/gerar-ranking.py).
JS_NICHO = r"""// Nicho: as buscas do scraping viram um nome curto; sem nicho, a categoria do Maps.
const NICHOS = [[/advog|advoc|jur[ií]dic/i, 'Advocacia'], [/est[eé]tica|sa[uú]de e beleza/i, 'Estética'], [/barbear/i, 'Barbearias'],
  [/pilates|fisio/i, 'Pilates e fisioterapia'], [/odonto|dentist/i, 'Odontologia'], [/cl[ií]nica/i, 'Clínicas']];
const nicho = l => {
  const s = (l.nicho || '') + ' ' + (l.categoria || '');
  for (const [re, nome] of NICHOS) if (re.test(s)) return nome;
  return (l.categoria || l.nicho || '').trim() || 'Sem nicho';
};
const ORDEM = ['novo', 'contatado', 'respondeu', 'reuniao', 'proposta', 'fechado'];
const nivel = l => {
  if (l.status === 'descartado') return l.ultimo_contato ? 1 : 0;
  const i = ORDEM.indexOf(l.status); return i < 0 ? 0 : i;
};
"""

JS_MONTAR = r"""const d = $('Ler dados').first().json, r = $json;
let leads = null;
try { leads = JSON.parse(r.data); } catch (e) { leads = null; }
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
if (!Array.isArray(leads)) {
  return { json: { html: HTML.replace('__CORPO__', '<p class="aviso">O CRM não respondeu agora. Tente de novo em alguns minutos.</p>').replace('__QUANDO__', '') } };
}
""" + JS_NICHO + r"""const auditados = new Set(d.auditados || []), abordadosB = new Set(d.abordados_boole || []), classes = d.classes || {};
const ETAPAS = [['auditados', 'Auditados'], ['abordados', 'Abordados'], ['responderam', 'Responderam'], ['quentes', 'Quentes'],
  ['mornos', 'Mornos'], ['frios', 'Frios'], ['reuniao', 'Reunião'], ['proposta', 'Proposta'], ['fechados', 'Fechados']];
const vazio = () => Object.fromEntries(ETAPAS.map(([k]) => [k, 0]).concat([['leads', 0], ['descartados', 0]]));
const somar = (alvo, l) => {
  const n = nivel(l), c = classes[l.id];
  alvo.leads++;
  if (auditados.has(l.id)) alvo.auditados++;
  if (n >= 1 || abordadosB.has(l.id)) alvo.abordados++;
  if (n >= 2) alvo.responderam++;
  if (c === 'quente') alvo.quentes++; else if (c === 'morno') alvo.mornos++; else if (c === 'frio') alvo.frios++;
  if (n >= 3) alvo.reuniao++;
  if (n >= 4) alvo.proposta++;
  if (n >= 5) alvo.fechados++;
  if (l.status === 'descartado') alvo.descartados++;
};
const total = vazio(), porNicho = {}, porOrigem = {};
for (const l of leads) {
  somar(total, l);
  const k = nicho(l); somar(porNicho[k] = porNicho[k] || vazio(), l);
  const o = l.origem === 'landing' ? 'Landing page' : l.origem === 'scraping' ? 'Scraping' : (l.origem || 'Outra');
  somar(porOrigem[o] = porOrigem[o] || vazio(), l);
}
const pct = (a, b) => b ? Math.round(100 * a / b) + '%' : '—';
const num = n => Number(n || 0).toLocaleString('pt-BR');
// Funil geral em barras.
const barras = ETAPAS.filter(([k]) => !['mornos', 'frios'].includes(k)).map(([k, rot]) => {
  const v = total[k], larg = total.leads ? Math.max(2, Math.round(100 * v / total.leads)) : 0;
  return `<div class="barra"><span class="rot">${rot}</span><span class="trilho"><span class="cheio${k === 'fechados' ? ' fim' : ''}" style="width:${larg}%"></span></span><span class="val">${num(v)}</span></div>`;
}).join('');
const linha = (nome, x) => `<tr><th scope="row">${esc(nome)}${x.abordados < 10 ? ' <span class="pouco" title="Menos de 10 abordados: tendência, não certeza">amostra pequena</span>' : ''}</th>`
  + `<td>${num(x.leads)}</td><td>${num(x.auditados)}</td><td>${num(x.abordados)}</td><td>${num(x.responderam)} <small>${pct(x.responderam, x.abordados)}</small></td>`
  + `<td>${num(x.quentes)}/${num(x.mornos)}/${num(x.frios)}</td><td>${num(x.reuniao)}</td><td>${num(x.proposta)}</td><td>${num(x.fechados)}</td></tr>`;
const cab = '<thead><tr><th scope="col"></th><th scope="col">Leads</th><th scope="col">Auditados</th><th scope="col">Abordados</th><th scope="col">Responderam</th>'
  + '<th scope="col" title="quentes/mornos/frios, só conversas com o agente">Q/M/F</th><th scope="col">Reunião</th><th scope="col">Proposta</th><th scope="col">Fechados</th></tr></thead>';
const tabela = obj => '<div class="rolar"><table>' + cab + '<tbody>' + Object.entries(obj)
  .sort((a, b) => b[1].abordados - a[1].abordados || b[1].leads - a[1].leads).map(([n, x]) => linha(n, x)).join('') + '</tbody></table></div>';
const s = d.semana || {};
const cartoes = [['Auditorias', s.auditorias], ['Abordagens', s.abordagens], ['Pedidos na landing', s.pedidos_landing],
  ['Leads com o agente', s.leads_agente], ['Respostas do agente', s.turnos_agente], ['Reuniões marcadas', s.reunioes]]
  .map(([r, v]) => `<div class="cartao"><b>${num(v)}</b><span>${r}</span></div>`).join('');
// Rascunhos do BOOLE parados: só conta se o lead ainda está em Novo no CRM (senão já saiu por outro caminho).
const porId = Object.fromEntries(leads.map(l => [l.id, l]));
const parados = (d.rascunhos_velhos || []).filter(id => porId[id] && porId[id].status === 'novo').length;
const fmt = new Intl.DateTimeFormat('pt-BR', { timeZone: 'America/Sao_Paulo', weekday: 'short', day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
const prox = (d.proximas || []).map(p => `<li>${esc(fmt.format(new Date(p.inicio)))}${p.google ? ' <span title="No Google Agenda">✓ Google Agenda</span>' : ''}</li>`).join('') || '<li class="suave">Nenhuma</li>';
// Ranking da semana (workflow "Ranking de nichos", segunda 8h): só sugestão.
const rk = d.ranking || [], topo = rk.find(x => x.abordados >= 10);
const dia = new Intl.DateTimeFormat('pt-BR', { timeZone: 'UTC', day: '2-digit', month: '2-digit' });
const ranking = !rk.length ? '' : `<section><h2>Ranking de nichos <small class="suave">semana de ${esc(dia.format(new Date(rk[0].semana)))} · últimas 8 semanas</small></h2>`
  + (topo ? `<p class="foco">Foque em <b>${esc(topo.nicho)}</b>: ${pct(topo.responderam, topo.abordados)} responderam, ${num(topo.quentes_reuniao)} ${topo.quentes_reuniao == 1 ? 'quente ou reunião' : 'quentes ou reuniões'}.</p>` : '<p class="suave">Nenhum nicho com 10 abordados ainda.</p>')
  + '<div class="rolar"><table><thead><tr><th scope="col">#</th><th scope="col">Nicho</th><th scope="col">Abordados</th><th scope="col">Responderam</th>'
  + '<th scope="col">Quentes/reunião</th><th scope="col">Fechados</th><th scope="col" title="média aproximada entre o último contato e a resposta">Resposta em</th><th scope="col">Nota</th></tr></thead><tbody>'
  + rk.map(x => `<tr><td>${x.abordados >= 10 ? x.posicao : '–'}</td><th scope="row">${esc(x.nicho)}${x.abordados < 10 ? ' <span class="pouco">amostra pequena</span>' : ''}</th>`
    + `<td>${num(x.abordados)}</td><td>${num(x.responderam)} <small>${pct(x.responderam, x.abordados)}</small></td><td>${num(x.quentes_reuniao)}</td><td>${num(x.fechados)}</td>`
    + `<td>${x.horas_resposta == null ? '—' : Number(x.horas_resposta) < 48 ? Math.round(x.horas_resposta) + ' h' : Math.round(x.horas_resposta / 24) + ' dias'}</td><td>${esc(String(x.nota).replace('.', ','))}</td></tr>`).join('')
  + '</tbody></table></div><p class="suave nota">Só sugestão: o scraping e a abordagem continuam escolhendo como hoje.</p></section>';
// Rascunhos de post (workflow "Posts", segunda 8h30). O dono copia, ajusta e publica à mão.
const FOCO = { geral: 'geral', avaliacoes: 'avaliações', site: 'site', instagram: 'Instagram' };
const posts = (d.posts || []).map(p => `<article class="post"><h3>${esc(p.nicho)} · foco ${esc(FOCO[p.foco] || p.foco)}${p.nota_dono ? ' · sua nota ' + esc(p.nota_dono) : ''}</h3>`
  + ((p.numeros_fora || []).length ? `<p class="alerta">Confira antes de publicar: números que não vieram das auditorias: ${esc(p.numeros_fora.join(', '))}</p>` : '')
  + `<div class="cardpost"><b>${esc(p.card.titulo)}</b>${(p.card.numeros || []).map(n => `<span><strong>${esc(n.valor)}</strong> ${esc(n.texto)}</span>`).join('')}</div>`
  + `<details><summary>Instagram e Facebook</summary><pre>${esc(p.instagram)}</pre></details>`
  + `<details><summary>LinkedIn</summary><pre>${esc(p.linkedin)}</pre></details></article>`).join('');
const secPosts = !posts ? '' : `<section><h2>Rascunhos de post <small class="suave">semana de ${esc(dia.format(new Date(d.posts[0].semana)))} · ${num(d.pedidos_post)} pedido(s) na landing vindos de posts</small></h2>`
  + posts + '<p class="suave nota">Só números somados das auditorias, sem nome de negócio. O BOOLE não publica nada: copie, ajuste e publique à mão.</p></section>';
const avisos = [];
if (parados) avisos.push(`${parados} primeiro(s) contato(s) esperando aprovação há mais de 2 dias em <b>Aprovar envios</b>.`);
const corpo = `
<section><h2>Últimos 7 dias</h2><div class="cartoes">${cartoes}</div></section>
${avisos.length ? '<section class="alerta">' + avisos.map(a => '<p>' + a + '</p>').join('') + '</section>' : ''}
<section><h2>Funil geral</h2><p class="suave">${num(total.leads)} leads no CRM · ${num(total.descartados)} descartados · resposta ${pct(total.responderam, total.abordados)} dos abordados</p>${barras}</section>
${ranking}
${secPosts}
<section><h2>Por nicho</h2>${tabela(porNicho)}</section>
<section><h2>Por origem</h2>${tabela(porOrigem)}</section>
<section class="duas"><div><h2>Próximas reuniões</h2><ul>${prox}</ul></div>
<div><h2>IA</h2><p>${num(d.ia_agente)} chamadas do agente no total (camada grátis do Gemini).</p></div></section>
<p class="suave nota">Cada etapa conta quem chegou nela ou passou dela (status atual no CRM). Q/M/F vem das conversas com o agente. Nicho com menos de 10 abordados é amostra pequena.</p>`;
return { json: { html: HTML.replace('__CORPO__', corpo).replace('__QUANDO__', esc(fmt.format(new Date()))) } };"""

HTML = r"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="robots" content="noindex"><meta name="referrer" content="no-referrer"><title>Painel · ASTRO</title>
<style>
:root{--tinta:#0f172a;--texto:#334155;--suave:#64748b;--linha:#e2e8f0;--marca:#2563eb;--fundo:#f8fafc;--ok:#16a34a}
*{box-sizing:border-box}
body{margin:0;font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--texto);background:var(--fundo)}
.post{border:1px solid var(--linha);border-radius:10px;padding:12px;margin:10px 0;background:#fff}
.post h3{margin:0 0 8px;font-size:15px;color:var(--tinta)}
.cardpost{display:flex;flex-direction:column;gap:4px;background:#eff6ff;border-radius:8px;padding:10px;margin-bottom:8px}
.cardpost strong{color:var(--marca);font-size:18px}
details{margin:6px 0}summary{cursor:pointer;font-weight:600;color:var(--tinta)}
pre{white-space:pre-wrap;font:inherit;background:var(--fundo);border-radius:8px;padding:10px;margin:6px 0;user-select:all}
.foco{font-size:17px;color:var(--tinta);margin:4px 0 10px}
main{max-width:1000px;margin:0 auto;padding:20px 16px calc(32px + env(safe-area-inset-bottom))}
header{display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap;margin-bottom:8px}
h1{font-size:22px;color:var(--tinta);margin:0}h2{font-size:16px;color:var(--tinta);margin:0 0 10px}
section{background:#fff;border:1px solid var(--linha);border-radius:12px;padding:16px;margin:14px 0}
.suave{color:var(--suave)}.nota{font-size:13px}
.cartoes{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px}
.cartao{border:1px solid var(--linha);border-radius:10px;padding:10px 12px}
.cartao b{display:block;font-size:24px;color:var(--tinta);font-variant-numeric:tabular-nums}.cartao span{font-size:13px;color:var(--suave)}
.barra{display:grid;grid-template-columns:110px 1fr 56px;align-items:center;gap:10px;margin:6px 0}
.trilho{height:14px;background:#eef2f7;border-radius:7px;overflow:hidden}.cheio{display:block;height:100%;background:var(--marca);border-radius:7px}
.cheio.fim{background:var(--ok)}.val{text-align:right;font-variant-numeric:tabular-nums;color:var(--tinta)}
.rolar{overflow-x:auto;-webkit-overflow-scrolling:touch}
table{border-collapse:collapse;width:100%;min-width:640px;font-variant-numeric:tabular-nums}
th,td{padding:8px 6px;border-bottom:1px solid var(--linha);text-align:right;white-space:nowrap}
th[scope=row],thead th:first-child{text-align:left;color:var(--tinta);font-weight:600}thead th{font-size:12px;color:var(--suave);font-weight:600}
td small{color:var(--suave)}
.pouco{font-size:11px;font-weight:500;color:#92400e;background:#fef3c7;border-radius:6px;padding:1px 6px;margin-left:4px}
.alerta{background:#fffbeb;border-color:#fde68a}.alerta p{margin:0}
.aviso{text-align:center;margin:30vh 0}
.duas{display:grid;grid-template-columns:1fr 1fr;gap:16px}.duas ul{margin:0;padding-left:18px}.duas p{margin:0}
@media (max-width:600px){.duas{grid-template-columns:1fr}.barra{grid-template-columns:90px 1fr 44px}}
</style></head><body><main>
<header><h1>Painel ASTRO</h1><span class="suave">Atualizado __QUANDO__</span></header>
__CORPO__
</main></body></html>"""


def no(nome, tipo, versao, pos, params, **extra):
    n = {"parameters": params, "name": nome, "type": tipo, "typeVersion": versao, "position": pos,
         "id": "pnl-" + "".join(ch for ch in nome.lower() if ch.isalnum())[:30]}
    n.update(extra)
    return n


def html(nome, pos, corpo, status):
    return no(nome, "n8n-nodes-base.respondToWebhook", 1.1, pos, {
        "respondWith": "text", "responseBody": corpo,
        "options": {"responseCode": status, "responseHeaders": {"entries": [
            {"name": "Content-Type", "value": "text/html; charset=utf-8"}, {"name": "Cache-Control", "value": "no-store"},
            {"name": "X-Robots-Tag", "value": "noindex"}, {"name": "Referrer-Policy", "value": "no-referrer"}]}}})


nodes = [
    no("Webhook GET Painel", "n8n-nodes-base.webhook", 2, [0, 0],
       {"httpMethod": "GET", "path": "painel", "responseMode": "responseNode", "options": {}},
       webhookId="boole-painel-get"),
    no("Ler dados", "n8n-nodes-base.postgres", 2.5, [220, 0],
       {"operation": "executeQuery", "query": SQL_DADOS,
        "options": {"queryReplacement": "={{ [(String($json.query.t || '').match(/[0-9a-f]{64}/i) || [''])[0].toLowerCase()] }}"}},
       credentials=PG, alwaysOutputData=True),
    no("Token válido?", "n8n-nodes-base.if", 2, [440, 0], {
        "conditions": {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose"},
                       "conditions": [{"id": "c1", "leftValue": "={{ $json.autorizado === true }}", "rightValue": "",
                                       "operator": {"type": "boolean", "operation": "true", "singleValue": True}}],
                       "combinator": "and"}, "options": {}}),
    no("Buscar leads no CRM", "n8n-nodes-base.httpRequest", 4.2, [660, -100], {
        "method": "GET", "url": CRM_URL + "/api/leads", "authentication": "genericCredentialType",
        "genericAuthType": "httpHeaderAuth",
        "options": {"timeout": 20000, "response": {"response": {"fullResponse": False, "neverError": True, "responseFormat": "text", "outputPropertyName": "data"}}}},
       credentials=CRM, onError="continueRegularOutput"),
    no("Montar painel", "n8n-nodes-base.code", 2, [880, -100],
       {"jsCode": "const HTML = " + json.dumps(HTML, ensure_ascii=False) + ";\n" + JS_MONTAR}),
    html("Responder painel", [1100, -100], "={{ $json.html }}", 200),
    html("Responder proibido", [660, 100], "<!DOCTYPE html><meta charset=utf-8><title>Link inválido</title><p style='font-family:sans-serif;text-align:center;margin-top:40vh'>Link inválido.</p>", 403),
]


def liga(*destinos):
    return {"main": [[{"node": d, "type": "main", "index": 0} for d in saida] for saida in destinos]}


connections = {
    "Webhook GET Painel": liga(["Ler dados"]),
    "Ler dados": liga(["Token válido?"]),
    "Token válido?": liga(["Buscar leads no CRM"], ["Responder proibido"]),
    "Buscar leads no CRM": liga(["Montar painel"]),
    "Montar painel": liga(["Responder painel"]),
}

if __name__ == "__main__":
    wf = {"id": "boole-workflow-painel", "name": "Painel", "active": True,
          "nodes": nodes, "connections": connections, "settings": {"executionOrder": "v1"},
          "pinData": {}, "staticData": None, "tags": [], "meta": None}
    json.dump(wf, open(sys.argv[1], "w"), ensure_ascii=False, indent=2)
    print("ok", len(nodes), "nós")
