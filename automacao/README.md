# Automação do JUPITER (n8n)

O que acontece em volta do painel, sem enviar o primeiro contato sozinho:

| Fluxo | O que faz |
|---|---|
| `auditoria.json` | Dá uma nota de 0 a 10 ao negócio (Google, site, velocidade, Instagram) e serve a página com o resultado |
| `abordagem-morna.json` | Prepara os rascunhos de primeiro contato do dia a partir da auditoria |
| `abordagem-link.json` | Quando o lead responde, prepara o rascunho com o link da auditoria |
| `agente-whatsapp.json` | Conversa com quem respondeu, qualifica e marca a reunião |
| `qualificador.json` | Simulador do agente, para testar a conversa sem WhatsApp |
| `landing.json` | Recebe os pedidos da página de captação |
| `ranking.json` · `posts.json` · `painel.json` | Ranking de nichos, rascunhos de post e painel da semana |

**A IA não decide:** nota, problemas, classificação do lead e horários são regra no código. A IA só escreve o texto.
**Quem envia é você:** o fluxo cria rascunhos e o painel pede a sua aprovação.

- [Arquitetura](docs/ARQUITETURA.md) · [Abordagem](docs/ABORDAGEM.md) · [Landing](docs/LANDING.md) · [Regras do n8n](docs/N8N-REGRAS.md)
- [Contrato entre a automação e o painel](../docs/API-BOOLE.md) ("BOOLE" é o nome interno da automação)

## Para rodar

1. Copie `infra/.env.example` para `infra/.env` e preencha.
2. `docker compose -f infra/docker-compose.yml up -d` e aplique `infra/schema.sql` no banco `boole`.
3. Troque `seu-servidor.example.ts.net` e `sua-landing` pelos seus endereços e a chave de teste do Turnstile pela sua.
4. Crie no n8n as credenciais citadas nos fluxos e importe os arquivos de `workflows/`.
