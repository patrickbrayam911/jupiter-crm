# Boas práticas para os envios de WhatsApp

Leia antes de começar a mandar mensagens pela fila. O maior risco de usar uma API não oficial do WhatsApp não é técnico: é o WhatsApp **banir o número** porque os destinatários denunciam ou ignoram as mensagens em massa. Quase tudo abaixo serve para evitar isso.

## O que não fazer

### Número e conta
- **Não use o seu número pessoal principal.** Prefira um chip só para prospecção, com WhatsApp Business, foto, nome da empresa e descrição preenchidos. Se ele for banido, você não perde os seus contatos.
- **Não comece a disparar com um número novo logo de cara.** Use o chip uns 5 a 7 dias em conversas normais (amigos, clientes) antes da primeira fila.
- **Não fique desconectando e reconectando o QR**, e não conecte o mesmo número em outros sistemas de disparo ao mesmo tempo.

### Volume e ritmo
- **Não comece em 30 por dia, muito menos em 50.** Na primeira semana, use 10 a 15 por dia e suba aos poucos, até 20 a 30.
- **Não deixe o intervalo no mínimo.** Use 60 a 120 segundos (ajuste na fila). Ler cada mensagem antes de confirmar já cria uma variação natural; não envie no automático.
- **Não mande à noite nem no fim de semana.** Prefira dias úteis, das 9h às 18h, que é quando uma empresa espera contato comercial.

### Conteúdo da mensagem
- **Não mande a mesma mensagem para todos.** Use mais de um modelo (Ajustes → Modelos) e mexa em algo em cada envio. Texto idêntico em série é o principal sinal de spam.
- **Não coloque link na primeira mensagem.** Link enviado por número desconhecido aumenta muito a chance de denúncia. Mande o link do portfólio só depois que a pessoa responder.
- **Não prometa demais nem pressione.** Use algo real do negócio (nome, bairro, o fato de não ter site) e deixe sempre uma saída fácil, por exemplo: "se não fizer sentido, é só me avisar que não mando mais".
- **Não mande áudio, imagem ou documento no primeiro contato.** Comece só com texto curto.

### Depois do envio
- **Não insista.** Faça no máximo um follow-up, alguns dias depois. Sem resposta, o lead esfria.
- **Não ignore quem pediu para parar.** Clique em **Descartar e bloquear** na aba Mensagens no mesmo dia. É obrigação pela LGPD e evita denúncia.
- **Não reenvie um envio "incerto" sem conferir no WhatsApp.** Marque **Saiu** ou **Não saiu** na aba Mensagens. Mensagem duplicada irrita e gera denúncia.
- **Não continue se aparecerem sinais ruins na aba Mensagens:** muitas mensagens paradas em "enviada" (sem "entregue"), quase ninguém respondendo, ou várias respostas pedindo para parar. Nesses casos, pare 2 ou 3 dias e reveja o texto.

### Dados e segurança
- **Não use a base para nada além do contato comercial com essas empresas.** Não venda nem repasse a lista.
- **Não exponha o painel (8090) nem a Evolution (8081) na internet, e não compartilhe o QR.**
- **Não publique seus dados.** `.env`, `painel/dados/` e `painel/backups/` nunca devem ir para o git; o `.gitignore` já cuida disso, mas confira antes de qualquer push.

## Plano para a primeira semana

1. Mande 10 a 15 por dia, com 2 ou 3 modelos diferentes, sem link, em horário comercial.
2. Use intervalo de 60 a 120 s entre envios.
3. No fim de cada dia, olhe a aba **Mensagens**: quantas foram entregues, quantas responderam e se alguém pediu para parar.
4. Se a entrega e a resposta estiverem saudáveis, aumente aos poucos, até 20 a 30 por dia.

## Endereços e comandos úteis

| O quê | Onde |
|---|---|
| Painel | http://localhost:8090 |
| Fila de envio | http://localhost:8090/fila |
| Painel da Evolution | http://localhost:8081/manager (API Key = `EVOLUTION_API_KEY` do `.env`) |

```bash
scripts/painel-servico.sh status       # o painel está rodando?
scripts/painel-servico.sh reiniciar    # depois de atualizar o código
scripts/painel-servico.sh logs         # se algo der errado
docker compose --profile whatsapp up -d   # sobe motor + Evolution (ou docker-compose, com hífen, no Compose antigo)
python3 painel/test_painel.py          # testes do painel
```

Detalhes técnicos da integração estão na seção "WhatsApp pela Evolution API" do [Guia técnico](GUIA-TECNICO.md#whatsapp-pela-evolution-api).
