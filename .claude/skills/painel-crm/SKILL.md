---
name: painel-crm
description: Opera o CRM de prospecção local (painel/) deste kit pela API em localhost:8090. Use sempre que o usuário falar de leads, CRM, funil, prospecção, "quem eu devo chamar hoje", mensagem de WhatsApp para um lead, mudar status (novo, contatado, respondeu, reunião, fechado, descartado), anotar contato, relatório do funil ou rodar uma busca de negócios por nicho e cidade. Use também quando ele pedir "monte a lista de hoje", "prepare as mensagens", "automatize a prospecção" ou "deixe os rascunhos prontos", mesmo sem citar o painel.
---

# Painel CRM (prospecção local)

O painel é um servidor Python (só biblioteca padrão) que guarda os leads, o funil e o histórico de contato, e dispara buscas no motor do Google Maps (Docker, porta 8080). Você opera tudo pela API HTTP. A interface web (`painel/index.html`) mostra os mesmos dados ao usuário.

## Regra de ouro: você prepara, o usuário aprova

Você pode automatizar tudo até a porta: escolher leads, escrever as mensagens e deixá-las prontas como **rascunhos**. O envio é sempre do usuário, um por um, na tela **Aprovar envios** (`http://localhost:8090/#/aprovar`). Portanto:

- **Nunca envie.** Não chame `POST /api/whatsapp/enviar` nem `POST /api/rascunhos/{id}/enviar`. O servidor recusa pedidos que não venham da página do painel (HTTP 403), e você não deve tentar contornar isso (por exemplo, forjando os cabeçalhos `Sec-Fetch-Site` ou `Origin`). Não há envio em lote. O único envio automático é o das respostas do agente do BOOLE (ver abaixo), que não passa por você.
- Diga que **preparou** os rascunhos e indique a tela Aprovar envios. Nunca diga que enviou.
- Com a Evolution, o painel registra o contato sozinho quando o usuário aprova. Sem ela (envio manual por `wa.me`), só registre um evento `whatsapp` depois que o usuário confirmar que enviou.
- Nunca marque `fechado` sem confirmação explícita dele.
- **Conversas do agente do BOOLE:** lead com `conversa_com: "boole"` está sendo atendido pelo agente qualificador do BOOLE, que fala como o usuário. Não crie rascunho de resposta para ele (o servidor recusa). Se o usuário quiser responder ele mesmo, ele assume a conversa pelo botão **Assumir a conversa** na ficha do lead (ou `PATCH /api/leads/{id}` com `{"conversa_com": "patrick"}`, só com o pedido dele). Nunca devolva a conversa ao agente nem ligue o envio automático (`PUT /api/agente`, que só funciona pela tela) por conta própria. `GET /api/agente` mostra se o automático está ligado e quantas respostas o agente mandou hoje.
- Quem pedir para não receber mais mensagens tem o número bloqueado: `POST /api/bloqueados` com `{"lead_id": "...", "motivo": "..."}`. Isso já marca o lead como `descartado`. Nunca desbloqueie sem pedido explícito.

## Antes de começar

```bash
curl -s http://localhost:8090/api/status      # {"motor": true, "fila": 0}
```

- Sem resposta: inicie o painel em segundo plano (`run_in_background: true`):
  `python3 painel/server.py --sem-navegador`
- `"motor": false`: o Docker está parado. Rode `docker compose up -d` e confira de novo.
- A porta vem de `PAINEL_PORT` (padrão 8090). O servidor escuta só em localhost e não tem autenticação. Nunca exponha na internet.

## API

Base: `http://localhost:8090`. Corpo sempre JSON (`-H 'Content-Type: application/json'`).

| Método e rota | Para quê |
|---|---|
| `GET /api/status` | Motor no ar e tamanho da fila |
| `GET /api/inicio` | Resumo: total, com WhatsApp, sem site, contagem por status, contatos e novos na semana, top cidades e categorias, últimos eventos |
| `GET /api/leads` | Todos os leads (sem o histórico, só `n_hist`) |
| `GET /api/leads/{id}` | Um lead completo, com `historico` |
| `GET /api/leads/{id}/conversa?n=40` | Últimas mensagens da conversa no WhatsApp conectado (`de`: `voce` ou `lead`, `t`, `texto`), da mais antiga para a mais nova. Inclui o que o usuário mandou pelo celular |
| `GET /api/conversas/sem-numero` | Conversas em que o WhatsApp não informou o telefone e que não estão ligadas a nenhum lead, com `jid` e `previa` |
| `POST /api/leads/{id}/conversa` | `{"chat_lid": "...@lid"}` liga essa conversa ao lead (`""` desliga). Só com confirmação do usuário |
| `POST /api/leads` | `{"nome", "whatsapp", "categoria"?, "cidade"?, "uf"?, "bairro"?, "obs"?}` cadastra um lead à mão |
| `PATCH /api/leads/{id}` | `{"status": "...", "obs": "..."}` (qualquer um dos dois). `{"retorno": "AAAA-MM-DD", "retorno_nota": "..."}` marca o dia de retomar a conversa (`""` desmarca). `{"proposta": {"valor": "1.200,00", "descricao": "..."}}` registra a proposta enviada e leva o lead para `proposta` (`null` remove). Só com o valor que o usuário informar |
| `POST /api/leads/{id}/evento` | `{"tipo": "whatsapp\|ligacao\|email\|nota", "txt": "..."}` |
| `POST /api/leads/lote` | `{"ids": [...], "status": "..."}` muda o status de vários |
| `GET /api/config` | Modelos de mensagem (`templates`), `padrao`, `auto_contatado` |
| `PUT /api/config` | Substitui os modelos (envie a lista completa) |
| `GET /api/municipios` | Municípios aceitos: `n` (nome), `uf`, `ddd`, `cap` |
| `POST /api/buscas` | Cria busca (veja abaixo) |
| `GET /api/buscas` e `GET /api/buscas/{id}` | Estado das buscas |
| `POST /api/buscas/{id}/cancelar`, `/repetir` ou `/recuperar` | Cancela, refaz, ou (busca com `recuperavel: true`) traz do motor o que já foi coletado antes do erro, sem ir de novo ao Google |
| `DELETE /api/buscas/{id}` | Apaga a busca. Mantém leads já trabalhados, a menos que use `?leads=apagar` |
| `GET /api/candidatos?tipo=primeiro\|followup&n=20` | Leads prontos para um rascunho, na ordem de prioridade, com `motivo`. Filtros opcionais: `cidade`, `sem_site=1`, `com_site=1` (quem já tem site: ofereça automação ou melhoria, não um site novo). Follow-up traz `primeira_mensagem` e `dias` |
| `POST /api/rascunhos` | `{"itens": [{"lead_id", "texto", "tipo": "primeiro\|followup\|resposta", "modelo"?, "motivo"?}]}` cria rascunhos. Devolve `criados` e `erros` por item |
| `POST /api/rascunhos/gerar` | `{"tipo", "n", "cidade"?, "sem_site"?, "com_site"?}` cria rascunhos a partir dos modelos, alternando entre eles; cada lead só recebe modelo cujo `para` (`""`, `sem_site`, `com_site`) serve para ele |
| `GET /api/rascunhos` | Rascunhos pendentes (`?estado=todos` para todos). `invalido` traz o motivo se o lead mudou |
| `PATCH /api/rascunhos/{id}` | `{"texto": "..."}` corrige um rascunho pendente |
| `POST /api/rascunhos/{id}/anexo` | `{"nome": "Proposta.pdf", "base64": "..."}` anexa um arquivo (PDF, JPG ou PNG, até 10 MB) a um rascunho de **resposta**; troca o anterior. `DELETE` na mesma rota tira. Também dá para mandar `anexo: {"nome", "base64"}` no item de `POST /api/rascunhos` |
| `GET /api/anexos/{id}` | Abre o arquivo anexado (para conferir) |
| `POST /api/rascunhos/{id}/descartar` | Descarta o rascunho (não mexe no lead) |
| `POST /api/whatsapp/conferir` `{"n"?}` e `GET /api/whatsapp/conferir` | Pergunta ao WhatsApp, pela Evolution e sem mandar mensagem, se o número de até 50 leads (Novo ou Contatado) tem WhatsApp. Número sem WhatsApp fica fora dos candidatos e não recebe rascunho; telefone fixo com WhatsApp Business ganha o campo `whatsapp`. Rascunho novo já confere antes, quando a Evolution está conectada |
| `POST /api/leads/{id}/site` | Abre o site do lead e guarda em `site_check`: `abre`, `whatsapp`, `https`, `celular`, `modelo` (texto de exemplo do tema que sobrou) e `problemas` (frases prontas). Entra na pontuação. Use os `problemas` na mensagem para quem já tem site |
| `POST /api/sites/avaliar` `{"n"?}` e `GET /api/sites/avaliar` | Avalia em segundo plano, um por vez, até 30 sites ainda sem avaliação; o GET mostra o andamento e quantos faltam |
| `GET /api/followup` | Quem já pode receber o follow-up (com prazo), quantos ainda esperam os 3 dias e `perdidos_semana` (perderam os 14 dias sem follow-up) |
| `GET /api/mensagens` | Envios pela Evolution com entrega, leitura, respostas e `optout` |
| `GET /api/desempenho?dias=30` | Taxa de resposta por tipo, modelo, categoria e cidade |
| `GET /api/envio` | Limite do dia, enviados hoje, restante, espera, `horario` (`inicio`, `fim`, `dias` 0 = segunda) e `fora_horario` (texto se agora está fora do horário de envio; `null` dentro) |
| `PUT /api/horario` | `{"inicio", "fim", "dias", "feriados"?}` muda o horário de envio; `feriados` são os locais ("DD/MM" ou "DD/MM/AAAA"), os nacionais já contam. Só com pedido do usuário |
| `POST /api/bloqueados` | `{"lead_id", "motivo"}` bloqueia o número de quem pediu para parar |
| `GET /api/resumo` | Resumo do dia: enviados, respostas, para tratar, rascunhos, follow-ups prontos, leads disponíveis, `retornos` (conversas combinadas para hoje ou atrasadas), `propostas` (`n`, `total` em centavos e `paradas`: sem resposta há 3+ dias) e `afazer` (lista do que fazer agora) |
| `GET /api/respostas` | Respostas a tratar com `classe` sugerida (`parar`, `recusa`, `reuniao`, `ja_tem`, `interesse`, `duvida`, `outro`), lida de todas as mensagens do lead desde o nosso último contato, `acao` e `dica` |
| `POST /api/leads/{id}/tratada` | `{"nota"?}` "Já tratei": tira a última resposta da lista sem mudar o funil (volta se o lead mandar outra). Só com aprovação do usuário |
| `GET /api/agendas`, `POST /api/agendas` | Buscas que se repetem: mesmo corpo de `POST /api/buscas` mais `dias` (0 = segunda … 6 = domingo) e `hora` (`HH:MM`) |
| `PATCH /api/agendas/{id}`, `DELETE /api/agendas/{id}` | `{"ativo": false}` pausa; DELETE apaga a agenda (as buscas já feitas ficam) |

Status válidos do funil: `novo`, `contatado`, `respondeu`, `reuniao`, `proposta`, `fechado`, `descartado`.

### Campos de um lead

`id` (place_id do Google), `nome`, `categoria`, `telefone`, `tel_digitos`, `tel_tipo` (`celular`, `fixo`, `0800` ou vazio), `whatsapp` (dígitos com 55, vazio se não houver), `whatsapp_origem` (`telefone` ou `site`), `email`, `site`, `instagram`, `facebook`, `linkedin`, `endereco`, `bairro`, `cidade`, `uf`, `cep`, `nota`, `avaliacoes`, `maps`, `fechado` (o negócio fechou as portas), `status`, `obs`, `buscas`, `criado_em`, `atualizado_em`, `ultimo_contato` (timestamps em segundos), `nicho`.

## Fluxos

### 1. Prospectar (nova busca)

```bash
curl -s -X POST localhost:8090/api/buscas -H 'Content-Type: application/json' -d '{
  "nichos": "clínica odontológica, dentista",
  "cidade": "Curitiba", "uf": "PR",
  "tamanho": "padrao", "redes": true
}'
```

- `nichos`: até 10, separados por vírgula, ponto e vírgula ou quebra de linha.
- `cidade` e `uf` obrigatórios. Confira o nome em `/api/municipios`. `bairro` é opcional.
- `tamanho`: `rapida` (depth 1), `padrao` (depth 5), `completa` (depth 10) ou `cidade` (grade 3x3, cobre a cidade toda e demora mais).
- As buscas rodam **uma por vez** na fila, de propósito. Não crie várias em paralelo para "acelerar": aumenta o risco de o Google bloquear o IP.
- Antes de uma busca grande (`completa`, `cidade`, muitos nichos), avise uma vez que pode demorar e que uso pesado sem proxy pode limitar o IP temporariamente. Depois prossiga.
- Acompanhe com `GET /api/buscas/{id}` em **segundo plano** (`run_in_background: true`), sem `sleep` em primeiro plano. Estados: `na_fila`, `rodando`, `concluida`, `erro`, `cancelada`. Em `erro`, o campo `etapa` traz o motivo (por exemplo, Docker fora do ar).
- Ao concluir, o resumo traz `total`, `novos`, `com_whatsapp`, `com_email` e `sem_site`. Reporte esses números.

### 2. Montar a lista de hoje ("monte a lista de hoje", "prepare as mensagens")

1. Confira o dia: `GET /api/envio` (se `fora_horario` vier preenchido, diga que primeiro contato e follow-up ficam para o próximo dia útil; o painel pede confirmação extra para enviar fora do horário, e responder conversas continua livre) (quantos ainda cabem hoje) e `GET /api/rascunhos` (o que já está esperando aprovação). Não prepare mais do que cabe no dia somado ao que já está pendente. Na primeira semana de um número novo, prefira 10 a 15 por dia.
2. **Follow-up primeiro:** `GET /api/candidatos?tipo=followup`. São leads que receberam a primeira mensagem há 3 a 14 dias e não responderam; cada um recebe no máximo um follow-up. Cada candidato traz o prazo (`vence_dia`, `uteis` = dias úteis restantes, `urgente` quando faltam até 3). Os urgentes vêm antes de qualquer primeiro contato; os rascunhos de follow-up trazem `prazo` e os urgentes já aparecem no começo de Aprovar envios.
3. **Primeiro contato:** `GET /api/candidatos?tipo=primeiro&n=...`. A ordem já é a da pontuação (0 a 100): sem site próprio, WhatsApp, nota, avaliações e a taxa de resposta real do nicho (suavizada). `GET /api/leads` traz `score` e `score_motivos` de cada lead; a tela de Leads mostra a coluna Pontos e o filtro Prioridade 70+.
4. Escreva os textos (passo 3) e crie os rascunhos com `POST /api/rascunhos`, todos numa chamada só (`itens`), com `motivo` curto (por que esse lead).
5. Se o usuário quiser só os modelos, sem texto sob medida, use `POST /api/rascunhos/gerar` (`tipo`, `n`).
6. Responda com um resumo curto: quantos rascunhos, de que tipo, os 3 a 5 primeiros com o motivo, e o link `http://localhost:8090/#/aprovar`. Não cole telefones.

### 3. Escrever a mensagem

- Parta dos modelos (`GET /api/config`): os de follow-up têm `followup: true`.
- Preencha com dados reais do lead (nome, bairro, cidade, categoria em minúsculas, nota, falta de site). Nada de elogio inventado, nem fatos que não estão no lead.
- Curta, natural, sem link na primeira mensagem, com saída fácil ("se não fizer sentido, é só avisar que não mando mais").
- **Varie:** não use o mesmo texto para todos. O servidor recusa texto idêntico a outro rascunho pendente.
- Follow-up: uma linha retomando a primeira mensagem (`primeira_mensagem` do candidato), sem cobrar resposta.
- Sem Evolution configurada, entregue o texto e o link `https://wa.me/<whatsapp>?text=<texto com URL encoding>` e pare aí.

### 3b. Responder uma conversa ("veja a conversa com X e monte a resposta")

1. Ache o lead (`GET /api/leads`, pelo nome) ou, se for novo, cadastre com `POST /api/leads` (só com o que o usuário informar). Se `conversa_com` for `"boole"`, pare e avise que o agente do BOOLE está nessa conversa; pergunte se o usuário quer assumir.
2. Leia a conversa: `GET /api/leads/{id}/conversa`. Se vier vazia, o WhatsApp pode ter guardado a conversa sem o telefone: procure em `GET /api/conversas/sem-numero` pela prévia, mostre ao usuário a que parece ser (data e um trecho curto) e só vincule (`POST /api/leads/{id}/conversa`) depois que ele confirmar. Na dúvida, peça para ele escolher na ficha do lead (**Ver conversa → Escolher a conversa**). Nunca invente o que foi dito.
3. Escreva a resposta à última mensagem dele: curta, no tom da conversa, respondendo o que foi perguntado. Não invente preço, prazo ou portfólio: se precisar de um dado que não está na conversa nem no lead, pergunte ao usuário antes.
4. Crie o rascunho com `tipo: "resposta"` (aceito para leads em Novo, Contatado, Respondeu, Reunião, Proposta enviada ou Fechado, que são os clientes) e um `motivo` curto, por exemplo "Perguntou o preço". Se for mandar um arquivo (proposta, orçamento, foto que o usuário pediu), anexe com `anexo` ou `POST /api/rascunhos/{id}/anexo`, só com arquivo que o usuário indicou ou que você gerou a pedido dele; o texto vira a legenda. Arquivo só vai em resposta: primeiro contato e follow-up são só texto.
5. Se o lead combinou um retorno ("vejo durante a semana", "me chama na segunda"), sugira marcar a data com `PATCH /api/leads/{id}` (`retorno`, `retorno_nota`) e marque quando o usuário concordar. No dia, o lead aparece em `retornos` do resumo; prepare um rascunho de resposta retomando a conversa.
6. Diga ao usuário que a resposta está em Aprovar envios, no filtro **Resposta**, com a conversa visível acima do texto. Enviar a resposta não muda o status do funil; isso continua sendo decisão do usuário.

### 4. Começo do dia ("como está hoje?", "o que eu faço agora?")

1. `GET /api/resumo` e responda em poucas linhas: enviados e quanto ainda cabe, respostas, e a lista `afazer` na ordem.
2. Se houver respostas, `GET /api/respostas` (só traz quem falou depois do nosso último contato, sem as respostas automáticas do WhatsApp Business, e inclui clientes e reuniões quando a conversa segue por rascunho de resposta). Para cada uma, mostre o nome, um trecho curto da resposta e a sugestão (`dica`). Itens com `conversa_com: "boole"` estão com o agente: só informe, sem preparar resposta. **Não mude status nem bloqueie sem o usuário aprovar**, exceto quando ele já pediu isso explicitamente. Pedido de parar (`classe: parar`) é prioridade: sugira bloquear hoje.
3. Resposta automática (saudação que chega segundos depois do envio ou com frases como "agradece seu contato", "como podemos ajudar") fica no histórico como "Resposta automática", não muda o funil, não conta no Desempenho e não impede o follow-up. A classificação é por regras de texto e pode errar. Leia a resposta antes de repetir a sugestão; se discordar, diga o que você entendeu.
4. Se o usuário quiser, ofereça montar a lista de hoje (fluxo 2).

### 5. Buscas agendadas ("busque barbearias em Joinville toda segunda")

- Crie com `POST /api/agendas`: `{"nichos": "barbearia", "cidade": "Joinville", "uf": "SC", "tamanho": "padrao", "dias": [0], "hora": "08:00"}`. Confira a cidade em `/api/municipios` antes.
- A busca entra na mesma fila sequencial no dia e hora marcados, uma vez por dia. Se o computador estiver desligado na hora, roda quando o painel subir no mesmo dia.
- Prefira `rapida` ou `padrao`. Para agendar `completa` ou `cidade`, avise uma vez sobre o risco de limitação do IP. Não crie várias agendas na mesma hora.
- Limite de 10 agendas. Para variar nichos e cidades, uma agenda por combinação.

### 6. Registrar o que aconteceu

```bash
# só sem a Evolution: depois que o usuário disser que enviou pelo wa.me
curl -s -X POST localhost:8090/api/leads/$ID/evento -H 'Content-Type: application/json' \
  -d '{"tipo":"whatsapp","txt":"Modelo: sem_site"}'
# resposta do lead
curl -s -X PATCH localhost:8090/api/leads/$ID -H 'Content-Type: application/json' \
  -d '{"status":"respondeu","obs":"Pediu orçamento de landing page"}'
```

Em `obs`, o texto novo **substitui** o anterior (limite de 2000 caracteres). Leia o lead antes e acrescente em vez de apagar. Para anotações avulsas, prefira `evento` com `tipo: "nota"`, que só acumula no histórico.

### 6b. Clientes e pagamentos ("fulano pagou", "quanto tenho a receber", "ela quer parcelar")

| Método e rota | Para quê |
|---|---|
| `GET /api/clientes` | Clientes com projetos e parcelas (`situacao`: `paga`, `atrasada`, `hoje`, `a_vencer`) e `totais` (`recebido`, `recebido_mes`, `a_receber`, `atrasado`). Valores em **centavos** |
| `POST /api/leads/{id}/projetos` | `{"descricao", "valor": "700,00", "parcelas": 1, "primeiro_vencimento": "AAAA-MM-DD", "entregue_em"?, "obs"?}` |
| `POST /api/projetos/{id}/parcelas/{n}/pagar` | `{"pago_em"?: "AAAA-MM-DD"}` (padrão: hoje). `/desfazer` volta para em aberto |
| `POST /api/projetos/{id}/reparcelar` | `{"parcelas", "primeiro_vencimento"}`: divide só o que está em aberto, mês a mês |
| `POST /api/projetos/{id}/lembrete` | Cria um rascunho (tipo resposta) sobre a parcela em aberto mais antiga |
| `PATCH /api/projetos/{id}`, `DELETE /api/projetos/{id}` | Edita `descricao`, `obs`, `entregue_em`; apaga o projeto |

- **Só registre pagamento quando o usuário disser que recebeu** (valor e, se possível, a data). Nunca deduza pagamento de uma mensagem do cliente ("já fiz o Pix" não é confirmação: pergunte se caiu).
- Projeto novo e reparcelamento só com os números que o usuário der. Criar projeto não muda o funil: `fechado` continua exigindo confirmação.
- Lembrete é rascunho: o texto padrão é neutro; ajuste ao jeito do usuário falar com aquele cliente (apelido, sem formalidade) com `PATCH /api/rascunhos/{id}` e indique Aprovar envios → Resposta.
- Ao falar de valores, converta centavos para reais (70000 = R$ 700,00).

### 7. Relatório do funil

Use `GET /api/inicio`. Apresente em poucas linhas: total de leads, contagem por status, contatos e novos da semana, e os leads em `respondeu` ou `reuniao` que estão parados (compare `ultimo_contato` com a data de hoje). Sugira o próximo passo concreto para cada um.

## Limites e cuidados

- **Ritmo de contato:** proponha lotes pequenos por dia (sugestão: 20 a 30 mensagens) com variação no texto. Mensagens iguais em massa levam a bloqueio do número de WhatsApp.
- **Dados pessoais:** telefones e emails raspados são dados pessoais (LGPD). Resuma no chat, não cole listas grandes. Os arquivos em `painel/dados/` ficam fora do git e devem continuar assim.
- **Descadastro:** inclua nos modelos uma saída fácil ("se não fizer sentido, é só avisar que não incomodo mais") e respeite pedidos de parada na hora.
- **Escopo:** o painel coleta listagens públicas de negócios. Não use para vigiar pessoas físicas nem para spam.
- **Nada de inventar:** se um campo estiver vazio (sem email, sem site), diga que está vazio. Não deduza.
