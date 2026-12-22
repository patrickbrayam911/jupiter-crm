#!/usr/bin/env python3
"""Gera workflows/qualificador.json (workflow "Qualificador", Passo 4a: simulador).
Uso: python3 infra/gerar-qualificador.py workflows/qualificador.json
Edite aqui (código legível) e gere o JSON. Regras: docs/N8N-REGRAS.md.

Fluxo de um turno: a IA (1) só EXTRAI os dados da conversa; a classificação quente/morno/frio é por REGRA
(no código); a IA (2) só ESCREVE a próxima mensagem com o objetivo que o código escolheu. Encerramentos,
reunião marcada e "passar para o Patrick" usam textos fixos."""
import json, sys

PG = {"postgres": {"id": "boole-postgres-cred", "name": "BOOLE Postgres (auditorias)"}}
GEMINI = {"httpHeaderAuth": {"id": "gemini-api-cred", "name": "Gemini API Key"}}
GOOGLE = {"googleApi": {"id": "google-agenda-cred", "name": "Google Agenda (conta de serviço)"}}
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent"
GEMINI_RESERVA = "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent"  # cota separada
BASE = "https://seu-servidor.example.ts.net:8443/webhook"

# ---------------------------------------------------------------- página do simulador
SQL_PAGINA = """SELECT (c.token_teste <> '' AND c.token_teste = $1) AS autorizado,
  (SELECT coalesce(jsonb_agg(x ORDER BY x.criada_em DESC), '[]') FROM (
     SELECT DISTINCT ON (a.entrada->>'nome') a.token, a.entrada->>'nome' AS nome, a.nota, a.criada_em
     FROM auditorias a WHERE a.completa ORDER BY a.entrada->>'nome', a.criada_em DESC) x) AS auditorias,
  (SELECT count(*) FROM conversas_teste WHERE avaliacao IS NOT NULL)::int AS avaliadas,
  (SELECT round(avg(avaliacao), 1) FROM conversas_teste WHERE avaliacao IS NOT NULL) AS media
FROM qualificacao_config c;"""

JS_PAGINA = r"""const d = $json;
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const ops = (d.auditorias || []).slice(0, 40).map(a => `<option value="${esc(a.token)}">${esc(a.nome)} (nota ${esc(a.nota)})</option>`).join('');
const html = HTML_PAGINA
  .replace('__AUDITORIAS__', ops)
  .replace('__PLACAR__', d.avaliadas ? `${d.avaliadas} conversa(s) avaliada(s) · média ${String(d.media).replace('.', ',')}` : 'Nenhuma conversa avaliada ainda');
return { json: { autorizado: d.autorizado === true, html } };"""

HTML_PAGINA = r"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="robots" content="noindex"><title>Simulador do agente · ASTRO</title>
<style>
:root{--tinta:#0f172a;--texto:#334155;--suave:#64748b;--linha:#e2e8f0;--marca:#2563eb;--zap:#d9fdd3;--fundo:#efeae2}
*{box-sizing:border-box}html,body{height:100%}
body{margin:0;font:16px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--texto);background:var(--fundo);display:flex;flex-direction:column}
header{background:var(--tinta);color:#fff;padding:12px 16px;padding-top:max(12px,env(safe-area-inset-top))}
header b{display:block;font-size:16px}header small{color:#cbd5e1;font-size:12px}
.estado{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px}
.chip{font-size:12px;padding:3px 9px;border-radius:99px;background:#1e293b;color:#e2e8f0}
.chip.quente{background:#b91c1c;color:#fff}.chip.morno{background:#b45309;color:#fff}.chip.frio{background:#334155;color:#fff}
main{flex:1;overflow-y:auto;padding:14px 12px;display:flex;flex-direction:column;gap:8px}
.msg{max-width:85%;padding:8px 11px;border-radius:10px;white-space:pre-wrap;word-wrap:break-word;box-shadow:0 1px 1px rgba(0,0,0,.08)}
.agente{background:#fff;align-self:flex-start;border-top-left-radius:2px}
.lead{background:var(--zap);align-self:flex-end;border-top-right-radius:2px}
.sistema{align-self:center;background:#fff8c5;font-size:13px;color:#57534e;text-align:center;max-width:95%}
.cartao{background:#fff;border-radius:12px;padding:16px;max-width:520px;width:100%;align-self:center}
.cartao h2{margin:0 0 6px;font-size:18px;color:var(--tinta)}.cartao p{margin:0 0 12px;font-size:14px;color:var(--suave)}
label{display:block;font-size:13px;font-weight:600;color:var(--tinta);margin:10px 0 4px}
select,textarea,input{width:100%;font:inherit;font-size:16px;padding:10px;border:1px solid #cbd5e1;border-radius:8px;background:#fff}
button{font:inherit;font-weight:700;border:0;border-radius:8px;padding:12px 16px;background:var(--marca);color:#fff;cursor:pointer;touch-action:manipulation}
button:disabled{opacity:.5}
.cheio{width:100%;margin-top:14px}
footer{display:flex;gap:8px;padding:8px;padding-bottom:max(8px,env(safe-area-inset-bottom));background:#f0f2f5}
footer textarea{flex:1;resize:none;height:44px;border-radius:22px;padding:10px 14px}
footer button{border-radius:22px;padding:0 18px}
.notas{display:flex;gap:6px;margin-top:6px}.notas button{flex:1;background:#e2e8f0;color:var(--tinta);padding:10px 0}
.notas button.sel{background:var(--marca);color:#fff}
.dados{font-size:12px;color:#cbd5e1;margin-top:6px}
[hidden]{display:none!important}
</style></head><body>
<header><b>Simulador do agente · ASTRO</b><small>Você faz o papel do dono do negócio. Nada é enviado no WhatsApp. __PLACAR__</small>
<div class="estado" id="estado" hidden><span class="chip" id="classe">coletando</span><span class="chip" id="contador"></span></div>
<div class="dados" id="dados"></div></header>
<main id="chat">
  <div class="cartao" id="inicio">
    <h2>Nova conversa de teste</h2>
    <p>O agente começa como se o Patrick tivesse acabado de mandar o link da análise. Responda como o dono do negócio responderia.</p>
    <label for="auditoria">Negócio (auditoria usada como contexto)</label>
    <select id="auditoria">__AUDITORIAS__</select>
    <label for="cenario">Cenário que você vai interpretar</label>
    <select id="cenario">
      <option value="pressa_e_dinheiro">Com pressa e com dinheiro (deve ficar quente e marcar reunião)</option>
      <option value="curioso">Só curioso (deve terminar morno ou frio)</option>
      <option value="quer_preco">Quer saber o preço logo</option>
      <option value="sem_dinheiro">Interessado, mas sem dinheiro agora</option>
      <option value="sem_interesse">Sem interesse / pede para parar</option>
      <option value="livre">Livre</option>
    </select>
    <button class="cheio" id="comecar">Começar conversa</button>
  </div>
</main>
<div class="cartao" id="avaliar" hidden style="margin:0 auto 10px">
  <h2>Como o agente se saiu?</h2><p>1 = péssimo · 5 = eu mandaria isso para um cliente</p>
  <div class="notas" id="notas"><button>1</button><button>2</button><button>3</button><button>4</button><button>5</button></div>
  <label for="comentario">O que ficou estranho? (opcional)</label>
  <textarea id="comentario" rows="2"></textarea>
  <button class="cheio" id="salvar" disabled>Salvar avaliação</button>
  <button class="cheio" id="nova" style="background:#334155">Nova conversa</button>
</div>
<footer id="rodape" hidden><textarea id="texto" placeholder="Sua resposta…"></textarea><button id="enviar">Enviar</button></footer>
<script>
(() => {
  const T = new URLSearchParams(location.search).get('t') || '';
  const API = location.pathname.replace(/qualificador-teste\/?$/, 'qualificador');
  const $ = id => document.getElementById(id);
  let conversa = '', nota = 0, ocupado = false;

  function bolha(de, texto) {
    const d = document.createElement('div'); d.className = 'msg ' + de; d.textContent = texto;
    $('chat').appendChild(d); d.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }
  function estado(r) {
    $('estado').hidden = false;
    $('classe').textContent = r.classificacao; $('classe').className = 'chip ' + r.classificacao;
    $('contador').textContent = `${r.mensagens_agente}/8 msgs do agente · ${r.chamadas_ia} chamadas IA`;
    const d = r.dados || {}, partes = [];
    if (d.interesse) partes.push('interesse: ' + d.interesse);
    if (d.prazo_dias != null) partes.push('prazo: ' + d.prazo_dias + ' dias');
    if (d.orcamento != null) partes.push('orçamento: R$ ' + d.orcamento);
    if (d.tem_site != null) partes.push('site: ' + (d.tem_site ? 'tem' : 'não tem'));
    $('dados').textContent = partes.join(' · ') + (r.motivo ? ' — ' + r.motivo : '');
    if (r.fim) { $('rodape').hidden = true; $('avaliar').hidden = false; bolha('sistema', 'Conversa encerrada: ' + r.classificacao.toUpperCase() + (r.reuniao ? ' · reunião ' + r.reuniao : '')); }
  }
  async function chamar(corpo) {
    const r = await fetch(API, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ t: T, ...corpo }) });
    const j = await r.json().catch(() => ({ ok: false, erro: 'Resposta inválida do servidor.' }));
    if (!j.ok) throw new Error(j.erro || 'Erro');
    return j;
  }
  $('comecar').onclick = async () => {
    $('comecar').disabled = true;
    try {
      const r = await chamar({ acao: 'iniciar', auditoria: $('auditoria').value, cenario: $('cenario').value });
      const nomeCenario = $('cenario').selectedOptions[0].text;
      conversa = r.conversa; $('inicio').remove();
      bolha('sistema', 'Cenário: ' + nomeCenario);
      r.novas.forEach(m => bolha('agente', m)); estado(r);
      $('rodape').hidden = false; $('texto').focus();
    } catch (e) { alert(e.message); $('comecar').disabled = false; }
  };
  async function enviar() {
    const texto = $('texto').value.trim(); if (!texto || ocupado) return;
    ocupado = true; $('enviar').disabled = true; $('texto').value = ''; bolha('lead', texto);
    const digitando = document.createElement('div'); digitando.className = 'msg agente'; digitando.textContent = 'digitando…';
    $('chat').appendChild(digitando); digitando.scrollIntoView({ block: 'end' });
    try { const r = await chamar({ acao: 'mensagem', conversa, texto }); digitando.remove(); r.novas.forEach(m => bolha('agente', m)); estado(r); }
    catch (e) { digitando.remove(); bolha('sistema', e.message + ' (sua mensagem não foi registrada; ela voltou para a caixa de texto)'); $('texto').value = texto; }
    finally { ocupado = false; $('enviar').disabled = false; }
  }
  $('enviar').onclick = enviar;
  $('texto').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); enviar(); } });
  $('notas').querySelectorAll('button').forEach(b => b.onclick = () => {
    nota = Number(b.textContent); $('notas').querySelectorAll('button').forEach(x => x.classList.toggle('sel', x === b)); $('salvar').disabled = false;
  });
  $('salvar').onclick = async () => {
    $('salvar').disabled = true;
    try { await chamar({ acao: 'avaliar', conversa, nota, comentario: $('comentario').value }); $('salvar').textContent = 'Avaliação salva ✓'; }
    catch (e) { alert(e.message); $('salvar').disabled = false; }
  };
  $('nova').onclick = () => location.reload();
})();
</script></body></html>"""

# ---------------------------------------------------------------- turno da conversa
JS_LER = r"""let b = $json.body;
if (typeof b === 'string') { try { b = JSON.parse(b); } catch (e) { b = {}; } }
b = b || {};
return { json: {
  t: String(b.t || '').slice(0, 80),
  acao: ['iniciar', 'mensagem', 'avaliar'].includes(b.acao) ? b.acao : '',
  conversa: String(b.conversa || '').replace(/[^a-f0-9]/g, '').slice(0, 40),
  texto: String(b.texto || '').replace(/\s+/g, ' ').trim().slice(0, 600),
  auditoria: String(b.auditoria || '').replace(/[^a-f0-9]/g, '').slice(0, 40),
  cenario: String(b.cenario || '').replace(/[^a-z_]/g, '').slice(0, 40),
  nota: Math.round(Number(b.nota)) || 0,
  comentario: String(b.comentario || '').trim().slice(0, 1000),
} };"""

SQL_CONTEXTO = """SELECT (c.token_teste <> '' AND c.token_teste = $1) AS autorizado,
  c.disponibilidade, c.faixa_minima, c.prazo_max_dias, c.servicos,
  (SELECT to_jsonb(cv) FROM conversas_teste cv WHERE cv.id = $2) AS conversa,
  (SELECT jsonb_build_object('token', a.token, 'nome', a.entrada->>'nome', 'categoria', a.entrada->>'categoria',
          'cidade', a.entrada->>'cidade', 'nota', a.nota, 'problemas', a.problemas,
          'tem_site', a.coleta->'site'->'tem_site')
     FROM auditorias a
    WHERE a.token = coalesce(nullif($3, ''), (SELECT auditoria_token FROM conversas_teste WHERE id = $2))) AS auditoria,
  (SELECT coalesce(jsonb_agg(r.inicio), '[]') FROM reunioes r WHERE r.estado = 'confirmada' AND r.inicio > now()) AS ocupados,
  c.google_agenda_id
FROM qualificacao_config c;"""

# Regras compartilhadas pelos nós "Preparar turno" e "Decidir próxima mensagem".
JS_REGRAS = r"""
const MAX_AGENTE = 8;
const LINK = '__BASE__/auditoria/';
const FIXOS = {
  parar: 'Tudo bem, obrigado pelo retorno! Não vou mais te mandar mensagem. Se um dia precisar, é só chamar por aqui.',
  passar: 'Combinado! Isso eu prefiro ver com calma e te respondo por aqui em breve.',
  limite: 'Deixa eu ver isso com calma e te respondo por aqui em breve, combinado?',
};
// Classificação por REGRA (nunca pela IA).
function classificar(d, cfg) {
  if (d.pediu_parar || d.interesse === 'nao') return ['frio', d.pediu_parar ? 'Pediu para parar.' : 'Disse que não tem interesse.'];
  const orc = d.orcamento, prazo = d.prazo_dias;   // -1 = perguntamos e ele não soube dizer
  if (d.interesse === 'sim' && orc != null && orc >= cfg.faixa_minima && prazo != null && prazo >= 0 && prazo <= cfg.prazo_max_dias)
    return ['quente', `Tem interesse, orçamento de R$ ${orc} e quer começar em até ${prazo} dias.`];
  if (!d.interesse && orc == null && prazo == null) return ['coletando', ''];
  const falta = [];
  if (d.interesse !== 'sim') falta.push('interesse ainda incerto');
  if (orc === -1) falta.push('não disse quanto quer investir');
  else if (orc != null && orc < cfg.faixa_minima) falta.push(`orçamento de R$ ${orc}, abaixo de R$ ${cfg.faixa_minima}`);
  if (prazo === -1) falta.push('sem prazo definido');
  else if (prazo != null && prazo > cfg.prazo_max_dias) falta.push(`sem pressa (${prazo} dias)`);
  return [falta.length ? 'morno' : 'coletando', falta.join('; ')];
}
// Horários livres: dias úteis da disponibilidade, a partir da antecedência, um por dia, sem cruzar nada ocupado.
// ocupados: inícios das reuniões internas (30 min) ou intervalos {ini, fim} do Google Agenda.
function horarios(disp, ocupados) {
  const dur = disp.duracao_min || 30, quer = disp.oferecer || 3;
  const [hi, mi] = String(disp.inicio || '09:00').split(':').map(Number), [hf, mf] = String(disp.fim || '18:00').split(':').map(Number);
  const pref = ['10:00', '14:30', '09:30', '16:00', '11:00', '15:00', '09:00', '13:30', '16:30', '17:00'];
  const ocup = (ocupados || []).map(x => typeof x === 'string'
    ? [new Date(x).getTime(), new Date(x).getTime() + 30 * 60e3] : [new Date(x.ini).getTime(), new Date(x.fim).getTime()]);
  const agoraBR = new Date(Date.now() - 3 * 3600e3);
  const out = [];
  for (let k = Math.max(1, disp.antecedencia_dias || 1); k < 21 && out.length < quer; k++) {
    const dia = new Date(Date.UTC(agoraBR.getUTCFullYear(), agoraBR.getUTCMonth(), agoraBR.getUTCDate() + k));
    if (!(disp.dias || [1, 2, 3, 4, 5]).includes(dia.getUTCDay())) continue;
    for (const p of pref.slice(out.length % 2 ? 1 : 0).concat(pref)) {
      const [h, m] = p.split(':').map(Number);
      if (h * 60 + m < hi * 60 + mi || h * 60 + m + dur > hf * 60 + mf) continue;
      const iso = `${dia.toISOString().slice(0, 10)}T${p}:00-03:00`;
      const t0 = new Date(iso).getTime(), t1 = t0 + dur * 60e3;
      if (ocup.some(([a, b]) => t0 < b && t1 > a)) continue;
      const sem = ['domingo', 'segunda', 'terça', 'quarta', 'quinta', 'sexta', 'sábado'][dia.getUTCDay()];
      out.push({ iso, rotulo: `${sem} ${dia.toISOString().slice(8, 10)}/${dia.toISOString().slice(5, 7)} às ${p.replace(':00', 'h').replace(':', 'h')}` });
      break;
    }
  }
  return out;
}
// No 4b, mensagens nossas anteriores à conversa do agente vêm com antes: true e não contam.
const msgsAgente = ms => ms.filter(m => m.de === 'agente' && !m.antes).length;
""".replace("__BASE__", BASE)

JS_PREPARAR = JS_REGRAS + r"""
const p = $('Ler pedido').first().json, ctx = __CTX__;
// Google Agenda (4d): horários ocupados do Patrick. Se falhar, segue só com a agenda interna.
let ocupG = [], erro_google = '';
if ($('Consultar Google Agenda').isExecuted) {
  const r = $('Consultar Google Agenda').first().json, gid = $('Carregar contexto').first().json.google_agenda_id;
  try {
    const cal = (JSON.parse(r.data).calendars || {})[gid];
    if (r.statusCode !== 200 || !cal || (cal.errors || []).length) throw new Error(JSON.stringify(cal ? cal.errors : r.data).slice(0, 200));
    ocupG = (cal.busy || []).map(b => ({ ini: b.start, fim: b.end }));
  } catch (e) { erro_google = 'Google Agenda: ' + String(e.message || e).slice(0, 220); }
}
const cfg = { faixa_minima: Number(ctx.faixa_minima) || 600, prazo_max_dias: Number(ctx.prazo_max_dias) || 30 };
const agora = Date.now();
const sair = erro => ({ json: { ok: false, erro, precisa_ia: false } });
if (ctx.autorizado !== true) return sair('Link inválido.');
if (!p.acao) return sair('Ação inválida.');

if (p.acao === 'iniciar') {
  const a = ctx.auditoria;
  if (!a) return sair('Escolha uma auditoria.');
  const id = require('crypto').randomBytes(10).toString('hex');
  const abertura = `Que bom que respondeu! Aqui está a análise que fiz do perfil de vocês no Google: ${LINK}${a.token}. Os pontos que mais pesam estão logo no começo. Se quiser, te explico em poucos minutos como eu resolveria.`;
  const dados = { tem_site: a.tem_site === true ? true : a.tem_site === false ? false : null, ramo: a.categoria || null };
  return { json: { ok: true, precisa_ia: false, conversa: { id, cenario: p.cenario || 'livre', auditoria_token: a.token,
    mensagens: [{ de: 'agente', texto: abertura, t: agora }], dados, classificacao: 'coletando', motivo: '', fim: false, chamadas_ia: 0 },
    novas: [abertura] } };
}

const c = ctx.conversa;
if (!c) return sair('Conversa não encontrada.');
if (p.acao === 'avaliar') {
  if (p.nota < 1 || p.nota > 5) return sair('Nota de 1 a 5.');
  return { json: { ok: true, precisa_ia: false, conversa: { ...c, avaliacao: p.nota, comentario: p.comentario }, novas: [] } };
}
if (c.fim) return sair('Esta conversa já terminou. Comece outra.');
if (!p.texto) return sair('Escreva uma mensagem.');

const mensagens = [...c.mensagens, { de: 'lead', texto: p.texto, t: agora }];
// "Pare" ou "não tenho interesse" encerra na hora, sem IA.
if (/\b(pare|parar|para de|n[aã]o (tenho|quero) interesse|sem interesse|n[aã]o me mande|me tira|remove|descadastr|n[aã]o quero mais)\b/i.test(p.texto)) {
  const dados = { ...c.dados, pediu_parar: true };
  mensagens.push({ de: 'agente', texto: FIXOS.parar, t: agora });
  return { json: { ok: true, precisa_ia: false, conversa: { ...c, mensagens, dados, classificacao: 'frio', motivo: 'Pediu para parar.', fim: true }, novas: [FIXOS.parar] } };
}

const a = ctx.auditoria || {};
const historico = mensagens.map(m => (m.de === 'agente' ? 'ASSISTENTE: ' : 'LEAD: ') + m.texto).join('\n');
const oferecidos = (c.dados.horarios_oferecidos || []);
const prompt = [
  'Você extrai dados de uma conversa de WhatsApp entre o assistente da ASTRO (sites e automações para negócios locais) e um dono de negócio.',
  'Leia a conversa e devolva SÓ um JSON com o que o LEAD disse até agora (null quando ele não disse):',
  '{"interesse": "sim"|"nao"|"talvez"|null, "tem_site": true|false|null, "ramo": string|null,',
  ' "prazo_dias": número de dias até ele querer começar (ex.: "agora" ou "essa semana" = 7, "mês que vem" = 45, "sem pressa" = 120) ou null,',
  ' "orcamento": valor em reais que ele topa investir (ex.: "uns mil" = 1000, "até 800" = 800, "não tenho dinheiro" = 0) ou null,',
  ' "pediu_parar": true|false, "quer_reuniao": true se ele pede para falar com o Patrick, pede uma conversa ou reunião, senão false,',
  ' "horario_escolhido": o "iso" EXATO de um dos horários oferecidos que o lead aceitou, ou null,',
  ' "pergunta_do_lead": a pergunta ou o pedido do lead na ÚLTIMA mensagem (inclui "pode explicar", "como funciona", "como assim?"), ou null,',
  ' "precisa_patrick": true só se a última mensagem pede proposta formal, desconto, contrato ou detalhe técnico (pergunta de preço NÃO conta)}',
  ' "pediu_explicacao": true se a ÚLTIMA mensagem pede para explicar a análise, diz que não entendeu ou pergunta "como assim"/"como funciona",',
  'Interesse "sim" = disse que quer resolver os pontos ou contratar. Pedir explicação, "pode explicar" ou "só estou olhando" NÃO é "sim" (use "talvez"); responder "faz sentido", "sim" ou "entendi, faz sentido" quando o assistente perguntou se faz sentido É "sim".',
  'Interesse "nao" só quando ele diz que não quer, não precisa ou não tem interesse. "Agora não dá", "não tenho esse dinheiro" ou "não cabe" NÃO é "nao": mantenha o interesse e registre o orçamento. Não invente: se não está escrito, é null.',
  'SERVIÇOS DA ASTRO: ' + (ctx.servicos || '(não informados)'),
  'HORÁRIOS OFERECIDOS: ' + JSON.stringify(oferecidos),
  'DADOS JÁ CONHECIDOS: ' + JSON.stringify(c.dados),
  'CONVERSA:\n' + historico,
].join('\n');
return { json: { ok: true, precisa_ia: true, prompt, conversa: { ...c, mensagens }, auditoria: a, cfg,
  servicos: ctx.servicos || '', livres: horarios(ctx.disponibilidade || {}, (ctx.ocupados || []).concat(ocupG)),
  google_ocupados: ocupG.length, erro_google } };"""

JS_PREPARAR_SIM = JS_PREPARAR.replace("__CTX__", "$('Carregar contexto').first().json")

# Evento no Google Agenda (4d). __TITULO__, __LEAD__ e __CRM__ mudam por workflow.
JS_EVENTO = r"""const f = $('Finalizar').first().json, prep = $('Preparar turno').first().json;
const c = f.conversa, a = prep.auditoria || {}, r = f.reuniao;
const ini = new Date(r.iso), fim = new Date(ini.getTime() + 30 * 60e3);
const nome = __LEAD__ || a.nome || 'lead';
const linhas = [
  'Marcada pelo agente do BOOLE no WhatsApp (' + r.rotulo + ').',
  __CRM__,
  'Classificação: ' + c.classificacao + (c.motivo ? ' (' + c.motivo + ')' : ''),
  a.token ? 'Auditoria: __BASE__/auditoria/' + a.token : '',
  c.dados && c.dados.orcamento > 0 ? 'Orçamento citado: R$ ' + c.dados.orcamento : '',
].filter(Boolean);
return { json: { reuniao_id: $json.reuniao_id || $json.id, evento: {
  summary: __TITULO__ + 'Conversa com ' + nome + ' (BOOLE)',
  description: linhas.join('\n'),
  start: { dateTime: ini.toISOString(), timeZone: 'America/Sao_Paulo' },
  end: { dateTime: fim.toISOString(), timeZone: 'America/Sao_Paulo' },
  reminders: { useDefault: true } } } };""".replace("__BASE__", BASE)

SQL_EVENTO = """UPDATE reunioes SET google_evento_id = nullif($2, '') WHERE id = nullif($1, '')::int RETURNING id, google_evento_id;"""

JS_DECIDIR = JS_REGRAS + r"""
const base = $('Preparar turno').first().json;
const c = base.conversa, cfg = base.cfg, agora = Date.now();
let ext = null;
try { ext = JSON.parse($json.candidates[0].content.parts[0].text); } catch (e) { ext = null; }
const dados = { ...c.dados };
const interesseAntes = dados.interesse;
if (ext) for (const k of ['interesse', 'tem_site', 'ramo', 'prazo_dias', 'orcamento']) if (ext[k] !== null && ext[k] !== undefined && ext[k] !== '') dados[k] = ext[k];
// Quem já disse que tem interesse não volta para "talvez" por não saber o prazo ou o valor; só "nao" muda.
if (interesseAntes === 'sim' && dados.interesse === 'talvez') dados.interesse = 'sim';
if (dados.prazo_dias != null) dados.prazo_dias = Number(dados.prazo_dias);
if (dados.orcamento != null) dados.orcamento = Number(dados.orcamento);
if (ext && ext.pediu_parar === true) dados.pediu_parar = true;
let classificacao, motivo;
const ultima = c.mensagens[c.mensagens.length - 1].texto;
const perguntouPreco = /quanto?s?\s+(que\s+)?(custa|cobra|fica|sai|[ée])|pre[çc]o|valor|or[çc]amento\?/i.test(ultima);
const vezes = { ...(dados.vezes || {}) };
const feitas = msgsAgente(c.mensagens);
let fim = false, fixo = '', objetivo = '', reuniao = null;
if (!ext) return { json: { ...base, ok: false, erro: 'A IA do Google está sobrecarregada agora. Espere uns 30 segundos e envie de novo.', prompt2: '' } };

const pediuExplicacao = ext.pediu_explicacao === true;
const perguntouRobo = /rob[oô]|\bbot\b|autom[aá]tic|intelig[eê]ncia artificial|\bia\b|chatgpt|[ée] (voc[eê]|o patrick) mesmo|[ée] uma pessoa|pessoa de verdade|humano/i.test(ultima);
// Pergunta feita no turno anterior e não respondida ("não sei") vira -1 e o agente segue sem insistir.
if (!pediuExplicacao && dados.ultimo === 'prazo' && dados.prazo_dias == null) dados.prazo_dias = -1;
if (!pediuExplicacao && !perguntouPreco && dados.ultimo === 'orcamento' && dados.orcamento == null) dados.orcamento = -1;
[classificacao, motivo] = classificar(dados, cfg);
const escolhido = ext.horario_escolhido;
const valido = (dados.horarios_oferecidos || []).find(h => h.iso === escolhido) && base.livres.find(h => h.iso === escolhido);
const somaMotivo = t => { motivo = (motivo ? motivo + '; ' : '') + t; if (classificacao === 'coletando') classificacao = 'morno'; };
let chave = '';
// Morno com interesse e orçamento (só falta a pressa): também recebe horários, mas continua morno.
const mornoComOrcamento = classificacao === 'morno' && dados.interesse === 'sim' && dados.orcamento >= cfg.faixa_minima && dados.prazo_dias != null;
if (ext && ext.quer_reuniao === true && classificacao !== 'frio') dados.pediu_reuniao = true;
const pedidoPatrick = ext && ext.precisa_patrick === true && classificacao !== 'frio';
if (pedidoPatrick && !vezes.horarios_pedido) dados.pediu_reuniao = true;
if (classificacao === 'frio') { fixo = dados.pediu_parar ? FIXOS.parar : 'Tudo bem, obrigado pelo retorno! A análise fica aí com você. Se um dia fizer sentido, é só chamar por aqui.'; fim = true; }
else if ((classificacao === 'quente' || mornoComOrcamento || dados.pediu_reuniao) && valido) {
  reuniao = valido; fim = true;
  fixo = `Combinado! Fica marcado para ${valido.rotulo}, uns 30 minutos. Te chamo por aqui nesse horário. Até lá!`;
  if (classificacao !== 'quente' && !mornoComOrcamento && dados.pediu_reuniao) motivo = 'pediu para falar com o Patrick';
  if (classificacao === 'coletando') classificacao = 'morno';
  motivo += ` Reunião: ${valido.rotulo}.`;
}
else if (ext.precisa_patrick === true && !(dados.pediu_reuniao && !vezes.horarios_pedido)) { fixo = FIXOS.passar; fim = true; somaMotivo('pediu algo que só o Patrick responde'); }
else if (feitas >= MAX_AGENTE) { fixo = FIXOS.limite; fim = true; somaMotivo('limite de mensagens'); }
else if (pediuExplicacao && (vezes.explicacao || 0) >= 3) {
  fixo = 'Acho que fica mais fácil eu te mostrar isso numa conversa rápida, sem compromisso. Te chamo por aqui em breve.'; fim = true;
  somaMotivo('pediu explicação 4 vezes');
}
else if (pediuExplicacao) {
  chave = 'explicacao';
  const duvida = ext.pergunta_do_lead || '';
  objetivo = (vezes.explicacao
    ? 'Ele tem uma dúvida sobre a explicação anterior: "' + duvida + '". Responda EXATAMENTE essa dúvida, de forma concreta, com um exemplo do dia a dia de um cliente dele (ex.: quanto tempo a pessoa espera, o que ela faz em seguida); NÃO repita as palavras das explicações anteriores.'
    : 'Explique de forma concreta os 1 ou 2 principais pontos da ANÁLISE e o que você faria.')
    + (perguntouPreco && base.servicos ? ' Ele também perguntou o PREÇO: inclua 1 frase com os valores de SERVIÇOS (site a partir de R$ 600 no Essencial e R$ 1.200 no Profissional).' : '')
    + ' Não prometa tempos de resposta nem resultados.'
    + (dados.pediu_reuniao && !vezes.horarios_pedido
      ? ' Ele também pediu proposta ou conversa: termine dizendo que você monta isso numa conversa de 30 minutos e ofereça estes horários pedindo que escolha um: ' + base.livres.map(h => h.rotulo).join('; ') + '. Pode usar até 3 frases.'
      : ' Termine perguntando só se faz sentido para ele. NÃO pergunte prazo, orçamento nem horário nesta mensagem. Pode usar até 3 frases.');
  if (dados.pediu_reuniao && !vezes.horarios_pedido) { dados.horarios_oferecidos = base.livres; vezes.horarios_pedido = 1; }
}
else if (dados.pediu_reuniao && !vezes.horarios_pedido && classificacao !== 'quente') {
  chave = 'horarios_pedido';
  dados.horarios_oferecidos = base.livres;
  objetivo = (pedidoPatrick ? 'Ele pediu algo que você resolve pessoalmente ("' + (ext.pergunta_do_lead || '') + '"). Diga que você cuida disso numa conversa rápida,' : 'Ele quer conversar com você. Diga que claro,') + ' e ofereça estes horários para uma conversa de 30 minutos, pedindo que escolha um: ' + base.livres.map(h => h.rotulo).join('; ') + '.';
}
else if (classificacao === 'quente') {
  dados.horarios_oferecidos = base.livres;
  objetivo = 'Diga que dá para resolver e ofereça estes horários para uma conversa de 30 minutos, pedindo que ele escolha um: ' + base.livres.map(h => h.rotulo).join('; ') + '.';
}
else if (mornoComOrcamento && !vezes.horarios_morno) {
  chave = 'horarios_morno';
  dados.horarios_oferecidos = base.livres;
  objetivo = 'Ele não tem pressa. Diga que não precisa começar agora, mas que vale deixar uma conversa de 30 minutos marcada para alinhar tudo com calma, e ofereça estes horários pedindo que escolha um: ' + base.livres.map(h => h.rotulo).join('; ') + '.';
}
else if (dados.orcamento >= 0 && dados.orcamento < cfg.faixa_minima && base.servicos && !vezes.ajuste) {
  chave = 'ajuste';
  objetivo = `Sem pressionar, diga que o plano mais simples de SERVIÇOS (o Essencial) é R$ ${cfg.faixa_minima} e pergunte se esse valor caberia para ele.`;
}
else if (classificacao === 'morno' && dados.interesse && dados.orcamento != null && dados.prazo_dias != null) {
  fim = true;
  objetivo = dados.orcamento >= 0 && dados.orcamento < cfg.faixa_minima
    ? 'Agradeça com sinceridade, diga que a análise fica com ele e que, quando fizer sentido investir, é só chamar por aqui. Não faça pergunta e não prometa desconto.'
    : 'Agradeça, diga que a análise fica com ele e que você pode falar com ele mais perto de quando quiser começar. Não faça pergunta.';
}
else if (dados.interesse !== 'sim' && ((vezes.interesse || 0) >= 2 || (dados.interesse === 'talvez' && (vezes.interesse || 0) >= 1))) {
  fixo = 'Sem problema! A análise fica aí com você. Se fizer sentido mais pra frente, é só chamar por aqui.'; fim = true;
  somaMotivo('não demonstrou interesse claro');
}
else if (dados.interesse !== 'sim') { chave = 'interesse'; objetivo = 'Pergunte o que ele achou da análise e se faz sentido resolver esses pontos.'; }
else if (dados.prazo_dias == null) { chave = 'prazo'; objetivo = 'Pergunte para quando ele gostaria de resolver isso.'; }
else if (dados.orcamento == null && perguntouPreco && base.servicos && (vezes.orcamento || 0) < 2) { chave = 'orcamento'; objetivo = 'Ele quer saber quanto precisa investir. Diga os valores de SERVIÇOS em 1 frase (site Essencial R$ 600, Profissional R$ 1.200, Premium a partir de R$ 2.500) e pergunte qual deles caberia para ele.'; }
else if (dados.orcamento == null) { chave = 'orcamento'; objetivo = 'Pergunte, com naturalidade e sem pressão, quanto ele pensa em investir nisso. Não fale de valores nesta mensagem.'; }
else { fixo = FIXOS.limite; fim = true; somaMotivo('sem próxima pergunta'); }
if (chave) vezes[chave] = (vezes[chave] || 0) + 1;
dados.ultimo = chave;
dados.vezes = vezes;
const RESPOSTA_PRECO = base.servicos ? '' : 'O valor depende do que for feito, e te passo certinho numa conversa rápida. ';
const RESERVA = {
  'Pergunte o que ele achou': 'O que você achou da análise? Faz sentido resolver esses pontos agora?',
  'Ele tem uma dúvida': 'Em resumo: quando alguém procura esse serviço no Google, quem tem mais avaliações e um perfil completo aparece primeiro e passa mais confiança. Faz sentido para você?',
  'Explique de forma': 'Os pontos que mais pesam são os do começo da análise, e eu cuidaria de cada um deles para o seu negócio aparecer melhor no Google. Faz sentido para você?',
  'Ele pediu algo': 'Isso eu vejo com você numa conversa rápida de 30 minutos. Tenho ' + base.livres.map(h => h.rotulo).join(', ') + '. Qual fica melhor?',
  'Ele quer falar': 'Claro! Para uma conversa de 30 minutos, tenho ' + base.livres.map(h => h.rotulo).join(', ') + '. Qual fica melhor?',
  'Ele não tem pressa': 'Não precisa começar agora, mas vale deixar uma conversa de 30 minutos marcada para alinhar com calma. Tenho ' + base.livres.map(h => h.rotulo).join(', ') + '. Algum fica bom?',
  'Sem pressionar': `O plano mais simples sai por R$ ${cfg.faixa_minima}. Esse valor caberia para você?`,
  'Pergunte para quando': 'E para quando você gostaria de resolver isso?',
  'Ele quer saber quanto': 'O site Essencial sai por R$ 600, o Profissional por R$ 1.200 e o Premium a partir de R$ 2.500. Qual deles caberia para você?',
  'Pergunte, com naturalidade': 'Para eu te passar algo que caiba no seu momento: quanto você pensa em investir nisso?',
};
const reserva = fixo || (perguntouPreco ? RESPOSTA_PRECO : '') + Object.entries(RESERVA).find(([k]) => objetivo.startsWith(k))?.[1]
  || (classificacao === 'quente' ? 'Dá para resolver, sim! Que tal uma conversa de 30 minutos? Tenho ' + base.livres.map(h => h.rotulo).join(', ') + '. Qual fica melhor?' : FIXOS.limite);

const a = base.auditoria || {};
const prompt = objetivo ? [
  'Você escreve pelo Patrick, dono da ASTRO, de Curitiba (sites e automações para negócios locais), na 1ª PESSOA, como se fosse ele ("eu faria", "te chamo"). Está no WhatsApp com o dono do negócio "' + (a.nome || '') + '".',
  'Escreva SÓ a próxima mensagem do assistente, em português do Brasil, tom de WhatsApp, simpático e direto.',
  'REGRAS: no máximo 2 frases curtas e no máximo UMA pergunta; fale na 1ª pessoa e nunca fale "o Patrick" na 3ª pessoa; mas, se perguntarem se é robô, IA ou mensagem automática, NUNCA negue;',
  'não invente números, preços, prazos ou promessas; só cite preço se estiver em SERVIÇOS; se SERVIÇOS estiver vazio, diga que você passa os valores na conversa;',
  'não repita a saudação nem copie as palavras do lead; não use "Google Meu Negócio" (diga "Perfil da Empresa no Google"); não mande link.',
  perguntouRobo ? 'O lead perguntou se está falando com robô, IA ou com o Patrick: comece dizendo a verdade, em 1 frase: "Sou o assistente automático do Patrick: escrevo as respostas por ele, e ele acompanha a conversa e faz a reunião pessoalmente."; só depois siga o objetivo.' : '',
  perguntouPreco && !base.servicos ? 'O lead perguntou PREÇO: comece dizendo que o valor depende do que for feito e que você passa na conversa (sem citar número).' : '',
  perguntouPreco && base.servicos ? 'O lead perguntou PREÇO: responda com os valores de SERVIÇOS em 1 frase (ex.: site a partir de R$ 600 no Essencial e R$ 1.200 no Profissional), sem inventar outros números.' : '',
  ext && ext.pergunta_do_lead && !pediuExplicacao ? 'PRIMEIRO responda em 1 frase a pergunta ou pedido do lead: "' + ext.pergunta_do_lead + '"; só depois siga o objetivo.' : '',
  'OBJETIVO DESTA MENSAGEM: ' + objetivo,
  'SERVIÇOS: ' + (base.servicos || '(vazio)'),
  'ANÁLISE: nota ' + (a.nota ?? '?') + '/10. Principais pontos (problema → o que você faria): ' + (a.problemas || []).slice(0, 3).map(x => x.titulo + ' → ' + (x.oque_fazer || '')).join(' | '),
  'CONVERSA ATÉ AGORA:\n' + c.mensagens.map(m => (m.de === 'agente' ? 'ASSISTENTE: ' : 'LEAD: ') + m.texto).join('\n'),
  'Devolva JSON: {"mensagem": "..."}',
].filter(Boolean).join('\n') : '';
return { json: { ...base, conversa: { ...c, dados, classificacao, motivo: motivo.trim(), fim, chamadas_ia: (c.chamadas_ia || 0) + 1 },
  extraido: ext, reuniao, fixo, reserva, prompt2: prompt } };"""

JS_FINALIZAR = r"""// Junta os caminhos (sem IA, com 1 ou 2 chamadas) e confere a mensagem escrita pela IA.
const prep = $('Preparar turno').first().json;
if (!prep.ok) return { json: prep };
if (!prep.precisa_ia) {
  const c = prep.conversa;
  return { json: { ok: true, conversa: c, novas: prep.novas, reuniao: null } };
}
const d = $('Decidir próxima mensagem').first().json;
if (d.ok === false) return { json: { ok: false, erro: d.erro } };
const c = { ...d.conversa };
let texto = d.fixo, chamadas = c.chamadas_ia;
if (!texto && $('Escrever mensagem').isExecuted) {
  chamadas += 1;
  const escrita = $('Escrever mensagem (reserva)').isExecuted ? $('Escrever mensagem (reserva)') : $('Escrever mensagem');
  try { texto = String(JSON.parse(escrita.first().json.candidates[0].content.parts[0].text).mensagem || '').trim(); } catch (e) { texto = ''; }
  // Trava: preço que não está nos serviços, link, mais de 2 perguntas ou texto longo demais → usa o texto reserva.
  // Compara só os dígitos (sem centavos): vale o que está em SERVIÇOS ou o que o próprio lead disse.
  const num = x => x.replace(/,\d{1,2}\b/, '').replace(/\D/g, '');
  const permitidos = new Set([...(d.servicos.match(/R\$\s?[\d.,]+/g) || []), ...c.mensagens.filter(m => m.de === 'lead').flatMap(m => m.texto.match(/\d[\d.,]*/g) || [])].map(num));
  const precoInventado = (texto.match(/R\$\s?[\d.,]+/g) || []).some(p => !permitidos.has(num(p)));
  if (!texto || precoInventado || /https?:\/\//.test(texto) || (texto.match(/\?/g) || []).length > 2 || texto.length > 500) texto = d.reserva;
}
if (!texto) texto = d.reserva;
c.chamadas_ia = chamadas;
c.mensagens = [...c.mensagens, { de: 'agente', texto, t: Date.now() }];
return { json: { ok: true, conversa: c, novas: [texto], reuniao: d.reuniao } };"""

SQL_GRAVAR = """INSERT INTO conversas_teste (id, cenario, auditoria_token, mensagens, dados, classificacao, motivo, fim, chamadas_ia, avaliacao, comentario)
VALUES ($1, $2, nullif($3, ''), $4::jsonb, $5::jsonb, $6, $7, $8::boolean, $9::int, nullif($10, '')::int, nullif($11, ''))
ON CONFLICT (id) DO UPDATE SET mensagens = EXCLUDED.mensagens, dados = EXCLUDED.dados, classificacao = EXCLUDED.classificacao,
  motivo = EXCLUDED.motivo, fim = EXCLUDED.fim, chamadas_ia = EXCLUDED.chamadas_ia,
  avaliacao = EXCLUDED.avaliacao, comentario = EXCLUDED.comentario, atualizada_em = now()
RETURNING id;"""

SQL_REUNIAO = """INSERT INTO reunioes (conversa_id, inicio, fim, estado)
SELECT $1, nullif($2, '')::timestamptz, nullif($2, '')::timestamptz + interval '30 minutes', 'confirmada'
WHERE $2 <> ''
ON CONFLICT DO NOTHING
RETURNING id;"""

F = "$('Finalizar').first().json"
C = F + ".conversa"


def no(nome, tipo, versao, pos, params, **extra):
    n = {"parameters": params, "name": nome, "type": tipo, "typeVersion": versao, "position": pos,
         "id": "qlf-" + "".join(ch for ch in nome.lower() if ch.isalnum())[:30]}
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


def gemini(nome, pos, prompt_expr, temperatura, url=GEMINI_URL):
    return no(nome, "n8n-nodes-base.httpRequest", 4.2, pos, {
        "method": "POST", "url": url, "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth",
        "sendBody": True, "specifyBody": "json",
        "jsonBody": "={{ JSON.stringify({ contents: [{ parts: [{ text: " + prompt_expr + " }] }], generationConfig: { responseMimeType: 'application/json', temperature: " + str(temperatura) + " } }) }}",
        "options": {"timeout": 30000}},
        credentials=GEMINI, onError="continueRegularOutput", retryOnFail=True, maxTries=2, waitBetweenTries=3000)


def google(nome, pos, metodo, url, corpo):
    return no(nome, "n8n-nodes-base.httpRequest", 4.2, pos, {
        "method": metodo, "url": url, "authentication": "predefinedCredentialType", "nodeCredentialType": "googleApi",
        "sendBody": True, "specifyBody": "json", "jsonBody": corpo,
        "options": {"timeout": 20000, "response": {"response": {"fullResponse": True, "neverError": True, "responseFormat": "text", "outputPropertyName": "data"}}}},
        credentials=GOOGLE, onError="continueRegularOutput", alwaysOutputData=True)


GID = "$('Carregar contexto').first().json.google_agenda_id"
# Só consulta o Google numa mensagem do lead e com a agenda configurada.
GOOGLE_LIGADO = "={{ !!" + GID + " && $('Ler pedido').first().json.acao === 'mensagem' }}"
FREEBUSY_URL = "https://www.googleapis.com/calendar/v3/freeBusy"
FREEBUSY_CORPO = ("={{ JSON.stringify({ timeMin: new Date().toISOString(), timeMax: new Date(Date.now() + 22 * 864e5).toISOString(), "
                  "timeZone: 'America/Sao_Paulo', items: [{ id: " + GID + " }] }) }}")
EVENTO_URL = "={{ 'https://www.googleapis.com/calendar/v3/calendars/' + encodeURIComponent(" + GID + ") + '/events' }}"
EVENTO_CORPO = "={{ JSON.stringify($json.evento) }}"
EVENTO_ID = "={{ [String($('Montar evento').first().json.reuniao_id || ''), (() => { try { return JSON.parse($json.data).id || ''; } catch (e) { return ''; } })()] }}"


def html(nome, pos, corpo, status):
    return no(nome, "n8n-nodes-base.respondToWebhook", 1.1, pos, {
        "respondWith": "text", "responseBody": corpo,
        "options": {"responseCode": status, "responseHeaders": {"entries": [
            {"name": "Content-Type", "value": "text/html; charset=utf-8"}, {"name": "Cache-Control", "value": "no-store"},
            {"name": "X-Robots-Tag", "value": "noindex"}]}}})


nodes = [
    # --- página ---
    no("Webhook GET Simulador", "n8n-nodes-base.webhook", 2, [0, 0],
       {"httpMethod": "GET", "path": "qualificador-teste", "responseMode": "responseNode", "options": {}},
       webhookId="boole-qualificador-pagina"),
    sql("Ler auditorias", [220, 0], SQL_PAGINA, "={{ [String($json.query.t || '').slice(0, 80)] }}"),
    code("Montar página", [440, 0], JS_PAGINA.replace("HTML_PAGINA", json.dumps(HTML_PAGINA, ensure_ascii=False))),
    se("Token válido?", [660, 0], "={{ $json.autorizado === true }}"),
    html("Responder página", [880, -100], "={{ $json.html }}", 200),
    html("Responder proibido", [880, 100], "<!DOCTYPE html><meta charset=utf-8><title>Link inválido</title><p style='font-family:sans-serif;text-align:center;margin-top:40vh'>Link inválido.</p>", 403),
    # --- turno ---
    no("Webhook POST Turno", "n8n-nodes-base.webhook", 2, [0, 400],
       {"httpMethod": "POST", "path": "qualificador", "responseMode": "responseNode", "options": {}},
       webhookId="boole-qualificador-turno"),
    code("Ler pedido", [220, 400], JS_LER),
    sql("Carregar contexto", [440, 400], SQL_CONTEXTO, "={{ [$json.t, $json.conversa, $json.auditoria] }}"),
    se("Google ligado?", [550, 550], GOOGLE_LIGADO),
    google("Consultar Google Agenda", [660, 650], "POST", FREEBUSY_URL, FREEBUSY_CORPO),
    code("Preparar turno", [660, 400], JS_PREPARAR_SIM),
    se("Precisa da IA?", [880, 400], "={{ $json.precisa_ia === true }}"),
    gemini("Extrair dados", [1100, 300], "$json.prompt", 0.1),
    se("Extração falhou?", [1210, 150], "={{ !$json.candidates }}"),
    gemini("Extrair dados (reserva)", [1210, 0], "$('Preparar turno').first().json.prompt", 0.1, GEMINI_RESERVA),
    code("Decidir próxima mensagem", [1320, 300], JS_DECIDIR),
    se("Precisa escrever?", [1540, 300], "={{ !!$json.prompt2 }}"),
    gemini("Escrever mensagem", [1760, 200], "$json.prompt2", 0.5),
    se("Escrita falhou?", [1870, 100], "={{ !$json.candidates }}"),
    gemini("Escrever mensagem (reserva)", [1870, -50], "$('Decidir próxima mensagem').first().json.prompt2", 0.5, GEMINI_RESERVA),
    code("Finalizar", [1980, 400], JS_FINALIZAR),
    se("Turno ok?", [2200, 400], "={{ $json.ok === true }}"),
    sql("Gravar conversa", [2420, 300], SQL_GRAVAR,
        "={{ [" + C + ".id, " + C + ".cenario, " + C + ".auditoria_token || '', JSON.stringify(" + C + ".mensagens), JSON.stringify(" + C
        + ".dados), " + C + ".classificacao, " + C + ".motivo || '', String(!!" + C + ".fim), String(" + C + ".chamadas_ia || 0), "
        + "String(" + C + ".avaliacao || ''), " + C + ".comentario || ''] }}"),
    sql("Gravar reunião", [2640, 300], SQL_REUNIAO,
        "={{ [" + C + ".id, " + F + ".reuniao ? " + F + ".reuniao.iso : ''] }}"),
    se("Reunião nova?", [2750, 450], "={{ !!$json.id && !!" + GID + " }}"),
    code("Montar evento", [2860, 550], JS_EVENTO.replace("__TITULO__", "'[TESTE] '").replace("__LEAD__", "''")
         .replace("__CRM__", "'Simulador do BOOLE (conversa ' + c.id + ').'")),
    google("Criar evento", [3080, 550], "POST", EVENTO_URL, EVENTO_CORPO),
    sql("Guardar evento", [3300, 550], SQL_EVENTO, EVENTO_ID),
    no("Responder turno", "n8n-nodes-base.respondToWebhook", 1.1, [2860, 300], {
        "respondWith": "json",
        "responseBody": "={{ JSON.stringify({ ok: true, conversa: " + C + ".id, novas: " + F + ".novas, classificacao: " + C
        + ".classificacao, motivo: " + C + ".motivo, fim: " + C + ".fim, dados: " + C + ".dados, chamadas_ia: " + C
        + ".chamadas_ia, mensagens_agente: " + C + ".mensagens.filter(m => m.de === 'agente').length, reuniao: " + F
        + ".reuniao ? " + F + ".reuniao.rotulo : '', google_ocupados: $('Preparar turno').first().json.google_ocupados, "
        + "erro_google: $('Preparar turno').first().json.erro_google || '', "
        + "evento_google: $('Guardar evento').isExecuted ? ($('Guardar evento').first().json.google_evento_id || 'falhou: ' + String($('Criar evento').first().json.data || '').slice(0, 200)) : '' }) }}",
        "options": {"responseHeaders": {"entries": [{"name": "Cache-Control", "value": "no-store"}]}}}),
    no("Responder erro", "n8n-nodes-base.respondToWebhook", 1.1, [2420, 500], {
        "respondWith": "json", "responseBody": "={{ JSON.stringify({ ok: false, erro: $json.erro || 'Erro.' }) }}",
        "options": {}}),
]


def liga(*destinos):
    return {"main": [[{"node": d, "type": "main", "index": 0} for d in saida] for saida in destinos]}


connections = {
    "Webhook GET Simulador": liga(["Ler auditorias"]),
    "Ler auditorias": liga(["Montar página"]),
    "Montar página": liga(["Token válido?"]),
    "Token válido?": liga(["Responder página"], ["Responder proibido"]),
    "Webhook POST Turno": liga(["Ler pedido"]),
    "Ler pedido": liga(["Carregar contexto"]),
    "Carregar contexto": liga(["Google ligado?"]),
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
    "Turno ok?": liga(["Gravar conversa"], ["Responder erro"]),
    "Gravar conversa": liga(["Gravar reunião"]),
    "Gravar reunião": liga(["Reunião nova?"]),
    "Reunião nova?": liga(["Montar evento"], ["Responder turno"]),
    "Montar evento": liga(["Criar evento"]),
    "Criar evento": liga(["Guardar evento"]),
    "Guardar evento": liga(["Responder turno"]),
}

if __name__ == "__main__":
    wf = {"id": "boole-workflow-qualificador", "name": "Qualificador", "active": True,
          "nodes": nodes, "connections": connections, "settings": {"executionOrder": "v1"},
          "pinData": {}, "staticData": None, "tags": [], "meta": None}
    json.dump(wf, open(sys.argv[1], "w"), ensure_ascii=False, indent=2)
    print("ok", len(nodes), "nós")
