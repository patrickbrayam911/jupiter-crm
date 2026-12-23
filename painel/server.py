#!/usr/bin/env python3
"""Painel de prospecção (pt-BR) para o Google Maps Scraper Kit.

Servidor local, só biblioteca padrão. Serve o sistema em http://localhost:8090 e conversa com o
motor (docker compose) em http://localhost:8080. As buscas rodam UMA DE CADA VEZ numa fila,
de propósito: buscas paralelas contra o Google aumentam a chance de bloqueio.

Dados (tudo local, em painel/dados/):
  leads.json       base única de leads (CRM), chave = place_id do Google
  buscas/<id>.json cada busca, com os ids dos leads que ela trouxe
  config.json      modelos de mensagem do WhatsApp

Backup: uma cópia compactada de painel/dados/ por dia em painel/backups/ (ou em PAINEL_BACKUP_DIR),
guardando os últimos 30 dias.

    python3 painel/server.py
"""
import base64, csv, datetime, difflib, hashlib, hmac, io, json, os, re, shutil, socket, subprocess, sys, threading, time, unicodedata
import urllib.error, urllib.parse, urllib.request, uuid, webbrowser, zipfile
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, os.pardir, "scripts"))
import scrape as kit  # noqa: E402  (reaproveita req, grid, dedupe, extração de email/redes)
import boole  # noqa: E402  (leitura do banco do BOOLE, para as telas dele)

def carregar_env_local():
    caminho = os.path.join(os.path.dirname(HERE), ".env")
    try:
        with open(caminho, encoding="utf-8") as f:
            for linha in f:
                linha = linha.strip()
                if linha and not linha.startswith("#") and "=" in linha:
                    chave, valor = linha.split("=", 1)
                    os.environ.setdefault(chave.strip(), valor.strip().strip("\"'"))
    except OSError:
        pass


carregar_env_local()
PORT = int(os.environ.get("PAINEL_PORT", "8090"))
# Acesso do n8n do BOOLE (docs/API-BOOLE.md): listener extra no gateway da rede Docker dele,
# com token e só as rotas de leads, candidatos e criação de rascunho. Sem BOOLE_TOKEN no ambiente, esse listener não sobe.
BOOLE_IP = os.environ.get("BOOLE_IP", "172.30.0.1")
BOOLE_MAX_ITENS = 30       # candidatos por consulta e rascunhos por chamada pelo listener do BOOLE
BOOLE_TENTA_A_CADA = 30   # s entre tentativas de bind enquanto a rede Docker do BOOLE não existe
AUDITORIA_LINK = os.environ.get("BOOLE_AUDITORIA_LINK", "").strip()   # começo do link de auditoria do BOOLE (config local)
ORIGENS_LEAD = ("scraping", "landing")
VERSAO = "2.2.0"   # mudou? registre no CHANGELOG.md
DADOS = os.path.join(HERE, "dados")
DIR_BUSCAS = os.path.join(DADOS, "buscas")
ARQ_LEADS = os.path.join(DADOS, "leads.json")
ARQ_CONFIG = os.path.join(DADOS, "config.json")
ARQ_MSGS = os.path.join(DADOS, "mensagens.json")   # envios pela Evolution API e respostas
ARQ_BLOQ = os.path.join(DADOS, "bloqueados.json")  # números que pediram para não receber mensagens
ARQ_RASC = os.path.join(DADOS, "rascunhos.json")   # mensagens preparadas (agente ou painel) esperando aprovação
DIR_ANEXOS = os.path.join(DADOS, "anexos")          # arquivos anexados a rascunhos de resposta (PDF, JPG, PNG)
# Backup diário: fora de painel/dados/ e fora do git. Aponte PAINEL_BACKUP_DIR (no .env) para outro
# disco ou para uma pasta sincronizada se quiser proteção contra perda do HD.
DIR_BACKUP = os.path.abspath(os.path.expanduser(os.environ.get("PAINEL_BACKUP_DIR") or os.path.join(HERE, "backups")))
os.makedirs(DIR_BUSCAS, exist_ok=True)
UA = kit.UA

TAMANHOS = {  # depth, grid, max_time (s)
    "rapida":   {"depth": 1,  "grid": 0, "max_time": 600},
    "padrao":   {"depth": 5,  "grid": 0, "max_time": 900},
    "completa": {"depth": 10, "grid": 0, "max_time": 1200},
    "cidade":   {"depth": 5,  "grid": 3, "max_time": 900},
}
STATUS_LEAD = ["novo", "contatado", "respondeu", "reuniao", "proposta", "fechado", "descartado"]
NOME_STATUS = {"novo": "Novo", "contatado": "Contatado", "respondeu": "Respondeu", "reuniao": "Reunião marcada",
               "proposta": "Proposta enviada", "fechado": "Fechou negócio", "descartado": "Descartado"}
# campos que vêm do Google/site e podem ser atualizados quando o lead aparece de novo numa busca
CAMPOS_CONTATO = ("nome", "categoria", "telefone", "tel_digitos", "tel_tipo", "whatsapp", "whatsapp_origem",
                  "email", "site", "instagram", "facebook", "linkedin", "endereco", "bairro", "cidade", "uf",
                  "cep", "nota", "avaliacoes", "maps", "fechado")

CONFIG_PADRAO = {"templates": [
    {"id": "apresentacao", "nome": "Primeiro contato",
     "texto": "Olá, tudo bem? Encontrei a {nome} no Google Maps aqui em {cidade} e queria conversar rapidinho "
              "sobre uma ideia para trazer mais clientes para vocês. Posso te mandar?"},
    {"id": "sem_site", "nome": "Para quem não tem site", "para": "sem_site",
     "texto": "Oi! Vi a {nome} no Google com ótimas avaliações, mas não encontrei um site de vocês. "
              "Trabalho justamente ajudando {categoria} de {cidade} a aparecer melhor na internet. Posso te mostrar um exemplo?"},
    {"id": "followup", "nome": "Retomar conversa", "followup": True,
     "texto": "Oi, tudo bem? Passando para retomar nosso contato sobre a {nome}. Se ainda fizer sentido, sigo daqui "
              "com você e tiro qualquer dúvida. Se não for o momento, sem problema: é só me avisar que eu não insisto."},
    {"id": "followup_curto", "nome": "Follow-up com saída fácil", "followup": True,
     "texto": "Oi, tudo bem? Te mandei uma mensagem há alguns dias sobre a {nome} aparecer melhor na internet. "
                      "Se tiver interesse, te mostro um exemplo rápido. Se não for o momento, sem problema: é só avisar que eu não insisto."},
], "padrao": "apresentacao", "auto_contatado": True,
   "envio": {"limite": 30, "intervalo": 30},
   "horario": {"inicio": 9, "fim": 18, "dias": [0, 1, 2, 3, 4]}}

lock = threading.RLock()
buscas = {}          # id -> busca
leads = {}           # id -> lead
config = {}
fila = []            # ids de buscas aguardando
fila_cond = threading.Condition(lock)
whatsapp_envios_ativos = set()
mensagens = {}       # key.id da Evolution -> envio acompanhado
bloqueados = {}      # chave do telefone (55 + DDD + 8 finais) -> registro do bloqueio
rascunhos = {}       # id -> rascunho (pendente, enviado, incerto, descartado)


# ── Persistência ────────────────────────────────────────────────────────────────
def _grava(caminho, obj):
    tmp = caminho + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, caminho)

def salvar_busca(b):
    with lock:
        _grava(os.path.join(DIR_BUSCAS, f"{b['id']}.json"), b)

def salvar_leads():
    with lock:
        _grava(ARQ_LEADS, leads)

def salvar_bloqueados():
    with lock:
        _grava(ARQ_BLOQ, bloqueados)

def salvar_rascunhos():
    with lock:
        _grava(ARQ_RASC, rascunhos)

def salvar_config():
    with lock:
        _grava(ARQ_CONFIG, config)

def _le(caminho, padrao):
    try:
        with open(caminho, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return padrao

# ── Backup diário de painel/dados/ ─────────────────────────────────────────────
BACKUP_MANTER = 30         # quantos dias de backup guardar
BACKUP_CICLO = 3600        # segundos entre verificações ("já tem backup de hoje?")
BACKUP_RE = re.compile(r"dados-(\d{4}-\d{2}-\d{2})\.zip")
backup_erro = None         # última falha do backup automático, para avisar na tela


def lista_backups():
    """Backups existentes, do mais novo para o mais antigo."""
    try:
        nomes = os.listdir(DIR_BACKUP)
    except OSError:
        return []
    out = []
    for nome in sorted(nomes, reverse=True):
        m = BACKUP_RE.fullmatch(nome)
        if m:
            st = os.stat(os.path.join(DIR_BACKUP, nome))
            out.append({"arquivo": nome, "dia": m.group(1), "tamanho": st.st_size, "t": st.st_mtime})
    return out


def fazer_backup(agora=None):
    """Compacta os JSON de painel/dados/ em dados-AAAA-MM-DD.zip (um por dia: o de hoje é
    substituído) e apaga os mais antigos que BACKUP_MANTER. Grava em .tmp e troca com os.replace."""
    dia = time.strftime("%Y-%m-%d", time.localtime(agora or time.time()))
    os.makedirs(DIR_BACKUP, exist_ok=True)
    destino = os.path.join(DIR_BACKUP, f"dados-{dia}.zip")
    tmp = destino + ".tmp"
    with lock:  # sem gravações no meio: leads, mensagens e bloqueios ficam coerentes entre si
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for raiz, pastas, arquivos in os.walk(DADOS):
                pastas.sort()
                for nome in sorted(arquivos):
                    if nome.endswith(".json"):
                        c = os.path.join(raiz, nome)
                        z.write(c, os.path.relpath(c, DADOS))
    os.replace(tmp, destino)
    for velho in lista_backups()[BACKUP_MANTER:]:
        os.remove(os.path.join(DIR_BACKUP, velho["arquivo"]))
    return next(b for b in lista_backups() if b["arquivo"] == os.path.basename(destino))


def backup_se_preciso(agora=None):
    """Faz o backup do dia se ainda não existir. Devolve o backup criado ou None."""
    global backup_erro
    hoje = time.strftime("%Y-%m-%d", time.localtime(agora or time.time()))
    if any(b["dia"] == hoje for b in lista_backups()):
        return None
    try:
        b = fazer_backup(agora)
        backup_erro = None
        return b
    except OSError as e:
        backup_erro = f"{time.strftime('%d/%m %H:%M')}: {e}"
        print(f"[backup] falhou: {e}", file=sys.stderr)
        return None


def backups_diarios():
    while True:
        try:
            backup_se_preciso()
        except Exception as e:  # nunca derruba a thread
            print(f"[backup] erro inesperado: {e}", file=sys.stderr)
        time.sleep(BACKUP_CICLO)


def estado_backup():
    bs = lista_backups()
    return {"pasta": DIR_BACKUP, "manter": BACKUP_MANTER, "ultimo": bs[0] if bs else None,
            "total": len(bs), "backups": bs, "erro": backup_erro}



# Pasta do backup completo (automacao/infra/backup-boole.sh). Se não existir, o painel não avisa nada.
DIR_BACKUP_GERAL = os.path.abspath(os.path.expanduser(os.environ.get("JUPITER_BACKUP_DIR") or "~/backups-boole"))
BACKUP_ATRASO = 30 * 3600   # um por dia, com folga
ENVIO_ATRASO = 2 * 3600     # tempo para o envio à nuvem depois do backup


def _segundos_ligado():
    try:
        with open("/proc/uptime") as f:
            return float(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        return float("inf")


def problemas_backup(agora=None):
    """Avisos do Início: backup diário ou envio à nuvem que falhou ou nem rodou. Lista vazia = tudo em dia."""
    agora, out = agora or time.time(), []
    if backup_erro:
        out.append({"tipo": "painel", "titulo": "O backup do painel falhou", "texto": str(backup_erro), "t": None, "comando": ""})
    try:
        nomes = [n for n in os.listdir(DIR_BACKUP_GERAL) if re.fullmatch(r"20\d\d-\d\d-\d\d_\d{6}", n)]
    except OSError:
        return out
    def estado(nome):
        try:
            with open(os.path.join(DIR_BACKUP_GERAL, nome), encoding="utf-8") as f:
                e = json.load(f)
            return e if isinstance(e, dict) and _numero(e.get("em")) else None
        except (OSError, ValueError):
            return None
    ultimo, feito = max(nomes, default=""), 0
    if ultimo:
        try:
            feito = time.mktime(time.strptime(ultimo, "%Y-%m-%d_%H%M%S"))
        except (ValueError, OverflowError):
            pass
    bk, nv = estado(".estado-backup.json"), estado(".estado-nuvem.json")
    ligado = _segundos_ligado() > 1800   # logo depois de ligar o notebook, o backup ainda pode estar rodando
    cmd = "automacao/infra/backup-boole.sh"
    if bk and bk.get("ok") is False and bk["em"] >= feito:
        out.append({"tipo": "backup", "titulo": "O último backup falhou", "texto": str(bk.get("erro") or ""), "t": feito or None, "comando": cmd})
    elif agora - feito > BACKUP_ATRASO and ligado:
        out.append({"tipo": "backup", "titulo": "O backup diário não rodou", "texto": "", "t": feito or None, "comando": cmd})
    if nv:   # só avisa da nuvem depois do primeiro envio
        cmd = "automacao/infra/enviar-nuvem.sh"
        if nv.get("ok") is False:
            out.append({"tipo": "nuvem", "titulo": "O envio ao Google Drive falhou", "texto": str(nv.get("erro") or ""), "t": None, "comando": cmd})
        elif ultimo > str(nv.get("ultimo") or "") and agora - feito > ENVIO_ATRASO and ligado:
            out.append({"tipo": "nuvem", "titulo": "O último backup não foi para o Google Drive", "texto": "", "t": None, "comando": cmd})
    return out


def carregar():
    leads.update(_le(ARQ_LEADS, {}))
    config.update(_le(ARQ_CONFIG, None) or json.loads(json.dumps(CONFIG_PADRAO)))
    mensagens.update(_le(ARQ_MSGS, {}))
    bloqueados.update(_le(ARQ_BLOQ, {}))
    rascunhos.update(_le(ARQ_RASC, {}))
    for nome in os.listdir(DIR_BUSCAS):
        if nome.endswith(".json"):
            b = _le(os.path.join(DIR_BUSCAS, nome), None)
            if b:
                buscas[b["id"]] = b
    # migra o formato antigo (uma busca por arquivo em dados/, com os leads dentro)
    for nome in os.listdir(DADOS):
        caminho = os.path.join(DADOS, nome)
        if not nome.endswith(".json") or caminho in (ARQ_LEADS, ARQ_CONFIG, ARQ_MSGS, ARQ_BLOQ, ARQ_RASC):
            continue
        b = _le(caminho, None)
        if not b or "parametros" not in b:
            continue
        antigos = b.pop("leads", None) or []
        b["lead_ids"] = mesclar_leads(b, antigos)
        buscas[b["id"]] = b
        salvar_busca(b)
        os.remove(caminho)
    for b in buscas.values():
        if b.get("estado") in ("na_fila", "rodando"):  # servidor caiu no meio: recoloca na fila
            b["estado"], b["etapa"] = "na_fila", "Aguardando (retomada após reinício)"
            fila.append(b["id"])
    fila.sort(key=lambda i: buscas[i]["criado_em"])
    migrar_bloqueios()
    migrar_followup()
    migrar_origem()
    salvar_leads()


def migrar_origem():
    """Leads de antes do campo origem vieram todos do scraping (busca, CSV ou cadastro manual)."""
    with lock:
        for l in leads.values():
            if l.get("origem") not in ORIGENS_LEAD:
                l["origem"] = "scraping"


def migrar_followup():
    """Bases antigas: marca o modelo "followup" como de follow-up e acrescenta o segundo texto."""
    if config.get("followup_migrado"):
        return
    with lock:
        tpls = config.setdefault("templates", [])
        for t in tpls:
            if t.get("id") == "followup":
                t["followup"] = True
        if not any(t.get("id") == "followup_curto" for t in tpls):
            tpls.append(dict(next(t for t in CONFIG_PADRAO["templates"] if t["id"] == "followup_curto")))
        config["followup_migrado"] = True
    salvar_config()


# ── Geografia ──────────────────────────────────────────────────────────────────
_municipios = None

def municipios():
    """Municípios do IBGE embutidos (painel/municipios.json): [{n, uf, lat, lon, ddd, cap}].
    Fonte: github.com/kelvins/municipios-brasileiros (códigos e coordenadas do IBGE)."""
    global _municipios
    if _municipios is None:
        with open(os.path.join(HERE, "municipios.json"), encoding="utf-8") as f:
            _municipios = json.load(f)
    return _municipios

def norm(s):
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if not unicodedata.combining(c)).lower().strip()

def _municipio(cidade, uf):
    alvo = norm(cidade)
    return next((m for m in municipios() if m["uf"] == uf and norm(m["n"]) == alvo), None)

def geocodificar(local):
    """'Bairro, Cidade, UF' -> (lat, lon, bbox) restrito ao Brasil, via OpenStreetMap. None se falhar."""
    q = urllib.parse.urlencode({"format": "json", "limit": 1, "countrycodes": "br", "q": local})
    r = urllib.request.Request(f"https://nominatim.openstreetmap.org/search?{q}", headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(r, timeout=20) as resp:
            hits = json.loads(resp.read())
    except Exception:
        return None
    time.sleep(1)  # política do Nominatim: ~1 req/s
    if not hits:
        return None
    return hits[0]["lat"], hits[0]["lon"], hits[0].get("boundingbox")

def localizar(cidade, uf, bairro=""):
    """Centro da busca. Bairro: OpenStreetMap. Cidade: OpenStreetMap (traz os limites, usados no
    modo 'cidade inteira'), com o centro do IBGE como reserva se o OSM estiver fora do ar."""
    if bairro:
        geo = geocodificar(f"{bairro}, {cidade}, {uf}, Brasil")
        if geo:
            return geo
    geo = geocodificar(f"{cidade}, {uf}, Brasil")
    if geo:
        return geo
    m = _municipio(cidade, uf)
    if not m:
        return None
    d = 0.12  # ~13 km para cada lado: caixa aproximada quando não há limites do OSM
    return str(m["lat"]), str(m["lon"]), [m["lat"] - d, m["lat"] + d, m["lon"] - d, m["lon"] + d]


# ── Normalização brasileira ────────────────────────────────────────────────────
def telefone_br(bruto):
    """-> (digitos_com_55, tipo) onde tipo ∈ celular | fixo | 0800 | ''."""
    d = re.sub(r"\D", "", bruto or "")
    if d.startswith(("0800", "0300", "0500", "0900")):
        return d, "0800"
    if d.startswith("55") and len(d) in (12, 13):
        d = d[2:]
    if d.startswith("0") and len(d) in (11, 12):  # 0 + DDD (formato de operadora)
        d = d[1:]
    if len(d) == 11 and d[2] == "9":
        return "55" + d, "celular"
    if len(d) == 10:
        return "55" + d, ("celular" if d[2] in "6789" else "fixo")
    return d, ""

def formata_tel(d55):
    d = d55[2:] if d55.startswith("55") else d55
    if len(d) == 11:
        return f"({d[:2]}) {d[2:7]}-{d[7:]}"
    if len(d) == 10:
        return f"({d[:2]}) {d[2:6]}-{d[6:]}"
    return d55

WA_RE = re.compile(r"(?:wa\.me/|api\.whatsapp\.com/send/?\?phone=|whatsapp\.com/send/?\?phone=|web\.whatsapp\.com/send\?phone=)\+?(\d{10,13})", re.I)

def whatsapp_em(texto):
    for n in WA_RE.findall(texto or ""):
        d, tipo = telefone_br(n)
        if tipo in ("celular", "fixo"):
            return d
    return ""

def _json(s, padrao):
    try:
        return json.loads(s) if s else padrao
    except ValueError:
        return padrao

def id_lead(row):
    if row.get("place_id"):
        return row["place_id"]
    base = f"{row.get('title', '')}|{row.get('address', '')}"
    return "h" + hashlib.sha1(base.encode()).hexdigest()[:20]

def lead_de(row):
    """Linha bruta do motor -> lead enxuto em português."""
    tel_d, tipo = telefone_br(row.get("phone"))
    end = _json(row.get("complete_address"), {}) or {}
    endereco = row.get("address", "")
    titulo = row.get("title", "")
    if titulo and endereco.startswith(titulo + " - "):
        endereco = endereco[len(titulo) + 3:]
    cep = end.get("postal_code") or (re.search(r"\d{5}-?\d{3}", endereco) or [""])[0]
    uf = end.get("state", "")
    m = re.search(r"-\s*([A-Z]{2})\b", endereco)
    if m and (not uf or len(uf) != 2):
        uf = m.group(1)
    try:
        nota = float(row.get("review_rating") or 0)
    except ValueError:
        nota = 0.0
    try:
        avaliacoes = int(float(row.get("review_count") or 0))
    except ValueError:
        avaliacoes = 0
    wa = whatsapp_em(row.get("order_online", "")) or whatsapp_em(row.get("reservations", ""))
    origem = "maps" if wa else ""
    if not wa and tipo == "celular":
        wa, origem = tel_d, "telefone"
    st = (row.get("status") or "").lower()
    return {
        "id": id_lead(row),
        "nome": titulo,
        "categoria": row.get("category", ""),
        "telefone": formata_tel(tel_d) if tipo in ("celular", "fixo") else (row.get("phone") or ""),
        "tel_digitos": tel_d,
        "tel_tipo": tipo,
        "whatsapp": wa,
        "whatsapp_origem": origem,
        "email": row.get("emails", ""),
        "site": row.get("website", ""),
        "instagram": "", "facebook": "", "linkedin": "",
        "endereco": endereco,
        "bairro": end.get("borough", ""),
        "cidade": end.get("city", ""),
        "uf": uf,
        "cep": cep,
        "nota": nota,
        "avaliacoes": avaliacoes,
        "maps": row.get("link", ""),
        "fechado": "permanently" in st or "permanentemente" in st,
    }

def mesclar_leads(busca, novos):
    """Junta leads de uma busca na base. Lead que já existe: atualiza contato, mantém status,
    anotações e histórico. Devolve os ids na ordem da busca."""
    agora, ids = time.time(), []
    with lock:
        for n in novos:
            lid = n.get("id") or id_lead({"place_id": n.get("place_id"), "title": n.get("nome"), "address": n.get("endereco")})
            atual = leads.get(lid)
            if atual:
                editados = set(atual.get("editados") or [])
                if "whatsapp" in editados:
                    editados.add("whatsapp_origem")
                for k in CAMPOS_CONTATO:
                    if k not in editados and n.get(k) not in (None, ""):   # edição manual vence a busca
                        atual[k] = n[k]
                if busca["id"] not in atual["buscas"]:
                    atual["buscas"].append(busca["id"])
            else:
                lead = {k: n.get(k, "") for k in CAMPOS_CONTATO}
                lead.update(id=lid, status=n.get("status") or "novo", obs=n.get("obs", ""), origem="scraping",
                            buscas=[busca["id"]], criado_em=agora, atualizado_em=agora, ultimo_contato=None,
                            nicho=", ".join(busca["parametros"]["nichos"]),
                            historico=[{"t": agora, "tipo": "criado",
                                        "txt": f"Encontrado na busca “{', '.join(busca['parametros']['nichos'])}”"}])
                if lead["obs"]:
                    lead["historico"].append({"t": agora, "tipo": "nota", "txt": lead["obs"]})
                if lead_bloqueado(lead):
                    lead["status"] = "descartado"
                    lead["historico"].append({"t": agora, "tipo": "nota",
                                              "txt": "Número bloqueado: pediu para não receber mensagens"})
                leads[lid] = lead
            if lid not in ids:
                ids.append(lid)
    return ids


# ── Enriquecimento a partir do site (emails, WhatsApp, redes) ──────────────────
CONTATO_RE = re.compile(r"contato|fale|sobre|quem-somos|quem_somos|atendimento|contact|about", re.I)
CAMINHOS = ("/contato", "/fale-conosco", "/sobre", "/quem-somos", "/contact")

def links_contato(html, base):
    if not base.startswith(("http://", "https://")):
        base = "http://" + base
    host, out = kit._host(base), []
    for href, txt in kit.HREF_RE.findall(html or ""):
        if not CONTATO_RE.search(href + " " + txt):
            continue
        url = urllib.parse.urldefrag(urllib.parse.urljoin(base, href.strip()))[0]
        if url.startswith(("http://", "https://")) and kit._host(url) == host and url not in out:
            out.append(url)
    for p in CAMINHOS:
        url = urllib.parse.urljoin(base, p)
        if len(out) < 3 and url not in out:
            out.append(url)
    return out[:3]

HOSTS_NAO_SITE = ("instagram.com", "facebook.com", "wa.me", "whatsapp.com", "linktr.ee")


def site_proprio(site):
    """Tem site de verdade? Link de rede social, WhatsApp ou Linktree no lugar do site não conta."""
    return bool(site) and not any(h in site for h in HOSTS_NAO_SITE)


def enriquecer(lead, redes):
    site = lead["site"]
    if not site_proprio(site):
        # o "site" é na verdade uma rede social / link de WhatsApp: aproveita direto
        if "instagram.com" in site: lead["instagram"] = site
        elif "facebook.com" in site: lead["facebook"] = site
        wa = whatsapp_em(site)
        if wa: lead["whatsapp"], lead["whatsapp_origem"] = wa, "site"
        return
    home = kit._fetch_cached(site)
    if not home:
        return
    wa = whatsapp_em(home)
    if wa and (not lead["whatsapp"] or lead["whatsapp_origem"] == "telefone"):
        lead["whatsapp"], lead["whatsapp_origem"] = wa, "site"
    if redes:
        for k, v in kit._find_socials(home).items():
            lead[k] = lead[k] or v
    if not lead["email"]:
        achados = kit.extract_emails(home, site)
        if not achados:
            paginas = "".join(kit._fetch_html(u, timeout=8) for u in links_contato(home, site))
            achados = kit.extract_emails(paginas, site)
            if not lead["whatsapp"]:
                wa = whatsapp_em(paginas)
                if wa: lead["whatsapp"], lead["whatsapp_origem"] = wa, "site"
        lead["email"] = ", ".join(achados)


# ── Execução das buscas ────────────────────────────────────────────────────────
class Cancelada(Exception):
    pass

def atualizar(b, **kw):
    with lock:
        b.update(kw)
        b["atualizado_em"] = time.time()

# O motor (gosom v1.18.1) às vezes desiste por inatividade ("exiting because of inactivity", ~4 min
# sem progresso) e deixa o job em "working" para sempre. O CSV parcial continua em /download, então
# o painel acompanha as linhas e, se elas param de crescer, fica com o que já foi coletado.
MOTOR_CONSULTA = 5          # s entre consultas ao status do job
MOTOR_CSV_A_CADA = 30       # s entre downloads do CSV parcial enquanto o job roda
MOTOR_SEM_PROGRESSO = 360   # s sem linha nova com o job em "working": o motor parou
MOTOR_PENDENTE_MAX = 300    # s com o job em "pending": a fila do motor travou
MOTOR_CONTAINER = os.environ.get("MOTOR_CONTAINER", "gmaps-scraper")   # container_name do docker-compose.yml
MOTOR_VOLTA_MAX = 120       # s esperando a API do motor responder depois do restart

def baixar_csv(jid):
    """Linhas que o motor já gravou para o job (parcial enquanto ele roda). [] se ainda não há arquivo."""
    try:
        _, raw = kit.req("GET", f"/api/v1/jobs/{jid}/download")
    except urllib.error.HTTPError:
        return []
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8", "replace"))))

def reiniciar_motor(b):
    """`docker restart` no container do motor e espera a API voltar. Roda no trabalhador da fila,
    então nenhuma outra busca está usando o motor. Devolve True se ele voltou."""
    atualizar(b, etapa="O motor travou: reiniciando…")
    try:
        r = subprocess.run(["docker", "restart", MOTOR_CONTAINER], capture_output=True, timeout=90)
        if r.returncode != 0:
            return False
    except (OSError, subprocess.SubprocessError):
        return False
    inicio = time.time()
    while time.time() - inicio < MOTOR_VOLTA_MAX:
        try:
            kit.req("GET", "/api/v1/jobs")
            return True
        except Exception:
            time.sleep(3)
    return False

def depois_do_restart(ok):
    return ("Reiniciei o motor automaticamente." if ok else
            f"Não consegui reiniciar o motor sozinho; antes da próxima busca rode: docker restart {MOTOR_CONTAINER}.")

def rodar_job(b, corpo, rotulo, tentativa=1):
    _, raw = kit.req("POST", "/api/v1/jobs", corpo)
    jid = json.loads(raw).get("id")
    if not jid:
        raise RuntimeError("O motor não devolveu id do job.")
    with lock:
        b["jobs_motor"].append(jid)
    base = b.get("parcial") or 0          # linhas de regiões anteriores (busca em grade)
    inicio = time.time()
    trabalhando_desde = ultima_linha = ultimo_csv = None
    n = 0
    while True:
        if b.get("cancelar"):
            raise Cancelada()
        _, raw = kit.req("GET", f"/api/v1/jobs/{jid}")
        st = json.loads(raw).get("Status")
        agora = time.time()
        atualizar(b, etapa=f"{rotulo} — {int(agora - inicio)}s")
        if st == "ok":
            return baixar_csv(jid)
        if st == "failed":
            raise RuntimeError("O Google recusou a busca (possível bloqueio temporário). Espere alguns minutos.")
        if st == "pending":
            if agora - inicio > MOTOR_PENDENTE_MAX:
                # a fila do motor travou (job anterior preso em "working"): reinicia e tenta uma vez de novo
                with lock:
                    b["jobs_motor"].remove(jid)
                try:
                    kit.req("DELETE", f"/api/v1/jobs/{jid}")
                except Exception:
                    pass
                ok = reiniciar_motor(b)
                if ok and tentativa == 1:
                    with lock:
                        b["avisos"].append("A fila do motor estava travada; reiniciei o motor e refiz a busca.")
                    return rodar_job(b, corpo, rotulo, tentativa=2)
                raise RuntimeError("O motor não começou a busca: a fila dele travou. " + depois_do_restart(ok)
                                   + " Depois clique em Repetir.")
        else:
            if trabalhando_desde is None:
                trabalhando_desde = ultima_linha = agora
            if ultimo_csv is None or agora - ultimo_csv >= MOTOR_CSV_A_CADA:
                ultimo_csv = agora
                parciais = baixar_csv(jid)
                if len(parciais) != n:
                    n, ultima_linha = len(parciais), agora
                    atualizar(b, parcial=base + n)
            parou = agora - ultima_linha > MOTOR_SEM_PROGRESSO
            if parou or agora - inicio > corpo["max_time"] + 300:
                linhas = baixar_csv(jid)
                ok = reiniciar_motor(b)   # o job fica preso em "working" e seguraria a próxima busca
                if not linhas:
                    raise RuntimeError("O motor parou sem trazer resultados. " + depois_do_restart(ok)
                                       + " Clique em Repetir.")
                with lock:
                    b["avisos"].append(f"O motor parou no meio da busca; aproveitei os {len(linhas)} resultados "
                                       f"que ele já tinha coletado. {depois_do_restart(ok)}")
                return linhas
        time.sleep(MOTOR_CONSULTA)

def recuperar_do_motor(b):
    """Junta o que os jobs desta busca já gravaram no motor, sem nova ida ao Google
    (busca que deu erro ou foi cancelada porque o motor parou no meio)."""
    atualizar(b, estado="rodando", etapa="Recuperando o que o motor já tinha coletado…",
              iniciado_em=time.time(), parcial=0)
    linhas = []
    for jid in list(b.get("jobs_motor", [])):
        if b.get("cancelar"):
            raise Cancelada()
        linhas = kit.dedupe(linhas + baixar_csv(jid))
    if not linhas:
        raise RuntimeError("O motor não tem nenhum resultado guardado para esta busca. Use Repetir.")
    with lock:
        b["avisos"].append(f"Recuperado do motor: {len(linhas)} resultados que já tinham sido coletados.")
    atualizar(b, parcial=len(linhas))
    return linhas

def buscar_no_maps(b, p, t):
    atualizar(b, estado="rodando", etapa="Localizando a cidade no mapa…", iniciado_em=time.time(), parcial=0)
    geo = localizar(p["cidade"], p["uf"], p.get("bairro"))
    if not geo:
        raise RuntimeError(f"Não encontrei \"{p['cidade']} - {p['uf']}\" no mapa.")
    lat, lon, bbox = geo
    onde = f"{p['bairro']}, {p['cidade']} - {p['uf']}" if p.get("bairro") else f"{p['cidade']} - {p['uf']}"
    corpo = {"name": f"painel:{b['id'][:8]}", "keywords": [f"{n} em {onde}" for n in p["nichos"]],
             "lang": "pt", "zoom": 15, "lat": str(lat), "lon": str(lon), "fast_mode": False,
             "radius": 3000 if p.get("bairro") else 10000,
             "depth": t["depth"], "email": True, "max_time": t["max_time"]}
    usa_grid = t["grid"] and bbox and not p.get("bairro")
    celulas = kit.grid_cells(bbox, t["grid"]) if usa_grid else [None]
    linhas = []
    for i, cel in enumerate(celulas, 1):
        rotulo = (f"Buscando no Google Maps — região {i}/{len(celulas)}" if len(celulas) > 1
                  else "Buscando no Google Maps")
        atualizar(b, progresso={"atual": i - 1, "total": len(celulas), "fase": "maps"})
        try:
            novas = rodar_job(b, dict(corpo, **cel) if cel else corpo, rotulo)
        except Cancelada:
            raise
        except Exception as e:
            if len(celulas) == 1:
                raise
            with lock:
                b["avisos"].append(f"Região {i} pulada: {e}")
            continue
        linhas = kit.dedupe(linhas + novas)
        atualizar(b, parcial=len(linhas))
    if usa_grid:
        linhas = [r for r in linhas if kit.in_bbox(r, bbox)]
    return linhas

def executar(b):
    p = b["parametros"]
    t = TAMANHOS[p["tamanho"]]
    linhas = recuperar_do_motor(b) if b.get("recuperar") else buscar_no_maps(b, p, t)
    novos = [lead_de(r) for r in linhas]
    if p.get("sem_site"):   # "Só me interessa quem não tem site"
        fora = sum(1 for l in novos if site_proprio(l["site"]))
        novos = [l for l in novos if not site_proprio(l["site"])]
        if fora:
            with lock:
                b["avisos"].append(f"{fora} empresas com site próprio ficaram de fora (filtro “só quem não tem site”).")

    com_site = [l for l in novos if l["site"]]
    feitos = 0
    atualizar(b, etapa=f"Visitando sites atrás de e-mail e WhatsApp — 0/{len(com_site)}",
              progresso={"atual": 0, "total": len(com_site), "fase": "sites"})
    with ThreadPoolExecutor(max_workers=8) as ex:
        for _ in ex.map(lambda l: enriquecer(l, p.get("redes", True)), com_site):
            feitos += 1
            if b.get("cancelar"):
                raise Cancelada()
            atualizar(b, etapa=f"Visitando sites atrás de e-mail e WhatsApp — {feitos}/{len(com_site)}",
                      progresso={"atual": feitos, "total": len(com_site), "fase": "sites"})
    ids = mesclar_leads(b, novos)
    ja_tinha = sum(1 for i in ids if len(leads[i]["buscas"]) > 1)
    atualizar(b, lead_ids=ids, novos=len(ids) - ja_tinha, estado="concluida", etapa="Concluída",
              concluido_em=time.time(), progresso=None)
    salvar_leads()

def trabalhador():
    while True:
        with fila_cond:
            while not fila:
                fila_cond.wait()
            bid = fila.pop(0)
            b = buscas.get(bid)
        if not b or b.get("cancelar"):
            continue
        try:
            executar(b)
        except Cancelada:
            atualizar(b, estado="cancelada", etapa="Cancelada", progresso=None)
        except urllib.error.HTTPError as e:
            atualizar(b, estado="erro", progresso=None,
                      etapa=f"O motor recusou a busca (HTTP {e.code}: {e.read().decode(errors='replace')[:200]})")
        except urllib.error.URLError as e:
            atualizar(b, estado="erro", progresso=None,
                      etapa=f"Motor fora do ar ({e.reason}). Abra o Docker e rode: docker compose up -d")
        except Exception as e:
            atualizar(b, estado="erro", etapa=str(e), progresso=None)
        b.pop("recuperar", None)
        salvar_busca(b)


# ── Visões para a API ──────────────────────────────────────────────────────────
def resumo_busca(b):
    ls = [leads[i] for i in b.get("lead_ids", []) if i in leads]
    out = {k: b.get(k) for k in ("id", "parametros", "estado", "etapa", "progresso", "criado_em",
                                 "iniciado_em", "concluido_em", "avisos", "parcial", "novos", "agenda_id")}
    out.update(total=len(ls),
               com_whatsapp=sum(1 for l in ls if l["whatsapp"]),
               com_email=sum(1 for l in ls if l["email"]),
               sem_site=sum(1 for l in ls if not l["site"]),
               posicao_fila=(fila.index(b["id"]) + 1) if b["id"] in fila else 0,
               # erro ou cancelada depois de passar pelo motor: dá para buscar lá o que já foi coletado
               recuperavel=b["estado"] in ("erro", "cancelada") and bool(b.get("jobs_motor")))
    return out

def lead_publico(l, taxas=None):
    pts, por = pontuacao(l, taxas)
    return ({k: v for k, v in l.items() if k != "historico"}
            | {"n_hist": len(l.get("historico", [])), "bloqueado": lead_bloqueado(l),
               "score": pts, "score_motivos": por, "sem_site": not site_proprio(l.get("site"))})

def painel_inicio():
    with lock:
        ls = list(leads.values())
        por_status = {s: 0 for s in STATUS_LEAD}
        for l in ls:
            por_status[l["status"]] = por_status.get(l["status"], 0) + 1
        def top(campo, n=8):
            c = {}
            for l in ls:
                if l.get(campo):
                    c[l[campo]] = c.get(l[campo], 0) + 1
            return sorted(c.items(), key=lambda x: -x[1])[:n]
        eventos = []
        for l in ls:
            for e in l.get("historico", []):
                if e["tipo"] != "criado":
                    eventos.append(e | {"lead": l["id"], "nome": l["nome"]})
        eventos.sort(key=lambda e: -e["t"])
        semana = time.time() - 7 * 86400
        return {
            "total": len(ls),
            "com_whatsapp": sum(1 for l in ls if l["whatsapp"]),
            "com_email": sum(1 for l in ls if l["email"]),
            "sem_site": sum(1 for l in ls if not l["site"]),
            "por_status": por_status,
            "contatos_semana": sum(1 for e in eventos if e["t"] >= semana and e["tipo"] == "whatsapp"),
            "novos_semana": sum(1 for l in ls if l["criado_em"] >= semana),
            "cidades": top("cidade"), "bairros": top("bairro"), "categorias": top("categoria"),
            "eventos": eventos[:12],
            "buscas_ativas": sum(1 for b in buscas.values() if b["estado"] in ("rodando", "na_fila")),
        }

def _numero(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v   # v == v descarta NaN

def validar_auditoria(a):
    """Valida o {"auditoria": {...}} do BOOLE. Devolve (auditoria limpa, None) ou (None, mensagem de erro)."""
    if not isinstance(a, dict):
        return None, "auditoria deve ser um objeto JSON."
    extras = set(a) - {"nota", "link", "gerada_em", "resumo"}
    if extras:
        return None, f"auditoria: campo(s) não aceito(s): {', '.join(sorted(extras))}."
    nota, link, gerada, resumo = a.get("nota"), a.get("link"), a.get("gerada_em"), a.get("resumo", "")
    if not _numero(nota) or not 0 <= nota <= 10:
        return None, "auditoria.nota deve ser um número de 0 a 10."
    if abs(round(nota, 1) - nota) > 1e-9:
        return None, "auditoria.nota aceita no máximo uma casa decimal (ex.: 6.5)."
    if not AUDITORIA_LINK:
        return None, "auditoria: o CRM não tem BOOLE_AUDITORIA_LINK configurado."
    if (not isinstance(link, str) or not link.startswith(AUDITORIA_LINK) or len(link) == len(AUDITORIA_LINK)
            or len(link) > 500 or any(c.isspace() or c in '"<>\\' for c in link)):
        return None, f"auditoria.link deve começar por {AUDITORIA_LINK} (com o token da auditoria depois)."
    if not _numero(gerada) or not 1_000_000_000 <= gerada <= time.time() + 86400:
        return None, "auditoria.gerada_em deve ser um timestamp Unix em segundos (ex.: 1765900000)."
    if not isinstance(resumo, str) or len(resumo) > 500:
        return None, "auditoria.resumo deve ser um texto de até 500 caracteres."
    return {"nota": round(float(nota), 1), "link": link, "gerada_em": int(gerada), "resumo": resumo.strip()}, None

def registrar(l, tipo, txt):
    agora = time.time()
    l.setdefault("historico", []).append({"t": agora, "tipo": tipo, "txt": txt})
    l["atualizado_em"] = agora
    if tipo == "whatsapp":
        l["ultimo_contato"] = agora

def motor_ok():
    try:
        kit.req("GET", "/api/v1/jobs")
        return True
    except Exception:
        return False


class EvolutionTimeout(RuntimeError):
    """A requisição saiu, mas a resposta não chegou a tempo: o resultado é desconhecido."""


MSG_SEM_WHATSAPP = ("Este número não tem WhatsApp. Nada foi enviado nem registrado. "
                    "Descarte o rascunho (ou pule o lead) e, se quiser, ligue ou mande e-mail.")


def erro_evolution(codigo, corpo):
    """Texto do erro da Evolution para quem está usando. Número sem WhatsApp vem como HTTP 400
    com "exists": false no corpo (v2.3.8)."""
    if codigo == 400 and re.search(r'"exists"\s*:\s*false', corpo or ""):
        return MSG_SEM_WHATSAPP
    return f"Evolution API retornou erro HTTP {codigo}."


def evolution_request(method, path, body=None, timeout=15):
    base = os.environ.get("EVOLUTION_API_URL", "http://127.0.0.1:8081").rstrip("/")
    key = os.environ.get("EVOLUTION_API_KEY", "")
    if not key:
        raise RuntimeError("Configure EVOLUTION_API_KEY no arquivo .env.")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"apikey": key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            corpo = e.read().decode("utf-8", "replace")
        except Exception:
            corpo = ""
        raise RuntimeError(erro_evolution(e.code, corpo)) from None
    except TimeoutError:
        raise EvolutionTimeout("Evolution API não respondeu a tempo.") from None
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError):
            raise EvolutionTimeout("Evolution API não respondeu a tempo.") from None
        raise RuntimeError(f"Falha de conexão com a Evolution API: {e.reason}.") from None


def evolution_estado():
    instancia = os.environ.get("EVOLUTION_INSTANCE", "aragon")
    try:
        data = evolution_request("GET", f"/instance/connectionState/{urllib.parse.quote(instancia)}")
        state = (data.get("instance") or {}).get("state") or data.get("state") or "desconectado"
        return {"conectado": state == "open", "estado": state}
    except Exception as e:
        return {"conectado": False, "estado": "indisponível", "erro": str(e)}


# ── Conferir se o número tem WhatsApp ───────────────────────────────────────────
# Mensagem para número sem WhatsApp não chega e pesa contra o número que envia. A Evolution
# pergunta ao WhatsApp (sem mandar nada) e o painel guarda em lead["wa_check"]. Telefone fixo
# sem WhatsApp cadastrado também é conferido: muita empresa usa WhatsApp Business no fixo.
WA_VALIDADE = 60 * 86400          # confere de novo depois de 60 dias
WA_LOTE_MAX = 50                  # números por consulta (lotes pequenos, sem varrer a base inteira)


def numero_para_checar(l):
    """O número que vale conferir: o WhatsApp, ou o telefone quando ainda não há WhatsApp."""
    for campo in ("whatsapp", "tel_digitos"):
        d = re.sub(r"\D", "", str(l.get(campo) or ""))
        if 12 <= len(d) <= 13 and d.startswith("55"):
            return d
    return ""


def precisa_checar_wa(l, agora=None):
    num = numero_para_checar(l)
    w = l.get("wa_check") or {}
    return bool(num) and l.get("status") in ("novo", "contatado") and not lead_bloqueado(l) and not l.get("fechado") \
        and (w.get("numero") != num or (agora or time.time()) - w.get("t", 0) > WA_VALIDADE)


def sem_whatsapp(l):
    """True se a última conferência diz que o WhatsApp do lead não existe."""
    w = l.get("wa_check") or {}
    return w.get("existe") is False and w.get("numero") == re.sub(r"\D", "", str(l.get("whatsapp") or ""))


def checar_numeros(numeros):
    """{número: True/False} perguntando à Evolution. Erro de conexão sobe como RuntimeError."""
    inst = urllib.parse.quote(os.environ.get("EVOLUTION_INSTANCE", "aragon"))
    out = {}
    for i in range(0, len(numeros), WA_LOTE_MAX):
        resp = evolution_request("POST", f"/chat/whatsappNumbers/{inst}", {"numbers": numeros[i:i + WA_LOTE_MAX]}, timeout=30)
        for r in resp if isinstance(resp, list) else []:
            num = re.sub(r"\D", "", str(r.get("number") or ""))
            if num:
                out[num] = bool(r.get("exists"))
    return out


def conferir_whatsapp(ids):
    """Confere os leads dados (só os que precisam). Devolve contagens. Sobe RuntimeError sem a Evolution."""
    agora = time.time()
    with lock:
        alvo = {lid: numero_para_checar(leads[lid]) for lid in ids if lid in leads and precisa_checar_wa(leads[lid], agora)}
    if not alvo:
        return {"conferidos": 0, "sem_whatsapp": 0, "recuperados": 0}
    res = checar_numeros(sorted(set(alvo.values())))
    sem, recup = 0, 0
    with lock:
        for lid, num in alvo.items():
            l = leads.get(lid)
            if not l or num not in res:
                continue
            existe = res[num]
            l["wa_check"] = {"t": agora, "numero": num, "existe": existe}
            if existe and not l.get("whatsapp"):
                l["whatsapp"], l["whatsapp_origem"] = num, "verificado"
                registrar(l, "nota", "WhatsApp encontrado no telefone (conferido pela Evolution)")
                recup += 1
            elif not existe and l.get("whatsapp") == num:
                registrar(l, "nota", "Este número não tem WhatsApp (conferido pela Evolution)")
                sem += 1
    salvar_leads()
    return {"conferidos": len(alvo), "sem_whatsapp": sem, "recuperados": recup}


def conferir_antes(ids):
    """Melhor esforço antes de criar rascunho: sem a Evolution, segue sem conferir."""
    try:
        conferir_whatsapp(ids)
    except RuntimeError:
        pass


def conferir_lote(n=WA_LOTE_MAX):
    """Confere até n leads em Novo ou Contatado ainda sem conferência, os de maior pontuação primeiro."""
    if not evolution_estado().get("conectado"):
        return 409, {"erro": "WhatsApp não conectado. Conecte pela fila de envio antes de conferir os números."}
    with lock:
        taxas = taxas_nicho()
        ids = [l["id"] for l in sorted((l for l in leads.values() if precisa_checar_wa(l)),
                                       key=lambda l: -score_lead(l, taxas))][:max(1, min(WA_LOTE_MAX, int(n or WA_LOTE_MAX)))]
    try:
        r = conferir_whatsapp(ids)
    except RuntimeError as e:
        return 502, {"erro": str(e)}
    with lock:
        r["pendentes"] = sum(1 for l in leads.values() if precisa_checar_wa(l))
    return 200, r


def evolution_conectar():
    instancia = os.environ.get("EVOLUTION_INSTANCE", "aragon")
    nome = urllib.parse.quote(instancia)
    try:
        evolution_request("POST", "/instance/create", {"instanceName": instancia, "integration": "WHATSAPP-BAILEYS"})
    except RuntimeError as e:
        # Instância já existe: a v2.3.8 responde 403 ("name already in use"), versões antigas 409.
        # Se o 403 for de chave errada, o /instance/connect abaixo falha com o erro certo.
        if "HTTP 409" not in str(e) and "HTTP 403" not in str(e):
            raise
    return evolution_request("GET", f"/instance/connect/{nome}")


# ── Acompanhamento das mensagens enviadas (consulta periódica à Evolution) ──────
# Na v2.3.8 as conversas são gravadas com JID "@lid", não com o telefone. Por isso
# guardamos o key.id no envio, achamos esse registro e dele tiramos o JID da conversa.
# A API ignora where.key.fromMe=false e filtro de data: filtramos aqui.
MSG_JANELA = 14 * 86400          # acompanha por 14 dias após o envio
MSG_CICLO = 30                   # segundos entre ciclos
STATUS_NUM = {0: "ERROR", 1: "PENDING", 2: "SERVER_ACK", 3: "DELIVERY_ACK", 4: "READ", 5: "PLAYED"}
STATUS_RANK = {"ERROR": -1, "PENDING": 0, "SERVER_ACK": 1, "DELIVERY_ACK": 2, "READ": 3, "PLAYED": 3}
STATUS_MSG = {"ERROR": "erro", "PENDING": "enviando", "SERVER_ACK": "enviada",
              "DELIVERY_ACK": "entregue", "READ": "lida", "PLAYED": "lida"}
# Pedido para parar: bloqueia o número. Recusa educada ("não tenho interesse", "não, obrigado")
# não entra aqui: vira a classe "recusa" e o lead é descartado, sem bloquear (ver CLASSES).
# "Sair" só conta como pedido quando a pessoa fala de si ("quero sair", "sair da lista"): sozinho pega
# frases como "sinto muito de você sair daqui" (depoimento enviado por um cliente).
OPTOUT_RE = re.compile(r"\b(pare|parar|para de|(quero|queria|gostaria de|pode me|me deixa|vou) sair|sair d[ae]ss?[ae]? (lista|grupo|contato)"
                       r"|me (tira|tire|exclu\w*)|remov\w*|descadastr\w*|nao (quero|me (mande|envie|chame|procure|incomode))"
                       r"|stop|bloque\w*)\b")
msgs_acordar = threading.Event()


def avisar(titulo, texto):
    """Aviso na área de trabalho (Linux: notify-send ou gdbus; macOS: osascript). Melhor esforço: se
    não houver como avisar, segue em silêncio. PAINEL_AVISOS=0 no .env desliga."""
    if os.environ.get("PAINEL_AVISOS", "1") == "0":
        return
    gv = lambda t: "'" + str(t).replace("\\", "\\\\").replace("'", "\\'") + "'"   # texto como string GVariant
    if sys.platform.startswith("linux") and shutil.which("notify-send"):
        cmd = ["notify-send", "-a", "JUPITER", "-i", "mail-message-new", titulo, texto]
    elif sys.platform.startswith("linux") and shutil.which("gdbus"):   # já vem com o GNOME e o GLib
        cmd = ["gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications",
               "--object-path", "/org/freedesktop/Notifications", "--method", "org.freedesktop.Notifications.Notify",
               "JUPITER", "0", "mail-message-new", gv(titulo), gv(texto), "[]", "{}", "10000"]
    elif sys.platform == "darwin" and shutil.which("osascript"):
        cmd = ["osascript", "-e", "on run argv", "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
               "-e", "end run", titulo, texto]
    else:
        return
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def salvar_mensagens():
    with lock:
        _grava(ARQ_MSGS, mensagens)


def _status_evo(s):
    s = STATUS_NUM.get(s, s) if isinstance(s, int) else str(s or "").upper()
    return s if s in STATUS_RANK else ""


def _texto_evo(rec):
    m = rec.get("message") or {}
    if isinstance(m.get("conversation"), str):
        return m["conversation"]
    for tipo in ("extendedTextMessage", "imageMessage", "videoMessage", "documentMessage", "documentWithCaptionMessage"):
        sub = m.get(tipo) or {}
        if tipo == "documentWithCaptionMessage":   # documento com legenda vem embrulhado
            sub = ((sub.get("message") or {}).get("documentMessage")) or {}
        if sub.get("text") or sub.get("caption"):
            return sub.get("text") or sub.get("caption")
        if sub.get("fileName"):
            return f"[arquivo: {sub['fileName']}]"
    return f"[{rec.get('messageType') or 'mídia'}]"


def _registros_evo(data):
    m = data.get("messages", data) if isinstance(data, dict) else data
    recs = m.get("records", []) if isinstance(m, dict) else m
    return [r for r in recs or [] if isinstance(r, dict) and isinstance(r.get("key"), dict)]


def _busca_evo(where=None, por_pagina=50):
    inst = urllib.parse.quote(os.environ.get("EVOLUTION_INSTANCE", "aragon"))
    corpo = {"page": 1, "offset": por_pagina}
    if where is not None:
        corpo["where"] = where
    return _registros_evo(evolution_request("POST", f"/chat/findMessages/{inst}", corpo))


def eh_optout(texto):
    return bool(OPTOUT_RE.search(norm(texto)))


# Resposta automática do WhatsApp Business (saudação, ausência): chega segundos depois do envio ou
# tem as frases de sempre. Não conta como resposta, não muda o funil e não avisa. Pedido de parar
# sempre conta como resposta de verdade.
AUTO_SEG = 5
AUTO_RE = re.compile(r"\b(agradece (o |seu |pelo )?(seu )?contato|como (podemos|posso) (te |lhe |the )?ajudar"
                     r"|mensagem automatica|resposta automatica|(retornaremos|responderemos|retornamos) (em breve|o mais breve|assim que)"
                     r"|nosso horario de atendimento|fora do (nosso )?horario|seja (muito )?bem[- ]?vind\w*"
                     r"|obrigad\w* por entrar em contato|em breve (retornaremos|responderemos|um de nossos))")


def eh_automatica(r, enviado_em):
    """A resposta `r` ao envio feito em `enviado_em` é uma resposta automática?"""
    texto = r.get("texto", "")
    if eh_optout(texto):
        return False
    return -60 <= (r.get("t") or 0) - enviado_em <= AUTO_SEG or bool(AUTO_RE.search(norm(texto)))


def respostas_lead(lid):
    """Respostas do lead sem repetição (a mesma resposta pode aparecer em dois envios da mesma
    conversa), da mais antiga para a mais nova, cada uma com `auto` e `dono` (o envio que ela
    responde: o último feito antes dela). Chamar com o lock."""
    ms = sorted((m for m in mensagens.values() if m["lead_id"] == lid), key=lambda m: m["enviado_em"])
    vistas, out = set(), []
    for m in ms:
        for r in m.get("respostas") or []:
            chave = r.get("id") or (r.get("t"), r.get("texto"))
            if chave in vistas:
                continue
            vistas.add(chave)
            antes = [x for x in ms if x["enviado_em"] - 60 <= (r.get("t") or 0)]
            dono = antes[-1] if antes else m
            out.append(r | {"auto": eh_automatica(r, dono["enviado_em"]), "dono": dono["id"]})
    return sorted(out, key=lambda r: r.get("t") or 0)


def _tel_jid(j):
    return re.sub(r"\D", "", str(j or "").split("@")[0]) if "@lid" not in str(j or "") else ""


def mesmo_tel(a, b):
    """Compara telefones/JIDs brasileiros com e sem o nono dígito (55 + DDD + 8 finais)."""
    a, b = _tel_jid(a), _tel_jid(b)
    return len(a) >= 10 and len(b) >= 10 and a[:4] == b[:4] and a[-8:] == b[-8:]


def _da_conversa(k, m):
    """A mensagem recebida (key) é da conversa deste envio? Na v2.3.8 a resposta chega com
    remoteJid "@lid" e o telefone só em remoteJidAlt."""
    rj = k.get("remoteJid")
    if m.get("chat_lid") and rj == m["chat_lid"]:
        return True
    return mesmo_tel(rj, m.get("chat_jid")) or mesmo_tel(k.get("remoteJidAlt"), m.get("chat_jid"))


def atualizar_mensagem(m, recentes):
    """Atualiza status e respostas de um envio. `recentes`: últimas mensagens da instância (uma
    consulta por ciclo, mais novas primeiro). Devolve True se mudou algo."""
    mudou = False
    if not m["id"].startswith("antigo-"):
        recs = _busca_evo({"key": {"id": m["id"]}}, 5)
        if recs:
            r = recs[0]
            if not m.get("chat_jid"):
                m["chat_jid"] = r["key"].get("remoteJid")
                mudou = True
            sts = [_status_evo(u.get("status")) for u in r.get("MessageUpdate") or [] if isinstance(u, dict)]
            sts.append(_status_evo(r.get("status")))
            melhor = max((x for x in sts if x), key=lambda x: STATUS_RANK[x], default="")
            if melhor and melhor != m.get("status") and (melhor == "ERROR" or STATUS_RANK[melhor] > STATUS_RANK.get(m.get("status"), -2)):
                m["status"], m["status_em"] = melhor, time.time()
                mudou = True
    if not m.get("chat_jid"):
        return mudou
    candidatos = list(recentes)
    if m.get("chat_lid"):   # respostas antigas, fora da janela das recentes
        candidatos += _busca_evo({"key": {"remoteJid": m["chat_lid"]}})
    ja = {x["id"] for x in m["respostas"]}
    for r in candidatos:
        k = r["key"]
        if k.get("fromMe") or not k.get("id") or k["id"] in ja or not _da_conversa(k, m):
            continue
        if str(k.get("remoteJid", "")).endswith("@lid") and not m.get("chat_lid"):
            m["chat_lid"] = k["remoteJid"]
            mudou = True
        if (r.get("messageTimestamp") or 0) >= m["enviado_em"] - 60:
            m["respostas"].append({"id": k["id"], "t": r.get("messageTimestamp") or time.time(),
                                   "texto": _texto_evo(r)[:1000]})
            ja.add(k["id"])
            mudou = True
    m["respostas"].sort(key=lambda x: x["t"])
    return mudou


def _variantes_tel(tel):
    """O mesmo celular com e sem o nono dígito (o WhatsApp guarda alguns números sem ele)."""
    tel = re.sub(r"\D", "", str(tel or ""))
    out = [tel]
    if len(tel) == 12 and tel.startswith("55"):
        out.append(tel[:4] + "9" + tel[4:])
    elif len(tel) == 13 and tel.startswith("55") and tel[4] == "9":
        out.append(tel[:4] + tel[5:])
    return [t for t in out if 10 <= len(t) <= 15]


def conversa_lead(l, n=40):
    """Últimas mensagens da conversa com o lead no WhatsApp conectado (as do painel, as do celular e as
    dele), da mais antiga para a mais nova. Só leitura: serve para o agente preparar uma resposta."""
    tels = _variantes_tel(l.get("whatsapp"))
    if not tels:
        return []
    with lock:
        lids = {j for m in mensagens.values() if m["lead_id"] == l["id"]
                for j in (m.get("chat_lid"), m.get("chat_jid")) if "@lid" in str(j or "")}
        if l.get("chat_lid"):   # vinculada à mão: o WhatsApp não informou o telefone desta conversa
            lids.add(l["chat_lid"])
    recs = []
    for t in tels:   # na v2.3.8 a conversa fica sob um JID "@lid"; o telefone aparece em remoteJidAlt
        recs += _busca_evo({"key": {"remoteJid": f"{t}@s.whatsapp.net"}}, 100)
        recs += _busca_evo({"key": {"remoteJidAlt": f"{t}@s.whatsapp.net"}}, 100)
    lids |= {r["key"]["remoteJid"] for r in recs
             if str(r["key"].get("remoteJid", "")).endswith("@lid") and mesmo_tel(r["key"].get("remoteJidAlt"), tels[0])}
    for j in lids:
        recs += _busca_evo({"key": {"remoteJid": j}}, 100)
    vistos, out = set(), []
    for r in recs:   # a API às vezes ignora o filtro: confere aqui se a mensagem é desta conversa
        k = r["key"]
        if not k.get("id") or k["id"] in vistos:
            continue
        if not (k.get("remoteJid") in lids or mesmo_tel(k.get("remoteJid"), tels[0]) or mesmo_tel(k.get("remoteJidAlt"), tels[0])):
            continue
        vistos.add(k["id"])
        out.append({"id": k["id"], "t": r.get("messageTimestamp") or 0, "de": "voce" if k.get("fromMe") else "lead",
                    "texto": _texto_evo(r)[:2000]})
    out.sort(key=lambda x: x["t"])
    return out[-max(1, min(200, n)):]


LID_RE = re.compile(r"\d{5,25}@lid")


def conversas_sem_numero(max_msgs=1000):
    """Conversas "@lid" em que o WhatsApp não informou o telefone e que ainda não estão ligadas a
    nenhum lead, da mais recente para a mais antiga, com uma prévia para o usuário reconhecer."""
    inst = urllib.parse.quote(os.environ.get("EVOLUTION_INSTANCE", "aragon"))
    por_jid = {}
    for pagina in range(1, max_msgs // 250 + 1):
        recs = _registros_evo(evolution_request("POST", f"/chat/findMessages/{inst}",
                                                {"page": pagina, "offset": 250}, timeout=40))
        for r in recs:
            por_jid.setdefault(r["key"].get("remoteJid"), []).append(r)
        if len(recs) < 250:
            break
    with lock:
        ligadas = {l.get("chat_lid") for l in leads.values() if l.get("chat_lid")}
        ligadas |= {j for m in mensagens.values() for j in (m.get("chat_lid"), m.get("chat_jid")) if j}
    out = []
    for jid, rs in por_jid.items():
        if not LID_RE.fullmatch(str(jid or "")) or jid in ligadas or any(r["key"].get("remoteJidAlt") for r in rs):
            continue
        rs.sort(key=lambda r: r.get("messageTimestamp") or 0)
        out.append({"jid": jid, "n": len(rs), "t": rs[-1].get("messageTimestamp") or 0,
                    "previa": [{"de": "voce" if r["key"].get("fromMe") else "contato", "t": r.get("messageTimestamp") or 0,
                                "texto": _texto_evo(r)[:200]} for r in rs[-4:]]})
    return sorted(out, key=lambda c: -c["t"])


def vincular_conversa(lid, chat_lid):
    """Liga (ou desliga, com chat_lid vazio) uma conversa "@lid" a um lead. Devolve (código, corpo)."""
    chat_lid = str(chat_lid or "").strip()
    if chat_lid and not LID_RE.fullmatch(chat_lid):
        return 400, {"erro": "Conversa inválida."}
    with lock:
        l = leads.get(lid)
        if not l:
            return 404, {"erro": "Lead não encontrado."}
        outro = next((x for x in leads.values() if chat_lid and x.get("chat_lid") == chat_lid and x["id"] != lid), None)
        if outro:
            return 409, {"erro": f"Essa conversa já está ligada ao lead “{outro['nome']}”."}
        if chat_lid:
            l["chat_lid"] = chat_lid
            registrar(l, "nota", "Conversa do WhatsApp vinculada ao lead")
        else:
            l.pop("chat_lid", None)
            registrar(l, "nota", "Conversa do WhatsApp desvinculada")
        salvar_leads()
        return 200, l


def importar_envios_antigos(recentes):
    """Leads com "Enviado pela Evolution API" no histórico e sem registro em mensagens.json
    (envios feitos antes da aba Mensagens existir) passam a ser acompanhados."""
    agora = time.time()
    with lock:
        com_registro = {m["lead_id"] for m in mensagens.values()}
        pend = [(l, e["t"]) for l in leads.values() if l["id"] not in com_registro
                for e in l.get("historico", [])
                if e["tipo"] == "whatsapp" and e["txt"] == "Enviado pela Evolution API" and agora - e["t"] < MSG_JANELA]
    novos = 0
    for l, t in pend:
        tel = re.sub(r"\D", "", str(l.get("whatsapp") or ""))
        achado = next((r for r in recentes if r["key"].get("fromMe") and abs((r.get("messageTimestamp") or 0) - t) < 120
                       and (mesmo_tel(r["key"].get("remoteJid"), tel) or mesmo_tel(r["key"].get("remoteJidAlt"), tel))), None)
        mid = achado["key"]["id"] if achado else f"antigo-{l['id']}"
        with lock:
            if mid in mensagens or any(m["lead_id"] == l["id"] for m in mensagens.values()):
                continue
            mensagens[mid] = {"id": mid, "lead_id": l["id"], "texto": _texto_evo(achado) if achado else "(enviada antes da aba Mensagens)",
                              "enviado_em": t, "status": "", "status_em": t, "respostas": [], "verificado_em": 0,
                              "chat_jid": (achado["key"].get("remoteJid") if achado else None) or f"{tel}@s.whatsapp.net",
                              "importado": True}
            novos += 1
    if novos:
        salvar_mensagens()


def aplicar_respostas(m, novas):
    """Respostas novas: registra no lead e move contatado → respondeu. Pedido de parar só vira sugestão."""
    l = leads.get(m["lead_id"])
    if not l:
        return []
    outras = {r.get("id") for x in mensagens.values() if x["lead_id"] == l["id"] and x["id"] != m["id"]
              for r in x.get("respostas") or []}
    auto = {r.get("id"): r["auto"] for r in respostas_lead(l["id"])}
    reais = []
    for r in novas:
        if r["id"] in outras:   # já registrada por outro envio da mesma conversa
            continue
        if auto.get(r["id"]):
            registrar(l, "resposta", f"Resposta automática no WhatsApp: {r['texto'][:200]}")
            continue
        registrar(l, "resposta", f"Respondeu no WhatsApp: {r['texto'][:200]}")
        reais.append(r)
        if eh_optout(r["texto"]):
            m["optout"] = True
    if reais and l["status"] == "contatado":
        l["status"] = "respondeu"
        registrar(l, "status", "Status: Respondeu")
    return reais


def ciclo_mensagens(forcar=False):
    agora = time.time()
    with lock:
        alvo = []
        for m in mensagens.values():
            idade = agora - m["enviado_em"]
            if idade > MSG_JANELA or m.get("incerto"):
                continue
            espera = MSG_CICLO if idade < 86400 else 300   # recentes a cada 30s; antigos a cada 5 min
            if forcar or agora - m.get("verificado_em", 0) >= espera:
                alvo.append(m["id"])
    if (not alvo and importar_envios_antigos.feito) or not evolution_estado().get("conectado"):
        return
    try:
        recentes = _busca_evo(None, 200)   # uma consulta por ciclo; filtramos por conversa aqui
    except RuntimeError:
        return
    if not importar_envios_antigos.feito:
        importar_envios_antigos(recentes)
        importar_envios_antigos.feito = True
        with lock:
            alvo += [m["id"] for m in mensagens.values() if m.get("importado") and m["id"] not in alvo]
    for mid in alvo:
        with lock:
            m = json.loads(json.dumps(mensagens.get(mid)))   # cópia: a rede roda fora do lock
        if not m:
            continue
        antes = {x["id"] for x in m["respostas"]}
        try:
            atualizar_mensagem(m, recentes)
            m.pop("erro_consulta", None)
        except RuntimeError as e:
            m["erro_consulta"] = str(e)
        m["verificado_em"] = time.time()
        with lock:
            if mid not in mensagens:
                continue
            mensagens[mid] = m
            novas = [x for x in m["respostas"] if x["id"] not in antes]
            if novas:
                reais = aplicar_respostas(m, novas)
                salvar_leads()
                l = leads.get(m["lead_id"]) or {}
                for r in reais:
                    avisar(("Pediu para parar: " if eh_optout(r["texto"]) else "Resposta de ") + l.get("nome", "lead"),
                           r["texto"][:180])
    salvar_mensagens()


importar_envios_antigos.feito = False


def acompanhar_mensagens():
    while True:
        forcar = msgs_acordar.wait(MSG_CICLO)
        msgs_acordar.clear()
        try:
            ciclo_mensagens(forcar)
        except Exception as e:  # nunca derruba a thread
            print(f"[mensagens] falha no ciclo: {e}", file=sys.stderr)


# ── Limite diário e intervalo entre envios (no servidor, valem para qualquer aba) ──
# A contagem vem de mensagens.json: envios confirmados e incertos (podem ter saído).
# Só a prospecção (primeiro contato e follow-up) entra no limite e no intervalo. Responder quem
# escreveu para você é conversa, não disparo: fica livre, mas conta à parte em respostas_enviadas_hoje.
LIMITE_MAX = 50            # teto de envios por dia, mesmo que o ajuste peça mais
INTERVALO_MIN = 15         # piso de segundos entre envios


def regras_envio():
    e = config.get("envio") or {}
    limite = min(LIMITE_MAX, max(1, int(e.get("limite") or 30)))
    intervalo = min(600, max(INTERVALO_MIN, int(e.get("intervalo") or 30)))
    return limite, intervalo


def _dia(t):
    return time.strftime("%Y-%m-%d", time.localtime(t))


def estado_envio(agora=None):
    agora = agora or time.time()
    limite, intervalo = regras_envio()
    with lock:
        prosp = [m["enviado_em"] for m in mensagens.values() if not m.get("resposta")]
        resp_hoje = sum(1 for m in mensagens.values() if m.get("resposta") and _dia(m["enviado_em"]) == _dia(agora))
    hoje = [t for t in prosp if _dia(t) == _dia(agora)]
    ultimo = max(prosp, default=0)
    espera = max(0, int(ultimo + intervalo - agora + 0.999))
    return {"dia": _dia(agora), "limite": limite, "intervalo": intervalo, "enviados_hoje": len(hoje),
            "respostas_enviadas_hoje": resp_hoje,
            "restante": max(0, limite - len(hoje)), "espera": espera,
            "limite_max": LIMITE_MAX, "intervalo_min": INTERVALO_MIN, "fora_horario": fora_horario(agora),
            "horario": dict(zip(("inicio", "fim", "dias"), regras_horario())) | {"feriados": feriados_extras()},
            "proximos_feriados": proximos_feriados(3, agora)}


# Horário comercial para prospecção: primeiro contato e follow-up fora dele pedem confirmação extra.
# Responder uma conversa que o lead puxou fica livre a qualquer hora. Ajustável em Configurações;
# o padrão é segunda a sexta, das 9h às 18h (feriados não entram).
DIAS_EXTENSO = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]


def regras_horario():
    """(início, fim, dias) do config, validados. dias: 0 = segunda … 6 = domingo."""
    h = config.get("horario") or {}
    try:
        ini, fim = int(h.get("inicio", 9)), int(h.get("fim", 18))
        dias = sorted({int(d) for d in h.get("dias", [0, 1, 2, 3, 4]) if 0 <= int(d) <= 6})
    except (TypeError, ValueError):
        ini, fim, dias = 9, 18, [0, 1, 2, 3, 4]
    if not 0 <= ini < fim <= 24:
        ini, fim = 9, 18
    return ini, fim, dias or [0, 1, 2, 3, 4]


# Feriados: os nacionais são calculados (os móveis a partir da Páscoa). Os municipais e estaduais o
# usuário cadastra em Configurações → Horário de envio ("MM-DD" todo ano ou "AAAA-MM-DD" uma vez).
FERIADOS_FIXOS = {"01-01": "Confraternização Universal", "04-21": "Tiradentes", "05-01": "Dia do Trabalho",
                  "09-07": "Independência", "10-12": "Nossa Senhora Aparecida", "11-02": "Finados",
                  "11-15": "Proclamação da República", "11-20": "Consciência Negra", "12-25": "Natal"}
FERIADOS_EXTRAS_MAX = 30


def _pascoa(ano):
    """Domingo de Páscoa (algoritmo de Meeus/Jones/Butcher)."""
    a, b, c = ano % 19, ano // 100, ano % 100
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes, dia = divmod(h + l - 7 * m + 114, 31)
    return datetime.date(ano, mes, dia + 1)


def feriados_extras():
    return [str(x) for x in (config.get("horario") or {}).get("feriados") or []]


def feriado(data):
    """Nome do feriado nessa data (datetime.date), ou None."""
    md = data.strftime("%m-%d")
    if md in FERIADOS_FIXOS:
        return FERIADOS_FIXOS[md]
    p = _pascoa(data.year)
    moveis = {p - datetime.timedelta(days=48): "Carnaval", p - datetime.timedelta(days=47): "Carnaval",
              p - datetime.timedelta(days=2): "Sexta-feira Santa", p + datetime.timedelta(days=60): "Corpus Christi"}
    if data in moveis:
        return moveis[data]
    extras = feriados_extras()
    if md in extras or data.isoformat() in extras:
        return "Feriado local"
    return None


def dia_de_envio(data, dias=None):
    """Dia da semana marcado em Horário de envio e que não é feriado."""
    return data.weekday() in (dias if dias is not None else regras_horario()[2]) and not feriado(data)


def proximos_feriados(n=3, agora=None):
    hoje = datetime.date.fromtimestamp(agora or time.time())
    out = []
    for i in range(0, 400):
        d = hoje + datetime.timedelta(days=i)
        f = feriado(d)
        if f:
            out.append({"dia": d.isoformat(), "nome": f})
            if len(out) >= n:
                break
    return out


def validar_horario(d):
    """({inicio, fim, dias, feriados}, None) ou (None, erro) para o PUT /api/horario."""
    try:
        ini, fim = int(d.get("inicio")), int(d.get("fim"))
        dias = sorted({int(x) for x in d.get("dias") or []})
    except (TypeError, ValueError):
        return None, "Informe início e fim como horas (0 a 24) e os dias da semana."
    if not 0 <= ini < fim <= 24:
        return None, "O início precisa ser antes do fim, entre 0h e 24h."
    if not dias or any(not 0 <= x <= 6 for x in dias):
        return None, "Escolha pelo menos um dia da semana."
    bruto = d.get("feriados", feriados_extras())
    if isinstance(bruto, str):
        bruto = re.split(r"[\s,;]+", bruto)
    feriados = []
    for x in bruto or []:
        x = str(x).strip()
        if not x:
            continue
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{4}))?", x)   # aceita DD/MM e DD/MM/AAAA
        if m:
            x = (f"{m.group(3)}-" if m.group(3) else "") + f"{int(m.group(2)):02d}-{int(m.group(1)):02d}"
        try:
            datetime.date.fromisoformat(x if len(x) == 10 else f"2024-{x}")   # 2024: aceita 29/02
        except ValueError:
            return None, f"Feriado inválido: {x}. Use DD/MM (todo ano) ou DD/MM/AAAA."
        if x not in feriados:
            feriados.append(x)
    if len(feriados) > FERIADOS_EXTRAS_MAX:
        return None, f"Cadastre no máximo {FERIADOS_EXTRAS_MAX} feriados locais."
    return {"inicio": ini, "fim": fim, "dias": dias, "feriados": sorted(feriados)}, None


def fora_horario(agora=None):
    """Motivo em texto se agora está fora do horário comercial; None se está dentro."""
    ini, fim, dias = regras_horario()
    lt = time.localtime(agora or time.time())
    hoje = datetime.date(lt.tm_year, lt.tm_mon, lt.tm_mday)
    prox = next((hoje + datetime.timedelta(days=i) for i in range(1, 30)
                 if dia_de_envio(hoje + datetime.timedelta(days=i), dias)), hoje + datetime.timedelta(days=1))
    proximo = DIAS_EXTENSO[prox.weekday()] + ("" if (prox - hoje).days < 7 else f" ({prox.day:02d}/{prox.month:02d})")
    nome = feriado(hoje)
    if nome and lt.tm_wday in dias:
        return (f"Hoje é feriado ({nome}). Mensagem de prospecção em feriado responde menos e incomoda mais: "
                f"o melhor é deixar para {proximo}, a partir das {ini}h.")
    if lt.tm_wday not in dias:
        return (f"Hoje é {DIAS_EXTENSO[lt.tm_wday]}, fora dos seus dias de envio. Mensagem de prospecção fora do horário "
                f"comercial responde menos e incomoda mais: o melhor é deixar para {proximo}, a partir das {ini}h.")
    if lt.tm_hour < ini:
        return f"Agora está fora do horário comercial ({ini}h às {fim}h). O melhor é esperar até as {ini}h."
    if lt.tm_hour >= fim:
        return f"Agora está fora do horário comercial ({ini}h às {fim}h). O melhor é enviar no próximo dia de envio ({proximo}), a partir das {ini}h."
    return None


def bloqueio_envio(agora=None):
    """Mensagem de erro se não pode enviar agora; None se pode."""
    e = estado_envio(agora)
    if e["restante"] <= 0:
        return f"Limite de {e['limite']} envios por dia atingido. Volte amanhã ou aumente o limite nos ajustes da fila."
    if e["espera"] > 0:
        return f"Aguarde {e['espera']}s entre um envio e outro."
    return None


def incerto_pendente(lid):
    with lock:
        return any(m.get("incerto") and m["lead_id"] == lid and not m.get("resolvido") for m in mensagens.values())


# ── Follow-up único ─────────────────────────────────────────────────────────────
# Uma segunda mensagem, uma vez só, para quem recebeu a primeira pela Evolution há
# FOLLOWUP_DIAS dias e não respondeu. Depois de MSG_JANELA o painel para de acompanhar as
# respostas, então o lead não entra mais (não dá para saber se ele respondeu).
FOLLOWUP_DIAS = 3
FOLLOWUP_ALERTA = 3   # dias úteis: abaixo disso o follow-up vai para a frente da fila e entra no resumo


def prazo_followup(enviado_em, agora=None):
    """Até quando o follow-up ainda vale (MSG_JANELA depois da primeira mensagem).
    `uteis`: dias de envio (Configurações → Horário de envio) de hoje até o último dia, contando os dois; 0 = já venceu."""
    agora = agora or time.time()
    fim = enviado_em + MSG_JANELA
    dia, ultimo = datetime.date.fromtimestamp(agora), datetime.date.fromtimestamp(fim)
    if fim <= agora:
        return {"vence_dia": ultimo.isoformat(), "vence_em": 0, "uteis": 0, "urgente": True}
    dias_envio = regras_horario()[2]
    uteis = sum(1 for i in range((ultimo - dia).days + 1) if dia_de_envio(dia + datetime.timedelta(days=i), dias_envio))
    return {"vence_dia": ultimo.isoformat(), "vence_em": (ultimo - dia).days, "uteis": uteis,
            "urgente": uteis <= FOLLOWUP_ALERTA}


def prazo_do_lead(lid, agora=None):
    """Prazo do follow-up a partir do último envio para o lead; None se ele não recebeu nada pela fila."""
    with lock:
        t = max((m["enviado_em"] for m in mensagens.values() if m["lead_id"] == lid), default=None)
    return prazo_followup(t, agora) if t else None


def followup_bloqueio(l, agora=None):
    """None se o lead pode receber o follow-up agora; senão, o motivo."""
    agora = agora or time.time()
    if not l:
        return "Lead não encontrado."
    if lead_bloqueado(l):
        return MSG_BLOQUEADO
    if l.get("status") != "contatado" or l.get("fechado"):
        return "O follow-up é só para leads em Contatado."
    with lock:
        ms = [m for m in mensagens.values() if m["lead_id"] == l["id"]]
    if not ms:
        return "Este lead não recebeu a primeira mensagem pela fila."
    if any(m.get("followup") for m in ms):
        return "Este lead já recebeu o follow-up. Não insista."
    if any(not r["auto"] for r in respostas_lead(l["id"])):   # resposta automática não conta
        return "Este lead já respondeu."
    if any(m.get("incerto") and not m.get("resolvido") for m in ms):
        return "O último envio para este lead ficou incerto. Resolva na aba Mensagens."
    ultimo = max(ms, key=lambda m: m["enviado_em"])
    if ultimo.get("status") == "ERROR":
        return "A primeira mensagem deu erro no WhatsApp."
    idade = agora - ultimo["enviado_em"]
    if idade < FOLLOWUP_DIAS * 86400:
        return f"Ainda não passaram {FOLLOWUP_DIAS} dias desde a primeira mensagem."
    if idade > MSG_JANELA:
        return "A primeira mensagem tem mais de 14 dias. Esse lead esfriou."
    return None


def lista_followup(agora=None):
    """Leads prontos para o follow-up (mais antigos primeiro, com o prazo), quantos ainda estão
    esperando os FOLLOWUP_DIAS e quantos perderam o prazo nos últimos 7 dias sem receber o follow-up."""
    agora = agora or time.time()
    with lock:
        ultimo = {}
        for m in mensagens.values():
            if m["enviado_em"] > ultimo.get(m["lead_id"], {"enviado_em": 0})["enviado_em"]:
                ultimo[m["lead_id"]] = m
        prontos, aguardando, perdidos = [], 0, 0
        for lid, m in ultimo.items():
            l = leads.get(lid)
            motivo = followup_bloqueio(l, agora)
            if motivo is None:
                prontos.append({"lead_id": lid, "enviado_em": m["enviado_em"], "texto": m.get("texto", ""),
                                "dias": int((agora - m["enviado_em"]) // 86400)} | prazo_followup(m["enviado_em"], agora))
            elif motivo.startswith("Ainda não passaram"):
                aguardando += 1
            elif motivo.startswith("A primeira mensagem tem mais de 14") and agora - m["enviado_em"] <= MSG_JANELA + 7 * 86400:
                perdidos += 1
    prontos.sort(key=lambda x: x["enviado_em"])
    return {"dias": FOLLOWUP_DIAS, "prontos": prontos, "aguardando": aguardando, "perdidos_semana": perdidos}


def enviar_whatsapp(lid, texto, followup=False, modelo_id=None, resposta=False, anexo=None, origem="", editado=False, auto=False):
    """Envio individual pela Evolution, com todas as travas (bloqueio, elegibilidade, um por vez,
    incerto, limite e intervalo). Devolve (código HTTP, corpo). Quem chama já tem a confirmação do usuário
    (ou, com `auto`, a chave do envio automático do agente ligada por ele).
    Com `anexo` (só em resposta), sai uma mensagem só: o arquivo com o texto de legenda.
    `origem` = origem do rascunho ("boole" conta nas travas do agente: ver bloqueio_agente)."""
    if anexo and (followup or not resposta):
        return (400, {"erro": MSG_ANEXO_SO_RESPOSTA})
    do_agente = origem == "boole" and resposta and not followup
    landing = False
    midia = None
    if anexo:
        try:
            with open(caminho_anexo(anexo), "rb") as f:
                midia = base64.b64encode(f.read()).decode()
        except OSError:
            return (410, {"erro": "O arquivo anexado não foi encontrado. Remova o anexo e anexe de novo."})
    anexo_reg = {"anexo": {k: anexo[k] for k in ("id", "nome", "ext", "tamanho")}} if anexo else {}
    with lock:
        t = next((t for t in config.get("templates", []) if t["id"] == modelo_id), None)
    modelo = {"modelo": t["id"], "modelo_nome": t["nome"]} if t else {}
    with lock:
        l = leads.get(lid)
        telefone = re.sub(r"\D", "", str(l.get("whatsapp") or "")) if l else ""
        elegivel = bool(l and l.get("status") == "novo" and not l.get("fechado"))
        if l and lead_bloqueado(l):
            return (403, {"erro": MSG_BLOQUEADO})
        if followup:
            motivo = followup_bloqueio(l)
            if motivo:
                return (400, {"erro": motivo})
            elegivel = True
        if resposta and not followup:   # continuar uma conversa: não exige status Novo
            elegivel = bool(l and l.get("status") in STATUS_CONVERSA and not l.get("fechado"))
        elif l:
            outro = numero_em_uso(l, followup)
            if outro:
                return (409, {"erro": msg_numero_em_uso(outro)})
        if not elegivel or not (10 <= len(telefone) <= 15) or not texto or len(texto) > 2000:
            return (400, {"erro": "Lead não elegível, telefone ou mensagem inválidos."})
        if whatsapp_envios_ativos:   # um envio por vez no painel inteiro
            return (409, {"erro": "Já há um envio em andamento. Aguarde ele terminar."})
        if incerto_pendente(lid):
            return (409, {"erro": "O último envio para este lead ficou incerto. Confira no WhatsApp "
                                             "e resolva na aba Mensagens antes de enviar de novo."})
        bloqueio = None if resposta and not followup else bloqueio_envio()   # resposta não entra no limite
        if bloqueio:
            return (429, {"erro": bloqueio, "envio": estado_envio()})
        if do_agente:   # resposta escrita pelo agente do BOOLE: limites próprios (por conversa e por dia)
            landing = not com_boole(l) and landing_inicial(l)
            erro = bloqueio_agente(l)
            if erro:
                return erro
        whatsapp_envios_ativos.add(lid)
    marca = {"origem": origem} if origem else {}
    marca |= ({"editado": True} if editado else {}) | ({"auto": True} if auto else {})
    try:
        if not evolution_estado().get("conectado"):
            return (409, {"erro": "WhatsApp não conectado."})
        instancia = urllib.parse.quote(os.environ.get("EVOLUTION_INSTANCE", "aragon"))
        try:
            if anexo:
                mime, tipo_midia = ANEXO_TIPOS[anexo["ext"]][:2]
                resp = evolution_request("POST", f"/message/sendMedia/{instancia}",
                                         {"number": telefone, "mediatype": tipo_midia, "mimetype": mime, "caption": texto,
                                          "media": midia, "fileName": anexo["nome"]}, timeout=120)
            else:
                resp = evolution_request("POST", f"/message/sendText/{instancia}",
                                         {"number": telefone, "text": texto}, timeout=40)
        except EvolutionTimeout:
            # A mensagem pode ter saído: conta no limite, aparece como "incerta" na aba
            # Mensagens e bloqueia novo envio a este lead até o usuário conferir.
            agora = time.time()
            with lock:
                mid = "incerto-" + uuid.uuid4().hex[:12]
                mensagens[mid] = {"id": mid, "lead_id": lid, "texto": texto, "enviado_em": agora,
                                  "status": "", "status_em": agora, "chat_jid": None, "respostas": [],
                                  "verificado_em": 0, "incerto": True, "followup": followup, "resposta": resposta} | modelo | anexo_reg | marca
                salvar_mensagens()
                dono_da_conversa(l, origem, followup, resposta, landing, agora)
                registrar(l, "nota", ("Follow-up" if followup else "Resposta" if resposta else "Envio") +
                          (f" com o arquivo {anexo['nome']}" if anexo else "") +
                          " pelo WhatsApp com resultado incerto (sem resposta da Evolution API)")
                salvar_leads()
            return (504, {"erro": "Resultado incerto: a Evolution API não respondeu a tempo. "
                                             "Confira no WhatsApp se a mensagem saiu antes de tentar de novo.",
                                     "incerto": True})
        if not (resp.get("key") or {}).get("id"):
            return (502, {"erro": "Evolution API não confirmou o envio."})
        agora = time.time()
        with lock:
            mid = resp["key"]["id"]
            mensagens[mid] = {"id": mid, "lead_id": lid, "texto": texto, "enviado_em": agora,
                              "status": _status_evo(resp.get("status")) or "PENDING", "status_em": agora,
                              "chat_jid": None, "respostas": [], "verificado_em": 0, "followup": followup,
                              "resposta": resposta} | modelo | anexo_reg | marca
            salvar_mensagens()
            registrar(l, "whatsapp", ("Follow-up enviado pela Evolution API" if followup else
                      "Resposta enviada pela Evolution API" if resposta else "Enviado pela Evolution API") +
                      (f", com o arquivo {anexo['nome']}" if anexo else "") +
                      (" (escrita pelo agente do BOOLE, envio automático)" if do_agente and auto else
                       " (escrita pelo agente do BOOLE)" if do_agente else ""))
            dono_da_conversa(l, origem, followup, resposta, landing, agora)
            if resposta and l.get("retorno") and l["retorno"] <= _hoje():   # o retorno combinado foi feito
                l.pop("retorno"); l.pop("retorno_nota", None)
            if l["status"] == "novo" and config.get("auto_contatado", True):
                l["status"] = "contatado"
                registrar(l, "status", "Status: Contatado")
            salvar_leads()
        return (200, {"enviado": True, "envio": estado_envio()})
    except RuntimeError as e:
        return (502, {"erro": str(e)})
    finally:
        with lock:
            whatsapp_envios_ativos.discard(lid)


MSG_SO_NAVEGADOR = ("O envio de WhatsApp só sai pela tela do painel, com o clique de uma pessoa. "
                    "Agentes e scripts preparam rascunhos (POST /api/rascunhos); quem aprova é o usuário.")


# ── Agente qualificador do BOOLE (docs/API-BOOLE.md) ────────────────────────────
# Um agente por conversa: lead["conversa_com"] = "boole" quando o primeiro contato saiu de um rascunho
# do BOOLE; o agente conversa até encerrar (PATCH qualificacao com fim) e a conversa volta para o Patrick.
# Ela também volta sozinha se o Patrick responder por fora do agente (painel ou celular): os dois nunca
# falam ao mesmo tempo. Sem o campo, a conversa é do Patrick.
CONVERSA_COM = ("patrick", "boole")
AGENTE_MAX_CONVERSA = 8      # mensagens do agente por conversa; a 9ª é recusada
AGENTE_LIMITE_DIA = 20       # respostas do agente por dia, separado do limite de prospecção
AGENTE_TESTE = 10            # conversas com resposta do agente aprovada à mão antes de ligar o automático
AGENTE_ESPERA = 60           # s entre o rascunho chegar e o envio automático (tempo de ler e "digitar")
JANELA_FOLGA = 60      # segundos de folga entre o relógio do WhatsApp e o do painel
AGENTE_CICLO = 20            # s entre ciclos do envio automático
EXPIRA_MAX = 7 * 86400       # expira_em de um rascunho: no máximo 7 dias à frente
CLASSES_QUALI = ("quente", "morno", "frio")
BRT = datetime.timezone(datetime.timedelta(hours=-3))   # horário de Brasília (sem horário de verão desde 2019)


def com_boole(l):
    return bool(l) and l.get("conversa_com") == "boole"


def passar_conversa(l, para, motivo, desde=None):
    """Muda quem conversa com o lead e registra no histórico. `desde` conta o início da conversa a partir
    de um envio já feito (a primeira mensagem do agente à landing entra no limite de 8). Chamar com o lock."""
    if (l.get("conversa_com") or "patrick") == para:
        return False
    if para == "patrick" and not l.get("agente_desde"):   # conversa do agente de antes deste campo
        l["agente_desde"] = _inicio_antigo(l)
    l["conversa_com"], l["conversa_com_em"] = para, desde or time.time()
    if para == "boole":   # de onde o BOOLE pode ler a conversa: do envio que a abriu (ou da última mensagem nossa)
        l["agente_desde"] = desde or max((m["enviado_em"] for m in mensagens.values() if m["lead_id"] == l["id"]),
                                         default=l["conversa_com_em"])
    l.pop("encerrar_apos", None)
    registrar(l, "nota", ("Conversa com o agente do BOOLE" if para == "boole" else "Conversa voltou para o Patrick") +
              (f": {motivo}" if motivo else ""))
    return True


def encerrar_se_pronto(l):
    """O agente mandou fim: true com a última mensagem ainda pendente: a conversa só volta para o
    Patrick quando esse rascunho sai, é descartado ou vence. Chamar com o lock. True se mudou."""
    rid = l and l.get("encerrar_apos")
    if not rid or (rascunhos.get(rid) or {}).get("estado") == "pendente":
        return False
    return passar_conversa(l, "patrick", "o agente encerrou a conversa")


def _inicio_antigo(l):
    """Conversa passada ao agente antes de existir agente_desde: começa na última mensagem nossa
    enviada até a passagem. Chamar com o lock."""
    antes = [m["enviado_em"] for m in mensagens.values() if m["lead_id"] == l["id"]
             and m["enviado_em"] <= (l.get("conversa_com_em") or 0)]
    return max(antes, default=l.get("conversa_com_em") or 0)


def janela_boole(l, conversa):
    """O BOOLE só lê a parte da conversa que é do agente: do envio que a abriu até ela voltar ao Patrick.
    O que veio antes (conversa antiga do Patrick com o número) são dados pessoais que ele não precisa."""
    with lock:
        ini = l.get("agente_desde") or (_inicio_antigo(l) if com_boole(l) else 0)
        fim = None if com_boole(l) else l.get("conversa_com_em")
    if not ini:
        return []
    return [x for x in conversa if x["t"] >= ini - JANELA_FOLGA and (fim is None or x["t"] <= fim + JANELA_FOLGA)]


def landing_inicial(l):
    """Lead que pediu contato pela landing page e ainda não recebeu nenhuma mensagem nossa: a primeira
    resposta do BOOLE (aprovada pelo Patrick) abre a conversa do agente, como um primeiro contato."""
    pedido = (l or {}).get("landing_pedido") or 0   # descartado que voltou pela landing: só conta o que veio depois
    if not l or (l.get("origem") != "landing" and not pedido):
        return False
    with lock:
        return not any(m["lead_id"] == l["id"] and m["enviado_em"] >= pedido for m in mensagens.values()) and \
            not any(e["tipo"] == "whatsapp" and e["t"] >= pedido for e in l.get("historico", []))


def avisar_pedido_landing(l, obs="", reaberto=False):
    """Quem já está na base pediu a análise pela landing: guarda o pedido para o aviso do Início.
    Bloqueado não gera aviso. Chamar com o lock."""
    if lead_bloqueado(l):
        return False
    link = next((x for x in obs.split() if AUDITORIA_LINK and x.startswith(AUDITORIA_LINK)), "")
    l["landing_aviso"] = {"t": time.time(), "link": link}
    if not reaberto:   # quem foi reaberto já tem a anotação
        registrar(l, "nota", obs or "Pediu a análise pela landing page")
    return True


def pedidos_landing():
    """Pedidos pela landing de quem já estava na base e que ainda esperam você. Sai da lista com mensagem
    enviada, rascunho criado depois do pedido (ou pendente), bloqueio, descarte ou "Já tratei"."""
    out = []
    with lock:
        for l in leads.values():
            a = l.get("landing_aviso")
            if not a or l.get("status") == "descartado" or lead_bloqueado(l) or _pendente(l["id"]) \
                    or any(e["tipo"] == "whatsapp" and e["t"] >= a["t"] for e in l.get("historico", [])) \
                    or any(m["lead_id"] == l["id"] and m["enviado_em"] >= a["t"] for m in mensagens.values()) \
                    or any(r["lead_id"] == l["id"] and r["criado_em"] >= a["t"] for r in rascunhos.values()):
                continue
            out.append({"lead_id": l["id"], "nome": l["nome"], "status": l["status"], "t": a["t"], "link": a.get("link", ""),
                        "whatsapp": l.get("whatsapp", "")})
    return sorted(out, key=lambda x: -x["t"])


def reabrir_pela_landing(l, obs=""):
    """Lead descartado que pediu a análise pela landing volta para Novo e pode receber um rascunho do
    BOOLE, que espera a aprovação do Patrick. Bloqueado (pediu para parar) e negócio fechado no Maps
    ficam como estão. Devolve True se reabriu. Chamar com o lock."""
    if l.get("status") != "descartado" or l.get("fechado") or lead_bloqueado(l):
        return False
    if com_boole(l):   # sem isto, o rascunho poderia sair sozinho com o envio automático ligado
        passar_conversa(l, "patrick", "pedido novo pela landing page")
    l["landing_pedido"] = time.time()
    l["status"] = "novo"
    registrar(l, "status", "Status: Novo (estava descartado e pediu a análise pela landing)")
    registrar(l, "nota", obs or "Pediu a análise pela landing page")
    return True


def dono_da_conversa(l, origem, followup, resposta, landing=False, enviado_em=None):
    """Depois de um envio: primeiro contato do BOOLE (ou a primeira resposta a quem veio da landing)
    entrega a conversa ao agente; resposta que não veio do agente devolve a conversa ao Patrick.
    Chamar com o lock."""
    if origem == "boole" and not followup and not resposta:
        passar_conversa(l, "boole", "primeiro contato preparado pelo BOOLE", enviado_em)
    elif landing and origem == "boole" and resposta:
        passar_conversa(l, "boole", "pediu contato pela landing page", enviado_em)
    elif resposta and origem != "boole" and com_boole(l):
        passar_conversa(l, "patrick", "você respondeu pelo painel")


def msgs_agente(lid, desde=0):
    """Mensagens do agente enviadas a este lead desde `desde` (incertas contam: podem ter saído)."""
    with lock:
        return sum(1 for m in mensagens.values() if m["lead_id"] == lid and m.get("origem") == "boole"
                   and m.get("resposta") and m["enviado_em"] >= desde)


def agente_hoje(agora=None):
    dia = _dia(agora or time.time())
    with lock:
        return sum(1 for m in mensagens.values() if m.get("origem") == "boole" and m.get("resposta") and _dia(m["enviado_em"]) == dia)


def bloqueio_agente(l, agora=None):
    """None se o agente pode mandar mais uma resposta a este lead; senão (código HTTP, corpo)."""
    if not com_boole(l) and not landing_inicial(l):
        return 409, {"erro": "A conversa com este lead está com o Patrick: o agente não responde mais por ele."}
    if msgs_agente(l["id"], l.get("conversa_com_em") or 0) >= AGENTE_MAX_CONVERSA:
        return 409, {"erro": f"O agente já mandou {AGENTE_MAX_CONVERSA} mensagens nesta conversa. Passe para o Patrick."}
    if agente_hoje(agora) >= AGENTE_LIMITE_DIA:
        return 429, {"erro": f"Limite de {AGENTE_LIMITE_DIA} respostas do agente por dia atingido. Volte amanhã."}
    return None


def checar_mao(l, conversa):
    """Mensagem nossa na conversa que não saiu pelo painel (escrita no celular) depois que o agente
    assumiu: a conversa volta para o Patrick. Devolve True se mudou. Chamar sem o lock."""
    with lock:
        if not com_boole(l):
            return False
        desde = l.get("conversa_com_em") or 0
        mao = any(x["de"] == "voce" and x["id"] not in mensagens and x["t"] > desde for x in conversa)
        if mao:
            passar_conversa(l, "patrick", "você escreveu direto no WhatsApp")
    if mao:
        salvar_leads()
    return mao


def autor_msg(x):
    """Quem escreveu a mensagem da conversa: lead, boole (rascunho do agente enviado sem edição) ou patrick."""
    if x["de"] == "lead":
        return "lead"
    m = mensagens.get(x["id"]) or {}
    return "boole" if m.get("origem") == "boole" and not m.get("editado") else "patrick"


def _quando(v, campo, futuro=False):
    """ISO-8601 (sem fuso vale Brasília) -> timestamp. Devolve (t, None) ou (None, erro)."""
    if not isinstance(v, str) or len(v) > 40:
        return None, f"{campo} deve ser data e hora ISO-8601 (ex.: 2026-12-21T10:00:00-03:00)."
    try:
        d = datetime.datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
    except ValueError:
        return None, f"{campo} deve ser data e hora ISO-8601 (ex.: 2026-12-21T10:00:00-03:00)."
    t = (d if d.tzinfo else d.replace(tzinfo=BRT)).timestamp()
    if futuro and not time.time() < t <= time.time() + EXPIRA_MAX:
        return None, f"{campo} deve estar no futuro, em até 7 dias."
    return t, None


def vencer_rascunhos(agora=None):
    """Rascunho com expira_em vencido sai da fila (estado "vencido") e não pode mais ser aprovado."""
    agora = agora or time.time()
    with lock:
        vencidos = [r for r in rascunhos.values() if r["estado"] == "pendente" and r.get("expira_em") and r["expira_em"] <= agora]
        for r in vencidos:
            r["estado"], r["resolvido_em"] = "vencido", agora
        mudou = [l for l in {r["lead_id"] for r in vencidos} if encerrar_se_pronto(leads.get(l))]
        if vencidos:
            salvar_rascunhos()
    if mudou:
        salvar_leads()
    return len(vencidos)


def validar_qualificacao(q):
    """Valida o {"qualificacao": {...}} do agente. Devolve (limpa, None) ou (None, erro)."""
    if not isinstance(q, dict):
        return None, "qualificacao deve ser um objeto JSON."
    extras = set(q) - {"classe", "motivo", "reuniao_em", "retorno_em", "fim", "t"}
    if extras:
        return None, f"qualificacao: campo(s) não aceito(s): {', '.join(sorted(extras))}."
    if q.get("classe") not in CLASSES_QUALI:
        return None, "qualificacao.classe deve ser quente, morno ou frio."
    motivo = q.get("motivo", "")
    if not isinstance(motivo, str) or len(motivo) > 300:
        return None, "qualificacao.motivo deve ser um texto de até 300 caracteres."
    if not isinstance(q.get("fim", False), bool):
        return None, "qualificacao.fim deve ser true ou false."
    t = q.get("t", time.time())
    if not _numero(t) or not 1_000_000_000 <= t <= time.time() + 86400:
        return None, "qualificacao.t deve ser um timestamp Unix em segundos."
    out = {"classe": q["classe"], "motivo": motivo.strip(), "fim": q.get("fim", False), "t": int(t)}
    for campo in ("reuniao_em", "retorno_em"):
        v = q.get(campo)
        if v is None:
            out[campo] = None
            continue
        quando, erro = _quando(v, f"qualificacao.{campo}")
        if erro:
            return None, erro
        out[campo] = datetime.datetime.fromtimestamp(quando, BRT).isoformat(timespec="minutes")
    return out, None


def aplicar_qualificacao(l, q, pediu_parar=False):
    """Grava o resultado do agente no lead. Reunião marcada leva a Reunião; retorno vira o "retorno" do
    painel; fim ou pedido de parar devolvem a conversa ao Patrick; pedido de parar bloqueia o número."""
    with lock:
        if q:
            l["qualificacao"] = q | {"recebida_em": int(time.time())}
            registrar(l, "qualificacao", f"Agente: {q['classe']}" + (f" ({q['motivo']})" if q["motivo"] else ""))
            if q["reuniao_em"]:
                d = datetime.datetime.fromisoformat(q["reuniao_em"])
                registrar(l, "nota", f"Reunião marcada pelo agente para {d:%d/%m} às {d:%H}h{d:%M}")
                if l["status"] in ("novo", "contatado", "respondeu"):
                    l["status"] = "reuniao"
                    registrar(l, "status", f"Status: {NOME_STATUS['reuniao']}")
            if q["retorno_em"]:
                marcar_retorno(l, q["retorno_em"][:10], "combinado pelo agente")
            if q["fim"] and com_boole(l):
                final = [r for r in rascunhos.values() if r["lead_id"] == l["id"] and r["estado"] == "pendente"
                         and r.get("origem") == "boole" and r["tipo"] == "resposta"]
                if final:   # a última mensagem ainda vai sair: a conversa volta para o Patrick depois dela
                    l["encerrar_apos"] = max(final, key=lambda r: r["criado_em"])["id"]
                    registrar(l, "nota", "O agente encerrou a conversa: ela volta para o Patrick depois da última mensagem")
                else:
                    passar_conversa(l, "patrick", "o agente encerrou a conversa")
            elif q["fim"]:
                passar_conversa(l, "patrick", "o agente encerrou a conversa")
        if pediu_parar:
            passar_conversa(l, "patrick", "pediu para parar")
            for r in rascunhos.values():
                if r["lead_id"] == l["id"] and r["estado"] == "pendente":
                    r["estado"], r["resolvido_em"] = "descartado", time.time()
            salvar_rascunhos()
    if pediu_parar:
        bloquear(l.get("whatsapp") or l.get("tel_digitos"), "Pediu para parar (detectado pelo agente do BOOLE)", l)
    salvar_leads()


def respostas_boole(desde=0):
    """Para o n8n: leads em conversa com o agente cuja última mensagem (real, sem as automáticas do
    WhatsApp Business) é depois de `desde` e ainda não foi respondida. Mais antigas primeiro."""
    with lock:
        out = []
        for l in leads.values():
            if not com_boole(l) or lead_bloqueado(l) or l.get("encerrar_apos"):
                continue
            reais = [r for r in respostas_lead(l["id"]) if not r["auto"]]
            if not reais or reais[-1]["t"] <= desde:
                continue
            ultimo = max([m["enviado_em"] for m in mensagens.values() if m["lead_id"] == l["id"]], default=0)
            if ultimo > reais[-1]["t"]:   # já respondida
                continue
            texto = _novas_respostas(l["id"], reais)
            out.append({"lead_id": l["id"], "t": reais[-1]["t"], "texto": texto, "classe": classificar(texto)[0],
                        "mensagens_agente": msgs_agente(l["id"], l.get("conversa_com_em") or 0),
                        "rascunho_pendente": _pendente(l["id"])})
    return sorted(out, key=lambda x: x["t"])


# Envio automático das respostas do agente: só com a chave ligada pelo Patrick, só rascunho de resposta
# do BOOLE, numa conversa que o lead começou, no horário de envio e dentro dos limites do agente.
# Desliga sozinho se o WhatsApp cair ou a Evolution falhar; só o Patrick religa (pela tela).
def conversas_teste():
    """Leads que já receberam resposta do agente aprovada à mão (o teste antes do automático)."""
    with lock:
        return len({m["lead_id"] for m in mensagens.values() if m.get("origem") == "boole" and m.get("resposta") and not m.get("auto")})


def estado_agente(agora=None):
    a = config.get("agente_auto") or {}
    return {"ligado": bool(a.get("ligado")), "motivo": a.get("motivo", ""), "em": a.get("em", 0),
            "enviadas_hoje": agente_hoje(agora), "limite_dia": AGENTE_LIMITE_DIA, "max_conversa": AGENTE_MAX_CONVERSA,
            "conversas_teste": conversas_teste(), "meta_teste": AGENTE_TESTE, "fora_horario": fora_horario(agora),
            "em_conversa": sum(1 for l in leads.values() if com_boole(l))}


def ligar_agente(ligado, motivo=""):
    with lock:
        config["agente_auto"] = {"ligado": bool(ligado), "motivo": motivo, "em": int(time.time())}
    salvar_config()
    if not ligado and motivo:
        avisar("Envio automático do agente desligado", motivo)


def ciclo_agente(agora=None):
    """Envia no máximo uma resposta do agente por ciclo. Devolve o id do rascunho enviado ou None."""
    agora = agora or time.time()
    if not (config.get("agente_auto") or {}).get("ligado"):
        return None
    vencer_rascunhos(agora)
    if fora_horario(agora):
        return None
    _, intervalo = regras_envio()
    with lock:
        ultimo = max((m["enviado_em"] for m in mensagens.values()), default=0)   # intervalo vale para qualquer envio
        fila_ag = sorted((r for r in rascunhos.values() if r["estado"] == "pendente" and r.get("origem") == "boole"
                          and r["tipo"] == "resposta" and not r.get("auto_erro") and r["criado_em"] <= agora - AGENTE_ESPERA),
                         key=lambda r: r["criado_em"])
    if not fila_ag or agora - ultimo < intervalo:
        return None
    est = evolution_estado()
    if not est.get("conectado"):
        ligar_agente(False, f"WhatsApp desconectado ({est.get('estado')}). Confira o número antes de religar.")
        return None
    for r in fila_ag:
        l = leads.get(r["lead_id"])
        if not com_boole(l):
            continue   # a conversa voltou para o Patrick: o rascunho fica para ele decidir
        try:
            if checar_mao(l, conversa_lead(l)):
                continue
        except RuntimeError:
            return None
        codigo, corpo = enviar_rascunho(r["id"], auto=True)
        if codigo == 200:
            return r["id"]
        if codigo == 429:   # limite do dia: espera amanhã
            return None
        if codigo == 409 and "em andamento" in str(corpo.get("erro")):   # outro envio saindo: tenta no próximo ciclo
            return None
        if codigo in (502, 504) or "não conectado" in str(corpo.get("erro")):
            ligar_agente(False, f"Falha no envio automático: {corpo.get('erro')} Confira o WhatsApp antes de religar.")
            return None
        with lock:
            r["auto_erro"] = corpo.get("erro") or f"HTTP {codigo}"   # não tenta de novo: fica para o Patrick
            salvar_rascunhos()
        return None
    return None


def agente_automatico():
    while True:
        time.sleep(AGENTE_CICLO)
        try:
            ciclo_agente()
        except Exception as e:  # nunca derruba a thread
            print(f"[agente] falha no ciclo: {e}", file=sys.stderr)


# ── Buscas: criação e agendamento ──────────────────────────────────────────────
def params_busca(d):
    """Valida e normaliza os parâmetros de uma busca. Devolve (parametros, None) ou (None, erro)."""
    nichos = d.get("nichos", "")
    if isinstance(nichos, list):
        nichos = ",".join(map(str, nichos))
    nichos = [n.strip() for n in re.split(r"[\n,;]", str(nichos)) if n.strip()][:10]
    cidade, uf = str(d.get("cidade") or "").strip(), str(d.get("uf") or "").strip().upper()
    if not nichos or not cidade or not uf:
        return None, "Informe o nicho e a cidade."
    return {"nichos": nichos, "cidade": cidade, "uf": uf, "bairro": str(d.get("bairro") or "").strip(),
            "tamanho": d.get("tamanho") if d.get("tamanho") in TAMANHOS else "padrao",
            "redes": bool(d.get("redes", True)), "sem_site": bool(d.get("sem_site", False))}, None


def criar_busca(d, agenda_id=None):
    """Põe uma busca na fila sequencial (uma por vez, de propósito)."""
    par, erro = params_busca(d)
    if erro:
        return None, erro
    bid = uuid.uuid4().hex
    b = {"id": bid, "criado_em": time.time(), "estado": "na_fila", "etapa": "Na fila", "parametros": par,
         "jobs_motor": [], "avisos": [], "lead_ids": [], "progresso": None}
    if agenda_id:
        b["agenda_id"] = agenda_id
    with fila_cond:
        buscas[bid] = b
        fila.append(bid)
        fila_cond.notify()
    salvar_busca(b)
    return b, None


AGENDA_MAX = 10
DIAS_SEMANA = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]   # índice = time.localtime().tm_wday


def criar_agenda(d):
    """Busca que se repete nos dias e na hora escolhidos. Devolve (agenda, None) ou (None, erro)."""
    par, erro = params_busca(d)
    if erro:
        return None, erro
    dias = sorted({int(x) for x in d.get("dias") or [] if str(x).isdigit() and 0 <= int(x) <= 6})
    hora = str(d.get("hora") or "")
    if not dias:
        return None, "Escolha pelo menos um dia da semana."
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", hora):
        return None, "Hora inválida: use HH:MM."
    with lock:
        ags = config.setdefault("agendas", [])
        if len(ags) >= AGENDA_MAX:
            return None, f"Limite de {AGENDA_MAX} buscas agendadas. Apague uma antes de criar outra."
        a = {"id": uuid.uuid4().hex[:10], "parametros": par, "dias": dias, "hora": hora, "ativo": True,
             "ultima": "", "criado_em": time.time()}
        ags.append(a)
    salvar_config()
    return a, None


def agendas_devidas(agora=None):
    """Agendas ativas cuja hora de hoje já passou e que ainda não rodaram hoje. Se o computador estava
    desligado na hora marcada, roda assim que o painel subir no mesmo dia (uma vez só)."""
    t = time.localtime(agora or time.time())
    hoje, agora_hm = time.strftime("%Y-%m-%d", t), time.strftime("%H:%M", t)
    with lock:
        return [a for a in config.get("agendas", [])
                if a.get("ativo") and t.tm_wday in a["dias"] and a["hora"] <= agora_hm and a.get("ultima") != hoje]


def rodar_agendas(agora=None):
    """Enfileira as buscas devidas. Não empilha: se a busca anterior da mesma agenda ainda está na
    fila ou rodando, marca o dia e espera a próxima vez."""
    hoje = time.strftime("%Y-%m-%d", time.localtime(agora or time.time()))
    criadas, devidas = [], agendas_devidas(agora)
    for a in devidas:
        with lock:
            ocupada = any(b.get("agenda_id") == a["id"] and b["estado"] in ("na_fila", "rodando") for b in buscas.values())
            a["ultima"] = hoje
        if not ocupada:
            b, _ = criar_busca(a["parametros"], a["id"])
            if b:
                criadas.append(b)
    if devidas:
        salvar_config()
    return criadas


def agendador():
    while True:
        try:
            rodar_agendas()
        except Exception as e:  # nunca derruba a thread
            print(f"[agenda] erro: {e}", file=sys.stderr)
        time.sleep(60)


# ── Rascunhos: o agente (ou o painel) prepara, o usuário aprova um por um ───────
# Rascunho não envia nada. O envio de um rascunho só sai pela tela Aprovar (navegador), com
# as mesmas travas da fila (enviar_whatsapp). Assim um agente automatiza tudo até a porta.
RASC_MAX_PENDENTES = 200
RASC_GUARDAR = 30 * 86400      # rascunhos já resolvidos somem depois de 30 dias
ORIGENS_RASC = ("agente", "painel", "boole")   # boole: só o listener do BOOLE grava (do_POST)
TIPOS_RASC = ("primeiro", "followup", "resposta")   # resposta: continuar uma conversa já aberta
TIPOS_GERAR = ("primeiro", "followup")               # candidatos e geração por modelo
STATUS_CONVERSA = ("novo", "contatado", "respondeu", "reuniao", "proposta", "fechado")   # quem pode receber uma resposta (cliente incluso)


# ── Pontuação do lead (0 a 100) ─────────────────────────────────────────────────
# Quanto vale abordar o lead agora. Cada parte tem um motivo em texto, para a tela mostrar o porquê.
# O nicho entra pela taxa de resposta real (aba Desempenho), suavizada pela média geral: com poucos
# envios no nicho, quase não mexe na nota.
NICHO_PESO = 10        # envios "fictícios" na média geral que suavizam a taxa do nicho
NICHO_MIN = 8          # contatos mínimos no nicho para a taxa entrar na pontuação


def _termos_nicho(l):
    """Termos da busca que trouxe o lead, sem acento e no singular: "escritórios de advocacia" e
    "advogado, escritório de advocacia" dividem o termo "escritorio de advocacia"."""
    sing = lambda t: " ".join(w[:-1] if len(w) > 3 and w.endswith("s") else w for w in t.split())
    return {sing(norm(x).strip()) for x in (l.get("nicho") or l.get("categoria") or "").split(",") if x.strip()}


def taxas_nicho():
    """{"geral": taxa, "termos": {termo: {lead_id: respondeu}}}. Conta por lead: respondeu (sem
    resposta automática) a qualquer mensagem de prospecção. Conversas de cliente ficam fora."""
    with lock:
        enviados = {m["lead_id"] for m in mensagens.values() if not m.get("resposta")
                    and not (m.get("incerto") and not m.get("resolvido"))}
        termos, resp = {}, {}
        for lid in enviados:
            l = leads.get(lid)
            if not l:
                continue
            resp[lid] = any(not r["auto"] for r in respostas_lead(lid))
            for t in _termos_nicho(l):
                termos.setdefault(t, {})[lid] = resp[lid]
    return {"geral": sum(resp.values()) / len(resp) if resp else 0, "termos": termos}


def nicho_do_lead(l, taxas):
    """Contatos e respostas de quem veio de buscas com algum termo em comum com este lead."""
    junto = {}
    for t in _termos_nicho(l):
        junto.update(taxas["termos"].get(t, {}))
    if not junto:
        return None
    c, r = len(junto), sum(junto.values())
    return {"contatos": c, "respostas": r, "taxa": (r + NICHO_PESO * taxas["geral"]) / (c + NICHO_PESO)}


def pontuacao(l, taxas=None):
    """(0 a 100, [motivos]). Sem site próprio 40, WhatsApp 20, nota até 10, avaliações até 10,
    base 10 e nicho de -10 a +10 conforme a resposta real. Negócio fechado ou número bloqueado: 0."""
    if l.get("fechado"):
        return 0, ["Negócio fechado no Google"]
    if lead_bloqueado(l):
        return 0, ["Pediu para não receber mensagens"]
    pts, por = 10, []
    av = l.get("site_check") or {}
    if not site_proprio(l.get("site")):
        pts += 40; por.append("Sem site próprio (+40)")
    elif av and not av.get("abre"):
        pts += 30; por.append("Site não abre (+30)")
    else:
        por.append("Já tem site")
        ps = min(15, 5 * len(av.get("problemas") or []))
        if ps:
            pts += ps; por.append(f"Site com {len(av['problemas'])} problema{'s' if len(av['problemas']) > 1 else ''} (+{ps})")
    if l.get("whatsapp"):
        pts += 20; por.append("Tem WhatsApp (+20)")
    else:
        por.append("Sem WhatsApp")
    nota = l.get("nota") or 0
    pn = 10 if nota >= 4.5 else 7 if nota >= 4 else 3 if nota >= 3.5 else 0
    if pn:
        pts += pn; por.append(f"Nota {str(nota).replace('.', ',')} (+{pn})")
    av = round(min(l.get("avaliacoes") or 0, 100) / 10)
    if av:
        pts += av; por.append(f"{l.get('avaliacoes')} avaliações (+{av})")
    taxas = taxas if taxas is not None else taxas_nicho()
    n = nicho_do_lead(l, taxas)
    if n and n["contatos"] >= NICHO_MIN and taxas["geral"]:
        b = max(-10, min(10, round((n["taxa"] / taxas["geral"] - 1) * 20)))
        if b:
            pts += b
            por.append(f"Nicho responde {'mais' if b > 0 else 'menos'} que a média: "
                       f"{n['respostas']} de {n['contatos']} ({'+' if b > 0 else ''}{b})")
    return max(0, min(100, pts)), por


def score_lead(l, taxas=None):
    return pontuacao(l, taxas)[0]


# ── Avaliação do site do lead ──────────────────────────────────────────────────
# Abre a página inicial uma vez e anota o que dá para ver de fora: se abre, se tem botão de
# WhatsApp, se sobrou texto de exemplo do tema, HTTPS e versão para celular. Serve para a
# pontuação e para a mensagem falar de algo real ("o site não abre", "não tem WhatsApp").
SITE_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
SITE_VALIDADE = 30 * 86400        # reavalia depois de 30 dias
SITE_LOTE_MAX = 30
SINAIS_MODELO = [   # (trecho sem acento e em minúsculas, como aparece para o usuário)
    ("lorem ipsum", "Lorem ipsum"), ("a small river named duden", "A small river named Duden"),
    ("ola, mundo!", "Olá, mundo!"), ("hello world!", "Hello world!"), ("just another wordpress site", "Just another WordPress site"),
    ("este e o seu primeiro post", "Este é o seu primeiro post"), ("sample page", "Sample Page"),
    ("read more", "Read More"), ("case studies", "Case Studies"),
]
WA_RE = re.compile(r"wa\.me/|api\.whatsapp\.com|whatsapp\.com/send|web\.whatsapp\.com", re.I)
sites_estado = {"rodando": False, "feitos": 0, "total": 0}


def _baixa_site(url, timeout=12):
    """(status HTTP, url final, html) ou (None, "", motivo do erro)."""
    if not url.startswith(("http://", "https://")):
        url = "http://" + url
    r = urllib.request.Request(url, headers={"User-Agent": SITE_UA, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
                                             "Accept-Language": "pt-BR,pt;q=0.9"})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, resp.geturl(), resp.read(600_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, url, ""
    except Exception as e:   # DNS, conexão recusada, certificado, tempo esgotado
        motivo = getattr(e, "reason", e)
        return None, "", str(motivo)[:120]


def avaliar_site(url):
    """Avaliação do site como o cliente veria. Não guarda o HTML."""
    status, final, html = _baixa_site(url)
    av = {"t": time.time(), "url": url, "status": status, "abre": bool(status and status < 400 and html)}
    if not av["abre"]:
        av["erro"] = f"erro {status}" if status else (html or "não respondeu")
        av["problemas"] = ["O site não abre (" + av["erro"] + ")"]
        return av
    texto = norm(re.sub(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", " ", html, flags=re.S | re.I))
    av.update(https=final.startswith("https://"), whatsapp=bool(WA_RE.search(html)),
              celular=bool(re.search(r'<meta[^>]+name=["\']viewport', html, re.I)),
              modelo=[rotulo for trecho, rotulo in SINAIS_MODELO if trecho in texto])
    probs = []
    if av["modelo"]:
        probs.append("Ainda tem texto de exemplo do tema (" + ", ".join(f"“{m}”" for m in av["modelo"][:3]) + ")")
    if not av["whatsapp"]:
        probs.append("Não tem botão de WhatsApp")
    if not av["https"]:
        probs.append("Sem HTTPS: o navegador mostra “não seguro”")
    if not av["celular"]:
        probs.append("Não está adaptado para celular")
    av["problemas"] = probs
    return av


def avaliar_site_lead(lid):
    """Avalia e guarda em lead["site_check"]. Devolve (código, corpo)."""
    with lock:
        l = leads.get(lid)
        site = l and l.get("site")
    if not l:
        return 404, {"erro": "Lead não encontrado."}
    if not site_proprio(site):
        return 400, {"erro": "Este lead não tem site próprio para avaliar."}
    av = avaliar_site(site)
    with lock:
        l["site_check"] = av
        registrar(l, "nota", "Site avaliado: " + ("; ".join(av["problemas"]) if av["problemas"] else "nada a apontar"))
    salvar_leads()
    return 200, av


def precisa_avaliar(l, agora=None):
    av = l.get("site_check")
    return (site_proprio(l.get("site")) and l.get("status") in ("novo", "contatado", "respondeu")
            and not lead_bloqueado(l) and (not av or (agora or time.time()) - av.get("t", 0) > SITE_VALIDADE))


def avaliar_sites_lote(n=SITE_LOTE_MAX):
    """Avalia em segundo plano, um site por vez, os leads com site ainda sem avaliação (ou antiga),
    na ordem da pontuação. Devolve o estado; não roda dois lotes ao mesmo tempo."""
    with lock:
        if sites_estado["rodando"]:
            return dict(sites_estado)
        taxas = taxas_nicho()
        ids = [l["id"] for l in sorted((l for l in leads.values() if precisa_avaliar(l)),
                                       key=lambda l: -score_lead(l, taxas))][:max(1, min(SITE_LOTE_MAX, int(n or SITE_LOTE_MAX)))]
        sites_estado.update(rodando=bool(ids), feitos=0, total=len(ids))
    def roda():
        try:
            for lid in ids:
                avaliar_site_lead(lid)
                with lock:
                    sites_estado["feitos"] += 1
        finally:
            with lock:
                sites_estado["rodando"] = False
    if ids:
        threading.Thread(target=roda, daemon=True).start()
    return dict(sites_estado)


def motivo_lead(l):
    av = l.get("site_check") or {}
    partes = ["Sem site" if not site_proprio(l.get("site")) else "Site não abre" if av and not av.get("abre")
              else f"Site com {len(av['problemas'])} problema{'s' if len(av['problemas']) > 1 else ''}" if av.get("problemas")
              else "Tem site"]
    if l.get("nota"):
        partes.append(f"nota {str(l['nota']).replace('.', ',')} ({l.get('avaliacoes') or 0} avaliações)")
    return " · ".join(partes)


def numero_em_uso(l, followup=False):
    """Outro lead com o mesmo WhatsApp que já foi abordado (saiu de Novo, recebeu mensagem pela fila
    ou tem rascunho de prospecção esperando). A mesma empresa costuma aparecer duas vezes no Google
    (filial, cadastro repetido): sem esta trava, ela recebe a mesma abordagem duas vezes.
    No follow-up, só barra se o outro lead já recebeu follow-up ou tem rascunho esperando: o
    número continua merecendo um follow-up só.
    Devolve o nome desse outro lead, ou "" se o número está livre."""
    k = chave_tel(l.get("whatsapp"))
    if not k:
        return ""
    with lock:
        outros = {o["id"]: o for o in leads.values() if o["id"] != l["id"] and chave_tel(o.get("whatsapp")) == k}
        if not outros:
            return ""
        for o in outros.values():
            if not followup and o.get("status") != "novo":
                return o["nome"]
        for m in mensagens.values():
            if m["lead_id"] in outros and (not followup or m.get("followup")):
                return outros[m["lead_id"]]["nome"]
        for r in rascunhos.values():
            if r["estado"] == "pendente" and r["tipo"] != "resposta" and r["lead_id"] in outros:
                return outros[r["lead_id"]]["nome"]
    return ""


def msg_numero_em_uso(nome):
    return f"Este WhatsApp é o mesmo do lead “{nome}”, que já foi abordado. Siga a conversa por lá."


def pode_rascunho(l, tipo):
    """None se o lead pode receber um rascunho desse tipo agora; senão, o motivo."""
    if not l:
        return "Lead não encontrado."
    if lead_bloqueado(l):
        return MSG_BLOQUEADO
    if tipo != "resposta" and sem_whatsapp(l):
        return "Este número não tem WhatsApp (conferido em " + time.strftime("%d/%m", time.localtime(l["wa_check"]["t"])) + ")."
    if tipo != "resposta":
        outro = numero_em_uso(l, tipo == "followup")
        if outro:
            return msg_numero_em_uso(outro)
    if tipo == "followup":
        return followup_bloqueio(l)
    if tipo == "resposta":
        if l.get("status") not in STATUS_CONVERSA or l.get("fechado"):
            return "Resposta só para leads em Novo, Contatado, Respondeu, Reunião ou Fechado (cliente)."
        if not 10 <= len(re.sub(r"\D", "", str(l.get("whatsapp") or ""))) <= 15:
            return "Lead sem WhatsApp."
        return None
    if l.get("status") != "novo" or l.get("fechado"):
        return "O primeiro contato é só para leads em Novo."
    if not 10 <= len(re.sub(r"\D", "", str(l.get("whatsapp") or ""))) <= 15:
        return "Lead sem WhatsApp."
    return None


def _pendente(lid):
    return any(r["lead_id"] == lid and r["estado"] == "pendente" for r in rascunhos.values())


def criar_rascunho(lid, texto, tipo="primeiro", modelo=None, motivo="", origem="agente", expira_em=None):
    """Devolve (rascunho, None) ou (None, erro). `expira_em`: ISO-8601; depois disso o rascunho vence."""
    texto = str(texto or "").strip()
    if tipo not in TIPOS_RASC:
        return None, "Tipo inválido: use primeiro, followup ou resposta."
    if not texto or len(texto) > 2000:
        return None, "Mensagem vazia ou com mais de 2000 caracteres."
    expira = None
    if expira_em is not None:
        expira, erro = _quando(expira_em, "expira_em", futuro=True)
        if erro:
            return None, erro
    agora = time.time()
    vencer_rascunhos(agora)
    with lock:
        l = leads.get(lid)
        erro = pode_rascunho(l, tipo)
        if erro:
            return None, erro
        if tipo == "resposta" and origem == "boole":
            if l.get("encerrar_apos"):
                return None, "O agente já encerrou esta conversa (fim: true). A última mensagem espera aprovação."
            barra = bloqueio_agente(l)
            if barra and barra[0] == 409:   # o limite do dia não impede preparar: só o envio espera
                return None, barra[1]["erro"]
        elif tipo == "resposta" and origem == "agente" and com_boole(l):
            return None, ("Este lead está em conversa com o agente do BOOLE. Para responder você, "
                          "passe a conversa para o Patrick no painel (ou escreva pela tela).")
        if _pendente(lid):
            return None, "Já existe um rascunho pendente para este lead."
        pend = [r for r in rascunhos.values() if r["estado"] == "pendente"]
        if len(pend) >= RASC_MAX_PENDENTES:
            return None, f"Já há {RASC_MAX_PENDENTES} rascunhos esperando aprovação. Aprove ou descarte antes de criar mais."
        if any(r["texto"] == texto for r in pend):
            return None, "Texto idêntico a outro rascunho pendente. Varie a mensagem."
        for rid in [k for k, r in rascunhos.items() if r["estado"] != "pendente" and agora - r.get("resolvido_em", agora) > RASC_GUARDAR]:
            if rascunhos[rid].get("anexo") and rascunhos[rid]["estado"] == "descartado":
                _apaga_anexo(rascunhos[rid]["anexo"])
            del rascunhos[rid]
        t = next((t for t in config.get("templates", []) if t["id"] == modelo), None)
        rid = uuid.uuid4().hex[:12]
        rascunhos[rid] = {"id": rid, "lead_id": lid, "texto": texto, "tipo": tipo, "modelo": t["id"] if t else None,
                          "motivo": str(motivo or motivo_lead(l))[:300], "origem": origem if origem in ORIGENS_RASC else "agente",
                          "estado": "pendente", "criado_em": agora} | ({"expira_em": int(expira)} if expira else {})
        salvar_rascunhos()
        return rascunhos[rid], None


# ── Arquivo anexado a um rascunho de resposta ───────────────────────────────────
# Só em resposta (conversa que o lead começou): arquivo no primeiro contato tem cara de spam e pesa
# contra o número. O tipo é conferido pelos primeiros bytes, não pelo nome. O arquivo fica em
# painel/dados/anexos/ (fora do git) e continua lá depois do envio, para o histórico.
ANEXO_MAX = 10 * 1024 * 1024
ANEXO_TIPOS = {"pdf": ("application/pdf", "document", b"%PDF-"),
               "jpg": ("image/jpeg", "image", b"\xff\xd8\xff"),
               "png": ("image/png", "image", b"\x89PNG\r\n\x1a\n")}
MSG_ANEXO_SO_RESPOSTA = ("Arquivo só vai em resposta, numa conversa que o lead já começou. "
                         "No primeiro contato e no follow-up, mande só texto.")


def validar_rascunhos_boole(d):
    """Regras extras de POST /api/rascunhos pelo listener do BOOLE: recusa a chamada inteira, antes de
    criar qualquer rascunho. Devolve (código HTTP, corpo) ou None. O resto é com criar_rascunho."""
    if not isinstance(d, dict):
        return 400, {"erro": "O corpo deve ser um objeto JSON."}
    itens = d.get("itens", [d])
    if not isinstance(itens, list) or not itens or not all(isinstance(it, dict) for it in itens):
        return 400, {"erro": "itens deve ser uma lista de objetos, com pelo menos um."}
    if len(itens) > BOOLE_MAX_ITENS:
        return 400, {"erro": f"Até {BOOLE_MAX_ITENS} rascunhos por chamada."}
    if "anexo" in d or any("anexo" in it for it in itens):
        return 400, {"erro": "Pelo BOOLE, rascunho não aceita anexo."}
    if any((it.get("tipo") or "primeiro") not in ("primeiro", "resposta") for it in itens):
        return 403, {"erro": "Pelo BOOLE, o rascunho só pode ser do tipo primeiro ou resposta."}
    return None


def caminho_anexo(a):
    return os.path.join(DIR_ANEXOS, f"{a['id']}.{a['ext']}")


def _apaga_anexo(a):
    try:
        os.remove(caminho_anexo(a))
    except OSError:
        pass


def _nome_anexo(nome, ext):
    nome = os.path.basename(str(nome or "").replace("\\", "/"))
    nome = re.sub(r'[\x00-\x1f<>:"/\\|?*]+', "", nome).strip(" .")
    base = re.sub(r"\.(pdf|jpe?g|png)$", "", nome, flags=re.I).strip(" .")[:100] or "arquivo"
    return f"{base}.{ext}"


def anexar(rid, nome, conteudo_b64):
    """Guarda o arquivo (base64, com ou sem o prefixo data:) e liga ao rascunho pendente de resposta.
    Troca o anexo anterior, se houver. Devolve (código HTTP, corpo)."""
    b64 = re.sub(r"^data:[^,]*,", "", str(conteudo_b64 or "").strip())
    try:
        dados = base64.b64decode(b64, validate=True)
    except ValueError:
        return 400, {"erro": "Arquivo inválido."}
    if not dados:
        return 400, {"erro": "Arquivo vazio."}
    if len(dados) > ANEXO_MAX:
        return 413, {"erro": "O arquivo passa de 10 MB."}
    ext = next((e for e, (_, _, assinatura) in ANEXO_TIPOS.items() if dados.startswith(assinatura)), None)
    if not ext:
        return 415, {"erro": "Só dá para anexar PDF, JPG ou PNG."}
    with lock:
        r = rascunhos.get(rid)
        if not r or r["estado"] != "pendente":
            return 404, {"erro": "Rascunho não encontrado ou já resolvido."}
        if r["tipo"] != "resposta":
            return 400, {"erro": MSG_ANEXO_SO_RESPOSTA}
        a = {"id": uuid.uuid4().hex[:16], "nome": _nome_anexo(nome, ext), "ext": ext,
             "tamanho": len(dados), "em": time.time()}
        os.makedirs(DIR_ANEXOS, exist_ok=True)
        tmp = caminho_anexo(a) + ".tmp"
        with open(tmp, "wb") as f:
            f.write(dados)
        os.replace(tmp, caminho_anexo(a))
        antigo, r["anexo"] = r.get("anexo"), a
        salvar_rascunhos()
    if antigo:
        _apaga_anexo(antigo)
    return 200, rascunho_publico(r)


def tirar_anexo(rid):
    with lock:
        r = rascunhos.get(rid)
        if not r or r["estado"] != "pendente":
            return 404, {"erro": "Rascunho não encontrado ou já resolvido."}
        a = r.pop("anexo", None)
        salvar_rascunhos()
    if a:
        _apaga_anexo(a)
    return 200, rascunho_publico(r)


def achar_anexo(aid):
    """Metadados do anexo pelo id, num rascunho ou numa mensagem enviada."""
    with lock:
        for x in list(rascunhos.values()) + list(mensagens.values()):
            a = x.get("anexo")
            if a and a.get("id") == aid:
                return a
    return None


def _dm(dia):
    """AAAA-MM-DD → "sex 18/12"."""
    d = datetime.date.fromisoformat(dia)
    return f"{DIAS_SEMANA[d.weekday()]} {d.day:02d}/{d.month:02d}"


def rascunho_publico(r):
    l = leads.get(r["lead_id"]) or {}
    ok = pode_rascunho(l, r["tipo"]) if r["estado"] == "pendente" else None
    prazo = prazo_do_lead(r["lead_id"]) if r["tipo"] == "followup" and r["estado"] == "pendente" else None
    return r | {"lead": {k: l.get(k) for k in ("nome", "categoria", "bairro", "cidade", "uf", "site", "nota", "avaliacoes", "status", "maps", "conversa_com")},
                "invalido": ok, "prazo": prazo}


def lista_rascunhos(estado="pendente"):
    """Em ordem de criação, mas follow-up perto de perder o prazo vem primeiro (o mais curto antes)."""
    vencer_rascunhos()
    with lock:
        rs = [rascunho_publico(r) for r in rascunhos.values() if estado == "todos" or r["estado"] == estado]
    urg = lambda r: (0, r["prazo"]["vence_em"]) if r["prazo"] and r["prazo"]["urgente"] and not r["invalido"] else (1, 0)
    return sorted(rs, key=lambda r: (urg(r), r["criado_em"]))


def candidatos(tipo="primeiro", n=20, cidade="", sem_site=False, com_site=False):
    """Leads prontos para um rascunho, na ordem de prioridade, sem os que já têm rascunho pendente."""
    n = max(1, min(100, int(n or 20)))
    if tipo == "followup":
        fu = {p["lead_id"]: p for p in lista_followup()["prontos"]}
        with lock:
            ls = [leads[i] for i in fu if i in leads]
    else:
        with lock:
            ls = [l for l in leads.values() if pode_rascunho(l, "primeiro") is None]
        taxas = taxas_nicho()
        ls.sort(key=lambda l: -score_lead(l, taxas))
    with lock:
        ls = [l for l in ls if not _pendente(l["id"]) and not (tipo != "followup" and l.get("landing_pedido"))
              and (not cidade or norm(l.get("cidade") or "") == norm(cidade))
              and (not sem_site or not site_proprio(l.get("site")))
              and (not com_site or site_proprio(l.get("site")))]
    out = []
    for l in ls[:n]:
        c = {k: l.get(k) for k in ("id", "nome", "categoria", "bairro", "cidade", "uf", "site", "nota", "avaliacoes", "instagram")}
        c["motivo"] = motivo_lead(l)
        if tipo == "followup":
            c["primeira_mensagem"] = fu[l["id"]]["texto"]
            c["dias"] = fu[l["id"]]["dias"]
            p = fu[l["id"]]
            c.update(vence_dia=p["vence_dia"], vence_em=p["vence_em"], uteis=p["uteis"], urgente=p["urgente"])
            c["motivo"] = f"Sem resposta há {p['dias']} dias, prazo até {_dm(p['vence_dia'])}"
        out.append(c)
    return out


PUBLICOS_TPL = ("", "sem_site", "com_site")


def publico_tpl(t):
    """Para quem o modelo serve: "" (todos), "sem_site" ou "com_site". Bases antigas não têm o campo:
    vale o id ("sem_site…" é para quem não tem site)."""
    p = t.get("para")
    if p in PUBLICOS_TPL:
        return p
    return "sem_site" if str(t.get("id", "")).startswith("sem_site") else ""


def tpl_serve(t, l):
    p = publico_tpl(t)
    return not p or (p == "com_site") == site_proprio(l.get("site"))


def gerar_rascunhos(tipo="primeiro", n=10, cidade="", sem_site=False, com_site=False):
    """Rascunhos a partir dos modelos, alternando entre eles para os textos não saírem iguais.
    Cada lead só recebe modelo que serve para ele: "Para quem não tem site" não vai para quem tem,
    e o de quem já tem site (ex.: atendimento com IA) não vai para quem não tem."""
    with lock:
        tpls = [t for t in config.get("templates", []) if bool(t.get("followup")) == (tipo == "followup")]
    if not tpls:
        return [], [{"erro": "Nenhum modelo de " + ("follow-up" if tipo == "followup" else "primeiro contato") + " cadastrado."}]
    criados, erros = [], []
    cands = candidatos(tipo, n + 10, cidade, sem_site, com_site)   # alguns podem cair na conferência do WhatsApp
    conferir_antes([c["id"] for c in cands])
    for i, c in enumerate(cands):
        if len(criados) >= n:
            break
        with lock:
            l = leads[c["id"]]
        opcoes = [t for t in tpls if tpl_serve(t, l)]
        if not opcoes:
            erros.append({"lead_id": l["id"], "erro": "Nenhum modelo serve para este lead (" +
                          ("ele já tem site" if site_proprio(l.get("site")) else "ele não tem site") + ")."})
            continue
        t = opcoes[i % len(opcoes)]
        r, erro = criar_rascunho(l["id"], _preenche(t["texto"], l), tipo, t["id"], c["motivo"], "painel")
        (criados.append(r) if r else erros.append({"lead_id": l["id"], "erro": erro}))
    return criados, erros


def enviar_rascunho(rid, texto=None, fora_horario_ok=False, auto=False):
    """Chamado pela tela Aprovar (o handler confere que veio do navegador) ou, com `auto`, pelo envio
    automático das respostas do agente (ciclo_agente, com a chave ligada pelo Patrick)."""
    vencer_rascunhos()
    with lock:
        r = rascunhos.get(rid)
        prospeccao = bool(r and r["estado"] == "pendente" and r["tipo"] != "resposta")
    motivo = fora_horario() if prospeccao and not fora_horario_ok else None
    if motivo:
        return 409, {"erro": motivo, "fora_horario": True}
    with lock:
        r = rascunhos.get(rid)
        if r and r["estado"] == "vencido":
            return 410, {"erro": "Este rascunho venceu (os horários oferecidos já iam passar). O agente prepara outro."}
        if not r or r["estado"] != "pendente":
            return 404, {"erro": "Rascunho não encontrado ou já resolvido."}
        if texto is not None:
            texto = str(texto).strip()
            if texto != r["texto"]:
                r["texto"], r["editado"] = texto, True
        lid, txt, tipo, modelo, anexo = r["lead_id"], r["texto"], r["tipo"], r.get("modelo"), r.get("anexo")
        origem, editado = r.get("origem", ""), bool(r.get("editado"))
    codigo, corpo = enviar_whatsapp(lid, txt, tipo == "followup", modelo, tipo == "resposta", anexo, origem, editado, auto)
    with lock:
        if codigo == 200 or corpo.get("incerto"):
            r["estado"], r["resolvido_em"] = ("enviado" if codigo == 200 else "incerto"), time.time()
            if auto:
                r["auto"] = True
        else:
            r["erro"] = corpo.get("erro")
        salvar_rascunhos()
        mudou = encerrar_se_pronto(leads.get(lid))
    if mudou:
        salvar_leads()
    return codigo, corpo | {"rascunho": rascunho_publico(r)}


# ── Respostas: classificação sugerida (nada muda sem o clique do usuário) ───────
# Regras simples sobre o texto sem acento. É uma sugestão para ordenar o trabalho: quem decide
# o status é o usuário (ou o agente, pedindo aprovação antes).
CLASSES = [   # (classe, rótulo, regex) na ordem de prioridade
    # Recusa educada ("no momento não temos interesse"): descarta sem bloquear. Vem antes de tudo,
    # porque costuma vir junto de uma saudação com "?" ou de um "agradeço".
    ("recusa", "Sem interesse", re.compile(r"\b(nao (tenho|temos|ha|tem) (interesse|necessidade)|sem interesse|nao,? obrigad\w*|nao (tenho|temos) necessidade|"
                                           r"nao (estou|estamos|to|tou) (precisando|interessad\w*|procurando)|"
                                           r"nao (preciso|precisamos|necessito|necessitamos)|nao (e|eh) o momento|"
                                           r"no momento nao (temos|tenho|estou|estamos|preciso|precisamos|ha)|"
                                           r"infelizmente nao|dispens\w*|nao vamos (precisar|querer|fazer)|"
                                           r"(obrigad\w*|agradec\w*)[^.!?]{0,30}\bmas nao)\b")),
    ("reuniao", "Quer conversar", re.compile(r"\b(reuniao|marcar|agendar|agenda|horario|me liga|pode ligar|liga\w* pra mim|"
                                               r"chamada|ligacao|(conversar|falar|ligar)\b.{0,20}\b(amanha|hoje|semana que vem|"
                                               r"segunda|terca|quarta|quinta|sexta))\b")),
    ("ja_tem", "Já tem fornecedor", re.compile(r"\bja (tenho|temos|possuo|possuimos|fiz|fizemos|uso|usamos)\b.{0,30}"
                                               r"\b(site|pagina|agencia|empresa|alguem|programador|designer)\b|\bja (tenho|temos) (um|uma)\b")),
    ("interesse", "Interessado", re.compile(r"\b(quero|queria|tenho interesse|interessad\w*|pode (mandar|enviar|me mandar|"
                                            r"mostrar)|manda\w*|quanto (custa|fica|sai|cobra)|valor\w*|preco\w*|orcamento\w*|"
                                            r"como funciona|gostaria|bora|vamos|sim|claro|com certeza|pode sim)\b")),
    ("duvida", "Pergunta", re.compile(r"\?|\b(quem (e|fala)|do que se trata|que empresa|como (achou|conseguiu))\b")),
]
SUGESTAO = {
    "parar": ("bloquear", "Pediu para parar de receber mensagens: bloqueie o número hoje (ele vai para Descartado)."),
    "reuniao": ("reuniao", "Quer conversar: combine dia e hora e mude para Reunião."),
    "recusa": ("descartado", "Recusou com educação: descarte (sem bloquear). Se quiser, agradeça numa linha."),
    "ja_tem": ("descartado", "Já tem site ou fornecedor: agradeça e descarte (sem bloquear)."),
    "interesse": ("responder", "Mostrou interesse: responda hoje, com o exemplo ou o portfólio."),
    "duvida": ("responder", "Fez uma pergunta: responda e explique em uma ou duas frases."),
    "outro": ("responder", "Leia a resposta e decida o próximo passo."),
}


def classificar(texto):
    """(classe, rótulo) de uma resposta. Pedido de parar sempre vence."""
    if eh_optout(texto):
        return "parar", "Pediu para parar"
    t = norm(texto)
    for classe, rotulo, rx in CLASSES:
        m = rx.search(t)
        if m:
            # "Já tenho site, mas se quiser mandar um modelo…": o que vem depois do "já tenho" manda
            if classe == "ja_tem" and CLASSES_RX["interesse"].search(t[m.end():]):
                return "interesse", "Interessado"
            return classe, rotulo
    return "outro", "Outra resposta"


CLASSES_RX = {c: rx for c, _, rx in CLASSES}


def _novas_respostas(lid, reais):
    """Mensagens do lead desde o nosso último contato (fila, wa.me ou celular), juntas num texto só:
    "não quero" + "por favor" se lê como um pedido. Sem contato registrado, vale só a última."""
    l = leads.get(lid) or {}
    ultimo = max([m["enviado_em"] for m in mensagens.values() if m["lead_id"] == lid] +
                 [e["t"] for e in l.get("historico", []) if e["tipo"] == "whatsapp"], default=0)
    novas = [r for r in reais if r["t"] > ultimo] or reais[-1:]
    return "\n".join(str(r.get("texto", "")) for r in novas)


def respostas_para_tratar():
    """Leads em Respondeu (ou ainda em Contatado) com resposta pela fila, da mais recente para a mais antiga."""
    with lock:
        por_lead, reais_por_lead = {}, {}
        for lid in {m["lead_id"] for m in mensagens.values()}:
            reais = [r for r in respostas_lead(lid) if not r["auto"]]
            if reais:
                por_lead[lid], reais_por_lead[lid] = reais[-1], reais
        em_conversa = {r["dono"] for r in por_lead.values() if (mensagens.get(r["dono"]) or {}).get("resposta")}
        enviado = {}   # último contato nosso por lead: pela fila ou registrado à mão (wa.me, celular)
        for m in mensagens.values():
            enviado[m["lead_id"]] = max(enviado.get(m["lead_id"], 0), m["enviado_em"])
        out = []
        for lid, r in por_lead.items():
            l = leads.get(lid)
            if not l or lead_bloqueado(l):
                continue
            # Reunião e cliente (Fechado) só entram quando a conversa segue pelo painel (rascunho de resposta)
            if l["status"] not in ("contatado", "respondeu", "proposta") and not (l["status"] in ("reuniao", "fechado") and r["dono"] in em_conversa):
                continue
            if (l.get("resposta_tratada") or 0) >= r["t"]:   # o usuário marcou "Já tratei"
                continue
            ultimo = max([enviado.get(lid, 0)] + [e["t"] for e in l.get("historico", []) if e["tipo"] == "whatsapp"])
            if ultimo > r["t"]:   # já respondemos depois da última mensagem dele
                continue
            texto = _novas_respostas(lid, reais_por_lead[lid])
            classe, rotulo = classificar(texto)
            acao, dica = SUGESTAO[classe]
            out.append({"lead_id": lid, "nome": l["nome"], "status": l["status"], "categoria": l.get("categoria", ""),
                        "cidade": l.get("cidade", ""), "resposta": texto, "t": r["t"],
                        "classe": classe, "rotulo": rotulo, "acao": acao, "dica": dica,
                        "conversa_com": l.get("conversa_com") or "patrick",
                        "rascunho_pendente": _pendente(lid)})
    return sorted(out, key=lambda x: -x["t"])


def marcar_tratada(lid, nota="", forcar=False):
    """"Marcar como lida": tira a última resposta do lead da lista, sem mexer no funil. Se ele mandar
    outra mensagem depois, volta para a lista. Devolve (código HTTP, corpo)."""
    nota = str(nota or "").strip()[:500]
    with lock:
        l = leads.get(lid)
        if not l:
            return 404, {"erro": "Lead não encontrado."}
        reais = [r for r in respostas_lead(lid) if not r["auto"]]
        if not reais:
            return 400, {"erro": "Este lead não tem resposta para tratar."}
        if classificar(_novas_respostas(lid, reais))[0] == "parar" and not forcar:   # pedido de parar se resolve bloqueando
            return 400, {"erro": "Essa resposta parece um pedido para parar. Bloqueie o número ou, se não for, use \"Não é pedido para parar\"."}
        l["resposta_tratada"] = reais[-1]["t"]
        registrar(l, "nota", "Resposta tratada" + (f": {nota}" if nota else " (sem nada a responder)"))
    salvar_leads()
    return 200, {"ok": True, "lead_id": lid}


# ── Clientes e pagamentos ───────────────────────────────────────────────────────
# Cada lead pode ter projetos (o que foi vendido), cada um com parcelas. Valores em centavos e
# datas em AAAA-MM-DD (dia local). Fica dentro do lead, em leads.json: uma busca nova não mexe nisso.
PARCELAS_MAX = 24


def _hoje():
    return time.strftime("%Y-%m-%d")


def _data(v, campo):
    """Devolve (AAAA-MM-DD, None) ou (None, erro). Aceita também DD/MM/AAAA."""
    v = str(v or "").strip()
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", v)
    if m:
        v = f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    try:
        return datetime.date.fromisoformat(v).isoformat(), None
    except ValueError:
        return None, f"Data inválida em {campo}: use AAAA-MM-DD ou DD/MM/AAAA."


def _centavos(v):
    """R$ em centavos: aceita 700, 700.5, "700,50", "R$ 1.234,56". None se inválido ou ≤ 0."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        c = round(v * 100)
    else:
        t = re.sub(r"[^\d,.]", "", str(v or ""))
        if "," in t:
            t = t.replace(".", "").replace(",", ".")
        try:
            c = round(float(t) * 100)
        except ValueError:
            return None
    return c if 0 < c <= 100_000_000 else None


def fmt_reais(c):
    return "R$ " + f"{c / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _mais_meses(data, n):
    d = datetime.date.fromisoformat(data)
    mes = d.month - 1 + n
    ano, mes = d.year + mes // 12, mes % 12 + 1
    dias = [31, 29 if ano % 4 == 0 and (ano % 100 or ano % 400 == 0) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][mes - 1]
    return datetime.date(ano, mes, min(d.day, dias)).isoformat()


def _parcelas(total, n, primeiro):
    """n parcelas mensais que somam `total` (a diferença de centavos vai na última)."""
    base = total // n
    return [{"valor": base + (total - base * n if i == n - 1 else 0), "vencimento": _mais_meses(primeiro, i),
             "pago_em": None} for i in range(n)]


def _numera(pr):
    for i, p in enumerate(pr["parcelas"], 1):
        p["n"] = i


def _n_parcelas(v):
    try:
        n = 1 if v in (None, "") else int(v)
    except (TypeError, ValueError):
        return None
    return n if 1 <= n <= PARCELAS_MAX else None


def achar_projeto(pid):
    """(lead, projeto) ou (None, None). Chamar com o lock."""
    for l in leads.values():
        for pr in l.get("projetos") or []:
            if pr["id"] == pid:
                return l, pr
    return None, None


def situacao(p, hoje=None):
    hoje = hoje or _hoje()
    return "paga" if p.get("pago_em") else "atrasada" if p["vencimento"] < hoje else "hoje" if p["vencimento"] == hoje else "a_vencer"


def projeto_publico(pr, hoje=None):
    hoje = hoje or _hoje()
    ps = [p | {"situacao": situacao(p, hoje)} for p in pr["parcelas"]]
    abertas = [p for p in ps if not p["pago_em"]]
    return pr | {"parcelas": ps, "total": sum(p["valor"] for p in ps),
                 "pago": sum(p["valor"] for p in ps if p["pago_em"]),
                 "em_aberto": sum(p["valor"] for p in abertas),
                 "atrasado": sum(p["valor"] for p in abertas if p["situacao"] == "atrasada"),
                 "proxima": min(abertas, key=lambda p: p["vencimento"]) if abertas else None}


def criar_projeto(lid, d):
    """Novo projeto vendido para o lead. Devolve (código, corpo). Não muda o status do funil."""
    desc = str(d.get("descricao") or "").strip()[:200]
    total = _centavos(d.get("valor"))
    n = _n_parcelas(d.get("parcelas"))
    primeiro, erro = _data(d.get("primeiro_vencimento"), "primeiro vencimento")
    if not desc:
        return 400, {"erro": "Informe o que foi vendido (descrição)."}
    if total is None:
        return 400, {"erro": "Valor inválido."}
    if n is None:
        return 400, {"erro": f"Parcelas: de 1 a {PARCELAS_MAX}."}
    if erro:
        return 400, {"erro": erro}
    entregue = None
    if d.get("entregue_em"):
        entregue, erro = _data(d.get("entregue_em"), "entrega")
        if erro:
            return 400, {"erro": erro}
    with lock:
        l = leads.get(lid)
        if not l:
            return 404, {"erro": "Lead não encontrado."}
        pr = {"id": uuid.uuid4().hex[:10], "descricao": desc, "criado_em": time.time(), "entregue_em": entregue,
              "obs": str(d.get("obs") or "").strip()[:1000], "parcelas": _parcelas(total, n, primeiro)}
        _numera(pr)
        l.setdefault("projetos", []).append(pr)
        registrar(l, "nota", f"Projeto: {desc}, {fmt_reais(total)}" + (f" em {n}x" if n > 1 else "") +
                  f", primeiro vencimento em {datetime.date.fromisoformat(primeiro).strftime('%d/%m/%Y')}")
        salvar_leads()
        return 201, projeto_publico(pr)


def pagar_parcela(pid, n, pago_em=None, desfazer=False, valor=None):
    """Marca a parcela como paga. Com `valor` menor que o da parcela (pagamento parcial), ela se divide:
    a parte paga fica registrada e o restante vira uma parcela em aberto com o mesmo vencimento."""
    parcial = None
    if valor not in (None, "") and not desfazer:
        parcial = _centavos(valor)
        if parcial is None:
            return 400, {"erro": "Valor pago inválido."}
    with lock:
        l, pr = achar_projeto(pid)
        p = next((x for x in (pr or {}).get("parcelas", []) if x["n"] == n), None)
        if not p:
            return 404, {"erro": "Parcela não encontrada."}
        if parcial is not None:
            if p["pago_em"]:
                return 400, {"erro": "Essa parcela já está paga."}
            if parcial > p["valor"]:
                return 400, {"erro": f"O valor pago passa o da parcela ({fmt_reais(p['valor'])})."}
            if parcial < p["valor"]:
                data, erro = _data(pago_em or _hoje(), "data do pagamento")
                if erro:
                    return 400, {"erro": erro}
                resto = {"valor": p["valor"] - parcial, "vencimento": p["vencimento"], "pago_em": None}
                p["valor"], p["pago_em"] = parcial, data
                pr["parcelas"].insert(pr["parcelas"].index(p) + 1, resto)
                _numera(pr)
                registrar(l, "nota", f"Recebido em parte: {fmt_reais(parcial)} de {pr['descricao']} em "
                          f"{datetime.date.fromisoformat(data).strftime('%d/%m/%Y')}; falta {fmt_reais(resto['valor'])}")
                salvar_leads()
                return 200, projeto_publico(pr)
        rot = f"parcela {n}/{len(pr['parcelas'])} de {pr['descricao']} ({fmt_reais(p['valor'])})"
        if desfazer:
            p["pago_em"] = None
            registrar(l, "nota", f"Pagamento desfeito: {rot}")
        else:
            data, erro = _data(pago_em or _hoje(), "data do pagamento")
            if erro:
                return 400, {"erro": erro}
            p["pago_em"] = data
            registrar(l, "nota", f"Recebido: {rot} em {datetime.date.fromisoformat(data).strftime('%d/%m/%Y')}")
        salvar_leads()
        return 200, projeto_publico(pr)


def reparcelar(pid, d):
    """Divide o que falta pagar em novas parcelas (as pagas ficam como estão)."""
    n = _n_parcelas(d.get("parcelas"))
    primeiro, erro = _data(d.get("primeiro_vencimento"), "primeiro vencimento")
    if n is None:
        return 400, {"erro": f"Parcelas: de 1 a {PARCELAS_MAX}."}
    if erro:
        return 400, {"erro": erro}
    with lock:
        l, pr = achar_projeto(pid)
        if not pr:
            return 404, {"erro": "Projeto não encontrado."}
        pagas = [p for p in pr["parcelas"] if p["pago_em"]]
        aberto = sum(p["valor"] for p in pr["parcelas"] if not p["pago_em"])
        if not aberto:
            return 400, {"erro": "Não há valor em aberto neste projeto."}
        pr["parcelas"] = pagas + _parcelas(aberto, n, primeiro)
        _numera(pr)
        registrar(l, "nota", f"Reparcelado: {fmt_reais(aberto)} de {pr['descricao']} em {n}x, a partir de "
                  f"{datetime.date.fromisoformat(primeiro).strftime('%d/%m/%Y')}")
        salvar_leads()
        return 200, projeto_publico(pr)


def editar_projeto(pid, d):
    with lock:
        l, pr = achar_projeto(pid)
        if not pr:
            return 404, {"erro": "Projeto não encontrado."}
        if "descricao" in d:
            desc = str(d.get("descricao") or "").strip()[:200]
            if not desc:
                return 400, {"erro": "Informe a descrição."}
            pr["descricao"] = desc
        if "obs" in d:
            pr["obs"] = str(d.get("obs") or "").strip()[:1000]
        if "entregue_em" in d:
            if d["entregue_em"]:
                data, erro = _data(d["entregue_em"], "entrega")
                if erro:
                    return 400, {"erro": erro}
                pr["entregue_em"] = data
            else:
                pr["entregue_em"] = None
        salvar_leads()
        return 200, projeto_publico(pr)


def apagar_projeto(pid):
    with lock:
        l, pr = achar_projeto(pid)
        if not pr:
            return 404, {"erro": "Projeto não encontrado."}
        l["projetos"].remove(pr)
        registrar(l, "nota", f"Projeto apagado: {pr['descricao']}")
        salvar_leads()
        return 200, {"ok": True}


def lista_clientes():
    """Clientes (leads com projeto) e os totais: recebido, recebido no mês, a receber e atrasado.
    Quem tem parcela atrasada vem primeiro; depois, pela próxima parcela."""
    hoje = _hoje()
    with lock:
        cs = []
        for l in leads.values():
            if not l.get("projetos"):
                continue
            prs = [projeto_publico(pr, hoje) for pr in l["projetos"]]
            abertas = [p for pr in prs for p in pr["parcelas"] if not p["pago_em"]]
            cs.append({"lead": {k: l.get(k) for k in ("id", "nome", "categoria", "cidade", "uf", "status", "whatsapp")},
                       "projetos": prs, "total": sum(pr["total"] for pr in prs), "pago": sum(pr["pago"] for pr in prs),
                       "em_aberto": sum(pr["em_aberto"] for pr in prs), "atrasado": sum(pr["atrasado"] for pr in prs),
                       "proximo_vencimento": min((p["vencimento"] for p in abertas), default=None)})
    pagas = [p for c in cs for pr in c["projetos"] for p in pr["parcelas"] if p["pago_em"]]
    cs.sort(key=lambda c: (not c["atrasado"], c["proximo_vencimento"] or "9999", c["lead"]["nome"]))
    return {"hoje": hoje, "clientes": cs,
            "totais": {"recebido": sum(p["valor"] for p in pagas),
                       "recebido_mes": sum(p["valor"] for p in pagas if p["pago_em"][:7] == hoje[:7]),
                       "a_receber": sum(c["em_aberto"] for c in cs), "atrasado": sum(c["atrasado"] for c in cs),
                       "clientes": len(cs)}}


def lembrete_pagamento(pid):
    """Rascunho de lembrete (tipo resposta) para a parcela em aberto mais antiga. O usuário revisa e
    aprova na tela Aprovar envios, como qualquer outro."""
    with lock:
        l, pr = achar_projeto(pid)
        if not pr:
            return 404, {"erro": "Projeto não encontrado."}
        abertas = sorted((p for p in pr["parcelas"] if not p["pago_em"]), key=lambda p: p["vencimento"])
        if not abertas:
            return 400, {"erro": "Este projeto já está pago."}
        p, hoje = abertas[0], _hoje()
        venc = datetime.date.fromisoformat(p["vencimento"]).strftime("%d/%m")
        qual = f"da parcela {p['n']}/{len(pr['parcelas'])}" if len(pr["parcelas"]) > 1 else "do valor"
        quando = f"que venceu em {venc}" if p["vencimento"] < hoje else "que vence hoje" if p["vencimento"] == hoje else f"que vence em {venc}"
        texto = (f"Oi, tudo bem? Passando só pra lembrar {qual} de {fmt_reais(p['valor'])} ({pr['descricao']}), {quando}. "
                 "Se ficar mais tranquilo pagar em outra data ou dividir, é só me falar. Qualquer coisa, estou por aqui!")
        lid = l["id"]
    r, erro = criar_rascunho(lid, texto, "resposta", None, f"Pagamento: {fmt_reais(p['valor'])} {quando}")
    return (201, rascunho_publico(r)) if r else (400, {"erro": erro})


# ── Resumo do dia ───────────────────────────────────────────────────────────────
# ── Retorno combinado ("durante a semana eu vejo", "me chama na segunda") ───────
# Data em que o usuário quer retomar a conversa. Aparece no Início e no resumo quando chega o dia;
# sai sozinho quando uma resposta é enviada a esse lead pelo painel no dia ou depois.
def marcar_retorno(l, data, nota=""):
    """Marca ("AAAA-MM-DD" ou "DD/MM/AAAA") ou limpa ("") o retorno do lead. Devolve erro ou None."""
    if not str(data or "").strip():
        if l.pop("retorno", None):
            l.pop("retorno_nota", None)
            registrar(l, "nota", "Retorno desmarcado")
        return None
    dia, erro = _data(data, "retorno")
    if erro:
        return erro
    nota = str(nota or "").strip()[:200]
    l["retorno"], l["retorno_nota"] = dia, nota
    registrar(l, "nota", f"Retomar a conversa em {_dm(dia)}" + (f": {nota}" if nota else ""))
    return None


# ── Proposta enviada ────────────────────────────────────────────────────────────
# O que foi proposto (valor e descrição) e quando. Registrar a proposta leva o lead para a etapa
# "Proposta enviada"; quem está nela há PROPOSTA_DIAS dias sem responder entra no "O que fazer agora".
PROPOSTA_DIAS = 3


def registrar_proposta(l, p):
    """{"valor": "1.200,00", "descricao": "...", "enviada_em"?: data} registra; None ou {} apaga. Erro ou None."""
    if not p:
        if l.pop("proposta", None):
            registrar(l, "nota", "Proposta removida")
        return None
    if not isinstance(p, dict):
        return "Proposta inválida."
    valor = _centavos(p.get("valor"))
    if not valor:
        return "Informe o valor da proposta (ex.: 1.200,00)."
    dia, erro = _data(p.get("enviada_em") or _hoje(), "enviada_em")
    if erro:
        return erro
    desc = str(p.get("descricao") or "").strip()[:200]
    l["proposta"] = {"valor": valor, "descricao": desc, "enviada_em": dia}
    registrar(l, "nota", f"Proposta enviada em {_dm(dia)}: " + (f"{desc} " if desc else "") + f"({fmt_reais(valor)})")
    if l["status"] in ("novo", "contatado", "respondeu", "reuniao"):
        l["status"] = "proposta"
        registrar(l, "status", f"Status: {NOME_STATUS['proposta']}")
    return None


def propostas_abertas(agora=None):
    """Leads em "Proposta enviada": total em centavos e quem está sem retorno há PROPOSTA_DIAS dias ou mais."""
    hoje = datetime.date.fromtimestamp(agora or time.time())
    with lock:
        ls = [l for l in leads.values() if l["status"] == "proposta"]
        total = sum((l.get("proposta") or {}).get("valor", 0) for l in ls)
        paradas = []
        for l in ls:
            p = l.get("proposta") or {}
            if not p.get("enviada_em") or l.get("retorno"):   # com retorno marcado, o lembrete é o do retorno
                continue
            dias = (hoje - datetime.date.fromisoformat(p["enviada_em"])).days
            ultima = max([r["t"] for r in respostas_lead(l["id"]) if not r["auto"]] or [0])
            if dias >= PROPOSTA_DIAS and ultima < time.mktime(datetime.date.fromisoformat(p["enviada_em"]).timetuple()):
                paradas.append({"lead_id": l["id"], "nome": l["nome"], "dias": dias, "valor": p.get("valor", 0)})
    return {"n": len(ls), "total": total, "paradas": sorted(paradas, key=lambda x: -x["dias"])}


def retornos_do_dia(agora=None):
    """Leads com retorno marcado para hoje ou antes (os atrasados primeiro)."""
    hoje = datetime.date.fromtimestamp(agora or time.time()).isoformat()
    with lock:
        rs = [{"lead_id": l["id"], "nome": l["nome"], "retorno": l["retorno"], "nota": l.get("retorno_nota", ""),
               "status": l["status"]}
              for l in leads.values() if l.get("retorno") and l["retorno"] <= hoje and l["status"] != "descartado"]
    return sorted(rs, key=lambda x: x["retorno"])


def resumo_dia(agora=None):
    """Números de hoje e a lista do que fazer, para a tela Início e para o agente."""
    agora = agora or time.time()
    dia = _dia(agora)
    env = estado_envio(agora)
    tratar = respostas_para_tratar()
    with lock:
        respostas_hoje = sum(1 for lid in {m["lead_id"] for m in mensagens.values()}
                             for r in respostas_lead(lid) if not r["auto"] and _dia(r["t"]) == dia)
        incertos = sum(1 for m in mensagens.values() if m.get("incerto") and not m.get("resolvido"))
        pend = sum(1 for r in rascunhos.values() if r["estado"] == "pendente")
        b_hoje = [b for b in buscas.values() if _dia(b.get("concluido_em") or 0) == dia and b["estado"] == "concluida"]
        novos_hoje = sum(b.get("novos") or 0 for b in b_hoje)
        ativas = sum(1 for b in buscas.values() if b["estado"] in ("na_fila", "rodando"))
        reunioes = [l["nome"] for l in leads.values() if l["status"] == "reuniao"]
    fu = lista_followup(agora)
    n_cand = len(candidatos("primeiro", 100))
    cli = lista_clientes()
    em3 = (datetime.date.fromisoformat(cli["hoje"]) + datetime.timedelta(days=3)).isoformat()
    cobrar = [c for c in cli["clientes"] if c["atrasado"]]
    vencendo = [c for c in cli["clientes"] if not c["atrasado"] and c["proximo_vencimento"] and c["proximo_vencimento"] <= em3]
    afazer = []
    parar = [x for x in tratar if x["classe"] == "parar"]
    if parar:
        afazer.append(f"Bloquear {len(parar)} {'número que pediu' if len(parar) == 1 else 'números que pediram'} para parar (aba Mensagens).")
    pedidos = pedidos_landing()
    if pedidos:
        afazer.append(f"Chamar {len(pedidos)} lead{'s' if len(pedidos) > 1 else ''} que pedi{'ram' if len(pedidos) > 1 else 'u'} a análise pela landing: "
                      + ", ".join(x["nome"] for x in pedidos[:3]) + ("…" if len(pedidos) > 3 else "") + ".")
    props = propostas_abertas(agora)
    if props["paradas"]:
        pp = props["paradas"]
        afazer.append(f"Pedir retorno de {len(pp)} proposta{'s' if len(pp) > 1 else ''} sem resposta há {PROPOSTA_DIAS}+ dias: "
                      + ", ".join(f"{x['nome']} ({fmt_reais(x['valor'])}, {x['dias']} dias)" for x in pp[:3])
                      + ("…" if len(pp) > 3 else "") + ".")
    retornos = retornos_do_dia(agora)
    if retornos:
        afazer.append(f"Retomar {len(retornos)} conversa{'s' if len(retornos) > 1 else ''} combinada{'s' if len(retornos) > 1 else ''} para hoje: "
                      + ", ".join(x["nome"] + (f" ({x['nota']})" if x["nota"] else "") for x in retornos[:3])
                      + ("…" if len(retornos) > 3 else "") + ".")
    if incertos:
        afazer.append(f"Conferir {incertos} envio{'s' if incertos > 1 else ''} incerto{'s' if incertos > 1 else ''} no WhatsApp (aba Mensagens).")
    if cobrar:
        afazer.append(f"Pagamento atrasado de {len(cobrar)} cliente{'s' if len(cobrar) > 1 else ''}: "
                      + ", ".join(f"{c['lead']['nome']} ({fmt_reais(c['atrasado'])})" for c in cobrar[:3])
                      + ("…" if len(cobrar) > 3 else "") + " (Clientes).")
    if vencendo:
        afazer.append("Vence nos próximos 3 dias: " + ", ".join(c["lead"]["nome"] for c in vencendo[:3])
                      + ("…" if len(vencendo) > 3 else "") + " (Clientes).")
    with lock:
        rasc_fu = [r for r in rascunhos.values() if r["estado"] == "pendente" and r["tipo"] == "followup"]
    com_rasc = {r["lead_id"] for r in rasc_fu}
    urg_rasc = [r for r in rasc_fu if (prazo_do_lead(r["lead_id"], agora) or {}).get("urgente")]
    urg_sem = [p for p in fu["prontos"] if p["urgente"] and p["lead_id"] not in com_rasc]
    if urg_rasc:
        afazer.append(f"Aprovar primeiro {len(urg_rasc)} follow-up{'s' if len(urg_rasc) > 1 else ''} perto de perder o prazo "
                      f"(até {FOLLOWUP_ALERTA} dias úteis). Eles já estão no começo de Aprovar envios.")
    if urg_sem:
        mais_curto = min(urg_sem, key=lambda p: p["vence_em"])
        afazer.append(f"{len(urg_sem)} follow-up{'s' if len(urg_sem) > 1 else ''} sem rascunho perde{'m' if len(urg_sem) > 1 else ''} o prazo "
                      f"em até {FOLLOWUP_ALERTA} dias úteis (o primeiro em {_dm(mais_curto['vence_dia'])}). "
                      "Gere os de follow-up antes dos de primeiro contato (Aprovar envios → Gerar rascunhos → Follow-up).")
    quentes = [x for x in tratar if x["classe"] in ("reuniao", "interesse", "duvida")]
    if quentes:
        afazer.append(f"Responder {len(quentes)} lead{'s' if len(quentes) > 1 else ''} com interesse ou pergunta: "
                      + ", ".join(x["nome"] for x in quentes[:3]) + ("…" if len(quentes) > 3 else "") + ".")
    if pend:
        afazer.append(f"Aprovar {pend} rascunho{'s' if pend > 1 else ''} (Aprovar envios).")
    elif env["restante"] > 0 and (fu["prontos"] or n_cand):
        partes = ([f"{len(fu['prontos'])} follow-up{'s' if len(fu['prontos']) > 1 else ''}"] if fu["prontos"] else []) + \
                 ([f"{n_cand} leads novos"] if n_cand else [])
        afazer.append(f"Preparar a lista de hoje: há {' e '.join(partes)} disponíveis (Aprovar envios → Gerar rascunhos).")
    if not n_cand and not ativas:
        afazer.append("A base de leads novos acabou: faça ou agende uma busca.")
    return {"dia": dia, "enviados_hoje": env["enviados_hoje"], "limite": env["limite"], "restante": env["restante"],
            "respostas_hoje": respostas_hoje, "para_tratar": len(tratar), "pediram_parar": len(parar),
            "incertos": incertos, "rascunhos_pendentes": pend, "followups_prontos": len(fu["prontos"]),
            "followups_aguardando": fu["aguardando"], "followups_vencendo": len(urg_rasc) + len(urg_sem),
            "followups_perdidos_semana": fu["perdidos_semana"], "leads_disponiveis": n_cand, "buscas_hoje": len(b_hoje),
            "novos_leads_hoje": novos_hoje, "buscas_ativas": ativas, "reunioes": reunioes[:10],
            "a_receber": cli["totais"]["a_receber"], "atrasado": cli["totais"]["atrasado"],
            "retornos": retornos[:10], "propostas": {"n": props["n"], "total": props["total"], "paradas": props["paradas"][:10]},
            "afazer": afazer}


# ── Desempenho: taxa de resposta por tipo, modelo, categoria e cidade ────────────
def _preenche(texto, l):
    """Mesma troca de variáveis da fila (fila.html → preenche)."""
    return (str(texto or "").replace("{nome}", l.get("nome") or "").replace("{cidade}", l.get("cidade") or "")
            .replace("{bairro}", l.get("bairro") or "").replace("{categoria}", (l.get("categoria") or "").lower()))


def modelo_do_envio(m, l, tpls):
    """(id, nome) do modelo usado. Envios novos trazem o id gravado; os antigos são identificados
    comparando o texto com cada modelo preenchido com os dados do lead."""
    if m.get("modelo"):
        t = tpls.get(m["modelo"])
        return m["modelo"], (t or {}).get("nome") or m.get("modelo_nome") or "Modelo apagado"
    melhor, nota = None, 0.7   # abaixo disso o texto foi reescrito demais para dizer de qual modelo veio
    for t in tpls.values():
        if bool(t.get("followup")) != bool(m.get("followup")):
            continue
        r = difflib.SequenceMatcher(None, _preenche(t.get("texto"), l), m.get("texto") or "").ratio()
        if r >= nota:
            melhor, nota = t, r
    return (melhor["id"], melhor["nome"]) if melhor else ("", "Sem modelo identificado")


def _linha(nome, itens, **extra):
    """itens: dicts com rank (status), resp e optout. Taxas sobre o total enviado."""
    n = len(itens)
    conta = lambda f: sum(1 for i in itens if f(i))
    resp = conta(lambda i: i["resp"])
    return {"nome": nome, "enviadas": n, "entregues": conta(lambda i: i["rank"] >= 2),
            "lidas": conta(lambda i: i["rank"] >= 3), "respondidas": resp,
            "optout": conta(lambda i: i["optout"]), "taxa": resp / n if n else 0} | extra


def _agrupa(itens, chave, top=None):
    grupos = {}
    for i in itens:
        grupos.setdefault(chave(i), []).append(i)
    linhas = sorted((_linha(k or "Não informado", v) for k, v in grupos.items()), key=lambda x: (-x["enviadas"], x["nome"]))
    if top and len(linhas) > top:   # o resto vira "Outras", nunca some da conta
        resto = [i for i in itens if (chave(i) or "Não informado") not in {x["nome"] for x in linhas[:top]}]
        linhas = linhas[:top] + [_linha("Outras", resto)]
    return linhas


def desempenho(dias=30, agora=None):
    """Envios pela fila no período (incertos não resolvidos ficam fora). Cada resposta conta só para
    o último envio feito antes dela: resposta ao follow-up não vale para a primeira mensagem."""
    agora = agora or time.time()
    desde = agora - dias * 86400 if dias else 0
    with lock:
        tpls = {t["id"]: t for t in config.get("templates", [])}
        por_lead = {}
        for m in mensagens.values():
            if not (m.get("incerto") and not m.get("resolvido")):
                por_lead.setdefault(m["lead_id"], []).append(m)
        envios, contatos = [], []
        for lid, ms in por_lead.items():
            ms.sort(key=lambda m: m["enviado_em"])
            l = leads.get(lid) or {}
            respostas = {}
            for m in ms:
                for r in m.get("respostas") or []:
                    respostas.setdefault(r["id"], r)
            dono = {m["id"]: [] for m in ms}
            for r in respostas.values():
                antes = [m for m in ms if m["enviado_em"] - 60 <= (r.get("t") or 0)]
                if antes and not eh_automatica(r, antes[-1]["enviado_em"]):   # automática não é resposta
                    dono[antes[-1]["id"]].append(r)
            no_periodo = []
            for m in ms:
                if m["enviado_em"] < desde or m.get("resposta"):   # resposta em conversa não é prospecção
                    continue
                rs = dono[m["id"]]
                mid, mnome = modelo_do_envio(m, l, tpls)
                i = {"rank": 3 if rs else STATUS_RANK.get(m.get("status"), -2), "resp": bool(rs),
                     "optout": any(eh_optout(r.get("texto", "")) for r in rs), "followup": bool(m.get("followup")),
                     "modelo": mid, "modelo_nome": mnome, "recente": agora - m["enviado_em"] < 2 * 86400 and not rs}
                envios.append(i)
                no_periodo.append(i)
            if no_periodo:   # por lead: respondeu se respondeu a qualquer envio do período
                contatos.append({"rank": max(i["rank"] for i in no_periodo), "resp": any(i["resp"] for i in no_periodo),
                                 "optout": any(i["optout"] for i in no_periodo),
                                 "categoria": l.get("categoria") or "", "cidade": l.get("cidade") or ""})
    nomes_modelo = {}
    for i in envios:
        nomes_modelo[i["modelo"] or i["modelo_nome"]] = i["modelo_nome"]
    por_modelo = _agrupa(envios, lambda i: i["modelo"] or i["modelo_nome"])
    for linha in por_modelo:
        chave = linha["nome"]
        linha["nome"] = nomes_modelo.get(chave, chave)
        linha["followup"] = bool((tpls.get(chave) or {}).get("followup"))
    return {
        "dias": dias,
        "total": _linha("Total", envios),
        "leads": _linha("Leads", contatos),
        "recentes": sum(1 for i in envios if i["recente"]),
        "por_tipo": _agrupa(envios, lambda i: "Follow-up" if i["followup"] else "Primeiro contato"),
        "por_modelo": por_modelo,
        "por_categoria": _agrupa(contatos, lambda i: i["categoria"], top=12),
        "por_cidade": _agrupa(contatos, lambda i: i["cidade"], top=12),
    }


def lista_mensagens():
    with lock:
        out = []
        for m in sorted(mensagens.values(), key=lambda x: -x["enviado_em"])[:300]:
            l = leads.get(m["lead_id"]) or {}
            rotulo = ("incerta" if m.get("incerto") and not m.get("resolvido")
                      else "respondida" if m["respostas"] else STATUS_MSG.get(m.get("status"), "enviada"))
            out.append(m | {"rotulo": rotulo,
                            "lead": {"nome": l.get("nome", "(lead removido)"), "status": l.get("status"),
                                     "categoria": l.get("categoria", ""), "bairro": l.get("bairro", ""),
                                     "cidade": l.get("cidade", ""), "obs": l.get("obs", "")}})
        return out


# ── Bloqueio de quem pediu para não receber mensagens (LGPD) ────────────────────
# Vale por telefone, não por lead: se uma busca futura trouxer a mesma empresa com outro
# cadastro no Maps, ou se o número for digitado à mão, ele continua bloqueado.
def chave_tel(bruto):
    d, _ = telefone_br(str(bruto or ""))
    return d[:4] + d[-8:] if d.startswith("55") and len(d) >= 12 else ""


def tel_bloqueado(bruto):
    k = chave_tel(bruto)
    return bool(k) and k in bloqueados


def lead_bloqueado(l):
    return any(tel_bloqueado(l.get(c)) for c in ("whatsapp", "tel_digitos") if l.get(c))


MSG_BLOQUEADO = "Este número pediu para não receber mensagens e está bloqueado. Se for engano, desbloqueie em Configurações."


def bloquear(tel, motivo, lead=None, aplicar=True):
    """Bloqueia o número. Com aplicar=True, todo lead com esse número (exceto clientes fechados)
    vira "descartado" com o motivo em obs. Devolve a chave ou "" se o número for inválido."""
    k = chave_tel(tel)
    if not k:
        return ""
    agora = time.time()
    motivo = (motivo or "Pediu para não receber mensagens").strip()[:300]
    with lock:
        novo = k not in bloqueados
        if novo:
            bloqueados[k] = {"chave": k, "tel": telefone_br(str(tel))[0], "motivo": motivo, "t": agora,
                             "lead_id": lead["id"] if lead else "", "nome": lead["nome"] if lead else ""}
        if aplicar:
            linha = f"Bloqueado em {time.strftime('%d/%m/%Y', time.localtime(agora))}: {motivo}"
            for l in leads.values():
                if not any(chave_tel(l.get(c)) == k for c in ("whatsapp", "tel_digitos") if l.get(c)):
                    continue
                if l["status"] not in ("descartado", "fechado"):
                    l["status"] = "descartado"
                    registrar(l, "status", "Status: Descartado")
                if linha not in (l.get("obs") or ""):
                    l["obs"] = ((l.get("obs") or "") + "\n" + linha).strip()[:2000]
                registrar(l, "nota", f"Número bloqueado: {motivo}")
            salvar_leads()
        if novo:
            salvar_bloqueados()
    return k


def migrar_bloqueios():
    """Descartes feitos pela aba Mensagens antes da lista de bloqueio existir viram bloqueio. Roda uma
    vez só: depois disso, um número que o usuário desbloqueou não pode voltar a ser bloqueado no reinício."""
    if config.get("bloqueios_migrados"):
        return
    for l in list(leads.values()):
        if l["status"] == "descartado" and "Pediu para não receber mensagens" in (l.get("obs") or ""):
            bloquear(l.get("whatsapp") or l.get("tel_digitos"), "Pediu para não receber mensagens (descarte anterior)",
                     l, aplicar=False)
    with lock:
        config["bloqueios_migrados"] = True
    salvar_config()


def desbloquear(k):
    with lock:
        b = bloqueados.pop(k, None)
        if not b:
            return False
        for l in leads.values():
            if any(chave_tel(l.get(c)) == k for c in ("whatsapp", "tel_digitos") if l.get(c)):
                registrar(l, "nota", "Número desbloqueado (o status não muda sozinho)")
        salvar_bloqueados()
        salvar_leads()
    return True


# ── Edição manual dos dados do lead ─────────────────────────────────────────────
CAMPOS_EDITAVEIS = {"nome": 200, "categoria": 120, "whatsapp": 30, "email": 300, "site": 300, "instagram": 300,
                    "endereco": 300, "bairro": 120, "cidade": 120, "uf": 2}
ROTULO_CAMPO = {"nome": "nome", "categoria": "categoria", "whatsapp": "WhatsApp", "email": "e-mail", "site": "site",
                "instagram": "Instagram", "endereco": "endereço", "bairro": "bairro", "cidade": "cidade", "uf": "UF"}


def editar_dados(l, dados):
    """Aplica a edição manual. Devolve (código, corpo) de erro, ou None se deu certo."""
    novos = {}
    for k, limite in CAMPOS_EDITAVEIS.items():
        if k in dados:
            v = str(dados[k] if dados[k] is not None else "").strip()[:limite]
            novos[k] = v.upper() if k == "uf" else v
    if "nome" in novos and not novos["nome"]:
        return 400, {"erro": "O nome não pode ficar vazio."}
    if novos.get("whatsapp"):
        tel, tipo = telefone_br(novos["whatsapp"])
        if tipo not in ("celular", "fixo"):
            return 400, {"erro": "WhatsApp inválido. Use DDD + número, por exemplo (48) 99999-0000."}
        if tel_bloqueado(tel) and not mesmo_tel(tel, l.get("whatsapp")):
            return 409, {"erro": MSG_BLOQUEADO}
        novos["whatsapp"] = tel
    with lock:
        if novos.get("whatsapp") and not mesmo_tel(novos["whatsapp"], l.get("whatsapp")):
            igual = next((x for x in leads.values() if x["id"] != l["id"] and
                          (mesmo_tel(x.get("whatsapp"), novos["whatsapp"]) or mesmo_tel(x.get("tel_digitos"), novos["whatsapp"]))), None)
            if igual:
                return 409, {"erro": f"Esse número já está no lead “{igual['nome']}”.", "lead_id": igual["id"]}
        mudou = [k for k, v in novos.items() if str(l.get(k) or "") != v]
        if not mudou:
            return None
        for k in mudou:
            l[k] = novos[k]
        if "whatsapp" in mudou:
            l["whatsapp_origem"] = "manual" if l["whatsapp"] else ""
        l["editados"] = sorted(set(l.get("editados") or []) | set(mudou))
        registrar(l, "nota", "Dados editados: " + ", ".join(ROTULO_CAMPO[k] for k in mudou))
    return None


# ── HTTP ───────────────────────────────────────────────────────────────────────
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _envia(self, code, corpo, tipo="application/json; charset=utf-8"):
        dados = corpo if isinstance(corpo, bytes) else json.dumps(corpo, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(dados)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(dados)

    def _arquivo_static(self, caminho, tipo, prefix=True):
        if prefix:
            caminho = os.path.join("painel", caminho)
        caminho_abs = os.path.join(HERE, caminho)
        with open(caminho_abs, "rb") as f:
            dados = f.read()
        self.send_response(200)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(dados)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(dados)
        return None

    def _corpo(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def _rota(self):
        return urllib.parse.urlparse(self.path).path

    def parse_request(self):
        """Pedidos que chegam pelo listener do BOOLE passam por _barra_boole antes de qualquer rota."""
        if not super().parse_request():
            return False
        if getattr(self.server, "boole", False):
            erro = self._barra_boole()
            if erro:
                self.close_connection = True
                self._envia(*erro)
                return False
        return True

    def _barra_boole(self):
        """Token obrigatório (401) e lista fechada de rotas (403). O n8n não envia mensagem pelo CRM."""
        token = os.environ.get("BOOLE_TOKEN", "")
        recebido = self.headers.get("X-Boole-Token") or ""
        if not token or not hmac.compare_digest(recebido.encode(), token.encode()):
            return 401, {"erro": "Token ausente ou inválido (cabeçalho X-Boole-Token)."}
        rota = self._rota()
        lead = re.fullmatch(r"/api/leads/[\w-]+", rota)
        conversa = re.fullmatch(r"/api/leads/[\w-]+/conversa", rota)
        if not ((self.command == "GET" and (rota == "/api/leads" or lead or conversa or rota == "/api/respostas"))
                or (self.command == "PATCH" and lead) or (self.command == "POST" and rota == "/api/leads")
                or (self.command == "GET" and rota == "/api/candidatos")
                or (self.command == "POST" and rota == "/api/rascunhos")):   # só cria; enviar fica de fora
            return 403, {"erro": "Rota não liberada para o BOOLE. Veja docs/API-BOOLE.md."}
        return None

    def _do_navegador(self):
        """O pedido veio da própria página do painel? O navegador marca isso sozinho (Sec-Fetch-Site
        e Origin); curl, scripts e agentes não. Também barra outro site tentando postar no localhost."""
        if self.headers.get("Sec-Fetch-Site") == "same-origin":
            return True
        origem = self.headers.get("Origin") or ""
        return origem in {f"http://localhost:{PORT}", f"http://127.0.0.1:{PORT}", f"http://[::1]:{PORT}"}

    def do_GET(self):
        path = self._rota()
        if path in ("/", "/index.html"):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                return self._envia(200, f.read(), "text/html; charset=utf-8")
        if path == "/api/status":
            return self._envia(200, {"motor": motor_ok(), "fila": len(fila), "versao": VERSAO})
        ma = re.fullmatch(r"/api/anexos/([0-9a-f]{16})", path)
        if ma:   # abre o arquivo para conferir antes de aprovar (ou depois, pelo histórico)
            a = achar_anexo(ma.group(1))
            try:
                with open(caminho_anexo(a), "rb") as f:
                    dados = f.read()
            except (OSError, TypeError):
                return self._envia(404, {"erro": "Arquivo não encontrado."})
            self.send_response(200)
            self.send_header("Content-Type", ANEXO_TIPOS[a["ext"]][0])
            self.send_header("Content-Length", str(len(dados)))
            self.send_header("Content-Disposition", "inline; filename*=UTF-8''" + urllib.parse.quote(a["nome"]))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(dados)
            return None
        if path == "/api/whatsapp/estado":
            return self._envia(200, evolution_estado())
        if path == "/api/mensagens":
            return self._envia(200, lista_mensagens())
        if path == "/api/whatsapp/conferir":
            with lock:
                return self._envia(200, {"pendentes": sum(1 for l in leads.values() if precisa_checar_wa(l))})
        if path == "/api/sites/avaliar":
            with lock:
                pend = sum(1 for l in leads.values() if precisa_avaliar(l))
                return self._envia(200, dict(sites_estado) | {"pendentes": pend})
        if path == "/api/envio":
            return self._envia(200, estado_envio())
        if path == "/api/backups":
            return self._envia(200, estado_backup())
        if path == "/api/backup-avisos":
            return self._envia(200, problemas_backup())
        if path == "/api/followup":
            return self._envia(200, lista_followup())
        if path == "/api/agendas":
            with lock:
                return self._envia(200, config.get("agendas", []))
        if path == "/api/pedidos-landing":
            return self._envia(200, pedidos_landing())
        if path == "/api/respostas":
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if getattr(self.server, "boole", False) or "desde" in q:   # o agente só vê as conversas dele
                try:
                    desde = float(q.get("desde", ["0"])[0])
                except ValueError:
                    return self._envia(400, {"erro": "desde deve ser um timestamp Unix em segundos."})
                return self._envia(200, respostas_boole(desde))
            return self._envia(200, respostas_para_tratar())
        if path == "/api/agente":
            return self._envia(200, estado_agente())
        if path == "/api/boole":
            try:
                d = boole.dados()
            except boole.Indisponivel as e:
                return self._envia(503, {"erro": str(e)})
            with lock:
                return self._envia(200, boole.montar(d, leads, rascunhos, AUDITORIA_LINK))
        if path == "/api/resumo":
            return self._envia(200, resumo_dia())
        if path in ("/api/rascunhos", "/api/candidatos"):
            q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}
            if path == "/api/rascunhos":
                return self._envia(200, lista_rascunhos(q.get("estado", "pendente")))
            try:
                n = int(q.get("n", 20))
            except ValueError:
                n = 20
            tipo = q.get("tipo", "primeiro")
            if tipo not in TIPOS_GERAR:
                return self._envia(400, {"erro": "Tipo inválido: use primeiro ou followup."})
            if getattr(self.server, "boole", False):
                if tipo != "primeiro":
                    return self._envia(403, {"erro": "Pelo BOOLE, só candidatos de tipo=primeiro."})
                n = min(n, BOOLE_MAX_ITENS)
            return self._envia(200, candidatos(tipo, n, q.get("cidade", ""), q.get("sem_site") in ("1", "true"),
                                              q.get("com_site") in ("1", "true")))
        if path == "/api/desempenho":
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                dias = max(0, min(3650, int((q.get("dias") or ["30"])[0])))
            except ValueError:
                dias = 30
            return self._envia(200, desempenho(dias))
        if path == "/api/municipios":
            return self._envia(200, [{k: m[k] for k in ("n", "uf", "ddd", "cap")} for m in municipios()])
        if path == "/api/inicio":
            return self._envia(200, painel_inicio())
        if path == "/api/config":
            return self._envia(200, config)
        if path == "/fila":
            self._arquivo_static("fila.html", "text/html; charset=utf-8", prefix=False)
            return None
        if path == "/api/buscas":
            with lock:
                lista = sorted((resumo_busca(b) for b in buscas.values()), key=lambda x: -x["criado_em"])
            return self._envia(200, lista)
        m = re.fullmatch(r"/api/buscas/([\w-]+)", path)
        if m and m.group(1) in buscas:
            with lock:
                b = buscas[m.group(1)]
                return self._envia(200, resumo_busca(b) | {"lead_ids": b.get("lead_ids", [])})
        if path == "/api/leads":
            taxas = taxas_nicho()
            with lock:
                return self._envia(200, [lead_publico(l, taxas) for l in leads.values()])
        if path == "/api/clientes":
            return self._envia(200, lista_clientes())
        if path == "/api/conversas/sem-numero":
            try:
                return self._envia(200, conversas_sem_numero())
            except RuntimeError as e:
                return self._envia(502, {"erro": str(e)})
        m = re.fullmatch(r"/api/leads/([\w-]+)/conversa", path)
        if m:
            with lock:
                l = leads.get(m.group(1))
            if not l:
                return self._envia(404, {"erro": "Lead não encontrado."})
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                n = int(q.get("n", ["40"])[0])
            except ValueError:
                n = 40
            try:
                conversa = conversa_lead(l, n)
                checar_mao(l, conversa)   # o Patrick escreveu no celular: a conversa volta para ele
                if getattr(self.server, "boole", False):
                    conversa = janela_boole(l, conversa)
                for x in conversa:
                    x["autor"] = autor_msg(x)
                return self._envia(200, {"lead_id": l["id"], "nome": l["nome"], "status": l["status"],
                                         "vinculada": bool(l.get("chat_lid")), "mensagens": conversa,
                                         "conversa_com": l.get("conversa_com") or "patrick",
                                         "mensagens_agente": msgs_agente(l["id"], l.get("conversa_com_em") or 0),
                                         "max_agente": AGENTE_MAX_CONVERSA})
            except RuntimeError as e:
                return self._envia(502, {"erro": str(e)})
        m = re.fullmatch(r"/api/leads/([\w-]+)", path)
        if m and m.group(1) in leads:
            with lock:
                l = leads[m.group(1)]
                pts, por = pontuacao(l)
                return self._envia(200, l | {"bloqueado": lead_bloqueado(l), "score": pts, "score_motivos": por,
                                             "sem_site": not site_proprio(l.get("site"))})
        if path == "/api/bloqueados":
            with lock:
                return self._envia(200, sorted(bloqueados.values(), key=lambda b: -b["t"]))
        self._envia(404, {"erro": "não encontrado"})

    def do_POST(self):
        path = self._rota()
        if path == "/api/backups":
            global backup_erro
            try:
                fazer_backup()
            except OSError as e:
                backup_erro = f"{time.strftime('%d/%m %H:%M')}: {e}"
                return self._envia(500, {"erro": f"Não consegui gravar o backup: {e}"})
            backup_erro = None
            return self._envia(200, estado_backup())
        if path == "/api/whatsapp/qr":
            try:
                data = evolution_conectar()
            except RuntimeError as e:
                return self._envia(502, {"erro": str(e)})
            qr = data.get("qrcode") or data.get("base64")
            if isinstance(qr, dict):
                qr = qr.get("base64")
            if not isinstance(qr, str) or not qr:
                return self._envia(502, {"erro": "Evolution API não devolveu QR code em imagem. Confira o estado da instância."})
            return self._envia(200, {"qr": qr, "estado": (data.get("instance") or {}).get("state")})
        m = re.fullmatch(r"/api/mensagens/(incerto-[0-9a-f]+)/resolver", path)
        if m:
            saiu = self._corpo().get("saiu")
            if not isinstance(saiu, bool):
                return self._envia(400, {"erro": "Informe se a mensagem saiu."})
            with lock:
                msg = mensagens.get(m.group(1))
                if not msg or not msg.get("incerto") or msg.get("resolvido"):
                    return self._envia(404, {"erro": "Envio incerto não encontrado."})
                l = leads.get(msg["lead_id"])
                if saiu:      # conferido no WhatsApp: conta como contato
                    msg.update(resolvido=True, status="SERVER_ACK")
                    if l:
                        registrar(l, "whatsapp", "Envio incerto conferido: a mensagem saiu")
                        if l["status"] == "novo" and config.get("auto_contatado", True):
                            l["status"] = "contatado"
                            registrar(l, "status", "Status: Contatado")
                else:         # não saiu: some da contagem e libera o lead
                    del mensagens[m.group(1)]
                    if l:
                        registrar(l, "nota", "Envio incerto conferido: a mensagem não saiu")
                salvar_mensagens()
                salvar_leads()
            return self._envia(200, {"ok": True, "envio": estado_envio()})
        if path == "/api/mensagens/verificar":
            msgs_acordar.set()
            return self._envia(202, {"ok": True})
        if path == "/api/rascunhos":
            boole = getattr(self.server, "boole", False)
            try:
                d = self._corpo()
            except ValueError:
                return self._envia(400, {"erro": "JSON inválido."})
            erro = validar_rascunhos_boole(d) if boole else None
            if erro:
                return self._envia(*erro)
            itens = d.get("itens") if isinstance(d.get("itens"), list) else [d]
            conferir_antes([str(it.get("lead_id") or "") for it in itens[:100] if isinstance(it, dict) and it.get("tipo") != "resposta"])
            criados, erros = [], []
            for it in itens[:100]:
                if not isinstance(it, dict):
                    continue
                r, erro = criar_rascunho(str(it.get("lead_id") or ""), it.get("texto"), it.get("tipo") or "primeiro",
                                         it.get("modelo"), it.get("motivo") or "",
                                         "boole" if boole else "painel" if it.get("origem") == "painel" else "agente",
                                         it.get("expira_em"))
                if r and isinstance(it.get("anexo"), dict):   # {"nome", "base64"}: falhou, o rascunho não fica
                    codigo, corpo = anexar(r["id"], it["anexo"].get("nome"), it["anexo"].get("base64"))
                    if codigo != 200:
                        with lock:
                            rascunhos.pop(r["id"], None)
                            salvar_rascunhos()
                        r, erro = None, corpo["erro"]
                    else:
                        r = rascunhos[r["id"]]
                (criados.append(rascunho_publico(r)) if r else erros.append({"lead_id": it.get("lead_id"), "erro": erro}))
            return self._envia(200 if criados or not erros else 400, {"criados": criados, "erros": erros})
        if path == "/api/rascunhos/gerar":
            d = self._corpo()
            tipo = d.get("tipo") or "primeiro"
            if tipo not in TIPOS_GERAR:
                return self._envia(400, {"erro": "Tipo inválido: use primeiro ou followup."})
            try:
                n = max(1, min(50, int(d.get("n") or 10)))
            except (TypeError, ValueError):
                n = 10
            criados, erros = gerar_rascunhos(tipo, n, str(d.get("cidade") or ""), bool(d.get("sem_site")), bool(d.get("com_site")))
            return self._envia(200, {"criados": [rascunho_publico(r) for r in criados], "erros": erros})
        ma = re.fullmatch(r"/api/rascunhos/([0-9a-f]{12})/anexo", path)
        if ma:
            if int(self.headers.get("Content-Length") or 0) > ANEXO_MAX * 4 // 3 + 64 * 1024:
                return self._envia(413, {"erro": "O arquivo passa de 10 MB."})
            d = self._corpo()
            return self._envia(*anexar(ma.group(1), d.get("nome"), d.get("base64")))
        m = re.fullmatch(r"/api/rascunhos/([0-9a-f]{12})/(descartar|enviar)", path)
        if m:
            if m.group(2) == "descartar":
                with lock:
                    r = rascunhos.get(m.group(1))
                    if not r or r["estado"] != "pendente":
                        return self._envia(404, {"erro": "Rascunho não encontrado ou já resolvido."})
                    r["estado"], r["resolvido_em"] = "descartado", time.time()
                    a = r.pop("anexo", None)
                    salvar_rascunhos()
                    mudou = encerrar_se_pronto(leads.get(r["lead_id"]))
                if mudou:
                    salvar_leads()
                if a:
                    _apaga_anexo(a)
                return self._envia(200, rascunho_publico(r))
            if not self._do_navegador():
                return self._envia(403, {"erro": MSG_SO_NAVEGADOR})
            d = self._corpo()
            if d.get("confirmado") is not True:
                return self._envia(400, {"erro": "Confirme o envio da mensagem."})
            return self._envia(*enviar_rascunho(m.group(1), d.get("texto"), d.get("fora_horario_ok") is True))
        if path == "/api/whatsapp/enviar":
            if not self._do_navegador():
                return self._envia(403, {"erro": MSG_SO_NAVEGADOR})
            d = self._corpo()
            if d.get("confirmado") is not True:
                return self._envia(400, {"erro": "Confirme o envio da mensagem."})
            motivo = fora_horario()
            if motivo and d.get("fora_horario_ok") is not True:   # a fila só envia primeiro contato e follow-up
                return self._envia(409, {"erro": motivo, "fora_horario": True})
            return self._envia(*enviar_whatsapp(str(d.get("lead_id") or ""), str(d.get("texto") or "").strip(),
                                                d.get("followup") is True, d.get("modelo")))

        if path == "/api/buscas":
            b, erro = criar_busca(self._corpo())
            return self._envia(400, {"erro": erro}) if erro else self._envia(201, resumo_busca(b))
        if path == "/api/agendas":
            a, erro = criar_agenda(self._corpo())
            return self._envia(400, {"erro": erro}) if erro else self._envia(201, a)
        m = re.fullmatch(r"/api/buscas/([\w-]+)/(cancelar|repetir|recuperar)", path)
        if m and m.group(1) in buscas:
            b = buscas[m.group(1)]
            if m.group(2) == "recuperar" and (b["estado"] not in ("erro", "cancelada") or not b.get("jobs_motor")):
                return self._envia(400, {"erro": "Só dá para recuperar busca com erro ou cancelada que já passou pelo motor."})
            with fila_cond:
                if m.group(2) == "cancelar":
                    b["cancelar"] = True
                    if b["id"] in fila:
                        fila.remove(b["id"])
                        b["estado"], b["etapa"] = "cancelada", "Cancelada"
                elif b["estado"] not in ("rodando", "na_fila"):
                    b.update(estado="na_fila", cancelar=False, avisos=[], progresso=None,
                             recuperar=m.group(2) == "recuperar",
                             etapa="Na fila (recuperar do motor)" if m.group(2) == "recuperar" else "Na fila")
                    fila.append(b["id"])
                    fila_cond.notify()
            salvar_busca(b)
            return self._envia(200, resumo_busca(b))
        m = re.fullmatch(r"/api/leads/([\w-]+)/projetos", path)
        if m:
            return self._envia(*criar_projeto(m.group(1), self._corpo()))
        m = re.fullmatch(r"/api/projetos/([0-9a-f]{10})/parcelas/(\d{1,2})/(pagar|desfazer)", path)
        if m:
            return self._envia(*pagar_parcela(m.group(1), int(m.group(2)), (c := self._corpo()).get("pago_em"),
                                                     m.group(3) == "desfazer", c.get("valor")))
        m = re.fullmatch(r"/api/projetos/([0-9a-f]{10})/(reparcelar|lembrete)", path)
        if m:
            return self._envia(*(reparcelar(m.group(1), self._corpo()) if m.group(2) == "reparcelar" else lembrete_pagamento(m.group(1))))
        m = re.fullmatch(r"/api/leads/([\w-]+)/conversa", path)
        if m:   # vincular à mão a conversa cujo telefone o WhatsApp não informou
            return self._envia(*vincular_conversa(m.group(1), self._corpo().get("chat_lid")))
        m = re.fullmatch(r"/api/leads/([\w-]+)/site", path)
        if m:
            return self._envia(*avaliar_site_lead(m.group(1)))
        if path == "/api/sites/avaliar":
            return self._envia(200, avaliar_sites_lote(self._corpo().get("n")))
        if path == "/api/whatsapp/conferir":
            return self._envia(*conferir_lote(self._corpo().get("n")))
        m = re.fullmatch(r"/api/leads/([\w-]+)/landing-tratado", path)
        if m:
            with lock:
                l = leads.get(m.group(1))
                if not l or not l.pop("landing_aviso", None):
                    return self._envia(404, {"erro": "Este lead não tem pedido da landing esperando."})
                registrar(l, "nota", "Pedido da landing tratado")
                salvar_leads()
            return self._envia(200, {"ok": True})
        m = re.fullmatch(r"/api/leads/([\w-]+)/tratada", path)
        if m:
            d = self._corpo()
            return self._envia(*marcar_tratada(m.group(1), d.get("nota"), d.get("forcar") is True))
        m = re.fullmatch(r"/api/leads/([\w-]+)/evento", path)
        if m and m.group(1) in leads:
            d, l = self._corpo(), leads[m.group(1)]
            with lock:
                tipo = d.get("tipo") if d.get("tipo") in ("whatsapp", "ligacao", "email", "nota") else "nota"
                txt = str(d.get("txt") or "")[:2000]
                if tipo == "nota" and not txt.strip():
                    return self._envia(400, {"erro": "Escreva a anotação."})
                registrar(l, tipo, txt)
                if tipo in ("whatsapp", "ligacao", "email") and l["status"] == "novo" and config.get("auto_contatado", True):
                    l["status"] = "contatado"
                    registrar(l, "status", "Status: Contatado")
            salvar_leads()
            return self._envia(200, l)
        if path == "/api/leads":   # lead cadastrado à mão (indicação, teste) ou vindo da landing do BOOLE
            try:
                d = self._corpo()
            except ValueError:
                return self._envia(400, {"erro": "Corpo não é um JSON válido."})
            if not isinstance(d, dict):
                return self._envia(400, {"erro": "O corpo deve ser um objeto JSON."})
            origem = d.get("origem") or "scraping"
            if origem not in ORIGENS_LEAD:
                return self._envia(400, {"erro": "origem deve ser \"scraping\" ou \"landing\"."})
            nome = str(d.get("nome") or "").strip()[:200]
            tel, tipo = telefone_br(str(d.get("whatsapp") or ""))
            if not nome:
                return self._envia(400, {"erro": "Informe o nome."})
            if tipo not in ("celular", "fixo"):
                return self._envia(400, {"erro": "WhatsApp inválido. Use DDD + número, por exemplo (48) 99999-0000."})
            if tel_bloqueado(tel):
                return self._envia(409, {"erro": MSG_BLOQUEADO})
            with lock:
                igual = next((l for l in leads.values()
                              if mesmo_tel(l.get("whatsapp"), tel) or mesmo_tel(l.get("tel_digitos"), tel)), None)
                if igual:
                    reaberto = origem == "landing" and reabrir_pela_landing(igual, str(d.get("obs") or "").strip()[:2000])
                    if origem == "landing" and avisar_pedido_landing(igual, str(d.get("obs") or "").strip()[:2000], reaberto):
                        salvar_leads()
                    return self._envia(409, {"erro": f"Esse número já está no lead “{igual['nome']}”.", "lead_id": igual["id"],
                                             "reaberto": reaberto})
                agora = time.time()
                lid = "manual-" + uuid.uuid4().hex[:10]
                l = {k: "" for k in CAMPOS_CONTATO}
                l.update(id=lid, nome=nome, telefone=formata_tel(tel), tel_digitos=tel, tel_tipo=tipo,
                         whatsapp=tel, whatsapp_origem="manual", nota=0, avaliacoes=0, fechado=False,
                         categoria=str(d.get("categoria") or "").strip()[:120],
                         cidade=str(d.get("cidade") or "").strip()[:120],
                         uf=str(d.get("uf") or "").strip().upper()[:2],
                         bairro=str(d.get("bairro") or "").strip()[:120],
                         obs=str(d.get("obs") or "").strip()[:2000],
                         status="novo", buscas=[], nicho="", criado_em=agora, atualizado_em=agora, origem=origem,
                         ultimo_contato=None, historico=[{"t": agora, "tipo": "criado",
                                                          "txt": "Veio da landing page" if origem == "landing"
                                                          else "Cadastrado manualmente"}])
                if l["obs"]:
                    l["historico"].append({"t": agora, "tipo": "nota", "txt": l["obs"]})
                leads[lid] = l
                salvar_leads()
            return self._envia(201, l)
        if path == "/api/bloqueados":
            d = self._corpo()
            l = leads.get(str(d.get("lead_id") or ""))
            tel = d.get("telefone") or (l and (l.get("whatsapp") or l.get("tel_digitos")))
            k = bloquear(tel, str(d.get("motivo") or ""), l)
            if not k:
                return self._envia(400, {"erro": "Telefone inválido para bloqueio."})
            with lock:
                return self._envia(200, {"bloqueio": bloqueados[k], "lead": (l | {"bloqueado": True}) if l else None})
        if path == "/api/leads/lote":
            d = self._corpo()
            if d.get("status") not in STATUS_LEAD:
                return self._envia(400, {"erro": "status inválido"})
            n = 0
            with lock:
                for lid in d.get("ids", []):
                    l = leads.get(lid)
                    if l and l["status"] != d["status"]:
                        l["status"] = d["status"]
                        registrar(l, "status", f"Status: {NOME_STATUS[d['status']]}")
                        n += 1
            salvar_leads()
            return self._envia(200, {"alterados": n})
        self._envia(404, {"erro": "não encontrado"})

    def do_PATCH(self):
        mp = re.fullmatch(r"/api/projetos/([0-9a-f]{10})", self._rota())
        if mp:
            return self._envia(*editar_projeto(mp.group(1), self._corpo()))
        ma = re.fullmatch(r"/api/agendas/([0-9a-f]{10})", self._rota())
        if ma:
            d = self._corpo()
            with lock:
                a = next((a for a in config.get("agendas", []) if a["id"] == ma.group(1)), None)
                if not a:
                    return self._envia(404, {"erro": "Agenda não encontrada."})
                if "ativo" in d:
                    a["ativo"] = bool(d["ativo"])
            salvar_config()
            return self._envia(200, a)
        mr = re.fullmatch(r"/api/rascunhos/([0-9a-f]{12})", self._rota())
        if mr:
            texto = str(self._corpo().get("texto") or "").strip()
            with lock:
                r = rascunhos.get(mr.group(1))
                if not r or r["estado"] != "pendente":
                    return self._envia(404, {"erro": "Rascunho não encontrado ou já resolvido."})
                if not texto or len(texto) > 2000:
                    return self._envia(400, {"erro": "Mensagem vazia ou com mais de 2000 caracteres."})
                r["texto"], r["editado"] = texto, True
                salvar_rascunhos()
            return self._envia(200, rascunho_publico(r))
        m = re.fullmatch(r"/api/leads/([\w-]+)", self._rota())
        if not m or m.group(1) not in leads:
            return self._envia(404, {"erro": "não encontrado"})
        try:
            d, l = self._corpo(), leads[m.group(1)]
        except ValueError:
            return self._envia(400, {"erro": "Corpo não é um JSON válido."})
        if not isinstance(d, dict):
            return self._envia(400, {"erro": "O corpo deve ser um objeto JSON."})
        boole = getattr(self.server, "boole", False)
        if boole and (not d or set(d) - {"auditoria", "qualificacao", "pediu_parar"}):
            # o BOOLE grava auditoria e o resultado do agente: status, dados e observações continuam com o dono
            return self._envia(403, {"erro": "Pelo BOOLE, o PATCH aceita só auditoria, qualificacao e pediu_parar."})
        auditoria = quali = None
        if "auditoria" in d:
            auditoria, erro = validar_auditoria(d["auditoria"])
            if erro:
                return self._envia(400, {"erro": erro})
        if "qualificacao" in d:
            quali, erro = validar_qualificacao(d["qualificacao"])
            if erro:
                return self._envia(400, {"erro": erro})
        if "pediu_parar" in d and not isinstance(d["pediu_parar"], bool):
            return self._envia(400, {"erro": "pediu_parar deve ser true ou false."})
        if boole and quali and not com_boole(l) and not d.get("pediu_parar"):   # pedido de parar vale sempre
            return self._envia(409, {"erro": "A conversa com este lead está com o Patrick: o agente não qualifica mais."})
        if not boole and "conversa_com" in d:
            if d["conversa_com"] not in CONVERSA_COM:
                return self._envia(400, {"erro": "conversa_com deve ser patrick ou boole."})
            if d["conversa_com"] == "boole" and lead_bloqueado(l):
                return self._envia(409, {"erro": MSG_BLOQUEADO})
            with lock:
                passar_conversa(l, d["conversa_com"], "mudado por você no painel")
        if isinstance(d.get("dados"), dict):
            erro = editar_dados(l, d["dados"])
            if erro:
                return self._envia(erro[0], erro[1])
        with lock:
            if d.get("status") in STATUS_LEAD and d["status"] != l["status"]:
                l["status"] = d["status"]
                registrar(l, "status", f"Status: {NOME_STATUS[d['status']]}")
            if "obs" in d:
                l["obs"] = str(d["obs"])[:2000]
                l["atualizado_em"] = time.time()
            if "retorno" in d:
                erro = marcar_retorno(l, d.get("retorno"), d.get("retorno_nota"))
                if erro:
                    return self._envia(400, {"erro": erro})
            if "proposta" in d:
                erro = registrar_proposta(l, d["proposta"])
                if erro:
                    return self._envia(400, {"erro": erro})
            if auditoria:
                l["auditoria"] = auditoria
                registrar(l, "auditoria", f"Auditoria gerada: nota {auditoria['nota']:.1f}".replace(".", ","))
        if quali or d.get("pediu_parar"):
            aplicar_qualificacao(l, quali, d.get("pediu_parar") is True)
        salvar_leads()
        self._envia(200, l)

    def do_PUT(self):
        if self._rota() == "/api/agente":   # chave do envio automático: só pela tela, com o clique do Patrick
            if not self._do_navegador():
                return self._envia(403, {"erro": "A chave do envio automático só muda pela tela Configurações do painel."})
            d = self._corpo()
            if not isinstance(d.get("ligado"), bool):
                return self._envia(400, {"erro": "Informe ligado: true ou false."})
            if d["ligado"] and conversas_teste() < AGENTE_TESTE:
                return self._envia(409, {"erro": f"Aprove à mão as respostas do agente em {AGENTE_TESTE} conversas antes "
                                                  f"de ligar o automático ({conversas_teste()} até agora)."})
            ligar_agente(d["ligado"], "" if d["ligado"] else "desligado por você")
            return self._envia(200, estado_agente())
        if self._rota() == "/api/envio":
            d = self._corpo()
            try:
                limite, intervalo = int(d.get("limite")), int(d.get("intervalo"))
            except (TypeError, ValueError):
                return self._envia(400, {"erro": "Informe limite e intervalo como números."})
            with lock:
                config["envio"] = {"limite": min(LIMITE_MAX, max(1, limite)),
                                   "intervalo": min(600, max(INTERVALO_MIN, intervalo))}
            salvar_config()
            return self._envia(200, estado_envio())
        if self._rota() == "/api/horario":
            h, erro = validar_horario(self._corpo())
            if erro:
                return self._envia(400, {"erro": erro})
            with lock:
                config["horario"] = h
            salvar_config()
            return self._envia(200, estado_envio())
        if self._rota() != "/api/config":
            return self._envia(404, {"erro": "não encontrado"})
        d = self._corpo()
        tpls = [{"id": str(t.get("id") or uuid.uuid4().hex[:8]), "nome": str(t.get("nome") or "Sem nome")[:80],
                 "texto": str(t.get("texto") or "")[:2000], "followup": bool(t.get("followup")), "para": publico_tpl(t)}
                for t in d.get("templates", [])][:30]
        with lock:
            config["templates"] = tpls or CONFIG_PADRAO["templates"]
            ids = [t["id"] for t in config["templates"]]
            config["padrao"] = d.get("padrao") if d.get("padrao") in ids else ids[0]
            config["auto_contatado"] = bool(d.get("auto_contatado", True))
        salvar_config()
        self._envia(200, config)

    def do_DELETE(self):
        ma = re.fullmatch(r"/api/rascunhos/([0-9a-f]{12})/anexo", self._rota())
        if ma:
            return self._envia(*tirar_anexo(ma.group(1)))
        mp = re.fullmatch(r"/api/projetos/([0-9a-f]{10})", self._rota())
        if mp:
            return self._envia(*apagar_projeto(mp.group(1)))
        ma = re.fullmatch(r"/api/agendas/([0-9a-f]{10})", self._rota())
        if ma:
            with lock:
                antes = len(config.get("agendas", []))
                config["agendas"] = [a for a in config.get("agendas", []) if a["id"] != ma.group(1)]
                achou = len(config["agendas"]) < antes
            if not achou:
                return self._envia(404, {"erro": "Agenda não encontrada."})
            salvar_config()
            return self._envia(200, {"ok": True})
        mb = re.fullmatch(r"/api/bloqueados/(\d{10,14})", self._rota())
        if mb:
            if not desbloquear(mb.group(1)):
                return self._envia(404, {"erro": "Número não está bloqueado."})
            return self._envia(200, {"ok": True})
        m = re.fullmatch(r"/api/buscas/([\w-]+)", self._rota())
        if not m or m.group(1) not in buscas:
            return self._envia(404, {"erro": "não encontrado"})
        manter_trabalhados = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("leads") != ["apagar"]
        with lock:
            b = buscas.pop(m.group(1))
            b["cancelar"] = True
            if b["id"] in fila:
                fila.remove(b["id"])
            for lid in b.get("lead_ids", []):
                l = leads.get(lid)
                if not l:
                    continue
                if b["id"] in l["buscas"]:
                    l["buscas"].remove(b["id"])
                trabalhado = l["status"] != "novo" or l.get("obs") or len(l.get("historico", [])) > 1
                if not l["buscas"] and not (manter_trabalhados and trabalhado) and not l.get("projetos"):   # cliente nunca
                    del leads[lid]
        try:
            os.remove(os.path.join(DIR_BUSCAS, f"{b['id']}.json"))
        except OSError:
            pass
        salvar_leads()
        for jid in b.get("jobs_motor", []):
            try:
                kit.req("DELETE", f"/api/v1/jobs/{jid}")
            except Exception:
                pass
        self._envia(200, {"ok": True})


class ServidorBoole(ThreadingHTTPServer):
    """Listener do gateway da rede Docker do BOOLE: H checa token e rotas (H._barra_boole)."""
    boole = True


def escutar_boole():
    """Escuta em BOOLE_IP:PORT (nunca 0.0.0.0). O IP só existe com a rede Docker do BOOLE de pé, que
    pode subir depois do painel: tenta o bind a cada 30 s e avisa no log só na primeira falha."""
    if not os.environ.get("BOOLE_TOKEN"):
        print(f"BOOLE: sem BOOLE_TOKEN no ambiente, {BOOLE_IP}:{PORT} não vai escutar.")
        return
    avisou = False
    while True:
        try:
            s = ServidorBoole((BOOLE_IP, PORT), H)
        except OSError as e:
            if not avisou:
                print(f"BOOLE: {BOOLE_IP}:{PORT} indisponível ({e.strerror or e}); tentando a cada {BOOLE_TENTA_A_CADA} s.")
                avisou = True
            time.sleep(BOOLE_TENTA_A_CADA)
            continue
        print(f"BOOLE: escutando em http://{BOOLE_IP}:{PORT} (só com X-Boole-Token)")
        s.serve_forever()
        return


def main():
    carregar()
    threading.Thread(target=trabalhador, daemon=True).start()
    threading.Thread(target=acompanhar_mensagens, daemon=True).start()
    threading.Thread(target=backups_diarios, daemon=True).start()
    threading.Thread(target=agendador, daemon=True).start()
    threading.Thread(target=agente_automatico, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    try:  # o navegador pode resolver "localhost" como ::1 (IPv6); continua só local
        class H6(ThreadingHTTPServer):
            address_family = socket.AF_INET6
        threading.Thread(target=H6(("::1", PORT), H).serve_forever, daemon=True).start()
    except OSError:
        pass
    threading.Thread(target=escutar_boole, daemon=True).start()
    url = f"http://localhost:{PORT}"
    print(f"Painel de prospecção rodando em {url}  (Ctrl+C para parar)")
    if not motor_ok():
        print("⚠  Motor fora do ar em", kit.BASE, "— abra o Docker e rode: docker compose up -d")
    if "--sem-navegador" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
