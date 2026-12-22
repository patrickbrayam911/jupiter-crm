# Regras do n8n deste servidor (leia antes de mexer em qualquer workflow)

Cada item abaixo já custou uma rodada inteira de tentativa e erro. Não redescubra.

## Workflow com lógica grande
Escreva um gerador em Python com o código legível (ex.: `infra/gerar-abordagem-morna.py`) e gere o JSON. Não edite JS minificado dentro do JSON à mão.

## Como testar: um comando só
```bash
infra/testar-workflow.sh workflows/<arquivo>.json <caminho-do-webhook> '<corpo json>'
```
O script confere as armadilhas abaixo, importa, publica, reinicia o n8n, dispara o webhook com o token certo, espera a execução e mostra **RESULTADO: success** ou o **nó e a mensagem do erro**. Só a execução no n8n vale como prova. **Nunca** simule o workflow com script próprio nem grave nas tabelas por fora.

## Esperar terminar (regra do terminal)
- **Nunca** escreva laços de espera do tipo `while pgrep -f '<texto>'`: o próprio comando contém o texto, se encontra e espera para sempre. O mesmo vale para `while ! grep ... arquivo`: um erro de digitação no nome do arquivo trava a sessão.
- Para testar um workflow, rode `infra/testar-workflow.sh` em **primeiro plano**: ele já espera a execução terminar (até 15 min) e encerra sozinho.
- Não espere por subagentes antigos nem por arquivos de saída de tarefas de outra hora.

## Ambiente
- n8n **3.6.5**, container `boole-n8n`. Banco do n8n: `docker exec boole-postgres psql -U boole -d n8n`. Banco do BOOLE: `-d boole`.
- **Não use `n8n execute`** pela linha de comando: a execução morre e fica presa como "running".
- Importar e ativar: `n8n import:workflow` + `n8n publish:workflow --id=<id>` + `docker restart boole-n8n` (o script faz isso). `update:workflow` está obsoleto.

## Nó que roda por item (armadilha comum)
- Todo nó roda **uma vez para cada item** que chega. Um nó Postgres de configuração colocado depois de "Buscar candidatos" roda 27 vezes e devolve só a configuração: a lista de leads some.
- Para ler configuração: ative **Execute Once** (`"executeOnce": true`) no nó e, no nó seguinte, pegue os leads de volta com `$('Buscar 30 candidatos').all().map(i => i.json)`.
- **Consulta que não acha nada para o fluxo.** Um nó Postgres que devolve 0 linhas não passa item adiante, e o resto do caminho simplesmente não roda (sem erro). Em consultas do tipo "já existe?", use `SELECT count(*) AS n ...` (sempre devolve 1 linha) ou ative **Always Output Data** (`"alwaysOutputData": true`) no nó.
- "RESULTADO: success" só quer dizer que nenhum nó deu erro. Confira a lista "itens por saída" do script: nó com 0 itens é onde o fluxo parou.

## Proibido nos workflows
| Não use | Use |
|---|---|
| `$env.QUALQUER_COISA` (erro "access to env vars denied") | Valor fixo no nó, credencial do n8n ou tabela de configuração no banco `boole` |
| Nó `n8n-nodes-base.cron` (não existe nesta versão) | `n8n-nodes-base.scheduleTrigger` (typeVersion 1.2) |
| `fetch()` dentro do nó Code (falha calada) | Nó HTTP Request, ou `this.helpers.httpRequest` no corpo principal do Code |
| `this.helpers` dentro de `function` comum (`this` vira undefined) | Arrow function, ou `const http = this.helpers.httpRequest.bind(this)` no topo |
| `$items('Nó')[0]` para pegar dado do item atual (pega sempre o 1º) | `$('Nó').item.json` (item pareado) |
| Webhook sem `webhookId` (o caminho vira `<id>/<nome do nó>/...` e dá 404) | `"webhookId": "boole-<nome>-post"` |
| Opções do HTTP Request soltas em `options` | Formato da v4.2: `options.response.response.{fullResponse, neverError, responseFormat}` e `options.redirect.redirect.{followRedirects, maxRedirects}` |

## Credenciais que existem (use exatamente estes ids)
| id | nome | uso |
|---|---|---|
| `boole-postgres-cred` | BOOLE Postgres (auditorias) | nós Postgres, banco `boole` |
| `crm-aragon-token-cred` | CRM ARAGON Token | HTTP para o CRM (`httpHeaderAuth`) |
| `auditoria-webhook-cred` | Auditoria Webhook Token | proteger webhooks do BOOLE e chamar o webhook da auditoria |
| `pagespeed-api-cred` | PageSpeed API Key | PageSpeed (`httpQueryAuth`) |
| `gemini-api-cred` | Gemini API Key | Gemini (`httpHeaderAuth`) |
| `google-agenda-cred` | Google Agenda (conta de serviço) | Google Calendar API (`googleApi`, escopo calendar; chave em `infra/credentials-google-agenda.json`, fora do git) |

Ninguém cria credencial com id inventado. Se faltar uma, pare e registre no relatório.

## Endereços
- Um workflow chamando outro webhook do BOOLE: use `http://127.0.0.1:5678/webhook/<caminho>`. O endereço público (`https://seu-servidor...`) **não** é alcançável de dentro do container (ECONNREFUSED).
- CRM (de dentro do n8n): `http://172.30.0.1:8090`, valor **fixo**. Rotas liberadas: `CRM-ARAGON/docs/API-BOOLE.md`.
- Webhooks públicos: `https://seu-servidor.example.ts.net:8443/webhook/<caminho>`, com o cabeçalho `X-Boole-Token: $AUDITORIA_WEBHOOK_TOKEN` (de `infra/.env`). Sem ele: 403.

## Loop Over Items (SplitInBatches v3)
- Saída **0 = done** (fim), saída **1 = loop** (um lote por vez).
- Ligue o processamento na saída 1 e ligue o **último nó de cada caminho** (inclusive o de "pular") de volta ao Loop. Caminho que não volta encerra o loop no meio.
- Nada de pedir de novo em loop sem limite: no máximo uma nova tentativa, depois "pular" com motivo.

## Gemini
- Modelo `gemini-3.5-flash-lite`, camada grátis, 6 s entre chamadas.
- Texto da IA é sempre validado (números fora dos dados, palavra colada, link) e tem texto reserva fixo.
- Mensagem para lead (WhatsApp) **não** é escrita pela IA: modelos fixos.
