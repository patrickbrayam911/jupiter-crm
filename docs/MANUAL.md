# Manual do JUPITER

Este manual é para quem vai usar o JUPITER no dia a dia: encontrar empresas, escolher quem abordar, mandar mensagens pelo WhatsApp e acompanhar as respostas. Não precisa saber programar. Os comandos de terminal aparecem só na instalação.

**Sumário**

1. [O que o JUPITER faz](#1-o-que-o-jupiter-faz)
2. [Instalação (uma vez só)](#2-instalação-uma-vez-só)
3. [Antes do primeiro envio](#3-antes-do-primeiro-envio)
4. [A rotina do dia, passo a passo](#4-a-rotina-do-dia-passo-a-passo)
5. [Usando com um agente (Claude Code)](#5-usando-com-um-agente-claude-code)
6. [Buscar empresas e agendar buscas](#6-buscar-empresas-e-agendar-buscas)
7. [Mapa das telas](#7-mapa-das-telas)
8. [Quando algo dá errado](#8-quando-algo-dá-errado)
9. [Cuidados com dados e com o seu número](#9-cuidados-com-dados-e-com-o-seu-número)

---

## 1. O que o JUPITER faz

O JUPITER roda no seu computador e junta três coisas:

- **Busca no Google Maps:** você diz o tipo de negócio e a cidade ("barbearias em Joinville"), e ele traz nome, telefone, WhatsApp, site, nota e avaliações de cada empresa.
- **CRM:** cada empresa vira um lead, com status (Novo, Contatado, Respondeu, Reunião, Proposta enviada, Fechado, Descartado), histórico e anotações.
- **WhatsApp com aprovação:** o painel prepara as mensagens e você aprova uma por uma. Nenhuma mensagem sai sozinha.

Tudo fica no seu computador, na pasta `painel/dados/`. Nada vai para a nuvem.

## 2. Instalação (uma vez só)

Você precisa de **Docker** e **Python 3**. No Windows, use o WSL.

```bash
git clone https://github.com/patrickbrayam911/jupiter-crm.git
cd jupiter-crm
cp .env.example .env
docker compose up -d                       # motor de busca (porta 8080)
python3 painel/server.py --sem-navegador   # painel (porta 8090)
```

Abra **http://localhost:8090** no navegador.

- **Linux:** para o painel subir sozinho junto com o computador, rode uma vez `scripts/painel-servico.sh instalar`. Se um dia você mudar a pasta de lugar ou de nome, rode de novo.
- **macOS:** dois cliques em `Prospeccao.command`.

### Conectar o WhatsApp (opcional, mas é o que permite enviar pelo painel)

1. No `.env`, preencha `EVOLUTION_API_KEY` (uma senha forte, inventada por você) e `EVOLUTION_DB_PASSWORD` (só letras e números).
2. Rode `docker compose --profile whatsapp up -d` (ou `docker-compose`, com hífen, se o seu Docker for mais antigo).
3. Abra **http://localhost:8090/fila**, clique em **Conectar WhatsApp (QR)** e leia o QR com o celular, como no WhatsApp Web.
4. Quando aparecer "WhatsApp conectado", está pronto.

Use um número **só para prospecção**, com WhatsApp Business. Se ele for bloqueado, você não perde o seu número pessoal.

Sem o WhatsApp conectado, o painel ainda funciona: o botão WhatsApp da ficha do lead abre a conversa no seu WhatsApp com o texto pronto, e você envia por lá.

## 3. Antes do primeiro envio

Faça isto uma vez, com calma. São 10 minutos que evitam o número ser banido.

1. **Leia o guia [Boas práticas para os envios de WhatsApp](whatsapp-boas-praticas.md).** O mais importante: comece com 10 a 15 mensagens por dia, só em dias úteis, das 9h às 18h, sem link na primeira mensagem.
2. **Revise os modelos** em **Ajustes → Modelos**:
   - Tenha pelo menos 2 ou 3 modelos de primeiro contato, para os textos não saírem todos iguais.
   - Toda mensagem precisa de uma **saída fácil**, por exemplo: "se não fizer sentido, é só me avisar que eu não mando mais".
   - Os modelos com a chave **Usar no follow-up** ligada são usados na segunda mensagem para quem não respondeu. Vêm dois prontos: "Retomar conversa", que também serve para retomar uma negociação que esfriou (escolha esse modelo no botão WhatsApp da ficha do lead), e "Follow-up com saída fácil".
   - Use as variáveis `{nome}`, `{cidade}`, `{bairro}` e `{categoria}`. Elas são trocadas pelos dados de cada empresa.
3. **Ajuste o ritmo** na fila (http://localhost:8090/fila → Ajustes da fila): limite de **15 por dia** e intervalo de **60 a 120 segundos** na primeira semana.

## 4. A rotina do dia, passo a passo

### De manhã (9h): 5 minutos

1. **Abra o Início.** O cartão **Hoje** mostra quantas mensagens já saíram, quantas respostas chegaram e a lista **O que fazer agora**, em ordem de prioridade. Siga a lista.
2. **Trate as respostas** (quadro **Respostas para tratar**, no topo do Início; o número vermelho no menu é quantas estão lá):
   - **Pediu para parar:** aparece primeiro, em vermelho. Clique em **Bloquear número** (e confirme) no mesmo dia. O número nunca mais recebe mensagem, mesmo que volte numa busca nova. É obrigação pela LGPD.
   - **As outras respostas** vêm com uma sugestão (Interessado, Quer conversar, Pergunta, Já tem fornecedor, Sem interesse). Clique em **Responder no WhatsApp** para continuar a conversa no seu celular. Quando marcar uma conversa, clique em **Marcar Reunião**. A sugestão é automática e pode errar: leia a resposta antes de decidir.
   - **Nada a fazer** ("obrigado", figurinha, despedida): clique em **Marcar como lida** (pode deixar uma nota, como "só se despediu"). Sai da lista sem mudar a etapa do lead e volta se a pessoa escrever de novo. Com várias, use **Marcar todas como lidas**.
   - **Envio incerto:** se aparecer o aviso, confira no WhatsApp se a mensagem saiu e marque **Saiu** ou **Não saiu**.

### Preparar e aprovar as mensagens: 15 a 20 minutos

3. Vá em **Prospecção → Aprovar envios**.
4. Prepare os rascunhos de um destes jeitos:
   - **Pelo painel:** escolha **Follow-up** e clique em **Gerar rascunhos** (quem não respondeu há 3 dias ou mais vem primeiro). Depois escolha **Primeiro contato**, coloque quantos quer (por exemplo, 10) e clique em **Gerar rascunhos** de novo. O painel escolhe os leads com maior **pontuação** (sem site, WhatsApp, nota, avaliações e o quanto aquele nicho costuma responder) e alterna entre os seus modelos.
   - **Pelo agente:** peça "monte a lista de hoje com 15 mensagens" (veja a [seção 5](#5-usando-com-um-agente-claude-code)). Ele escreve textos sob medida para cada empresa.
5. Para cada rascunho:
   - Leia o texto. Se quiser, edite direto na caixa.
   - **Aprovar e enviar:** a mensagem sai pelo seu WhatsApp para aquela empresa, e o lead passa para Contatado.
   - **Pular:** deixa para o fim da fila (o rascunho continua lá).
   - **Descartar rascunho:** apaga o texto. O lead não muda.
   - **Prazo** (só follow-up): até quando o follow-up ainda vale. Em amarelo, está perto do fim; esses vêm primeiro na fila.
6. Fora do seu **horário de envio** (padrão: segunda a sexta, das 9h às 18h; mude em **Configurações**), aparece uma faixa amarela e o primeiro clique em **Aprovar e enviar** não envia: o botão vira **Enviar mesmo assim**. Fim de semana e noite respondem menos e incomodam mais; o melhor é esperar. Respostas a quem falou com você saem a qualquer hora.
7. Depois de cada envio, o botão mostra **Aguarde Xs**: é o intervalo entre mensagens, de propósito. Quando chegar ao limite do dia, o botão avisa e para. Respostas para quem te escreveu ficam fora do limite e do intervalo: dá para responder a qualquer hora.

Rascunho que não foi aprovado hoje continua lá amanhã.

Acima do rascunho, os filtros **Todos**, **Primeiro contato**, **Follow-up** e **Resposta** mostram só um tipo por vez. Por exemplo: deixe em **Follow-up** para enviar só os follow-ups.

**Responder uma conversa com ajuda do agente:** peça "veja a conversa com [nome do lead] e monte a resposta" (se o lead ainda não estiver no painel, cadastre antes em Leads ou peça ao agente). O agente lê a conversa no WhatsApp conectado, inclusive o que você mandou pelo celular, e deixa um rascunho do tipo **Resposta**. Na tela Aprovar envios, a conversa aparece acima do texto para você conferir antes de aprovar. Responder não muda o status do lead.

**Mandar um arquivo (proposta, orçamento, foto):** num rascunho de **Resposta**, clique em **Anexar arquivo** e escolha um PDF, JPG ou PNG de até 10 MB. Clique no nome do arquivo para conferir antes de aprovar. Ao aprovar, o arquivo sai com o texto do rascunho de legenda, numa mensagem só. O agente também pode deixar o arquivo anexado ("anexe a proposta ao rascunho do fulano"). Arquivo só vai para quem já está conversando com você: no primeiro contato e no follow-up, o painel manda só texto.

**Quando alguém responde:** aparece um aviso na área de trabalho (Linux e macOS), mesmo com o painel fechado no navegador, e o número de respostas para tratar fica no menu **Início** e na aba do navegador, por exemplo "(2) JUPITER". Respostas automáticas do WhatsApp Business ("agradece seu contato, como podemos ajudar?") não avisam nem contam como resposta: ficam só no histórico do lead. Para desligar os avisos, coloque `PAINEL_AVISOS=0` no `.env`.

**Ver a conversa de um lead:** na ficha do lead, clique em **Ver conversa**. Se aparecer "Não encontrei a conversa pelo número", o WhatsApp guardou essa conversa sem o telefone (acontece com alguns contatos). Clique em **Escolher a conversa**, reconheça a certa pelas últimas mensagens e clique em **É esta conversa**. Isso é feito uma vez só; se errar, use **Desvincular**.

### No fim do dia (ou na sexta): 5 minutos

8. Olhe **Mensagens**: quantas foram entregues, lidas e respondidas.
9. Olhe **Desempenho**: a taxa de resposta por modelo, categoria e cidade. Com menos de 10 envios num grupo, os números ainda variam muito; compare só quando tiver volume.
10. Se a entrega e as respostas estiverem saudáveis, aumente aos poucos, até 20 a 30 por dia. Se aparecerem muitas mensagens paradas em "enviada" ou vários pedidos para parar, pare 2 ou 3 dias e reveja os textos.

### O que acontece sozinho

- **Respostas:** o painel confere o WhatsApp a cada 30 segundos. Quem responde passa para **Respondeu** e aparece em Respostas para tratar.
- **Follow-up:** quem não respondeu em 3 dias entra na lista de follow-up. Cada lead recebe no máximo um. Depois de 14 dias sem resposta, sai da lista.
- **Buscas agendadas:** rodam nos dias e horários marcados.
- **Motor travado:** se a busca parar de trazer resultado por 6 minutos, o painel guarda o que já coletou, reinicia o motor e segue a fila.
- **Pontuação:** a nota de cada nicho se ajusta conforme as respostas chegam.
- **Backup:** uma cópia dos seus dados por dia em `painel/backups/`, guardando 30 dias. Se ele falhar, ou se falhar o backup geral com envio ao Google Drive (quando configurado), aparece um aviso no Início.

O que **nunca** acontece sozinho: enviar mensagem, mudar status por causa de uma resposta, fechar negócio e desbloquear um número.

### Clientes e pagamentos

Quando fechar um negócio, abra o lead, mude a etapa para **Fechado** e, em **Projetos e pagamentos**, clique em **Novo projeto**: o que foi vendido, valor, número de parcelas, primeiro vencimento e (se já entregou) a data de entrega. As parcelas são mensais.

A tela **Clientes** mostra o que você recebeu no mês, o que falta receber e o que está atrasado. Em cada parcela:
- **Recebido:** registra o pagamento (com a data em que caiu).
- **Desfazer:** se marcou por engano.
- **Reparcelar:** divide o que falta pagar em novas parcelas (as pagas ficam como estão). Útil quando o cliente pede para parcelar.
- **Lembrete:** prepara uma mensagem educada sobre a parcela em aberto e leva para **Aprovar envios → Resposta**. Você revisa (ajuste o jeito de falar com cada cliente) e aprova; nada sai sozinho.

Pagamento atrasado também aparece no cartão **Hoje**, em "O que fazer agora".

## 5. Usando com um agente (Claude Code)

Se você usa o [Claude Code](https://claude.com/claude-code) na pasta do JUPITER, ele já sabe operar o painel (ele lê o `CLAUDE.md` e a skill `painel-crm` do projeto). Fale com ele normalmente:

| Você pede | O que o agente faz |
|---|---|
| "Como está hoje?" ou "o que eu faço agora?" | Lê o resumo do dia e as respostas e diz o que fazer, em ordem. |
| "Monte a lista de hoje com 15 mensagens" | Junta os follow-ups e os melhores leads novos, escreve um texto para cada um e deixa tudo em **Aprovar envios**. |
| "Prepare mensagens só para quem não tem site em Curitiba" | O mesmo, com filtro. |
| "Quem respondeu? O que eu respondo?" | Lê as respostas, explica cada uma e sugere uma resposta. |
| "A Clínica X pediu para parar" | Bloqueia o número (você pediu, então ele faz). |
| "Busque academias em Florianópolis" | Coloca a busca na fila e avisa quando terminar. |
| "Busque barbearias em Joinville toda segunda às 8h" | Cria uma busca agendada. |
| "Como foi a semana?" | Relatório com envios, respostas, reuniões e taxa de resposta. |

O agente **prepara**, você **aprova**. Ele não consegue enviar mensagem: o painel só aceita envio vindo da tela, com o seu clique. Ele também não muda o status de um lead por conta própria por causa de uma resposta: pergunta antes.

## 6. Buscar empresas e agendar buscas

1. **Prospecção → Nova busca.**
2. Escreva o que procura do jeito que um cliente buscaria no Google ("clínicas odontológicas, dentistas"). Pode colocar mais de um, separados por vírgula.
3. Escolha a cidade na lista e, se quiser, um bairro.
4. Escolha o tamanho:
   - **Rápida:** poucas empresas, alguns minutos. Bom para testar.
   - **Padrão:** o dia a dia.
   - **Completa:** mais fundo, demora mais.
   - **Cidade inteira:** divide a cidade em 9 regiões. Demora bastante; não faça várias no mesmo dia, ou o Google pode limitar o seu IP por algumas horas.
5. **Só me interessa quem não tem site:** marque se você vende sites.
6. Clique em **Buscar empresas**. As buscas rodam uma de cada vez, numa fila; pode enfileirar várias e continuar trabalhando.

**Para repetir toda semana:** marque **Repetir esta busca toda semana**, escolha os dias e a hora e clique em **Agendar busca**. As agendas ficam em **Buscas**, com **Pausar** e **Apagar**. Leads que já estão na base não duplicam; a busca repetida traz os negócios novos.

## 7. Mapa das telas

| Tela | Para quê |
|---|---|
| **Início** | Pedidos da landing de quem já estava na base e respostas para tratar (no topo), resumo do dia (cartão Hoje), números da base, funil e atividade recente. |
| **Clientes** | O que você vendeu, recebeu e tem a receber; registrar pagamento, reparcelar e preparar lembrete. |
| **Nova busca** | Buscar empresas no Google Maps, agora ou toda semana. |
| **Buscas** | Histórico das buscas e buscas agendadas. |
| **Leads** | A base inteira, com filtros e a coluna **Pontos** (0 a 100; filtro **Prioridade 70+**). Clique num lead para abrir a ficha (dados, histórico, anotações, botão WhatsApp, editar, bloquear). |
| **Funil de vendas** | Os leads por etapa, em colunas. |
| **Aprovar envios** | Onde as mensagens saem: gerar, revisar e aprovar uma por uma. O número vermelho no menu é quantos rascunhos estão esperando. |
| **Mensagens** | Tudo o que foi enviado: entregue, lida, respondida. Respostas para tratar e pedidos para parar. |
| **Desempenho** | Taxa de resposta por tipo (primeiro contato ou follow-up), modelo, categoria e cidade. |
| **Modelos** | Os textos de mensagem e quais vão para o follow-up. |
| **Configurações** | Motor, seus dados, backup automático, horário de envio, números bloqueados e a versão instalada. |
| **Fila** (botão no topo) | Conectar o WhatsApp (QR), ajustar limite e intervalo e o modo antigo de envio, um lead por vez. |

## 8. Quando algo dá errado

| O que aparece | O que fazer |
|---|---|
| "WhatsApp desconectado" | Abra a **Fila** e clique em **Conectar WhatsApp (QR)**. Se não aparecer o QR, rode `docker compose --profile whatsapp up -d`. |
| "Fora do horário comercial" / "Enviar mesmo assim" | Normal: você está fora do horário de envio. Deixe para o próximo dia de envio ou ajuste o horário em **Configurações**. |
| Busca parada em "rodando" por muito tempo | O painel resolve sozinho em alguns minutos (guarda o parcial e reinicia o motor). Se aparecer "Não consegui reiniciar o motor", rode `docker restart gmaps-scraper`. |
| Botão "Aguarde Xs" | Normal: é o intervalo entre envios. Espere a contagem. |
| "Limite do dia atingido" | Normal: o contador zera à meia-noite. Os rascunhos ficam para amanhã. |
| "Este número não tem WhatsApp" | Nada foi enviado nem contado. Descarte o rascunho; se quiser, ligue ou mande e-mail pela ficha do lead. |
| "Resultado incerto" | A mensagem pode ter saído. Confira no WhatsApp e marque **Saiu** ou **Não saiu** na aba Mensagens. Não reenvie antes de conferir. |
| "Este rascunho não pode mais ser enviado" | O lead mudou (respondeu, foi descartado ou bloqueado). Descarte o rascunho. |
| "Motor desligado" | Abra o Docker e rode `docker compose up -d`. |
| O painel não abre | Linux: `scripts/painel-servico.sh status` e, se preciso, `scripts/painel-servico.sh reiniciar`. Sem o serviço: `python3 painel/server.py --sem-navegador`. |
| Perdi ou estraguei os dados | Pare o painel, renomeie `painel/dados` e descompacte o backup do dia em `painel/dados` (detalhes no [Guia técnico](GUIA-TECNICO.md#backup-automático)). |

## 9. Cuidados com dados e com o seu número

- **LGPD:** telefones e e-mails de empresas ainda são dados pessoais. Use só para contato comercial, bloqueie no mesmo dia quem pedir para parar e não venda nem repasse a lista.
- **Seu número:** o WhatsApp bane números que mandam muita mensagem igual para quem não conhece. Ritmo baixo, textos variados, sem link no primeiro contato e saída fácil em toda mensagem.
- **Segurança:** o painel e o motor não têm senha e só funcionam no seu computador. Não exponha as portas 8080, 8081 e 8090 na internet e não compartilhe o QR do WhatsApp.
- **Backup:** está ligado por padrão. Para se proteger de perda do HD, aponte `PAINEL_BACKUP_DIR` no `.env` para um pendrive, outro disco ou uma pasta sincronizada.
