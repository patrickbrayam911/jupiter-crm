# Arquitetura

## Ideia central
Em vez de "quer um site?", o primeiro contato entrega **uma auditoria grátis** do negócio (perfil no Google, site, velocidade, presença online) com nota e 3 problemas concretos. O lead percebe valor antes de qualquer venda, e a auditoria também mostra na prática a automação com IA que vendemos.

## Visão geral

```
                    ┌──────────── NUVEM (grátis) ────────────┐
 Orgânico (posts) ─►│ Landing page "Auditoria grátis"        │
                    │ (Cloudflare Pages / Vercel)            │
                    └───────────────┬────────────────────────┘
                                    │ webhook (HTTPS)
                       Tailscale Funnel
                                    │
 ┌──────────────────────── NOTEBOOK (servidor 24h) ───────────────────────┐
 │                                                                         │
 │  Leads do scraping ─► n8n ──► MÁQUINA DE AUDITORIA ──► CRM (existente)  │
 │  (Google Maps)         │        ├ dados Google Maps      (nicho, nota,  │
 │                        │        ├ Google PageSpeed API    origem)       │
 │                        │        └ IA (Gemini, grátis)                   │
 │                        │                                                │
 │                        └──► Evolution API (WhatsApp, chip separado)     │
 │                               └ agente qualificador ─► agenda reunião   │
 └─────────────────────────────────────────────────────────────────────────┘
```

## Componentes

| # | Componente | Ferramenta | Onde | Custo |
|---|---|---|---|---|
| 1 | Orquestração | n8n auto-hospedado | Notebook (Docker) | 0 |
| 2 | Acesso externo | Tailscale Funnel (URL fixa *.ts.net) | Notebook | 0 |
| 3 | WhatsApp | Evolution API, **chip dedicado** | Notebook (Docker) | 0 (chip) |
| 4 | IA | Gemini API (camada gratuita) | Nuvem | 0 |
| 5 | Dados técnicos de sites | Google PageSpeed Insights API | Nuvem | 0 |
| 6 | Landing page | Cloudflare Pages ou Vercel | Nuvem | 0 |
| 7 | CRM | CRM já existente do dono | Notebook | 0 |
| 8 | Backup | Pasta sincronizada (Drive/OneDrive) | Notebook → nuvem | 0 |

## Fluxos

**A. Abordagem morna (começa primeiro)**
1. Lead do scraping entra no n8n (nome, telefone, site, link do Maps, nicho).
2. A Máquina de Auditoria gera o relatório (página web ou PDF) e salva no CRM: nicho, nota, link da auditoria, origem `scraping`.
3. **O dono revisa** e envia manualmente, ou com aprovação um a um, de 10 a 20 por dia. Nada de disparo em massa.

**B. Entrada orgânica**
1. Post ("Analisei 10 clínicas de [cidade]...") leva à landing page.
2. O formulário chama o webhook do n8n, que gera a auditoria e envia pelo WhatsApp e/ou e-mail.
3. Lead salvo no CRM com origem `organico`.

**C. Qualificação**
1. Quem responde no WhatsApp conversa com o agente de IA: segmento, se tem site, urgência, faixa de orçamento.
2. Nota do lead: **quente** → link de agenda; **morno** → follow-up D+1/D+3/D+7; **frio** → só conteúdo.
3. Tudo registrado no CRM.

**D. Ranking de nichos (semanal)**
Com base no CRM (taxa de fechamento, ticket, ciclo, taxa de resposta à auditoria), define em quais nichos focar a semana seguinte.

## Regras de dados
- Todo lead tem **nicho, origem, nota e status**. Sem isso o ranking não funciona.
- Dados de scraping servem para auditoria e contato individual. **Nunca** subir listas raspadas como público personalizado em plataformas de anúncio (LGPD e regras das plataformas).
- Todo lead pode pedir para sair; o pedido é registrado no CRM e respeitado.

## Riscos conhecidos
| Risco | Mitigação |
|---|---|
| Notebook desliga, suspende ou reinicia | Configurar energia e updates; serviços com reinício automático; landing page na nuvem |
| Chip do WhatsApp banido (Evolution não é API oficial) | Chip separado, volume baixo, mensagens personalizadas; plano B: WhatsApp Cloud API oficial |
| Limite da camada grátis do Gemini | Fila no n8n com ritmo controlado; registrar consumo |
| Perda de dados | Backup diário com 7 dias de retenção e teste de restauração |
| Conflito com o CRM ou o outro projeto | Levantar portas antes; nunca alterar o que existe |
