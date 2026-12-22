#!/usr/bin/env python3
"""Gera workflows/posts.json (workflow "Posts", Passo 5c).
Uso: python3 infra/gerar-posts.py workflows/posts.json Regras: docs/N8N-REGRAS.md.

Segunda às 8h30 (depois do ranking) ou POST /webhook/posts com X-Boole-Token e {"nicho": "Estética"} para teste:
  1. pega o nicho do topo do ranking (ou o pedido no corpo);
  2. calcula números agregados das auditorias desse nicho (a mais recente de cada lead; nada de nome);
  3. o Gemini escreve a legenda (Instagram/Facebook) e a versão do LinkedIn só com esses números;
  4. o código confere cada número do texto contra os fatos, monta o card e acrescenta o link ?origem=post;
  5. grava em posts_rascunho. O painel mostra; o dono revisa e publica à mão."""
import importlib.util, json, os, sys

_dir = os.path.dirname(__file__)
def _carregar(nome, arq):
    spec = importlib.util.spec_from_file_location(nome, os.path.join(_dir, arq))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m
painel = _carregar("painel", "gerar-painel.py")
qualif = _carregar("qualif", "gerar-qualificador.py")
PG, CRM, CRM_URL, JS_NICHO = painel.PG, painel.CRM, painel.CRM_URL, painel.JS_NICHO
GEMINI, GEMINI_URL = qualif.GEMINI, qualif.GEMINI_URL
WH = {"httpHeaderAuth": {"id": "auditoria-webhook-cred", "name": "Auditoria Webhook Token"}}
LINK = "https://sua-landing.pages.dev/?origem=post"

SQL_DADOS = """SELECT
  (SELECT nicho FROM ranking_nichos WHERE semana = (SELECT max(semana) FROM ranking_nichos) AND abordados >= 10
    ORDER BY posicao LIMIT 1) AS topo,
  (SELECT coalesce(jsonb_agg(jsonb_build_object('lead_id', lead_id, 'coleta', coleta)), '[]') FROM (
     SELECT DISTINCT ON (lead_id) lead_id, coleta FROM auditorias
     WHERE completa AND lead_id IS NOT NULL ORDER BY lead_id, criada_em DESC) a) AS auditorias;"""

JS_FATOS = JS_NICHO + r"""
const d = $('Ler dados').first().json;
let corpo = {};
try { corpo = $('Webhook teste').first().json.body || {}; } catch (e) { corpo = {}; }
const pedido = String(corpo.nicho || '').trim();
// Foco do post: pedido no teste ou girando pela semana do ano, para os posts não se repetirem.
const FOCOS = { geral: 'o panorama geral', avaliacoes: 'as avaliações no Google', site: 'ter (ou não ter) site', instagram: 'o Instagram no perfil do Google' };
const semanaAno = Math.floor((Date.now() / 86400000 + 4) / 7);
const foco = FOCOS[corpo.foco] ? corpo.foco : Object.keys(FOCOS)[semanaAno % 4];
const alvo = pedido || d.topo;
if (!alvo) throw new Error('Sem nicho: o ranking ainda não tem nicho com 10 abordados e nenhum foi pedido.');
let leads = null;
try { leads = JSON.parse($json.data); } catch (e) { leads = null; }
if (!Array.isArray(leads)) throw new Error('O CRM não devolveu a lista de leads.');
const porId = Object.fromEntries(leads.map(l => [l.id, l]));
const col = (d.auditorias || []).filter(a => porId[a.lead_id] && nicho(porId[a.lead_id]) === alvo).map(a => ({ c: a.coleta || {}, l: porId[a.lead_id] }));
const N = col.length;
if (N < 5) throw new Error(`Só ${N} auditoria(s) completas em ${alvo}: pouco para um post (mínimo 5).`);
const NOMES = { 'Advocacia': 'escritórios de advocacia', 'Estética': 'clínicas de estética', 'Barbearias': 'barbearias',
  'Pilates e fisioterapia': 'estúdios de pilates e fisioterapia', 'Odontologia': 'consultórios odontológicos', 'Clínicas': 'clínicas' };
const plural = NOMES[alvo] || alvo.toLowerCase();
const cidades = {};
for (const x of col) { const c = (x.l.cidade || '').trim(); if (c) cidades[c] = (cidades[c] || 0) + 1; }
const [cidade, nc] = Object.entries(cidades).sort((a, b) => b[1] - a[1])[0] || ['', 0];
const ondeTxt = nc === N ? ' em ' + cidade : nc >= 0.7 * N ? ' em ' + cidade + ' e região' : '';
const pct = (n, b) => Math.round(100 * n / b);
const fatos = [];
const fato = (chave, n, base, texto) => { if (base >= 5 && n > 0) fatos.push({ chave, n, base, pct: pct(n, base), texto }); };
const gm = col.map(x => x.c.google_maps || {}).filter(g => g.status === 'ok');
fato('sem_site', col.filter(x => (x.c.site || {}).status === 'sem_site').length, N, 'não têm site');
fato('sem_avaliacao', gm.filter(g => !Number(g.avaliacoes)).length, gm.length, 'não têm nenhuma avaliação no Google');
fato('poucas_avaliacoes', gm.filter(g => Number(g.avaliacoes) < 10).length, gm.length, 'têm menos de 10 avaliações no Google');
fato('sem_instagram', col.filter(x => (x.c.redes || {}).instagram === false).length, N, 'não têm o link do Instagram no perfil do Google');
const sites = col.filter(x => (x.c.site || {}).tem_site);
fato('sem_https', sites.filter(x => x.c.site.https === false).length, sites.length, 'dos que têm site estão sem cadeado de segurança (https)');
const med = col.map(x => (x.c.pagespeed_mobile || {}).performance).filter(v => typeof v === 'number');
fato('site_lento', med.filter(v => v < 50).length, med.length, 'dos sites medidos são lentos no celular (nota abaixo de 50 de 100)');
if (fatos.length < 3) throw new Error(`Só ${fatos.length} fato(s) com dado suficiente em ${alvo}: pouco para um post.`);
// Card: os 3 fatos de maior porcentagem, sem repetir avaliação duas vezes.
const ordem = [...fatos].sort((a, b) => b.pct - a.pct);
const CHAVES = { avaliacoes: ['sem_avaliacao', 'poucas_avaliacoes'], site: ['sem_site'], instagram: ['sem_instagram'], geral: [] };
const doFoco = ordem.filter(f => CHAVES[foco].includes(f.chave));
const card3 = doFoco.slice(0, 1);
for (const f of ordem) { if (card3.length < 3 && !card3.includes(f) && !(f.chave.includes('avalia') && card3.some(g => g.chave.includes('avalia')))) card3.push(f); }
const card = { titulo: `Analisei ${N} ${plural}${ondeTxt}`, numeros: card3.map(f => ({ valor: f.pct + '%', texto: f.texto })) };
const permitidos = new Set([N, 10, 50, 100, 3]);
for (const f of fatos) { permitidos.add(f.n); permitidos.add(f.pct); permitidos.add(f.base); }
const linhasFatos = fatos.map(f => `- ${f.n} de ${f.base} (${f.pct}%) ${f.texto}`).join('\n');
const prompt = [
  'Você escreve posts para redes sociais como o Patrick, na 1ª pessoa. Ele cria sites e ajuda negócios locais a serem encontrados e escolhidos no Google.',
  `Foco deste post: ${FOCOS[foco]}. Abra com o número desse foco e use os outros só como apoio.`,
  `Ele analisou a presença no Google de ${N} ${plural}${ondeTxt}. Os únicos números que você pode usar são estes (não invente nenhum outro número, nem arredonde diferente):`,
  linhasFatos,
  'Regras:',
  '- Nunca cite nome de negócio, pessoa, rua ou bairro. Fale do grupo.',
  '- Use poucos números por texto (os 3 ou 4 mais fortes), sempre com a base ("15 de 18") ou a porcentagem.',
  '- Não prometa resultado (nada de "aumente X% suas vendas"). Explique em linguagem simples por que cada ponto faz o cliente escolher o concorrente.',
  '- Português do Brasil, tom direto e respeitoso, sem jargão. Sem travessão longo.',
  '- Termine com um convite para a pessoa pedir a análise grátis do próprio negócio. Não escreva o link: ele entra numa linha logo abaixo do texto.',
  '- "instagram": legenda curta para Instagram e Facebook, até 600 caracteres, pode ter 1 ou 2 emojis e no máximo 3 hashtags no fim.',
  '- "linkedin": versão de 900 a 1400 caracteres, mais profissional, com 2 ou 3 parágrafos curtos, sem emojis e sem hashtags.',
  'Responda só com JSON: {"instagram": "...", "linkedin": "..."}',
].join('\n');
return [{ json: { nicho: alvo, foco, N, fatos, card, permitidos: [...permitidos], prompt } }];
"""

JS_CONFERIR = r"""const f = $('Calcular fatos').first().json;
const LINK = %s;
let t = null;
try { t = JSON.parse((((($json.candidates || [])[0] || {}).content || {}).parts || [])[0].text); } catch (e) { t = null; }
if (!t || typeof t.instagram !== 'string' || typeof t.linkedin !== 'string')
  throw new Error('O Gemini não devolveu o texto: ' + JSON.stringify($json.error || $json).slice(0, 300));
const limpa = s => s.replace(/\s*—\s*/g, ', ').replace(/https?:\/\/\S+/g, '').trim();
const ig = limpa(t.instagram), li = limpa(t.linkedin);
// Cada número escrito tem de estar entre os fatos (ou ser um dos limites usados neles).
const ok = new Set(f.permitidos.map(String));
const fora = [...new Set([...(ig + ' ' + li).matchAll(/\d+(?:[.,]\d+)?/g)].map(m => m[0]).filter(n => !ok.has(n.replace(',', '.'))))];
return [{ json: {
  nicho: f.nicho, foco: f.foco, fatos: f.fatos, card: f.card, numeros_fora: fora,
  instagram: ig + '\n\n👉 ' + LINK,
  linkedin: li + '\n\n' + LINK,
} }];
""" % json.dumps(LINK)

SQL_GRAVAR = """INSERT INTO posts_rascunho (semana, nicho, foco, fatos, instagram, linkedin, card, numeros_fora)
VALUES (date_trunc('week', now())::date, $1, $7, $2::jsonb, $3, $4, $5::jsonb, $6::jsonb)
ON CONFLICT (semana, nicho, foco) DO UPDATE SET fatos = EXCLUDED.fatos, instagram = EXCLUDED.instagram, linkedin = EXCLUDED.linkedin,
  card = EXCLUDED.card, numeros_fora = EXCLUDED.numeros_fora, nota_dono = NULL, criado_em = now()
RETURNING nicho, foco, numeros_fora, card;"""


def no(nome, tipo, versao, pos, params, **extra):
    n = {"parameters": params, "name": nome, "type": tipo, "typeVersion": versao, "position": pos,
         "id": "pst-" + "".join(ch for ch in nome.lower() if ch.isalnum())[:30]}
    n.update(extra)
    return n


nodes = [
    no("Segunda 08h30", "n8n-nodes-base.scheduleTrigger", 1.2, [0, 0],
       {"rule": {"interval": [{"field": "cronExpression", "expression": "30 8 * * 1"}]}}),
    no("Webhook teste", "n8n-nodes-base.webhook", 2, [0, 200],
       {"httpMethod": "POST", "path": "posts", "authentication": "headerAuth",
        "responseMode": "lastNode", "responseData": "firstEntryJson", "options": {}},
       webhookId="boole-posts-teste", credentials=WH),
    no("Ler dados", "n8n-nodes-base.postgres", 2.5, [250, 100],
       {"operation": "executeQuery", "query": SQL_DADOS, "options": {}},
       credentials=PG, executeOnce=True, alwaysOutputData=True),
    no("Buscar leads no CRM", "n8n-nodes-base.httpRequest", 4.2, [500, 100], {
        "method": "GET", "url": CRM_URL + "/api/leads", "authentication": "genericCredentialType",
        "genericAuthType": "httpHeaderAuth",
        "options": {"timeout": 30000, "response": {"response": {"fullResponse": False, "responseFormat": "text", "outputPropertyName": "data"}}}},
       credentials=CRM),
    no("Calcular fatos", "n8n-nodes-base.code", 2, [750, 100], {"jsCode": JS_FATOS}),
    no("Escrever post", "n8n-nodes-base.httpRequest", 4.2, [1000, 100], {
        "method": "POST", "url": GEMINI_URL, "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth",
        "sendBody": True, "specifyBody": "json",
        "jsonBody": "={{ JSON.stringify({ contents: [{ parts: [{ text: $json.prompt }] }], generationConfig: { responseMimeType: 'application/json', temperature: 0.6 } }) }}",
        "options": {"timeout": 60000}},
       credentials=GEMINI, retryOnFail=True, maxTries=3, waitBetweenTries=5000),
    no("Conferir números", "n8n-nodes-base.code", 2, [1250, 100], {"jsCode": JS_CONFERIR}),
    no("Gravar rascunho", "n8n-nodes-base.postgres", 2.5, [1500, 100],
       {"operation": "executeQuery", "query": SQL_GRAVAR,
        "options": {"queryReplacement": "={{ [$json.nicho, JSON.stringify($json.fatos), $json.instagram, $json.linkedin, JSON.stringify($json.card), JSON.stringify($json.numeros_fora), $json.foco] }}"}},
       credentials=PG),
]


def liga(*destinos):
    return {"main": [[{"node": d, "type": "main", "index": 0} for d in saida] for saida in destinos]}


connections = {
    "Segunda 08h30": liga(["Ler dados"]),
    "Webhook teste": liga(["Ler dados"]),
    "Ler dados": liga(["Buscar leads no CRM"]),
    "Buscar leads no CRM": liga(["Calcular fatos"]),
    "Calcular fatos": liga(["Escrever post"]),
    "Escrever post": liga(["Conferir números"]),
    "Conferir números": liga(["Gravar rascunho"]),
}

if __name__ == "__main__":
    wf = {"id": "boole-workflow-posts", "name": "Posts", "active": True,
          "nodes": nodes, "connections": connections, "settings": {"executionOrder": "v1", "timezone": "America/Sao_Paulo"},
          "pinData": {}, "staticData": None, "tags": [], "meta": None}
    json.dump(wf, open(sys.argv[1], "w"), ensure_ascii=False, indent=2)
    print("ok", len(nodes), "nós")
