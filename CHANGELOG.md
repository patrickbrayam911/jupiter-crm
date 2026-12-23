# Novidades do JUPITER

Cada versão lista o que mudou para quem usa o painel. A versão instalada aparece no rodapé da barra lateral e em **Configurações → Sobre**.

Para atualizar: `git pull`, depois reinicie o painel (`scripts/painel-servico.sh reiniciar` no Linux, ou feche e abra o `python3 painel/server.py`). Seus dados em `painel/dados/` não mudam.

## [2.2.0] - 2026-12-22

- **Aviso no Início quando o backup falha:** aparece se o backup diário ou o envio ao Google Drive der erro ou nem rodar, com o motivo e o comando para tentar de novo. Sai sozinho quando der certo. Quem não usa o backup de `automacao/` só vê falhas do backup do próprio painel.

## [2.1.0] - 2026-12-22

- **Aviso no Início quando um lead da base pede a análise pela landing:** cartão no topo, número no menu e na aba, e a primeira linha de "O que fazer agora". Sai quando você envia pelo painel ou clica em **Já tratei**.

## [2.0.1] - 2026-12-22

- **Descartado que pede a análise pela landing volta para Novo**, com o pedido no histórico e um rascunho para você aprovar. Quem pediu para parar continua bloqueado.

## [2.0.0] - 2026-12-22

### ARAGON + BOOLE = JUPITER
- **Um projeto só:** o painel (ARAGON) e a automação (BOOLE, em `automacao/`) ficam no mesmo repositório, com os dois históricos.
- **Nova identidade:** faixas de Júpiter (creme, ocre e ferrugem) no lugar do vermelho e da aranha. O vermelho da Grande Mancha aparece só no que espera por você: respostas, aprovações e tarefas do dia.
- **Telas do BOOLE no painel**, no grupo Inteligência:
  - **Auditorias:** nota, problemas e etapa de cada negócio, com filtros e o que mais aparece na sua base.
  - **Agente:** conversas, o que ele descobriu, classificação e próximas reuniões.
  - **Nichos:** ranking da semana e o foco recomendado, com atalho para a busca. Menos de 10 abordados não vira foco.
  - **Posts:** arte e textos da semana, prontos para copiar. Avisa se algum número não veio das auditorias.
  - As telas só leem o banco do BOOLE, direto no computador: nada fica exposto na internet nem muda na automação.
- **Landing:** o número do WhatsApp saiu do código. Defina `LANDING_WHATSAPP` em `automacao/infra/.env` e publique com `automacao/infra/publicar-landing.sh`.
- **Trava de privacidade:** cobre também os segredos da automação.
- Nada muda nas regras de envio, nos limites, nos bloqueios nem na API.

## [1.6.0] - 2026-12-18

### Agente qualificador do BOOLE
- **Um agente por conversa:** quando você aprova um primeiro contato preparado pelo BOOLE, quem responde aquele lead passa a ser o agente dele, falando em seu nome. A ficha do lead mostra quem responde e tem o botão **Assumir a conversa** (ou **Devolver ao agente**).
- **A conversa volta para você sozinha** quando você responde pelo painel, escreve direto no celular, o agente encerra ou o lead pede para parar. Os dois nunca falam ao mesmo tempo.
- **Qualificação na ficha:** o agente grava quente, morno ou frio com o motivo. Reunião marcada por ele leva o lead para **Reunião marcada**; retorno combinado vira o retorno do painel.
- **Privacidade:** o BOOLE só lê a parte da conversa que é do agente. As mensagens antigas com o número ficam só no painel.
- **Última mensagem do agente:** quando o agente encerra a conversa, a mensagem de despedida que ainda espera aprovação continua valendo. A conversa volta para você depois que ela sai, é descartada ou vence.
- **Quem pede contato pela landing page** também entra na conversa do agente quando você aprova a primeira resposta preparada pelo BOOLE.
- **Pedido de parar:** o agente também bloqueia o número de quem pede para não receber mensagens, como você faz pelo painel.
- **Limites do agente:** até 8 mensagens por conversa e 20 respostas por dia, separado do limite de primeiro contato.
- **Rascunho com validade:** resposta que oferece horários vence sozinha; em Aprovar envios aparece "Vence dd/mm hh:mm" e, depois disso, ela sai da fila.
- **Envio automático das respostas (opcional):** em **Configurações → Agente do BOOLE**. Libera depois de você aprovar à mão as respostas do agente em 10 conversas. Só respostas do agente em conversas que ele começou, no horário de envio e com o intervalo mínimo. Primeiro contato e follow-up continuam com o seu clique. Desliga sozinho e avisa se o WhatsApp cair ou um envio falhar; só você religa.
- **Link da auditoria configurável:** o endereço aceito nos links de auditoria do BOOLE saiu do código e virou a variável `BOOLE_AUDITORIA_LINK` (em `~/.config/aragon/boole.env` no serviço Linux, ou no `.env`). Sem ela, o painel recusa a auditoria e explica o motivo.
- Contrato atualizado em `docs/API-BOOLE.md`.

## [1.5.0] - 2026-12-17

### Rascunhos preparados pelo BOOLE
- **O BOOLE prepara, você aprova:** o n8n agora pode consultar os leads prontos para o primeiro contato e deixar a mensagem como rascunho. Em Aprovar envios, ele aparece como "Preparado pelo BOOLE".
- **Nada de envio:** o acesso do BOOLE não envia, não aprova, não edita e não anexa arquivo. Follow-up também fica de fora. Limite diário, intervalo, horário e bloqueios continuam iguais. Contrato em `docs/API-BOOLE.md`.

## [1.4.0] - 2026-12-16

### Auditorias do BOOLE
- **Nota da auditoria no lead:** quando o BOOLE gera a auditoria de um lead, a ficha mostra a nota de 0 a 10, o resumo e o botão **Ver auditoria**, que abre a página. Na lista de leads, a nota aparece embaixo da categoria. O histórico registra "Auditoria gerada: nota X".
- **Origem do lead:** todo lead agora diz de onde veio: `scraping` (busca, CSV ou cadastro manual) ou `landing` (formulário da landing page). Os leads que você já tinha viraram `scraping`, sem mudar mais nada.
- **Acesso restrito para o n8n:** o painel escuta também em `172.30.0.1:8090`, o gateway da rede Docker do BOOLE, com token obrigatório e só quatro rotas: listar leads, ver um lead, gravar auditoria e cadastrar lead. Envio de WhatsApp, rascunhos e configurações ficam fora. Contrato em `docs/API-BOOLE.md`.

## [1.3.0] - 2026-12-15

### Arquivo junto com a resposta
- **Anexar arquivo:** rascunho de resposta pode levar um PDF, JPG ou PNG de até 10 MB, como uma proposta, um orçamento ou uma foto. Em Aprovar envios, **Anexar arquivo** escolhe o arquivo, o nome abre para conferir e **Trocar** ou **Remover** mudam de ideia. Ao aprovar, sai uma mensagem só: o arquivo com o texto de legenda.
- **O agente também anexa:** ele pode deixar a proposta que gerou anexada ao rascunho; quem aprova o envio continua sendo você.
- **Só em conversa:** primeiro contato e follow-up continuam só com texto, porque arquivo para quem não pediu tem cara de spam e pesa contra o seu número.
- **Fica registrado:** o histórico do lead diz qual arquivo foi, e a aba Mensagens tem o link para abrir. Arquivo que o lead manda sem legenda aparece pelo nome, em vez de "[documentMessage]".

## [1.2.1] - 2026-12-15

### Correção
- **Pedido para parar mais preciso:** a palavra "sair" sozinha não marca mais a resposta como pedido para parar. Um depoimento enviado por cliente ("sinto muito de você sair daqui") aparecia como "Pediu para parar" e o Início sugeria bloquear o número. Agora só conta quando a pessoa fala de si: "quero sair", "sair da lista", "me tira da lista", "me exclui".

## [1.2.0] - 2026-12-15

### Respostas e conversas
- **Respostas fora do limite diário:** só primeiro contato e follow-up contam no limite e no intervalo entre envios. Responder quem escreveu para você sai na hora, mesmo com o limite do dia atingido.
- **Proposta enviada:** nova etapa do funil. Na ficha, registre o valor e o que foi proposto; o cartão Hoje mostra o total em propostas abertas, e quem não responde em 3 dias aparece em "O que fazer agora" para você pedir retorno.
- **Classificação mais certeira:** recusa educada ("não tenho interesse", "no momento não temos interesse", "não, obrigado") vira **Sem interesse**, com botão **Descartar**, em vez de cair em Pergunta. O bloqueio do número fica só para quem pede para parar ("pare", "não quero", "me remove"). O painel lê todas as mensagens que a pessoa mandou desde o seu último contato ("não quero" + "por favor" é pedido para parar), e "já tenho site, mas pode mandar" conta como interesse.
- **Retomar a conversa em:** na ficha do lead, marque o dia combinado ("vejo durante a semana"). No dia, ele aparece no Início em "O que fazer agora" e sai sozinho quando você responde.

### Prospecção
- **Conferir WhatsApp:** o painel pergunta ao WhatsApp, sem mandar mensagem, se o número do lead existe. Número sem WhatsApp não recebe rascunho (mensagem que não chega pesa contra o seu número), e telefone fixo com WhatsApp Business vira lead com WhatsApp. Rascunho novo já confere sozinho.
- **A mesma empresa não é abordada duas vezes:** quando dois cadastros do Google têm o mesmo WhatsApp, depois que um é abordado o outro não recebe primeiro contato nem um segundo follow-up.
- **Feriados:** os nacionais (inclusive Carnaval, Sexta-feira Santa e Corpus Christi) contam como fora do horário e não entram no prazo do follow-up. Os locais você cadastra em Configurações → Horário de envio.
- **Avaliar sites:** o painel abre o site de quem já tem um e anota se abre, se tem WhatsApp, se sobrou texto de exemplo do tema, HTTPS e versão para celular. Entra na pontuação e aparece na ficha.
- **Modelos com "Para quem":** todos, só quem não tem site ou só quem já tem. **Gerar rascunhos** ganhou o filtro "Só com site", para oferecer automação ou melhoria a quem já tem site.
- **Recuperar resultados:** busca com erro que já passou pelo motor ganhou o botão que traz o que foi coletado, sem rodar de novo.

### Tela
- **Celular:** o topo mostra só o nome da página atual, e os botões Fila e Nova busca não saem mais cortados.
- **Capturas novas** no README, com a etapa Proposta enviada, o cartão Hoje e duas telas de celular. A demonstração (`scripts/demo_dados.py`) ganhou propostas, sites avaliados e números conferidos.

### Limpeza
- Saíram os restos do kit original que o ARAGON não usa: guias e receitas do scraper em inglês, `SETUP.md`, exemplos, os comandos `/scrape*`, a skill `google-maps-scraper` e o `scrape.sh`. O `scripts/scrape.py` fica, porque o painel usa as funções dele.

## [1.1.0] - 2026-12-12

### Automação com aprovação
- **Aprovar envios:** o agente (ou o botão **Gerar rascunhos**) prepara as mensagens como rascunhos; cada uma só sai quando você aprova. Filtros por tipo: Primeiro contato, Follow-up e Resposta.
- **Rascunhos de resposta:** o agente lê a conversa no WhatsApp e prepara a resposta, que aparece com a conversa acima do texto. Vale também para clientes (status Fechado).
- **Buscas agendadas:** repita uma busca nos dias e na hora que escolher.
- **Cartão Hoje** no Início, com o que fazer agora, na ordem.

### Respostas
- **Respostas para tratar no topo do Início**, no mesmo lugar do número do menu, com sugestão de próximo passo.
- **Marcar como lida** (uma a uma ou todas) para "obrigado", figurinha ou despedida: sai da lista sem mudar o funil e volta se a pessoa escrever de novo.
- **Pedido para parar** aparece em vermelho, com **Bloquear número**. Não dá para marcar como lida por engano.
- Áudio, figurinha e imagem aparecem com o nome do tipo, em português.
- Respostas automáticas do WhatsApp Business ficam separadas: não avisam, não contam no Desempenho e não impedem o follow-up.
- **Aviso na área de trabalho** quando alguém responde (Linux e macOS). `PAINEL_AVISOS=0` desliga.
- **Vincular conversa à mão** quando o WhatsApp guarda a conversa sem o telefone.

### Prioridade e ritmo
- **Pontuação de leads (0 a 100)**, com o motivo de cada ponto: sem site próprio, WhatsApp, nota, avaliações e a taxa de resposta real do nicho. Coluna **Pontos** e filtro **Prioridade 70+** em Leads; os rascunhos seguem essa ordem.
- **Horário de envio** (Configurações): fora dos dias e horas escolhidos, primeiro contato e follow-up pedem um clique a mais. Padrão: segunda a sexta, das 9h às 18h. Respostas saem a qualquer hora.
- **Prazo do follow-up:** cada rascunho mostra até quando o follow-up vale (14 dias). Os que estão perto do fim vão para o começo da fila e aparecem no cartão Hoje.

### Clientes e pagamentos
- Tela **Clientes**: projetos vendidos, parcelas, recebido no mês, a receber e atrasado.
- Registrar pagamento (inclusive parcial), desfazer, reparcelar e preparar lembrete de pagamento como rascunho.

### Busca mais resistente
- Se o motor do Google Maps travar no meio da busca, o painel aproveita o que já foi coletado, reinicia o motor sozinho (precisa de permissão para usar o Docker) e segue a fila.
- `POST /api/buscas/{id}/recuperar` reimporta uma busca com erro sem ir de novo ao Google.

### Aparência
- Novo ícone: uma aranha com abdômen de pino de mapa, também na aba do navegador.
- Barra lateral, cartões e botões revistos, mantendo o vermelho; foco visível pelo teclado e respeito a "reduzir movimento".

### Segurança e privacidade
- Trava no git (`.githooks/`) contra dado pessoal em commit e push. Ative com `git config core.hooksPath .githooks`.
- Número sem WhatsApp dá aviso claro, sem contar no limite do dia.

## [1.0.0] - 2026-12-04

Primeira versão pública: coleta no Google Maps pelo motor `gosom/google-maps-scraper`, painel CRM local com funil, fila do dia, envio individual pela Evolution API (opcional), aba Mensagens, follow-up único, Desempenho, números bloqueados e backup diário.
