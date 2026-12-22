# Guia técnico do JUPITER

Detalhes de operação para quem instala e mantém o painel: serviço no Linux, backup, WhatsApp pela Evolution API, rotas da API, problemas conhecidos, testes e a trava de privacidade do git. Para o uso do dia a dia, veja o [Manual](MANUAL.md); para a visão geral, o [README](../README.md).

## Instalação e serviço

### Painel sempre ligado (Linux)

No Linux com systemd, instale o painel uma vez como serviço do usuário. Ele passa a subir junto com a sua sessão e volta sozinho se cair, o que mantém a aba Mensagens acompanhando as respostas:

```bash
scripts/painel-servico.sh instalar     # cria, habilita e inicia
scripts/painel-servico.sh status       # está rodando?
scripts/painel-servico.sh logs         # últimas linhas do log
scripts/painel-servico.sh reiniciar    # depois de atualizar o código
scripts/painel-servico.sh remover      # volta a rodar só à mão
```

Com o serviço instalado, não rode `python3 painel/server.py` em outro terminal: os dois disputariam a porta 8090. O motor e a Evolution são containers com `restart: unless-stopped` e voltam sozinhos quando o Docker sobe.

Se você mudar a pasta do projeto de lugar ou de nome, rode `scripts/painel-servico.sh instalar` de novo, a partir da pasta nova. O serviço guarda o caminho antigo e fica reiniciando sem conseguir subir.

### Backup automático

Enquanto o painel está ligado, ele faz uma cópia compactada de `painel/dados/` por dia (`dados-AAAA-MM-DD.zip`) em `painel/backups/` e guarda os últimos 30 dias. A primeira cópia do dia sai ao iniciar o painel, e depois ele confere de hora em hora. A pasta fica fora do git.

Em **Configurações → Backup automático** dá para ver a data do último backup e fazer um na hora. Se uma cópia falhar, o aviso aparece ali.

A pasta padrão fica no mesmo disco dos dados: protege contra arquivo apagado ou corrompido, não contra perda do HD. Para isso, aponte `PAINEL_BACKUP_DIR` no `.env` para outro disco ou para uma pasta sincronizada e reinicie o painel.

Para restaurar, pare o painel, troque o conteúdo de `painel/dados/` pelo do zip escolhido e suba de novo:

```bash
systemctl --user stop jupiter-painel
mv painel/dados painel/dados-antes-da-restauracao
mkdir painel/dados && unzip painel/backups/dados-2026-12-04.zip -d painel/dados
systemctl --user start jupiter-painel
```

## Fluxo de prospecção

1. Inicie o motor e o painel.
2. No painel, crie uma busca por nicho e cidade. Marque **Só me interessa quem não tem site** para deixar de fora quem já tem site próprio. Link de Instagram, Facebook, Linktree ou WhatsApp no lugar do site conta como sem site.
3. Revise os leads e seus dados no CRM. Para indicações ou para testar o envio, cadastre um lead à mão em **Leads → Novo lead** (nome e WhatsApp com DDD). Para testar, use um celular diferente do conectado na Evolution. Para corrigir nome, WhatsApp, cidade e outros dados, use **Editar dados** na ficha do lead; o que você corrigir não é sobrescrito quando uma busca nova trouxer a mesma empresa.
4. Abra **Fila** para montar uma lista diária. A fila prioriza leads novos com WhatsApp e permite ajustar quantidade, cidade, modelo de mensagem, limite diário e intervalo entre envios.
5. Na fila, revise e edite a mensagem e confirme o envio. Cada mensagem sai individualmente pela Evolution API, só depois da sua confirmação.
6. Use **Pular** ou **Descartar** quando necessário.
7. Acompanhe entrega, leitura e respostas na aba **Mensagens** do painel.

A fila não envia mensagens automaticamente nem em lote.

## WhatsApp pela Evolution API

O envio usa a [Evolution API](https://github.com/EvolutionAPI/evolution-api) `v2.3.8`, uma integração **não oficial** com o WhatsApp que roda localmente no perfil opcional `whatsapp` do `docker-compose.yml`, junto com um Postgres próprio.

### Configuração

1. No `.env`, defina `EVOLUTION_API_KEY` (chave forte) e `EVOLUTION_DB_PASSWORD` (só letras e números). `EVOLUTION_INSTANCE` é o nome da instância (padrão `aragon`).
2. Suba o serviço: `docker-compose --profile whatsapp up -d` (ou `docker compose --profile whatsapp up -d`, se a sua versão do Docker aceitar).
3. Abra a fila e clique em **Conectar WhatsApp (QR)**. Leia o QR com o celular. Quando aparecer "WhatsApp conectado", a fila está pronta.

O QR e a sessão dão acesso à sua conta: não os compartilhe e não exponha a porta 8081 fora do computador. A API não oficial pode desconectar ou levar a restrições na conta do WhatsApp.

### Como o envio funciona

- **Individual e confirmado:** cada mensagem é revisada e confirmada por você. O painel aceita um envio por vez, em qualquer aba.
- **Limite diário e intervalo no servidor:** o padrão é 30 envios por dia e 30 s entre envios, ajustáveis na fila até o teto de 50 por dia e o piso de 15 s. A contagem zera à meia-noite (horário do computador) e vale para qualquer aba ou navegador.
- **Registro só com sucesso:** o contato entra no histórico do lead apenas quando a Evolution confirma o envio.
- **Envio incerto:** se a Evolution não responder a tempo, a mensagem pode ter saído. O envio conta no limite, aparece como "incerta" na aba **Mensagens** e o lead fica bloqueado até você conferir no WhatsApp e marcar **Saiu** ou **Não saiu**.

### Aprovar envios (automação com agente)

Um agente (o Claude Code, por exemplo, com a skill `painel-crm`) pode fazer a rotina inteira: escolher os leads com melhor chance, escrever mensagens personalizadas e deixá-las como **rascunhos**. Peça algo como "monte a lista de hoje". Sem agente, o botão **Gerar rascunhos** faz o mesmo a partir dos seus modelos, alternando entre eles.

O envio continua sendo seu: na tela **Prospecção → Aprovar envios**, cada rascunho aparece com o lead, o motivo da escolha e o texto editável. **Aprovar e enviar** manda aquela mensagem, com as mesmas travas da fila (limite diário, intervalo, um envio por vez). Rascunho de **resposta** (quem escreveu para você) não entra no limite diário nem no intervalo: só primeiro contato e follow-up contam. As respostas enviadas aparecem à parte, em `respostas_enviadas_hoje` de `GET /api/envio`. A mesma empresa às vezes aparece duas vezes no Google (filial, cadastro repetido) com o mesmo WhatsApp: depois que um dos cadastros é abordado, o outro não recebe primeiro contato nem um segundo follow-up, e a conversa segue pelo primeiro. **Pular** deixa para depois e **Descartar rascunho** apaga o texto sem mexer no lead.

**Arquivo junto (PDF, JPG ou PNG, até 10 MB):** só em rascunho de **resposta**, numa conversa que o lead já começou. Arquivo no primeiro contato tem cara de spam e pesa contra o número, por isso o servidor recusa. No rascunho, **Anexar arquivo** escolhe o arquivo; o nome aparece com link para abrir e conferir antes de aprovar, e **Trocar** ou **Remover** mudam de ideia. Ao aprovar, sai uma mensagem só: o arquivo com o texto de legenda (rota `sendMedia` da Evolution). O tipo é conferido pelos primeiros bytes do arquivo, não pelo nome. Os arquivos ficam em `painel/dados/anexos/` (fora do git e do backup diário, que só guarda os JSON); o enviado continua lá para abrir pelo histórico e pela aba Mensagens, e o de rascunho descartado é apagado.

O servidor só aceita envio vindo da página do painel: o navegador marca isso sozinho, e scripts, agentes ou outros sites não. Assim a automação vai até a porta, mas nenhuma mensagem sai sem o clique de uma pessoa.

Rotas: `GET /api/candidatos?tipo=primeiro|followup&n=20`, `GET /api/leads/{id}/conversa`, `GET /api/clientes`, `POST /api/leads/{id}/projetos`, `POST /api/projetos/{id}/parcelas/{n}/pagar|desfazer`, `POST /api/projetos/{id}/reparcelar|lembrete`, `POST /api/rascunhos` (`itens`, com `tipo` `primeiro`, `followup` ou `resposta` e, só em resposta, `anexo`: `{"nome", "base64"}`), `POST /api/rascunhos/{id}/anexo` (`nome`, `base64`) e `DELETE /api/rascunhos/{id}/anexo`, `GET /api/anexos/{id}` (abre o arquivo), `POST /api/rascunhos/gerar`, `GET /api/rascunhos`, `PATCH /api/rascunhos/{id}`, `POST /api/rascunhos/{id}/descartar`. Rascunhos ficam em `painel/dados/rascunhos.json`.

### Rotina do dia, respostas e buscas agendadas

- **Hoje** (no Início): enviados e quanto ainda cabe, respostas, rascunhos, follow-ups prontos e a lista **O que fazer agora** (bloquear quem pediu para parar, conferir envios incertos, responder interessados, aprovar rascunhos, preparar a lista ou buscar mais leads). Rota: `GET /api/resumo`.
- **Respostas para tratar** (no topo do Início e na aba Mensagens): cada resposta ganha uma classificação sugerida a partir do texto (Quer conversar, Interessado, Pergunta, Já tem fornecedor, Sem interesse, Pediu para parar) e um próximo passo. A classificação lê todas as mensagens que a pessoa mandou desde o seu último contato, não só a última. É só sugestão: nada muda até você clicar em **Marcar Reunião**, **Descartar** ou **Responder no WhatsApp**. Quando não há nada a fazer ("obrigado", figurinha, despedida), **Marcar como lida** tira a resposta da lista sem mudar o funil; se a pessoa escrever de novo, ela volta. **Marcar todas como lidas** faz o mesmo de uma vez, menos os pedidos para parar, que aparecem em vermelho com **Bloquear número**. Rotas: `GET /api/respostas`, `POST /api/leads/{id}/tratada` (`nota` opcional).
- **Proposta enviada** (etapa do funil, entre Reunião e Fechou negócio): na ficha do lead, registre o valor e o que foi proposto. O lead vai para essa etapa, o cartão Hoje mostra o total em propostas abertas e, se ele não responder em 3 dias, aparece em "O que fazer agora" para você pedir retorno (a não ser que tenha um retorno marcado). Rota: `PATCH /api/leads/{id}` com `proposta` (`valor`, `descricao`, `enviada_em` opcional; `null` remove) e `propostas` em `GET /api/resumo`.
- **Retomar a conversa em** (ficha do lead): quando o lead combina um retorno ("vejo durante a semana"), marque a data e uma nota. No dia, ele aparece no Início em "O que fazer agora"; sai sozinho quando você envia uma resposta a ele pelo painel. Rotas: `PATCH /api/leads/{id}` (`retorno`, `retorno_nota`; `""` desmarca) e `retornos` em `GET /api/resumo`.
- **Horário de envio** (Configurações): fora dos dias e horas escolhidos, primeiro contato e follow-up mostram um aviso e pedem um segundo clique (**Enviar mesmo assim**). Padrão: segunda a sexta, das 9h às 18h. Feriados nacionais (fixos e os móveis da Páscoa: Carnaval, Sexta-feira Santa e Corpus Christi) contam como fora do horário e não entram nos dias úteis do prazo do follow-up; os municipais e estaduais você cadastra no mesmo cartão. Responder conversas fica livre a qualquer hora. Rotas: `GET /api/envio` (`fora_horario`, `horario`, `proximos_feriados`), `PUT /api/horario` (`inicio`, `fim`, `dias` com 0 = segunda … 6 = domingo, `feriados` opcional: "DD/MM" todo ano ou "DD/MM/AAAA").
- **Buscas agendadas**: em **Nova busca**, marque **Repetir esta busca toda semana** e escolha os dias e a hora. A busca entra na mesma fila (uma por vez) e roda uma vez por dia marcado; se o computador estiver desligado na hora, roda quando o painel subir no mesmo dia. A lista fica em **Buscas**, com pausar e apagar. Rotas: `GET/POST /api/agendas`, `PATCH/DELETE /api/agendas/{id}`.

### Pontuação de leads

Cada lead recebe de 0 a 100 pontos: base 10, **sem site próprio** +40 (perfil de rede social conta como sem site), **WhatsApp** +20, **nota** até +10, **avaliações** até +10 e **nicho** de -10 a +10. O nicho compara a taxa de resposta real dos leads que vieram de buscas parecidas (termos em comum, como "escritório de advocacia" e "escritórios de advocacia") com a média geral, puxada para a média enquanto há poucos envios; só entra a partir de 8 contatos no nicho. Negócio fechado no Google ou número bloqueado fica com 0.

Em **Leads**, a coluna **Pontos** mostra o número (passe o mouse para ver os motivos) e o filtro **Prioridade 70+** deixa só os melhores. Junte com o status **Novo** para ver quem abordar. A ficha do lead mostra a conta completa. **Gerar rascunhos** e o agente seguem essa mesma ordem. Rota: `GET /api/leads` (`score`, `score_motivos`, `sem_site`).

### Follow-up único

Quem não respondeu a primeira mensagem pode receber **uma** segunda mensagem, uma vez só. Na fila, escolha **Tipo de fila → Follow-up**. Entra quem:

- está em **Contatado**, não está bloqueado e não respondeu;
- recebeu a primeira mensagem **pela fila** (Evolution) há 3 a 14 dias. Contatos feitos pelo botão WhatsApp da ficha (`wa.me`) ficam de fora, porque o painel não acompanha as respostas deles;
- ainda não recebeu follow-up. O servidor recusa um segundo.

O follow-up passa pelas mesmas travas do primeiro contato (revisão, confirmação, um por vez, limite diário e intervalo) e conta no limite do dia. Os mais antigos vêm primeiro. O lead continua em Contatado, e na aba **Mensagens** o envio aparece marcado como "Follow-up". Depois de 14 dias sem resposta, o lead esfriou: não insista.

**Prazo:** o follow-up vale até 14 dias depois da primeira mensagem. Cada rascunho de follow-up em **Aprovar envios** mostra até quando vale; com 3 dias de envio ou menos, o aviso fica amarelo e o rascunho vai para o começo da fila. O cartão **Hoje** avisa quantos estão perto do fim e quantos perderam o prazo na semana.

**Conferir WhatsApp** (tela Leads): pela Evolution, o painel pergunta ao WhatsApp, sem mandar mensagem, se o número de até 50 leads em Novo ou Contatado tem WhatsApp, os de maior pontuação primeiro. Número sem WhatsApp não entra nos candidatos nem recebe rascunho (mensagem que não chega pesa contra o seu número); telefone fixo que tem WhatsApp Business vira lead com WhatsApp. Ao criar rascunhos, o painel confere sozinho quem ainda não foi conferido, se o WhatsApp estiver conectado. Vale por 60 dias. Rotas: `POST` e `GET /api/whatsapp/conferir`.

**Avaliar sites** (tela Leads, ou **Avaliar site** na ficha): o painel abre a página inicial do site de cada lead, um por vez, e anota se abre, se tem botão de WhatsApp, se sobrou texto de exemplo do tema ("Lorem ipsum", "Read More"…), se tem HTTPS e se está pronto para celular. Site que não abre soma 30 pontos (é quase um lead sem site) e cada problema soma 5, até 15. Os problemas aparecem na ficha e servem de assunto para a mensagem. Reavalia depois de 30 dias. Rotas: `POST /api/leads/{id}/site`, `POST` e `GET /api/sites/avaliar`.

Cada modelo tem um campo **Para quem** (Todos, Só quem não tem site, Só quem já tem site). Ao gerar rascunhos, cada lead só recebe modelo que serve para ele, e o filtro "Só com site" em Aprovar envios gera rascunhos para quem já tem site, a quem faz sentido oferecer automação ou melhoria em vez de um site novo.

A fila alterna entre os modelos marcados como follow-up em **Ajustes → Modelos** (chave "Usar no follow-up"), para os textos não saírem todos iguais. O painel já traz dois: "Retomar conversa" e "Follow-up com saída fácil". Rota: `GET /api/followup`; envio por `POST /api/whatsapp/enviar` com `"followup": true`.

### Desempenho

A tela **Prospecção → Desempenho** mostra a taxa de resposta dos envios feitos pela fila (7, 30 ou 90 dias, ou tudo), em quatro recortes:

- **Primeiro contato × follow-up** e **por modelo de mensagem:** contam por envio. Cada resposta vale só para a última mensagem enviada antes dela: quem respondeu depois do follow-up não conta como resposta ao primeiro texto.
- **Por categoria** (a do Google) e **por cidade:** contam por lead. O lead respondeu se respondeu a qualquer envio do período.

A fila grava qual modelo foi usado em cada envio. Envios antigos, sem esse registro, são identificados comparando o texto com cada modelo; texto reescrito demais aparece como "Sem modelo identificado". Envios incertos ainda não resolvidos ficam fora da conta. Grupos com menos de 10 envios aparecem como "poucos dados": com volume tão baixo, uma resposta a mais muda a taxa em 10 pontos ou mais. Rota: `GET /api/desempenho?dias=30` (`0` = tudo).

### Aba Mensagens

Mostra os envios feitos pela fila e o que aconteceu depois: enviada, entregue, lida, respondida ou erro, além das respostas do lead. "Lida" só aparece se o cliente deixa a confirmação de leitura ligada no WhatsApp; quando ele responde, o envio aparece como **respondida** e conta como lido. O painel consulta a Evolution a cada 30 s nas primeiras 24 h após o envio e a cada 5 min até completar 14 dias.

- Quando o lead responde, a resposta entra no histórico e o status passa de **Contatado** para **Respondeu**.
- Se a resposta parece um pedido para parar ("pare", "não quero", "me remove", "não me mande"…), o painel mostra um aviso e o botão **Descartar e bloquear**, que pede dois cliques. Recusa educada ("não tenho interesse", "não, obrigado", "no momento não precisamos") não bloqueia: aparece como **Sem interesse**, com **Descartar**. Lead descartado já não recebe follow-up nem primeiro contato, nem por outro cadastro com o mesmo número.

### Números bloqueados

Quem pede para não receber mensagens tem o **número** bloqueado, não só o lead. O bloqueio é feito pelo botão **Descartar e bloquear** da aba Mensagens ou por **Bloquear número** na ficha do lead, e vale também com e sem o nono dígito:

- todo lead com esse número vai para **Descartado**, com o motivo nas observações (clientes fechados mantêm o status);
- a fila não mostra o lead e o servidor recusa o envio, mesmo que alguém volte o status para Novo;
- se uma busca nova trouxer a mesma empresa com outro cadastro, ela já entra como Descartado;
- não dá para cadastrar o número à mão nem colocá-lo em outro lead pela edição;
- "Copiar WhatsApps" deixa esses números de fora.

A lista fica em **Configurações → Números bloqueados**, onde dá para desbloquear em caso de engano (o lead continua Descartado até você mudar). Ela é gravada em `painel/dados/bloqueados.json`.

Para isso, a Evolution guarda no Postgres local **todas as mensagens do número conectado**, inclusive conversas pessoais. O painel só lê as conversas dos leads para os quais enviou mensagem. Os envios acompanhados ficam em `painel/dados/mensagens.json`.

### Agente do BOOLE (v1.6.0)

O agente qualificador do BOOLE conversa com os leads cujo primeiro contato saiu de um rascunho do BOOLE. O lead guarda quem responde em `conversa_com` (`boole` ou `patrick`). O contrato completo está em `docs/API-BOOLE.md`. Peças no `server.py`:

- `dono_da_conversa`, `passar_conversa` e `checar_mao` decidem quem responde. Uma mensagem nossa na conversa que não está em `mensagens.json` (escrita no celular) devolve a conversa ao Patrick.
- `bloqueio_agente` aplica 8 mensagens por conversa e 20 respostas do agente por dia, além das travas de `enviar_whatsapp`.
- Rascunhos com `expira_em` vencem em `vencer_rascunhos` (estado `vencido`, 410 ao aprovar).
- O envio automático fica em `config.json` → `agente_auto`. A thread `agente_automatico` roda `ciclo_agente` a cada 20 s e envia no máximo uma resposta por ciclo, só com a chave ligada, no horário, com o intervalo mínimo e 60 s depois de o rascunho chegar. Ela desliga a chave e chama `avisar` se o WhatsApp desconectar ou um envio falhar. A chave só muda por `PUT /api/agente` vindo da página do painel, e só liga depois de 10 conversas com resposta do agente aprovada à mão. Envios automáticos ficam marcados com `auto: true` em `mensagens.json`.

### Problemas conhecidos

- **"Falha de conexão com a Evolution API: tempo esgotado" e instância presa em `connecting`:** a Evolution tentava usar um Redis que não existe no compose. O `docker-compose.yml` já desliga o Redis (`CACHE_REDIS_ENABLED: "false"`).
- **`P1000: Authentication failed` nos logs da Evolution:** a senha em `EVOLUTION_DB_PASSWORD` não é a mesma com que o volume do Postgres foi criado. Trocar a senha no `.env` não muda o banco; é preciso aplicar `ALTER USER evolution WITH PASSWORD ...` no container `aragon-evolution-postgres` ou recriar o volume, o que apaga a sessão do WhatsApp.
- **`unknown flag: --profile`:** a sua instalação tem o Compose independente. Use `docker-compose`, com hífen.
- **Respostas gravadas com `@lid`:** na `v2.3.8`, a resposta do lead chega com um identificador interno (`@lid`) e o telefone só no campo `remoteJidAlt`, enquanto a mensagem enviada fica com o telefone. O painel casa os dois, com e sem o nono dígito.
- **Busca parada em "rodando" (motor travado):** às vezes o motor do Google Maps para de responder no meio da busca. O painel percebe (6 minutos sem resultado novo), importa o que já foi coletado, reinicia o motor sozinho com `docker restart gmaps-scraper` e segue a fila. Para isso, o usuário que roda o painel precisa ter permissão para usar o Docker; se o nome do container for outro, defina `MOTOR_CONTAINER` no `.env`. Se uma busca terminou com erro, o botão **Recuperar resultados** na tela da busca (ou `POST /api/buscas/{id}/recuperar`) reimporta o que o motor coletou sem ir de novo ao Google. O botão aparece quando `recuperavel` vem `true` em `GET /api/buscas/{id}`.
- **Envios antigos e manuais:** o painel acompanha os envios feitos pela fila. Envios pela Evolution feitos antes da aba Mensagens existir são importados do histórico do lead. Envios manuais por `wa.me` não passam pela Evolution e não aparecem na aba.

## Testes

Os testes rodam offline, só com a biblioteca padrão do Python. Os do painel simulam a Evolution API e usam uma pasta temporária, sem tocar em `painel/dados/`.

```bash
python3 painel/test_painel.py      # painel: mensagens, limite diário, envio incerto, lead manual, edição de lead, bloqueio, filtro sem site, backup, follow-up, desempenho, rascunhos, arquivo em resposta, envio só pelo navegador, agendas, respostas, resumo
python3 scripts/test_scrape.py     # funções de coleta (scripts/scrape.py) que o painel usa
```

## Trava contra dado pessoal no git

O repositório é público e o painel guarda dados pessoais. Ative a trava uma vez em cada cópia:

```bash
git config core.hooksPath .githooks
```

Antes de cada commit e de cada push, `scripts/verificar_privacidade.py` bloqueia arquivos de `painel/dados/`, `painel/backups/` e `.env`, e qualquer telefone, e-mail ou ID de conversa que exista nos seus dados, além das chaves do `.env`. Valores extras (chave Pix, telefone de cliente que não é lead) vão em `.githooks/privados.local`, um por linha; esse arquivo fica fora do git. Números fictícios dos testes passam com um aviso. Para conferir à mão o que ainda não subiu: `python3 scripts/verificar_privacidade.py --pendentes`.


## Telas do BOOLE (Auditorias, Agente, Nichos e Posts)

`painel/boole.py` faz uma consulta com `docker exec boole-postgres psql`, em sessão somente leitura e com limite de 5 s, e guarda o resultado por 10 s. `GET /api/boole` cruza com os leads do painel, que é quem manda na etapa do funil. A rota não existe no listener do n8n (403) e devolve 503 com o motivo se o banco estiver parado.

| Variável | Para quê |
|---|---|
| `BOOLE_DB_CONTAINER` | Nome do container (padrão `boole-postgres`) |
| `BOOLE_AUDITORIA_LINK` | Começo do link do botão **Ver auditoria**; sem ela, o botão não aparece |
| `BOOLE_DADOS_ARQUIVO` | Só na demonstração: JSON lido no lugar do banco |
