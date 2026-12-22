# Abordagem morna (workflow "Abordagem do dia")

Prepara o primeiro contato com leads do CRM a partir da auditoria. **Nunca envia mensagem.** No modo real, cria rascunhos no CRM, e o dono aprova um por um em **Prospecção → Aprovar envios**.

## Como funciona
1. Gatilhos: segunda a sexta às 8h, botão manual no editor e `POST /webhook/abordagem` (cabeçalho `X-Boole-Token`).
2. **Ler configuração e histórico** (uma consulta só): `por_dia`, `simular`, quantas abordagens já saíram hoje, leads já tratados e as auditorias completas dos últimos 7 dias.
3. **Buscar candidatos no CRM:** `GET /api/candidatos?tipo=primeiro&n=30` (ordem de prioridade do CRM).
4. **Selecionar candidatos:** tira os leads já tratados. Para quando já houver `por_dia` abordagens no dia.
5. Para cada lead, um por vez:
   - confere se ainda há vaga no dia (senão, encerra);
   - usa a auditoria mais recente do lead, se for **completa** e tiver até 7 dias; senão, gera uma nova chamando o webhook da auditoria pelo endereço interno `http://127.0.0.1:5678`;
   - monta o texto com um dos 3 modelos fixos e o gancho do 1º problema, sem IA;
   - simulação: grava `simulado`. Modo real: cria o rascunho no CRM e grava `rascunho` com o `rascunho_id`;
   - pula, com motivo gravado, quando a auditoria sai incompleta, falha, o gancho não está mapeado ou o CRM recusa.

O `motivo` do rascunho (só o dono vê) começa pelo link da auditoria: `<link> · Auditoria <nota>/10 · <problemas>`.

## Configuração (sem reiniciar nada)
```sql
-- docker exec -it boole-postgres psql -U boole -d boole
UPDATE abordagem_config SET por_dia = 10;     -- 1 a 15 por dia
UPDATE abordagem_config SET simular = true;   -- true: só registra; false: cria rascunhos no CRM
```
Antes de mudar para `simular = false`, apague as simulações, senão esses leads seriam pulados como já tratados:
```sql
DELETE FROM abordagens WHERE estado = 'simulado';
```

## Quem não entra de novo
- Lead com abordagem `rascunho` ou `enviada` (para sempre).
- Lead com `simulado` (só enquanto a simulação estiver ligada).
- Lead pulado por **auditoria incompleta** (por 7 dias). Outros pulos (falha de rede, CRM recusou) são tentados de novo no dia seguinte.

## Testar
```bash
infra/testar-workflow.sh workflows/abordagem-morna.json abordagem
```
Veja `docs/N8N-REGRAS.md`. Conferência no banco:
```sql
SELECT a.id, a.estado, a.lead_id = au.lead_id AS bate, a.motivo, a.texto
FROM abordagens a LEFT JOIN auditorias au ON au.id = a.auditoria_id ORDER BY a.id DESC LIMIT 20;
```

## Desligar
No editor do n8n, desative o workflow "Abordagem do dia". Ou, para só parar de criar rascunhos, `UPDATE abordagem_config SET simular = true;`.

## Segundo rascunho: o link da auditoria (workflow "Link da auditoria")
- Roda a cada 15 min, de segunda a sexta, das 8h às 19h (e por `POST /webhook/abordagem-link`, para teste). Fonte: `infra/gerar-abordagem-link.py`.
- Lê as abordagens `primeiro` em `rascunho`/`enviada` que ainda não têm linha `link` e consulta cada lead no CRM.
- Lead que saiu de `novo`: a abordagem passa de `rascunho` para `enviada` (o dono aprovou o envio).
- Lead em `respondeu` e não bloqueado: cria no CRM um rascunho `resposta` com texto fixo e o link da auditoria, e grava a linha `link`. Um por lead, nunca repete (nem se o dono descartar).
- O motivo lembra o dono de ler a resposta antes: se o lead pediu para parar ou não tem interesse, descarte.
