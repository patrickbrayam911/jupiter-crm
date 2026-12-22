# API do CRM para o BOOLE

Contrato entre o painel CRM (JUPITER) e o n8n do projeto BOOLE. Este arquivo vale mais que qualquer resumo em outro lugar. Se algo aqui mudar, a mudança é do dono do CRM.

## Conexão

| Item | Valor |
|---|---|
| URL base | `http://172.30.0.1:8090` |
| Cabeçalho obrigatório | `X-Boole-Token: <token>` |
| Corpo | JSON em UTF-8 com `Content-Type: application/json` |
| Respostas | JSON em UTF-8, inclusive nos erros: `{"erro": "mensagem"}` |

- `172.30.0.1` é o gateway da rede Docker do BOOLE (`172.30.0.0/24`). O CRM escuta nesse IP só quando a rede existe; ele tenta de novo a cada 30 s, então não importa a ordem em que o Docker e o CRM sobem.
- O CRM **não** escuta em `0.0.0.0` nem no IP da rede Wi-Fi. De fora do notebook não há acesso.
- O token fica no `infra/.env` do BOOLE como `CRM_TOKEN`, e a URL como `CRM_URL=http://172.30.0.1:8090`. Não versionar o token.
- Do lado do CRM, o token é a variável `BOOLE_TOKEN`, lida de `~/.config/aragon/boole.env` pelo serviço `jupiter-painel`. Sem ela, o listener `172.30.0.1` não sobe. No mesmo arquivo fica `BOOLE_AUDITORIA_LINK`, o começo do link de auditoria do BOOLE (o endereço da máquina na rede Tailscale, que não entra no código).

## Rotas liberadas

Só estas oito. Qualquer outra rota ou método pelo listener do BOOLE devolve **403**, mesmo com token válido. Isso inclui WhatsApp, envio, listar, editar, descartar ou aprovar rascunhos, anexos, configurações, a chave do envio automático e a própria página do painel: **o n8n prepara rascunhos, mas não envia mensagem pelo CRM.** Quem envia é o CRM: primeiro contato só com o clique do dono em **Aprovar envios**; respostas do agente, com o clique dele ou, se ele ligar o envio automático, sozinhas (veja "Agente qualificador").

| Método | Rota | Uso |
|---|---|---|
| `GET` | `/api/leads` | Lista todos os leads |
| `GET` | `/api/leads/<id>` | Um lead, com histórico |
| `GET` | `/api/leads/<id>/conversa?n=N` | A conversa de WhatsApp do lead, com o autor de cada mensagem |
| `GET` | `/api/respostas?desde=<unix>` | Mensagens novas de leads em conversa com o agente |
| `PATCH` | `/api/leads/<id>` | Grava `auditoria`, `qualificacao` e `pediu_parar` (nada mais) |
| `POST` | `/api/leads` | Cria um lead (ex.: vindo da landing page) |
| `GET` | `/api/candidatos?tipo=primeiro&n=N` | Leads prontos para o primeiro contato, por prioridade |
| `POST` | `/api/rascunhos` | Cria rascunhos para o dono aprovar (não envia) |

## Códigos de erro

| Código | Quando |
|---|---|
| 400 | JSON inválido, campo fora do formato (a mensagem em `erro` diz qual), ou `POST /api/rascunhos` com `anexo`, com mais de 30 itens ou sem nenhum rascunho criado |
| 401 | Sem `X-Boole-Token`, token errado, ou CRM sem `BOOLE_TOKEN` configurado |
| 403 | Rota fora da lista acima, `PATCH` vazio ou com algum campo além de `auditoria`, `qualificacao` e `pediu_parar`, candidatos com `tipo` diferente de `primeiro`, ou rascunho com `tipo` diferente de `primeiro` e `resposta` |
| 404 | Lead não existe |
| 409 | `POST /api/leads` com número já cadastrado em outro lead (vem `lead_id` do existente) ou número bloqueado; `PATCH` com `qualificacao` num lead cuja conversa já está com o Patrick |
| 502 | `GET .../conversa`: a Evolution API (WhatsApp) não respondeu |

## Formato do lead

Campos que o BOOLE usa (outros podem existir e devem ser ignorados). Campo vazio é `""`; não deduza o que falta.

```json
{
  "id": "a1b2c3d4e5",
  "nome": "Padaria Exemplo",
  "categoria": "Padaria",
  "nicho": "padaria",
  "nota": 4.6,
  "avaliacoes": 120,
  "site": "",
  "instagram": "https://instagram.com/exemplo",
  "facebook": "",
  "whatsapp": "5548999990000",
  "maps": "https://www.google.com/maps/...",
  "cidade": "Florianópolis",
  "uf": "SC",
  "bairro": "Centro",
  "status": "novo",
  "origem": "scraping",
  "auditoria": {"nota": 6.5, "link": "https://...", "gerada_em": 1765900000, "resumo": "texto curto"},
  "conversa_com": "boole",
  "conversa_com_em": 1765950000.0,
  "qualificacao": {"classe": "quente", "motivo": "...", "reuniao_em": "2026-12-21T10:00-03:00", "retorno_em": null, "fim": false, "t": 1765960000, "recebida_em": 1765960001},
  "criado_em": 1765800000.0,
  "atualizado_em": 1765900000.0
}
```

- `origem`: `"scraping"` (Google Maps, CSV ou cadastro manual) ou `"landing"`. Todo lead tem esse campo.
- `auditoria`: só existe depois do primeiro `PATCH` de auditoria. Guarda a mais recente.
- `conversa_com`: `"boole"` enquanto o agente conversa com o lead; `"patrick"` (ou campo ausente) quando a conversa é do dono. Veja "Agente qualificador".
- `qualificacao`: só existe depois do primeiro `PATCH` de qualificação. Guarda a mais recente.
- `nota` (do lead) é a nota do Google Maps, de 0 a 5. Não confundir com `auditoria.nota`, de 0 a 10.
- `GET /api/leads` traz ainda `score`, `score_motivos`, `sem_site`, `bloqueado` e `n_hist`, mas **não** traz `historico`.
- `GET /api/leads/<id>` traz `historico` (lista de `{"t", "tipo", "txt"}`), `score`, `score_motivos`, `sem_site` e `bloqueado`.

## GET /api/leads

```bash
curl -s -H "X-Boole-Token: $CRM_TOKEN" "$CRM_URL/api/leads"
```

Resposta 200: lista JSON de leads (formato acima). Filtre do lado do n8n (por exemplo, `status == "novo"`, `site` vazio ou não).

## GET /api/leads/&lt;id&gt;

```bash
curl -s -H "X-Boole-Token: $CRM_TOKEN" "$CRM_URL/api/leads/a1b2c3d4e5"
```

Resposta 200: um objeto JSON (o lead). 404 se não existir.

## PATCH /api/leads/&lt;id&gt; (auditoria)

Pelo BOOLE, o corpo aceita só `auditoria`, `qualificacao` e `pediu_parar`, juntos ou separados (os dois últimos estão em "PATCH: qualificação e pedido de parar"). Para a auditoria:

```json
{"auditoria": {"nota": 6.5, "link": "https://maquina.exemplo.ts.net:8443/webhook/auditoria/<token-da-auditoria>", "gerada_em": 1765900000, "resumo": "texto curto"}}
```

| Campo | Regra |
|---|---|
| `nota` | Número de 0 a 10, no máximo uma casa decimal (`6.5` sim, `6.55` não). Obrigatório. Texto (`"6.5"`) é recusado. |
| `link` | Obrigatório. Começa pelo endereço da variável `BOOLE_AUDITORIA_LINK` do CRM (no exemplo, `https://maquina.exemplo.ts.net:8443/webhook/auditoria/`) e tem algo depois. Sem a variável, toda auditoria dá 400. Até 500 caracteres, sem espaços, aspas ou `<>`. |
| `gerada_em` | Obrigatório. Timestamp Unix em **segundos** (inteiro ou decimal; milissegundos são recusados). Não pode estar mais de 1 dia no futuro. |
| `resumo` | Opcional. Texto de até 500 caracteres. |

Outros campos dentro de `auditoria` dão 400. Outros campos fora dela (`status`, `obs`, `dados`, `conversa_com`...) dão 403: status, dados e observações continuam com o dono.

O que o CRM faz:
- guarda em `lead.auditoria` (substitui a anterior);
- registra no histórico: `{"tipo": "auditoria", "txt": "Auditoria gerada: nota 6,5"}`;
- mostra a nota e o botão **Ver auditoria** na ficha do lead, e a nota na lista de leads.

```bash
curl -s -X PATCH -H "X-Boole-Token: $CRM_TOKEN" -H "Content-Type: application/json" \
  -d '{"auditoria": {"nota": 6.5, "link": "https://maquina.exemplo.ts.net:8443/webhook/auditoria/abc123", "gerada_em": 1765900000, "resumo": "Sem site próprio; Instagram ativo."}}' \
  "$CRM_URL/api/leads/a1b2c3d4e5"
```

Resposta 200: o lead completo, com `auditoria` e `historico`.

Exemplos de 400:

```json
{"erro": "auditoria.nota deve ser um número de 0 a 10."}
{"erro": "auditoria.nota aceita no máximo uma casa decimal (ex.: 6.5)."}
{"erro": "auditoria.link deve começar por https://maquina.exemplo.ts.net:8443/webhook/auditoria/ (com o token da auditoria depois)."}
{"erro": "auditoria.gerada_em deve ser um timestamp Unix em segundos (ex.: 1765900000)."}
{"erro": "auditoria.resumo deve ser um texto de até 500 caracteres."}
```

## POST /api/leads

| Campo | Regra |
|---|---|
| `nome` | Obrigatório, até 200 caracteres. |
| `whatsapp` | Obrigatório. DDD + número, em qualquer formato (`(48) 99999-0000`, `5548999990000`). Celular ou fixo. |
| `origem` | `"scraping"` ou `"landing"`. Padrão `"scraping"`. Lead da landing page: mande `"landing"`. |
| `categoria`, `cidade`, `bairro` | Opcionais, até 120 caracteres. |
| `uf` | Opcional, 2 letras. |
| `obs` | Opcional, até 2000 caracteres (vai também para o histórico). |

```bash
curl -s -X POST -H "X-Boole-Token: $CRM_TOKEN" -H "Content-Type: application/json" \
  -d '{"nome": "Clínica Exemplo", "whatsapp": "(48) 99999-0000", "origem": "landing", "categoria": "Clínica", "cidade": "Florianópolis", "uf": "SC"}' \
  "$CRM_URL/api/leads"
```

Resposta 201: o lead criado (`id` começa com `manual-`, `status` `"novo"`). Erros: 400 (nome ou WhatsApp inválido, origem inválida) e 409 (número repetido ou bloqueado).

Com `origem: "landing"` e um número que está num lead **descartado**, o lead volta para Novo, o pedido entra no histórico e o BOOLE pode criar um rascunho `resposta`, que espera a aprovação do Patrick. A resposta continua 409, com `lead_id` e `"reaberto": true`. Número bloqueado e negócio fechado no Maps não reabrem.

Em qualquer etapa, o pedido de quem já está na base (menos bloqueado) vira um aviso no Início do painel, que some quando há rascunho ou mensagem depois do pedido.

Campos como `site`, `instagram` e `maps` não são aceitos no POST; o dono completa pela ficha do lead se precisar.

## GET /api/candidatos

Leads em Novo que podem receber o primeiro contato agora, na ordem de prioridade do painel. Já ficam de fora bloqueados, sem WhatsApp, número já abordado e quem tem rascunho pendente.

| Parâmetro | Regra |
|---|---|
| `tipo` | Só `primeiro` (padrão, se não vier). Pelo BOOLE, `followup` dá 403. |
| `n` | Quantos leads. Padrão 20, no máximo 30 (acima disso, devolve 30). |

```bash
curl -s -H "X-Boole-Token: $CRM_TOKEN" "$CRM_URL/api/candidatos?tipo=primeiro&n=5"
```

Resposta 200: lista JSON, vazia se não houver candidato. Cada item traz `id`, `nome`, `categoria`, `bairro`, `cidade`, `uf`, `site`, `nota`, `avaliacoes`, `instagram` e `motivo` (por que está na lista). Para a auditoria e os outros campos, use `GET /api/leads/<id>`.

## POST /api/rascunhos

Cria rascunhos que aparecem em **Prospecção → Aprovar envios** como "Preparado pelo BOOLE". **Nada é enviado.** O dono lê, edita, aprova ou descarta cada um, e no envio continuam valendo limite diário, intervalo, horário e bloqueios.

Corpo: `{"itens": [...]}`, com 1 a 30 itens (ou um item só, direto no corpo):

| Campo | Regra |
|---|---|
| `lead_id` | Obrigatório. O `id` do lead. |
| `texto` | Obrigatório, até 2000 caracteres. Não pode ser idêntico ao de outro rascunho pendente. |
| `tipo` | `"primeiro"` (padrão; lead em Novo) ou `"resposta"` (conversa já aberta). Outro valor: 403. |
| `motivo` | Opcional, até 300 caracteres. Aparece para o dono ao lado do rascunho. |
| `modelo` | Opcional. `id` de um modelo de mensagem do painel. |
| `expira_em` | Opcional. Data e hora ISO-8601 (`2026-12-19T18:00:00-03:00`; sem fuso vale Brasília), no futuro e em até 7 dias. Depois dela o rascunho vence: sai da fila, não pode mais ser aprovado (410 para o dono) e libera a vaga do lead. Use quando o texto oferece horários. |
| `anexo` | **Não aceito**: a chamada dá 400. |
| `origem` | Ignorado. O CRM grava sempre `"boole"`. |

```bash
curl -s -X POST -H "X-Boole-Token: $CRM_TOKEN" -H "Content-Type: application/json" \
  -d '{"itens": [{"lead_id": "a1b2c3d4e5", "tipo": "primeiro", "texto": "Padaria Exemplo, tudo bem? ...", "motivo": "Auditoria: nota 6,5"}]}' \
  "$CRM_URL/api/rascunhos"
```

Resposta 200, com pelo menos um rascunho criado (ou 400, se nenhum foi):

```json
{
  "criados": [{"id": "0123456789ab", "lead_id": "a1b2c3d4e5", "tipo": "primeiro", "origem": "boole", "estado": "pendente", "texto": "...", "motivo": "..."}],
  "erros": [{"lead_id": "f6g7h8", "erro": "Já existe um rascunho pendente para este lead."}]
}
```

- **Confira `erros` mesmo com 200:** cada item é validado sozinho. Motivos comuns: lead fora de Novo, número bloqueado, sem WhatsApp ou já abordado, rascunho pendente para o mesmo lead, texto repetido.
- `anexo`, `tipo` não liberado ou mais de 30 itens recusam a **chamada inteira**, com `{"erro": "..."}`, e nenhum rascunho é criado.
- Antes de criar um `primeiro`, o CRM pode perguntar ao WhatsApp se o número existe (sem mandar mensagem). Use um tempo limite de pelo menos 60 s no n8n.
- Cada lead tem no máximo um rascunho pendente; o painel guarda até 200 pendentes no total.
- `tipo: "resposta"` só para lead com `conversa_com == "boole"` (ou lead da landing ainda sem mensagem, veja abaixo) e com menos de 8 mensagens do agente nesta conversa. Fora disso, o item volta em `erros`.

## Agente qualificador

Um agente por conversa. O CRM guarda quem responde ao lead em `conversa_com` e aplica as regras abaixo do lado dele; o BOOLE não precisa (nem consegue) contorná-las.

| Regra | Como funciona |
|---|---|
| Começo | Quando o dono aprova um rascunho `primeiro` do BOOLE, o lead passa para `conversa_com: "boole"`. Primeiro contato feito pelo painel não passa. **Landing page:** lead com `origem: "landing"` que ainda não recebeu nenhuma mensagem aceita um rascunho `resposta` do BOOLE; quando o dono o aprova, o lead também passa para `"boole"`. Essa primeira mensagem nunca sai pelo envio automático. |
| Volta para o Patrick | Quando ele responde pelo painel (rascunho que não é do BOOLE), quando aparece na conversa mensagem dele que não saiu pelo CRM (escrita no celular), com `qualificacao.fim: true`, com `pediu_parar: true` ou pelo botão na ficha do lead. Depois disso o agente não cria mais `resposta` nem grava `qualificacao` neste lead. Só o dono devolve a conversa ao agente. |
| Por conversa | No máximo 8 mensagens do agente desde que a conversa passou para ele. A 9ª é recusada (ao criar o rascunho e ao enviar). Passe a conversa com `fim: true` antes disso. |
| Por dia | No máximo 20 respostas do agente por dia, separadas do limite de primeiro contato. A 21ª espera o dia seguinte (o rascunho fica pendente). |
| Envio | Rascunho de resposta do BOOLE vai para **Aprovar envios**. Depois de 10 conversas aprovadas à mão, o dono pode ligar o **envio automático** em Configurações: aí as respostas saem sozinhas, uma por vez, no horário de envio, respeitando o intervalo mínimo e esperando 1 minuto depois de o rascunho chegar. Primeiro contato e follow-up nunca saem sozinhos. |
| Desliga sozinho | Se o WhatsApp desconectar ou a Evolution falhar num envio, o automático desliga e avisa o dono. Só ele religa. |

## GET /api/leads/&lt;id&gt;/conversa

As últimas mensagens da conversa com o lead, lidas da Evolution, da mais antiga para a mais nova. `n` é quantas (padrão 40).

**Só a parte do agente.** Pelo token do BOOLE, a conversa vem cortada: começa no envio que abriu a conversa do agente (primeiro contato do BOOLE, primeira resposta à landing ou, se o Patrick passou a conversa pelo botão, a última mensagem enviada antes disso) e, depois que a conversa volta para o Patrick, termina nessa volta. O que vem antes (conversa antiga do Patrick com o número) não é entregue. Lead que nunca esteve com o agente vem com `mensagens: []`. O `n` vale antes do corte. Na tela do painel a conversa continua inteira.

```bash
curl -s -H "X-Boole-Token: $CRM_TOKEN" "$CRM_URL/api/leads/a1b2c3d4e5/conversa?n=20"
```

```json
{
  "lead_id": "a1b2c3d4e5", "nome": "Padaria Exemplo", "status": "respondeu", "vinculada": false,
  "conversa_com": "boole", "mensagens_agente": 2, "max_agente": 8,
  "mensagens": [
    {"id": "3EB0...", "t": 1765950000, "de": "voce", "autor": "boole", "texto": "Padaria Exemplo, tudo bem? ..."},
    {"id": "A1B2...", "t": 1765951000, "de": "lead", "autor": "lead", "texto": "Quanto fica?"}
  ]
}
```

- `autor`: `"lead"`, `"boole"` (saiu de um rascunho do BOOLE sem edição) ou `"patrick"` (escrita ou editada pelo dono, no painel ou no celular). `de` continua como antes (`"voce"` ou `"lead"`).
- Ler a conversa já confere se o dono escreveu no celular: se sim, `conversa_com` vem `"patrick"`.
- `mensagens_agente`: quantas mensagens o agente já mandou nesta conversa (limite em `max_agente`).
- 502 se a Evolution não responder.

## GET /api/respostas?desde=&lt;unix&gt;

Para o n8n consultar a cada 2 minutos. Devolve os leads em conversa com o agente (`conversa_com == "boole"`, não bloqueados) cuja última mensagem real do lead (sem as respostas automáticas do WhatsApp Business) é depois de `desde` e ainda não foi respondida. Mais antigas primeiro.

```bash
curl -s -H "X-Boole-Token: $CRM_TOKEN" "$CRM_URL/api/respostas?desde=1765950000"
```

```json
[{"lead_id": "a1b2c3d4e5", "t": 1765951000, "texto": "Quanto fica?", "classe": "interesse", "mensagens_agente": 1, "rascunho_pendente": false}]
```

- `texto` junta todas as mensagens do lead desde o último envio nosso.
- `classe`: a leitura do CRM (`interesse`, `duvida`, `reuniao`, `ja_tem`, `recusa`, `parar`, `outro`). É só uma dica; quem decide é o agente.
- Guarde o maior `t` recebido e mande como `desde` na próxima consulta. Um lead continua aparecendo enquanto não for respondido, então não crie outro rascunho se `rascunho_pendente` for `true`.
- `desde` inválido: 400. Sem `desde` vale 0.
- As mensagens chegam ao CRM pela leitura da Evolution a cada 30 s (envios do último dia) ou 5 min (mais antigos).

## PATCH: qualificação e pedido de parar

```json
{"qualificacao": {"classe": "quente", "motivo": "quer site até janeiro, orçamento ok", "reuniao_em": "2026-12-21T10:00:00-03:00", "retorno_em": null, "fim": true, "t": 1765960000}}
```

| Campo | Regra |
|---|---|
| `classe` | Obrigatório: `quente`, `morno` ou `frio`. |
| `motivo` | Opcional, até 300 caracteres. |
| `reuniao_em` | `null` ou data e hora ISO-8601 (sem fuso vale Brasília). Leva o lead para **Reunião marcada** (se estiver em Novo, Contatado ou Respondeu) e registra no histórico. |
| `retorno_em` | `null` ou ISO-8601. Vira o **retorno** do painel (o dia aparece em "O que fazer agora"). |
| `fim` | `true` ou `false` (padrão). `true` devolve a conversa ao Patrick. Se houver um rascunho `resposta` do BOOLE pendente para o lead (a mensagem de despedida, criada **antes** do PATCH), ele continua valendo, para aprovação à mão ou envio automático, e a conversa só volta ao Patrick quando ele sai, é descartado ou vence. Nesse meio-tempo o lead some de `/api/respostas` e um novo rascunho `resposta` é recusado. Ordem: `POST /api/rascunhos` com a última mensagem e depois `PATCH` com `fim: true`. |
| `t` | Opcional. Timestamp Unix em segundos; padrão é agora. |

Outros campos dentro de `qualificacao` dão 400. Num lead com a conversa já com o Patrick, dá 409.

```json
{"pediu_parar": true}
```

O lead pediu para não receber mais mensagens. O CRM bloqueia o número (o lead vai para Descartado, com o motivo em `obs`), descarta os rascunhos pendentes dele e devolve a conversa ao Patrick. Vale em qualquer conversa. Pode vir junto com `qualificacao` (classe `frio`). `pediu_parar` que não seja `true` ou `false` dá 400.

Resposta 200 nos dois casos: o lead completo.

## Teste rápido de dentro da rede do BOOLE

```bash
# token certo: 200
docker run --rm --network <rede-do-boole> curlimages/curl -s -o /dev/null -w '%{http_code}\n' \
  -H "X-Boole-Token: $CRM_TOKEN" http://172.30.0.1:8090/api/leads
# sem token: 401
docker run --rm --network <rede-do-boole> curlimages/curl -s -o /dev/null -w '%{http_code}\n' \
  http://172.30.0.1:8090/api/leads
# rota fora da lista: 403
docker run --rm --network <rede-do-boole> curlimages/curl -s -o /dev/null -w '%{http_code}\n' \
  -H "X-Boole-Token: $CRM_TOKEN" http://172.30.0.1:8090/api/config
```

Se o container não alcançar `172.30.0.1:8090`, confira no notebook se o CRM já está escutando (`ss -ltn | grep 172.30.0.1:8090`) e se o firewall do host (ufw, por exemplo) aceita a porta 8090 vinda de `172.30.0.0/24`. Neste notebook o ufw está ativo e não bloqueou (testado em 2026-12-16). Se um dia bloquear, libere só essa origem e esse destino:

```bash
sudo ufw allow in from 172.30.0.0/24 to 172.30.0.1 port 8090 proto tcp comment 'BOOLE -> CRM'
```
