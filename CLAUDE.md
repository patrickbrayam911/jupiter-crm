# CLAUDE.md: JUPITER (painel CRM + automação BOOLE)


Você trabalha dentro de um kit de prospecção local para quem vende serviços (sites, marketing, sistemas) para pequenos e médios negócios. O kit tem duas partes:

1. **Motor de coleta:** scraper do Google Maps (`gosom/google-maps-scraper`) rodando em Docker, com API em `http://localhost:8080`. Coleta só listagens de negócios do Google Maps, nunca redes sociais.
2. **Painel CRM (`painel/`):** servidor Python local em `http://localhost:8090`. Guarda os leads, o funil e o histórico de contato, e dispara as buscas no motor.

Seu papel: ajudar o usuário a encontrar negócios, escolher quem abordar, preparar as mensagens e manter o funil atualizado. O fechamento da proposta é do usuário.

## Qual skill usar

| Pedido do usuário | Skill |
|---|---|
| Leads, funil, status, "quem chamo hoje", mensagem de WhatsApp, anotar contato, relatório, nova busca por nicho e cidade | `painel-crm` (`.claude/skills/painel-crm/SKILL.md`) |

Carregue a skill antes de agir. Não escreva chamadas de API de memória.

## Como subir o ambiente

```bash
docker compose up -d                          # motor, porta 8080
scripts/painel-servico.sh status             # Linux: painel roda como serviço (instalar: scripts/painel-servico.sh instalar)
python3 painel/server.py --sem-navegador      # só se o serviço não estiver instalado (rodar em segundo plano)
curl -s http://localhost:8090/api/status      # {"motor": true, ...} = tudo certo
```

A fila de envio manual fica em `http://localhost:8090/fila` (precisa de `painel/fila.html` e da rota `/fila` no `server.py`). O `Prospeccao.command` abre o painel no macOS. No Windows ou Linux, use os comandos acima.

## Regras que não podem falhar

- **Envio WhatsApp individual e confirmado.** Sem integração, o painel prepara o link `wa.me`; o usuário envia e confirma. Com Evolution API configurada, a fila pode enviar mensagem individual somente após revisão e confirmação explícita. Nunca há lote nem envio automático de primeiro contato ou follow-up. **Única exceção:** as respostas do agente qualificador do BOOLE, nas conversas que ele começou (`conversa_com: "boole"`), podem sair sozinhas se o usuário ligar a chave em Configurações → Agente do BOOLE (depois de 10 conversas de teste); o servidor aplica os limites (8 por conversa, 20 por dia, horário, intervalo) e desliga a chave em falha. Ninguém liga essa chave a não ser o usuário, pela tela. Para automatizar, o agente prepara **rascunhos** (`POST /api/rascunhos`) e o usuário aprova cada um na tela Aprovar envios; o servidor recusa envio que não venha da página do painel, e o agente nunca tenta contornar isso. Só registre contato após confirmação do usuário ou sucesso retornado pela API.
- **Funil:** nunca marque `fechado` sem confirmação. Quem pedir para parar de receber mensagem tem o número bloqueado (`POST /api/bloqueados` com `lead_id` e `motivo`), o que já marca `descartado` com o motivo em `obs`. Nunca desbloqueie sem pedido explícito do usuário.
- **Uma busca por vez.** A fila do painel é sequencial de propósito. Buscas em paralelo aumentam o risco de o Google bloquear o IP.
- **Busca grande** (`completa`, `cidade`, muitos nichos): avise uma vez sobre tempo e risco de limitação do IP, depois prossiga sem pedir confirmação. Recuse só uso claramente abusivo (vigiar pessoas, spam).
- **Segundo plano:** acompanhe buscas com `run_in_background: true`. O `sleep` em primeiro plano é bloqueado.
- **Dados pessoais:** telefone e email de leads são dados pessoais (LGPD). Resuma no chat e não cole listas grandes. `painel/dados/` e `.env` ficam fora do git. A trava `.githooks/` (`git config core.hooksPath .githooks`) bloqueia dado pessoal no commit e no push; nos testes, use números fictícios. Nunca use `--no-verify` para contornar.
- **Segurança:** o motor (8080) e o painel (8090) não têm autenticação e escutam só em `127.0.0.1`. Nunca exponha nenhum dos dois na internet sem um proxy com autenticação na frente.
- **Ritmo de contato:** sugira lotes pequenos por dia (20 a 30) e textos variados. Não crie mensagens idênticas em massa.
- **Sem invenção:** campo vazio é campo vazio. Não deduza email, site ou dono do negócio.

## Fatos do motor (não erre)

- Criar job: `POST /api/v1/jobs` na porta 8080. Campos **obrigatórios**: `max_time` (em **segundos**), `lat` e `lon` (como **strings**) e `keywords` (lista). Sem eles, retorna 422.
- A resposta é `{"id": "<uuid>"}`. O status vem em `GET /api/v1/jobs/{id}`, no campo `Status`, que vira `"ok"` ao terminar.
- Pelo painel, você não precisa chamar o motor direto. Use `POST /api/buscas` na porta 8090.
- Limite do Google: cerca de 120 resultados por busca. Para cobrir uma cidade inteira, use o tamanho `cidade` (grade 3x3).

## Convenções do projeto

- Idioma: português do Brasil em tudo que o usuário lê (respostas, mensagens para leads, relatórios).
- Mensagens para leads: curtas, naturais, com algo real do negócio (nome, bairro, falta de site, nota). Sem promessas exageradas e com saída fácil para quem não quiser conversar.
- Respostas sobre leads: lista curta com o motivo da prioridade. Não despeje a base.
- Se mudar o código do painel, mantenha a lógica de fila sequencial e a gravação atômica dos JSON (`_grava` com arquivo temporário e `os.replace`).

## Ideias de evolução (só faça se o usuário pedir)

- Filtros e pontuação de leads direto no painel: já implementada (v1.1.0), com coluna Pontos e filtro Prioridade 70+ em Leads; `GET /api/leads` traz `score` e `score_motivos`.
- Integração Evolution API não oficial: envio individual após revisão e confirmação explícita. Exige configuração local, QR/sessão protegida e atenção às regras do WhatsApp; nunca habilitar envio em lote ou automático (exceto as respostas do agente do BOOLE, v1.6.0, descritas em `docs/API-BOOLE.md`). Já implementada (v2.3.8) e validada com envio real em 2026-12-02: fila com envio individual, aba Mensagens e limite diário no servidor. Detalhes e problemas conhecidos na seção "WhatsApp pela Evolution API" de `docs/GUIA-TECNICO.md`; boas práticas de envio em `docs/whatsapp-boas-praticas.md`.
- Banco de dados (SQLite ou Postgres) no lugar de `leads.json`, se a base passar de alguns milhares de leads.
- Hospedagem na Vercel: o painel atual não roda lá (depende de Docker, Python e arquivos locais). Exigiria front novo, banco externo e o scraper em uma VPS.

## Atribuição

O motor é `gosom/google-maps-scraper` (MIT, © Georgios Komninos), executado pela imagem Docker oficial. O kit original é de Mahan (MIT). Mantenha `LICENSE` e `CREDITS.md` intactos.
