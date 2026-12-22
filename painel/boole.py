"""Leitura do banco do BOOLE para as telas Auditorias, Agente, Nichos e Posts do JUPITER.

Só leitura e só neste computador: roda uma consulta com o psql de dentro do container do Postgres,
numa sessão que não aceita escrita. Não passa pelo n8n, então nada disso fica acessível pela internet.
Na demonstração, BOOLE_DADOS_ARQUIVO aponta para um JSON no mesmo formato.
"""
import json, os, re, subprocess, threading, time

CONTAINER = os.environ.get("BOOLE_DB_CONTAINER", "boole-postgres")
CACHE_S = 10
MIN_ABORDADOS = 10   # a mesma regra do ranking: menos que isso é amostra pequena

SQL = """SELECT jsonb_build_object(
 'auditorias', (SELECT coalesce(jsonb_agg(to_jsonb(a) ORDER BY a.t DESC), '[]') FROM (
    SELECT DISTINCT ON (coalesce(lead_id, token)) lead_id, token, nota, completa, problemas,
           entrada->>'nome' AS nome, entrada->>'cidade' AS cidade, extract(epoch FROM criada_em)::bigint AS t
    FROM auditorias ORDER BY coalesce(lead_id, token), criada_em DESC) a),
 'conversas', (SELECT coalesce(jsonb_agg(to_jsonb(c) ORDER BY c.t DESC), '[]') FROM (
    SELECT lead_id, classificacao, motivo, fim, dados, extract(epoch FROM atualizada_em)::bigint AS t,
      (SELECT coalesce(jsonb_agg(jsonb_build_object('t', extract(epoch FROM x.criado_em)::bigint, 'lead', x.texto_lead,
         'agente', x.resposta, 'rascunho_id', x.rascunho_id, 'erro', x.erro) ORDER BY x.id), '[]')
       FROM agente_turnos x WHERE x.lead_id = conversas_agente.lead_id) AS turnos
    FROM conversas_agente) c),
 'reunioes', (SELECT coalesce(jsonb_agg(jsonb_build_object('lead_id', lead_id, 'inicio', extract(epoch FROM inicio)::bigint,
      'estado', estado, 'google', google_evento_id IS NOT NULL) ORDER BY inicio), '[]') FROM reunioes WHERE lead_id IS NOT NULL),
 'agente_ligado', (SELECT coalesce(bool_or(agente_ligado), false) FROM qualificacao_config),
 'ranking', (SELECT coalesce(jsonb_agg(to_jsonb(r) - 'criado_em' ORDER BY r.posicao), '[]') FROM ranking_nichos r
    WHERE r.semana = (SELECT max(semana) FROM ranking_nichos)),
 'posts', (SELECT coalesce(jsonb_agg(to_jsonb(p) - 'criado_em' ORDER BY p.semana DESC, p.criado_em DESC), '[]') FROM posts_rascunho p
    WHERE p.semana >= current_date - 56),
 'semana', jsonb_build_object(
    'auditorias', (SELECT count(*) FROM auditorias WHERE criada_em > now() - interval '7 days'),
    'landing', (SELECT count(*) FROM pedidos_landing WHERE criado_em > now() - interval '7 days')),
 'landing_total', (SELECT count(*) FROM pedidos_landing),
 'landing_posts', (SELECT count(*) FROM pedidos_landing WHERE origem = 'post'));"""

# Os títulos dos problemas trazem números ("Só 21 avaliações…"); aqui viram o tipo do problema. A ordem importa.
TIPOS_PROBLEMA = [
    (r"não conseguimos abrir|não abre", "Site não abre"),
    (r"lento", "Site lento no celular"),
    (r"https|segurança", "Site sem cadeado de segurança"),
    (r"instagram|redes sociais", "Instagram ou redes fora do perfil"),
    (r"sem site|ausência de site", "Sem site próprio"),
    (r"avaliaç", "Poucas avaliações no Google"),
    (r"^(sem )?nota\b.*maps", "Nota baixa ou ausente no Maps"),
]

_lock = threading.Lock()
_cache = {"t": 0.0, "d": None}


class Indisponivel(RuntimeError):
    pass


def tipo_problema(titulo):
    t = str(titulo or "").lower()
    return next((nome for re_, nome in TIPOS_PROBLEMA if re.search(re_, t)), "Outros")


def consultar():
    """O JSON bruto do banco. Lança Indisponivel com uma frase que o usuário entende."""
    arquivo = os.environ.get("BOOLE_DADOS_ARQUIVO")
    if arquivo:
        try:
            with open(arquivo, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            raise Indisponivel("Não consegui ler o arquivo de demonstração do BOOLE.") from None
    try:
        r = subprocess.run(
            ["docker", "exec", "-i", "-e", "PGOPTIONS=-c default_transaction_read_only=on -c statement_timeout=5000",
             CONTAINER, "psql", "-U", "boole", "-d", "boole", "-X", "-qAt", "-v", "ON_ERROR_STOP=1"],
            input=SQL, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        raise Indisponivel("O banco do BOOLE não respondeu. Confira se o Docker está aberto.") from None
    if r.returncode:
        raise Indisponivel(f"O banco do BOOLE não respondeu. Confira se o container {CONTAINER} está rodando.")
    try:
        return json.loads(r.stdout)
    except ValueError:
        raise Indisponivel("O banco do BOOLE devolveu uma resposta inesperada.") from None


def dados():
    with _lock:   # várias telas abertas viram uma consulta só
        if _cache["d"] is None or time.monotonic() - _cache["t"] > CACHE_S:
            _cache["d"] = consultar()
            _cache["t"] = time.monotonic()
        return _cache["d"]


def limpar_cache():
    with _lock:
        _cache["d"] = None


def montar(d, leads, rascunhos, link=""):
    """Cruza o BOOLE com os leads do painel. Quem manda na etapa do funil é sempre o painel."""
    def do_lead(lid):
        l = leads.get(lid) if lid else None
        return {"id": lid, "nome": l["nome"], "categoria": l.get("categoria", ""), "cidade": l.get("cidade", ""),
                "status": l.get("status", "novo"), "origem": l.get("origem", ""),
                "conversa_com": l.get("conversa_com", "")} if l else None

    auditorias, tipos = [], {}
    for a in d["auditorias"]:
        probs = [p for p in a.get("problemas") or [] if isinstance(p, dict)]
        for t in {tipo_problema(p.get("titulo")) for p in probs}:
            tipos[t] = tipos.get(t, 0) + 1
        auditorias.append({"lead": do_lead(a["lead_id"]), "nome": a.get("nome") or "", "cidade": a.get("cidade") or "",
                           "nota": float(a["nota"]), "completa": a["completa"], "t": a["t"],
                           "problemas": [str(p.get("titulo") or "") for p in probs],
                           "link": link + a["token"] if link else ""})
    conversas = []
    for c in d["conversas"]:
        turnos = [{"t": t["t"], "lead": t["lead"] or "", "agente": t["agente"] or "", "erro": t["erro"] or "",
                   "envio": (rascunhos.get(t["rascunho_id"]) or {}).get("estado", "")} for t in c["turnos"]]
        conversas.append({"lead": do_lead(c["lead_id"]), "classe": c["classificacao"], "motivo": c["motivo"],
                          "fim": c["fim"], "t": c["t"], "turnos": turnos,
                          "coletado": {k: v for k, v in (c.get("dados") or {}).items()
                                       if k in ("ramo", "tem_site", "interesse", "orcamento", "prazo_dias")
                                       and isinstance(v, (str, int, float)) and v != ""}})
    ranking = [r | {"nota": float(r["nota"]), "pequena": r["abordados"] < MIN_ABORDADOS} for r in d["ranking"]]
    return {"auditorias": auditorias,
            "problemas": sorted(tipos.items(), key=lambda x: (x[0] == "Outros", -x[1])),
            "agente_ligado": d["agente_ligado"], "conversas": conversas,
            "reunioes": [{"lead": do_lead(r["lead_id"]), "inicio": r["inicio"], "estado": r["estado"], "google": r["google"]}
                         for r in d["reunioes"]],
            "ranking": ranking, "foco": next((r["nicho"] for r in ranking if not r["pequena"]), None),
            "posts": d["posts"], "semana": d["semana"], "landing_total": d["landing_total"],
            "landing_posts": d["landing_posts"]}
