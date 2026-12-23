# JUPITER — CRM de prospecção com auditoria por IA e WhatsApp

*by ASTRO*

O JUPITER une dois projetos: o **ARAGON** (busca empresas no Google Maps, pontua, organiza o funil e envia pelo
WhatsApp com aprovação) e o **BOOLE** (gera uma auditoria grátis de cada negócio, conversa com quem responde,
qualifica e marca a reunião). O painel fica em `painel/` e a automação em n8n em [`automacao/`](automacao/README.md).
Você decide e aprova; o resto ele prepara.

O painel foi construído a partir do **Google Maps Scraper Kit**, de Mahan (MIT). Veja [CREDITS.md](CREDITS.md).

**Versão atual:** 2.2.0 · [Novidades](CHANGELOG.md) · [Manual do usuário](docs/MANUAL.md) · Licença MIT

| Leads com pontuação | Aprovar envios |
|---|---|
| ![Lista de leads ordenada pela pontuação de 0 a 100](docs/screenshots/leads-pontuacao.jpg) | ![Rascunho de mensagem esperando aprovação](docs/screenshots/aprovar-envios.jpg) |
| **Funil de vendas** | **Clientes e pagamentos** |
| ![Funil em colunas: Respondeu, Reunião marcada, Proposta enviada e Fechou negócio](docs/screenshots/funil.jpg) | ![Projetos vendidos, parcelas recebidas e a receber](docs/screenshots/clientes.jpg) |
| **O que espera por você** | **Desempenho** |
| ![Início com o aviso de quem pediu a análise pela landing e as respostas para tratar](docs/screenshots/inicio-respostas.jpg) | ![Taxa de resposta por tipo, modelo, categoria e cidade](docs/screenshots/desempenho.jpg) |
| **O que fazer hoje** | **Proposta enviada** |
| ![Cartão Hoje com propostas abertas e a lista do que fazer agora](docs/screenshots/inicio-hoje.jpg) | ![Ficha do lead com o valor da proposta e a data para retomar a conversa](docs/screenshots/ficha-proposta.jpg) |
| **Auditorias** | **Agente de WhatsApp** |
| ![Notas de 0 a 10 dos negócios auditados e os problemas mais comuns](docs/screenshots/auditorias.jpg) | ![Conversas do agente, classificação dos leads e próximas reuniões](docs/screenshots/agente.jpg) |
| **Landing de captação** | **Página que o lead recebe** |
| ![Formulário de análise grátis com Júpiter ao fundo](docs/screenshots/landing.jpg) | ![Auditoria com nota 5,0 e os pontos a corrigir](docs/screenshots/auditoria-publica.jpg) |

<p align="center">
  <img src="docs/screenshots/celular-inicio.jpg" width="240" alt="No celular: cartão Hoje e o que fazer agora">
  &nbsp;
  <img src="docs/screenshots/celular-aprovar.jpg" width="240" alt="No celular: aprovar um rascunho de mensagem">
  &nbsp;
  <img src="docs/screenshots/celular-auditoria.jpg" width="240" alt="No celular: a auditoria que o lead recebe">
</p>

As capturas usam a base de demonstração (`scripts/demo_dados.py`): empresas, telefones e sites fictícios.

## Destaques

- **Você aprova, a máquina prepara.** Um agente (Claude Code, com a skill `painel-crm`) ou o botão
  **Gerar rascunhos** escolhe os leads e escreve as mensagens. Cada uma só sai com o seu clique em
  **Aprovar envios**: o servidor recusa envio que não venha da página do painel, então script nenhum
  dispara mensagem sozinho. Nunca há envio em lote.
- **Pontuação de 0 a 100 que aprende.** Sem site próprio (ou com site fora do ar ou com problemas),
  WhatsApp, nota e avaliações, mais a **taxa de resposta real** do nicho, suavizada pela média enquanto
  há poucos envios. Cada ponto vem com o motivo.
- **Ritmo que protege o seu número.** Limite diário e intervalo entre envios no servidor (só para
  prospecção: responder é livre), aviso fora do horário e nos feriados, follow-up único com prazo de
  14 dias, a mesma empresa nunca abordada duas vezes e bloqueio do número de quem pede para parar,
  mesmo que ela volte numa busca nova.
- **Do primeiro contato à proposta.** Funil com a etapa Proposta enviada (valor e lembrete quando o
  cliente some), data para retomar cada conversa, números conferidos no WhatsApp antes de abordar e
  a proposta em PDF enviada pelo painel, anexada à resposta.
- **Olha o site do lead por você.** Abre o site de quem já tem um e anota se está fora do ar, sem
  botão de WhatsApp ou com texto de exemplo do tema: vira pontuação e assunto para a mensagem.
- **Respostas não se perdem.** O painel acompanha o WhatsApp a cada 30 segundos, separa respostas
  automáticas, sugere o próximo passo e põe tudo no topo do Início, com aviso na área de trabalho.
- **Busca resistente.** Se o motor do Google Maps travar, o painel guarda o que já coletou, reinicia o
  motor e segue a fila. As buscas rodam uma por vez, de propósito, para não bloquear o seu IP.
- **Seus dados ficam com você.** Arquivos JSON gravados de forma atômica em `painel/dados/`, backup
  diário e uma trava no git que impede telefone, e-mail ou chave de subir para o repositório.

## Números

| | |
|---|---|
| Dependências Python externas | **0** (só biblioteca padrão) |
| Testes automáticos | **168** (157 do painel, 11 das funções de coleta), offline |
| Envios por vez | **1**, sempre com aprovação |
| Limite diário padrão | **30** mensagens de prospecção (teto de 50), 30 s entre envios; respostas não contam |
| Follow-up | **1** por lead, entre 3 e 14 dias depois da primeira mensagem, sem contar feriados |
| Backup | **1** por dia, guardando os últimos 30 |

## Stack

- Python 3, só biblioteca padrão (`http.server`, `json`, `threading`): o painel é um único `server.py`
- HTML, CSS e JavaScript sem framework e sem etapa de build
- [`gosom/google-maps-scraper`](https://github.com/gosom/google-maps-scraper) em Docker, como motor de coleta
- [Evolution API](https://github.com/EvolutionAPI/evolution-api) `v2.3.8` + Postgres em Docker (opcional, para enviar pelo WhatsApp)
- systemd do usuário (Linux) para manter o painel sempre ligado
- n8n + Postgres em Docker para a automação: auditoria, agente de WhatsApp, landing, ranking e posts
- Gemini API para os textos da auditoria e da conversa; nota e classificação são por regra, não pela IA
- Landing estática no Cloudflare Pages, com Turnstile
- Claude Code com a skill `painel-crm` para a rotina com agente

## Rodando localmente

```bash
git clone https://github.com/patrickbrayam911/jupiter-crm.git
cd jupiter-crm
cp .env.example .env
git config core.hooksPath .githooks        # trava contra dado pessoal no commit e no push

docker compose up -d                       # motor de busca, porta 8080
python3 painel/server.py                   # painel em http://localhost:8090
scripts/painel-servico.sh instalar         # Linux: painel como serviço, sobe com a sessão

docker compose --profile whatsapp up -d    # opcional: WhatsApp pela Evolution API

python3 painel/test_painel.py              # testes do painel
python3 scripts/test_scrape.py             # testes das funções de coleta
```

**Só quer experimentar?** Numa cópia separada do projeto, gere a base de demonstração e abra o painel em outra porta:

```bash
python3 scripts/demo_dados.py
PAINEL_PORT=8091 python3 painel/server.py
python3 scripts/demo_dados.py --rascunhos http://localhost:8091   # com o painel aberto
```

No macOS, `Prospeccao.command` sobe o Docker, o motor e o painel. Requisitos: Docker com Compose,
Python 3, e Linux, macOS ou Windows com WSL. O passo a passo completo está no [Manual](docs/MANUAL.md).

## Estrutura

```
painel/
├─ server.py          # servidor e API: buscas, leads, WhatsApp, rascunhos, pontuação, propostas, clientes
├─ index.html         # o painel (uma página, sem build)
├─ fila.html          # fila do dia e conexão do WhatsApp
├─ boole.py           # leitura do banco da automação (telas de Inteligência)
├─ test_painel.py     # testes offline, com a Evolution simulada
└─ dados/             # seus leads e mensagens (fora do git)
scripts/
├─ scrape.py          # funções de coleta usadas pelo painel (grade, e-mail, redes)
├─ demo_dados.py      # base de demonstração com empresas fictícias
├─ painel-servico.sh  # serviço systemd do painel
└─ verificar_privacidade.py   # usado pela trava do git
automacao/
├─ workflows/         # fluxos do n8n
├─ infra/             # Docker, banco e os geradores dos fluxos
└─ landing/           # página de captação
.claude/skills/       # skill do agente: painel-crm
docs/                 # manual, guia técnico, boas práticas de WhatsApp, capturas
```

Documentação completa: [`docs/MANUAL.md`](docs/MANUAL.md) · [`docs/GUIA-TECNICO.md`](docs/GUIA-TECNICO.md) ·
[`docs/whatsapp-boas-praticas.md`](docs/whatsapp-boas-praticas.md) · [`CHANGELOG.md`](CHANGELOG.md).

## Segurança e uso responsável

- O motor e o painel são serviços locais sem autenticação; não os exponha à internet.
- Execute uma busca por vez. Buscas pesadas ou repetidas podem provocar limitação temporária de IP pelo Google.
- Telefones e emails são dados pessoais. Use-os com responsabilidade e respeite a LGPD. Bloqueie o número de quem pedir para não receber novos contatos.
- O envio de WhatsApp é sempre individual, revisado e confirmado, com limite diário e intervalo mínimo. Varie os textos e mantenha lotes pequenos (20 a 30 por dia).
- `painel/dados/`, `painel/backups/` e `.env` são arquivos locais e não devem ser publicados.
- Antes do primeiro envio pela fila, leia [Boas práticas para os envios de WhatsApp](docs/whatsapp-boas-praticas.md): número dedicado, ritmo de envio e o que evitar para não ter o número banido.
- O projeto é oferecido como está, sem garantia (veja a [LICENSE](LICENSE)). Quem usa é responsável pelos próprios contatos e pelo cumprimento da LGPD e das regras do WhatsApp.

## Créditos

Personalizado e mantido por **Patrick Borges** ([@patrickbrayam911](https://github.com/patrickbrayam911)).

O painel do JUPITER é uma personalização e extensão local baseada no **Google Maps Scraper Kit**, criado por **Mahan** ([@Mahanaicoach](https://github.com/Mahanaicoach)). O motor Google Maps Scraper é o projeto de código aberto de **Georgios Komninos** ([@gosom](https://github.com/gosom)), distribuído sob licença MIT. Consulte [CREDITS.md](CREDITS.md) para atribuições e detalhes das licenças. Mantenha os avisos de copyright e os termos da [LICENSE](LICENSE).

A interface do painel, a integração com o CRM, a fila de mensagens e a integração com a Evolution API foram adicionadas ou personalizadas para o projeto ARAGON, hoje parte do JUPITER; elas não alteram a autoria dos projetos originais.
