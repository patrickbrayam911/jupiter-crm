#!/usr/bin/env python3
"""Trava contra dado pessoal no git (o repositório é público).

Roda nos hooks de .githooks/ (pre-commit e pre-push) e também à mão:

    python3 scripts/verificar_privacidade.py --staged          # o que está no stage
    python3 scripts/verificar_privacidade.py --range A..B      # commits de um intervalo
    python3 scripts/verificar_privacidade.py --pendentes       # commits que ainda não estão em nenhum remoto

Bloqueia:
  - arquivos que nunca vão para o git (painel/dados/, painel/backups/, .env, anotações locais);
  - telefones, e-mails e IDs de conversa que existem nos seus dados (painel/dados/);
  - valores do .env (chaves e senhas) e o seu e-mail do git, se não for o anônimo do GitHub;
  - valores extras listados em .githooks/privados.local (fora do git), um por linha:
    chave Pix, telefone de cliente que não é lead, nome de familiar etc.
Avisa (sem bloquear) quando vê algo com cara de celular ou CPF que não está na lista acima.

Números fictícios dos testes (que não estão nos seus dados) passam. Para pular a trava numa
emergência: git commit --no-verify (não recomendado num repositório público)."""
import json, os, re, subprocess, sys

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# CRM-ARAGON/ e BOOLE/ são as pastas antigas, ainda em produção até a troca para o JUPITER.
PASTAS_DADOS = [os.path.join(RAIZ, *p) for p in (("painel", "dados"), ("CRM-ARAGON", "painel", "dados"))]
ARQS_ENV = [os.path.join(RAIZ, *p) for p in ((".env",), ("automacao", "infra", ".env"),
                                             ("CRM-ARAGON", ".env"), ("BOOLE", "infra", ".env"))]
LOCAL = os.path.join(RAIZ, ".githooks", "privados.local")
CAMINHOS_PROIBIDOS = re.compile(r"^(painel/dados/|painel/backups/|(?:.*/)?\.env$|(?:.*/)?\.env\.|(?:.*/)?credentials[^/]*\.json$|handoff\.md$|instrucoes\.md$|"
                                r".*\.session$|\.evolution/|evolution_instances/)")
PERMITIDOS = {".env.example", "automacao/infra/.env.example", "infra/.env.example"}   # o último: caminho no histórico do BOOLE
TEL_RE = re.compile(r"(?<![\w.])(?:\+?55[\s.-]?)?\(?\d{2}\)?[\s.-]?9?[\s.]?\d{4}[\s.-]?\d{4}(?![\w])")
CPF_RE = re.compile(r"(?<!\d)\d{3}\.\d{3}\.\d{3}-\d{2}(?!\d)")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
LID_RE = re.compile(r"\d{8,25}@lid")
# Arquivos e trechos que sempre mencionam e-mails de exemplo ou de projeto, nunca de pessoas.
EMAILS_OK = re.compile(r"(@users\.noreply\.github\.com|@anthropic\.com|@example\.(com|org)|@exemplo\.com|"
                       r"noreply@|@s\.whatsapp\.net|@g\.us|@lid)$", re.I)


def git(*args):
    return subprocess.run(["git", *args], cwd=RAIZ, capture_output=True, text=True, check=True).stdout


def chave_tel(digitos):
    """(DDD, 8 últimos) de um telefone brasileiro, com ou sem 55 e nono dígito; None se não parece um."""
    d = re.sub(r"\D", "", digitos)
    if d.startswith("55") and len(d) in (12, 13):
        d = d[2:]
    if len(d) not in (10, 11) or d[0] == "0":
        return None
    return d[:2], d[-8:]


def valores_privados():
    """Telefones (como chave DDD+8 finais) e textos exatos que não podem entrar no git."""
    tels, textos = set(), set()

    def junta_tel(v):
        k = chave_tel(str(v or ""))
        if k:
            tels.add(k)

    for caminho in [os.path.join(p, n) for p in PASTAS_DADOS
                    for n in ("leads.json", "mensagens.json", "bloqueados.json", "rascunhos.json")]:
        try:
            with open(caminho, encoding="utf-8") as f:
                dados = json.load(f)
        except (OSError, ValueError):
            continue
        itens = dados.values() if isinstance(dados, dict) else dados
        for it in itens:
            if not isinstance(it, dict):
                continue
            for campo in ("whatsapp", "tel_digitos", "telefone", "numero", "tel"):
                junta_tel(it.get(campo))
            for campo in ("email",):
                for e in EMAIL_RE.findall(str(it.get(campo) or "")):
                    textos.add(e.lower())
            for campo in ("chat_lid", "chat_jid"):
                v = str(it.get(campo) or "")
                if v.endswith("@lid"):
                    textos.add(v.split("@")[0])
                else:
                    junta_tel(v.split("@")[0])
    for arq_env in ARQS_ENV:   # chaves e senhas
        try:
            with open(arq_env, encoding="utf-8") as f:
                for linha in f:
                    if "=" in linha and not linha.lstrip().startswith("#"):
                        chave, v = linha.split("=", 1)
                        v = v.strip().strip("\"'")
                        if len(v) >= 8 and re.search(r"KEY|SENHA|PASS|TOKEN|SECRET", chave, re.I):
                            textos.add(v.lower())
        except OSError:
            pass
    for escopo in ("--global", "--local"):   # o e-mail pessoal do git (o anônimo do GitHub pode)
        try:
            e = git("config", escopo, "--get", "user.email").strip().lower()
        except subprocess.CalledProcessError:
            continue
        if e and not EMAILS_OK.search(e):
            textos.add(e)
    try:
        with open(LOCAL, encoding="utf-8") as f:
            for linha in f:
                v = linha.strip()
                if not v or v.startswith("#"):
                    continue
                k = chave_tel(v) if re.fullmatch(r"[\d\s()+.-]+", v) else None
                (tels.add(k) if k else textos.add(v.lower()))
    except OSError:
        pass
    return tels, {t for t in textos if len(t) >= 3}


def linhas_adicionadas(diff):
    """[(arquivo, linha)] das linhas adicionadas num diff unificado."""
    arq, out = None, []
    for linha in diff.splitlines():
        if linha.startswith("+++ "):
            arq = linha[6:] if linha.startswith("+++ b/") else None
        elif linha.startswith("+") and not linha.startswith("+++") and arq:
            out.append((arq, linha[1:]))
    return out


def verificar(arquivos, diff):
    tels, textos = valores_privados()
    erros, avisos = [], []
    for a in arquivos:
        if a not in PERMITIDOS and CAMINHOS_PROIBIDOS.match(a):
            erros.append(f"{a}: arquivo que nunca vai para o git")
    for arq, linha in linhas_adicionadas(diff):
        if arq in PERMITIDOS or CAMINHOS_PROIBIDOS.match(arq) or arq == "scripts/verificar_privacidade.py":
            continue
        baixa = linha.lower()
        for t in textos:
            if t in baixa:
                erros.append(f"{arq}: contém um valor privado ({t[:3]}…)")
        for m in TEL_RE.finditer(linha):
            k = chave_tel(m.group(0))
            if not k:
                continue
            if k in tels:
                erros.append(f"{arq}: telefone dos seus dados ou da lista privada ({k[0]}) …{k[1][-4:]}")
            elif len(re.sub(r"\D", "", m.group(0))) >= 10 and k[1][0] in "6789":
                avisos.append(f"{arq}: parece um celular ({k[0]}) …{k[1][-4:]}: confira se é fictício")
        for m in LID_RE.finditer(linha):
            if m.group(0).split("@")[0] in textos:
                erros.append(f"{arq}: ID de conversa real do WhatsApp")
        for m in CPF_RE.finditer(linha):
            avisos.append(f"{arq}: parece um CPF ({m.group(0)[:3]}…): confira")
        for m in EMAIL_RE.finditer(linha):
            e = m.group(0).lower()
            if e not in textos and not EMAILS_OK.search(e) and not re.search(r"\.(png|jpe?g|svg|webp|gif)$", e):
                avisos.append(f"{arq}: e-mail {e[:2]}…@{e.split('@')[1]}: confira se pode ser público")
    return sorted(set(erros)), sorted(set(avisos))


def main():
    args = sys.argv[1:]
    try:
        if args[:1] == ["--staged"]:
            arquivos = git("diff", "--cached", "--name-only", "--diff-filter=ACMR").split()
            diff = git("diff", "--cached", "-U0", "--diff-filter=ACMR")
            onde = "no commit"
        elif args[:1] in (["--range"], ["--pendentes"]):
            # --range aceita o que o git rev-list aceita: "A..B" ou "B --not --remotes"
            selecao = args[1:] if args[0] == "--range" else ["HEAD", "--not", "--remotes"]
            commits = git("rev-list", *selecao).split()
            arquivos = sorted({a for c in commits for a in git("show", "--name-only", "--format=",
                                                               "--diff-filter=ACMR", c).split()})
            diff = "".join(git("show", "-U0", "--format=", "--diff-filter=ACMR", c) for c in commits)
            onde = f"nos commits a enviar ({len(commits)})"
        else:
            print(__doc__)
            return 2
    except subprocess.CalledProcessError as e:
        print(f"verificar_privacidade: git falhou: {e.stderr.strip()}", file=sys.stderr)
        return 2
    erros, avisos = verificar(arquivos, diff)
    for a in avisos:
        print(f"  aviso: {a}", file=sys.stderr)
    if erros:
        print(f"\nBLOQUEADO: dado pessoal {onde} (o repositório é público).", file=sys.stderr)
        for e in erros:
            print(f"  - {e}", file=sys.stderr)
        print("Tire o dado (use um valor fictício) e tente de novo. Se já está num commit local, "
              "corrija com git commit --amend ou git rebase antes do push.", file=sys.stderr)
        return 1
    if avisos:
        print(f"Verificação de privacidade: nada bloqueado, mas confira os avisos acima.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
