# Landing "Análise grátis"

Página: **https://sua-landing.pages.dev**, no Cloudflare Pages, plano gratuito, projeto `sua-landing`.

## Como funciona

1. O visitante preenche nome do negócio, cidade, WhatsApp e o consentimento LGPD. Ramo, site e Instagram são opcionais. Depois passa pelo Turnstile.
2. A página envia um `POST` para `/webhook/landing` pelo Funnel. O formato é `text/plain`, para evitar a consulta prévia de CORS. O n8n só aceita a origem `https://sua-landing.pages.dev`.
3. O workflow **Landing** (`workflows/landing.json`, gerado por `infra/gerar-landing.py`) confere, nesta ordem:
   - o formulário;
   - o Turnstile;
   - o limite de 1 pedido por WhatsApp a cada 24 h;
   - o limite diário (`landing_config.limite_dia`, padrão 30).

   Em seguida responde `{ok, pedido}` na hora.
4. Em segundo plano, o workflow:
   - busca `nome + cidade` no gmaps-scraper;
   - escolhe o resultado cujo título tenha pelo menos metade das palavras do nome pedido (se nenhum tiver, considera "não encontrado");
   - gera a auditoria;
   - cria o lead no CRM com origem `landing` (se o número já existe, reaproveita o lead);
   - grava a nota no lead;
   - cria um rascunho do tipo `resposta` para o dono aprovar.
5. A página consulta `/webhook/landing-status?pedido=` a cada 5 s e mostra o botão "Ver minha análise" quando o pedido fica `pronto`. Isso leva de 40 s a 2 min.

## Configuração

| O quê | Onde |
|---|---|
| Chave pública do Turnstile | `landing/index.html` (`data-sitekey`) |
| Chave secreta do Turnstile | `infra/.env` (`TURNSTILE_SECRET`) e `landing_config.turnstile_secret` (o n8n bloqueia `$env`) |
| Limite diário | `UPDATE landing_config SET limite_dia = N` |
| WhatsApp do botão | `infra/.env` (`LANDING_WHATSAPP`); `infra/publicar-landing.sh` preenche ao publicar |
| Fontes e imagem de compartilhamento | `landing/fontes/` e `landing/capa.jpg`, servidas pela própria página |
| Pedidos | tabela `pedidos_landing` (estado `gerando`/`pronto`/`erro`) |

## Publicar uma mudança na página

```bash
infra/publicar-landing.sh   # usa LANDING_WHATSAPP do infra/.env
```

Não use `--force` nem `wrangler pages project create`: o projeto já existe.

## Testar o workflow sem o Turnstile real

```bash
docker exec boole-postgres psql -U boole -d boole -c "UPDATE landing_config SET turnstile_secret='1x0000000000000000000000000000000AA'"
infra/testar-workflow.sh workflows/landing.json landing '{"nome":"...","cidade":"Curitiba","whatsapp":"41...","consentimento":true,"turnstile":"x"}'
# depois, volte a chave real (TURNSTILE_SECRET do infra/.env)
```

## Quando o negócio não está no Maps

A auditoria:
- marca os itens do Google como "não verificado";
- calcula a nota sobre os 6 pontos restantes;
- põe como primeiro problema "Não encontramos seu negócio no Google Maps";
- não cita o perfil do Google nos outros itens.
