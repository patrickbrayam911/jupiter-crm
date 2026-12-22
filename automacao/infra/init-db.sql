CREATE DATABASE evolution;
CREATE DATABASE boole;

\connect boole

CREATE TABLE IF NOT EXISTS auditorias (
  id BIGSERIAL PRIMARY KEY,
  token TEXT NOT NULL UNIQUE,
  lead_id TEXT,
  entrada JSONB NOT NULL,
  coleta JSONB NOT NULL,
  nota NUMERIC(3,1) NOT NULL,
  problemas JSONB NOT NULL,
  texto TEXT NOT NULL,
  completa BOOLEAN NOT NULL DEFAULT TRUE,
  criada_em TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS abordagens (
  id BIGSERIAL PRIMARY KEY,
  lead_id TEXT NOT NULL,
  auditoria_id BIGINT REFERENCES auditorias (id),
  rascunho_id TEXT,
  tipo TEXT NOT NULL CHECK (tipo IN ('primeiro', 'link')),
  estado TEXT NOT NULL CHECK (estado IN ('simulado', 'rascunho', 'enviada', 'pulado')),
  motivo TEXT NOT NULL DEFAULT '',
  texto TEXT,
  criada_em TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_abordagens_lead_tipo ON abordagens (lead_id, tipo);
CREATE INDEX IF NOT EXISTS idx_abordagens_estado ON abordagens (estado);

CREATE TABLE IF NOT EXISTS abordagem_config (
  id BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (id),
  por_dia INTEGER NOT NULL DEFAULT 10 CHECK (por_dia BETWEEN 1 AND 15),
  simular BOOLEAN NOT NULL DEFAULT TRUE
);

INSERT INTO abordagem_config (id) VALUES (TRUE) ON CONFLICT (id) DO NOTHING;
CREATE UNIQUE INDEX IF NOT EXISTS uq_abordagens_primeiro_lead
  ON abordagens (lead_id, tipo)
  WHERE tipo = 'primeiro' AND estado IN ('rascunho', 'enviada');
CREATE UNIQUE INDEX IF NOT EXISTS uq_abordagens_link_lead
  ON abordagens (lead_id, tipo)
  WHERE tipo = 'link' AND estado IN ('rascunho', 'enviada');

CREATE INDEX IF NOT EXISTS idx_auditorias_lead_id ON auditorias (lead_id);
CREATE INDEX IF NOT EXISTS idx_auditorias_criada_em ON auditorias (criada_em DESC);
CREATE INDEX IF NOT EXISTS idx_auditorias_completa ON auditorias (completa);

-- O schema completo também está em infra/schema.sql para aplicação em bases existentes.
-- Fim da inicialização.
-- Passo 3: pedidos da landing page "Auditoria grátis"
CREATE TABLE IF NOT EXISTS landing_config (
  id boolean PRIMARY KEY DEFAULT true CHECK (id),
  turnstile_secret text NOT NULL DEFAULT '',   -- preenchido à mão a partir de infra/.env (TURNSTILE_SECRET); nunca no git
  limite_dia integer NOT NULL DEFAULT 30
);
INSERT INTO landing_config (id) VALUES (true) ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS pedidos_landing (
  id text PRIMARY KEY,
  criado_em timestamptz NOT NULL DEFAULT now(),
  whatsapp text NOT NULL,
  nome text NOT NULL,
  cidade text NOT NULL,
  estado text NOT NULL DEFAULT 'gerando' CHECK (estado IN ('gerando', 'pronto', 'erro')),
  auditoria_token text,
  lead_id text,
  maps_encontrado boolean,
  erro text,
  ip text
);
CREATE INDEX IF NOT EXISTS ix_pedidos_landing_whatsapp ON pedidos_landing (whatsapp, criado_em);

-- Passo 4a: agente qualificador (simulador)
CREATE TABLE IF NOT EXISTS qualificacao_config (
  id boolean PRIMARY KEY DEFAULT true CHECK (id),
  -- dias: 1 = segunda ... 5 = sexta; horários de Brasília
  disponibilidade jsonb NOT NULL DEFAULT '{"dias":[1,2,3,4,5],"inicio":"09:00","fim":"18:00","duracao_min":30,"antecedencia_dias":1,"oferecer":3}',
  faixa_minima integer NOT NULL DEFAULT 600,      -- investimento mínimo (R$) que conta como "tem orçamento"
  prazo_max_dias integer NOT NULL DEFAULT 30,     -- quer começar em até N dias = "tem pressa"
  servicos text NOT NULL DEFAULT '',              -- o que a ASTRO vende e as faixas de preço; vazio = o agente não cita valores
  token_teste text NOT NULL DEFAULT ''            -- protege a página do simulador; gerado no banco, nunca no git
);
INSERT INTO qualificacao_config (id) VALUES (true) ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS conversas_teste (
  id text PRIMARY KEY,
  criada_em timestamptz NOT NULL DEFAULT now(),
  atualizada_em timestamptz NOT NULL DEFAULT now(),
  cenario text NOT NULL DEFAULT '',
  auditoria_token text,
  mensagens jsonb NOT NULL DEFAULT '[]',          -- [{de: 'agente'|'lead', texto, t}]
  dados jsonb NOT NULL DEFAULT '{}',              -- dados coletados + horários oferecidos
  classificacao text NOT NULL DEFAULT 'coletando' CHECK (classificacao IN ('coletando', 'quente', 'morno', 'frio')),
  motivo text NOT NULL DEFAULT '',
  fim boolean NOT NULL DEFAULT false,
  chamadas_ia integer NOT NULL DEFAULT 0,
  avaliacao integer CHECK (avaliacao BETWEEN 1 AND 5),
  comentario text
);

CREATE TABLE IF NOT EXISTS reunioes (
  id serial PRIMARY KEY,
  criada_em timestamptz NOT NULL DEFAULT now(),
  conversa_id text,
  lead_id text,
  inicio timestamptz NOT NULL,
  fim timestamptz NOT NULL,
  estado text NOT NULL DEFAULT 'confirmada' CHECK (estado IN ('proposta', 'confirmada', 'cancelada'))
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_reunioes_inicio ON reunioes (inicio) WHERE estado = 'confirmada';
