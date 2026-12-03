-- V2.25_01. PENDIENTE DE APROBACIÓN. Ejecutar por un DBA, no por el proceso web.
-- Requiere el esquema base de Five Minutes. Cada cambio nuevo tiene inversa registrada.
BEGIN;
SET LOCAL search_path = public, pg_catalog;
SET LOCAL lock_timeout = '5s';

CREATE SCHEMA fivemin_v225_reversion;
REVOKE ALL ON SCHEMA fivemin_v225_reversion FROM PUBLIC;
DO $$
DECLARE r name;
BEGIN
    FOR r IN SELECT DISTINCT roles.rolname FROM pg_namespace n
             CROSS JOIN LATERAL aclexplode(n.nspacl) a JOIN pg_roles roles ON roles.oid = a.grantee
             WHERE n.nspname = 'fivemin_v225_reversion' AND a.grantee <> n.nspowner
    LOOP
        EXECUTE format('REVOKE ALL ON SCHEMA fivemin_v225_reversion FROM %I', r);
    END LOOP;
END $$;
CREATE TABLE fivemin_v225_reversion.esquema (
    orden bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sentencia text NOT NULL,
    tabla_nueva name
);
REVOKE ALL ON TABLE fivemin_v225_reversion.esquema FROM PUBLIC;

CREATE OR REPLACE FUNCTION pg_temp.registrar_tabla(tabla name) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    IF to_regclass(format('public.%I', tabla)) IS NULL THEN
        INSERT INTO fivemin_v225_reversion.esquema(sentencia, tabla_nueva)
        VALUES (format('DROP TABLE public.%I RESTRICT', tabla), tabla);
    END IF;
END $$;

CREATE OR REPLACE FUNCTION pg_temp.registrar_indice(indice name) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    IF to_regclass(format('public.%I', indice)) IS NULL THEN
        INSERT INTO fivemin_v225_reversion.esquema(sentencia)
        VALUES (format('DROP INDEX public.%I RESTRICT', indice));
    END IF;
END $$;

CREATE OR REPLACE FUNCTION pg_temp.registrar_columna(tabla name, columna name) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_attribute
                   WHERE attrelid = to_regclass(format('public.%I', tabla))
                     AND attname = columna AND NOT attisdropped) THEN
        INSERT INTO fivemin_v225_reversion.esquema(sentencia)
        VALUES (format('ALTER TABLE public.%I DROP COLUMN %I RESTRICT', tabla, columna));
    END IF;
END $$;

SELECT pg_temp.registrar_tabla('inventario_historico');
CREATE TABLE IF NOT EXISTS inventario_historico (
    id SERIAL PRIMARY KEY,
    producto_id INTEGER NOT NULL REFERENCES productos(id) ON DELETE CASCADE,
    fecha_inventario DATE NOT NULL,
    inventario_eur DOUBLE PRECISION NOT NULL DEFAULT 0,
    unidades_inventario INTEGER NOT NULL DEFAULT 0,
    CONSTRAINT uq_inventario_historico_producto_fecha UNIQUE (producto_id, fecha_inventario)
);

SELECT pg_temp.registrar_indice('ix_inventario_historico_producto_fecha');
CREATE INDEX IF NOT EXISTS ix_inventario_historico_producto_fecha
ON inventario_historico (producto_id, fecha_inventario);

SELECT pg_temp.registrar_indice('ix_inventario_historico_fecha');
CREATE INDEX IF NOT EXISTS ix_inventario_historico_fecha
ON inventario_historico (fecha_inventario);

SELECT pg_temp.registrar_columna('productos', 'marca');
ALTER TABLE productos ADD COLUMN IF NOT EXISTS marca VARCHAR;

SELECT pg_temp.registrar_columna('productos', 'familia_marca');
ALTER TABLE productos ADD COLUMN IF NOT EXISTS familia_marca VARCHAR;

SELECT pg_temp.registrar_columna('productos', 'product_manager');
ALTER TABLE productos ADD COLUMN IF NOT EXISTS product_manager VARCHAR;

SELECT pg_temp.registrar_columna('productos', 'seccion');
ALTER TABLE productos ADD COLUMN IF NOT EXISTS seccion VARCHAR;

SELECT pg_temp.registrar_tabla('clientes');
CREATE TABLE IF NOT EXISTS clientes (
    id SERIAL PRIMARY KEY,
    empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    cliente_pk VARCHAR(120) NOT NULL,
    nombre VARCHAR(255) NOT NULL,
    tipo_cliente VARCHAR(120),
    comercial_cliente VARCHAR(255),
    CONSTRAINT uq_clientes_empresa_cliente_pk UNIQUE (empresa_id, cliente_pk)
);

SELECT pg_temp.registrar_columna('ventas_historicas', 'margen_bruto_eur');
ALTER TABLE ventas_historicas ADD COLUMN IF NOT EXISTS margen_bruto_eur DOUBLE PRECISION NOT NULL DEFAULT 0;

SELECT pg_temp.registrar_columna('ventas_historicas', 'margen_destino_eur');
ALTER TABLE ventas_historicas ADD COLUMN IF NOT EXISTS margen_destino_eur DOUBLE PRECISION NOT NULL DEFAULT 0;

SELECT pg_temp.registrar_columna('ventas_historicas', 'cliente_id');
ALTER TABLE ventas_historicas ADD COLUMN IF NOT EXISTS cliente_id INTEGER REFERENCES clientes(id) ON DELETE SET NULL;

SELECT pg_temp.registrar_columna('ventas_historicas', 'comercial_factura');
ALTER TABLE ventas_historicas ADD COLUMN IF NOT EXISTS comercial_factura VARCHAR(255);

SELECT pg_temp.registrar_tabla('producto_metricas');
CREATE TABLE IF NOT EXISTS producto_metricas (
    producto_id INTEGER PRIMARY KEY REFERENCES productos(id),
    abc VARCHAR, xyz VARCHAR, matriz_abc VARCHAR,
    dias_cobertura INTEGER, riesgo_rotura BOOLEAN DEFAULT FALSE
);

SELECT pg_temp.registrar_indice('ix_clientes_empresa_id');
CREATE INDEX IF NOT EXISTS ix_clientes_empresa_id ON clientes (empresa_id);

SELECT pg_temp.registrar_indice('ix_ventas_historicas_cliente_id');
CREATE INDEX IF NOT EXISTS ix_ventas_historicas_cliente_id ON ventas_historicas (cliente_id);

SELECT pg_temp.registrar_tabla('agent_signals');
CREATE TABLE IF NOT EXISTS agent_signals (
    id SERIAL PRIMARY KEY, empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    agente VARCHAR(40) NOT NULL, detector VARCHAR(120) NOT NULL,
    entidad_tipo VARCHAR(40), entidad_id VARCHAR(255), periodo_inicio DATE, periodo_fin DATE,
    severidad SMALLINT NOT NULL DEFAULT 1, impacto_eur DOUBLE PRECISION NOT NULL DEFAULT 0,
    impacto_tipo VARCHAR(20) NOT NULL DEFAULT 'en_riesgo', impacto_ponderado_eur DOUBLE PRECISION NOT NULL DEFAULT 0,
    naturaleza VARCHAR(20) NOT NULL DEFAULT 'riesgo',
    confianza DOUBLE PRECISION NOT NULL DEFAULT 0, valor_actual DOUBLE PRECISION,
    valor_esperado DOUBLE PRECISION, desviacion DOUBLE PRECISION, evidencia TEXT NOT NULL DEFAULT '{}',
    fingerprint VARCHAR(64) NOT NULL, estado VARCHAR(20) NOT NULL DEFAULT 'nueva',
    primera_deteccion TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ultima_deteccion TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_agent_signals_empresa_fingerprint UNIQUE (empresa_id, fingerprint)
);

SELECT pg_temp.registrar_indice('ix_agent_signals_empresa_estado');
CREATE INDEX IF NOT EXISTS ix_agent_signals_empresa_estado ON agent_signals (empresa_id, estado);

SELECT pg_temp.registrar_columna('agent_signals', 'impacto_tipo');
ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS impacto_tipo VARCHAR(20) NOT NULL DEFAULT 'en_riesgo';

SELECT pg_temp.registrar_columna('agent_signals', 'impacto_ponderado_eur');
ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS impacto_ponderado_eur DOUBLE PRECISION NOT NULL DEFAULT 0;

SELECT pg_temp.registrar_columna('agent_signals', 'naturaleza');
ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS naturaleza VARCHAR(20) NOT NULL DEFAULT 'riesgo';

SELECT pg_temp.registrar_columna('agent_signals', 'episodio_id');
ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS episodio_id INTEGER;

SELECT pg_temp.registrar_columna('agent_signals', 'descartada_por');
ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS descartada_por INTEGER;

SELECT pg_temp.registrar_columna('agent_signals', 'descartada_motivo');
ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS descartada_motivo TEXT;

SELECT pg_temp.registrar_columna('agent_signals', 'descartada_en');
ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS descartada_en TIMESTAMP;

SELECT pg_temp.registrar_columna('agent_signals', 'office_status');
ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS office_status VARCHAR(20) NOT NULL DEFAULT 'abierta';

SELECT pg_temp.registrar_columna('agent_signals', 'office_owner');
ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS office_owner VARCHAR(255);

SELECT pg_temp.registrar_tabla('agent_episodes');
CREATE TABLE IF NOT EXISTS agent_episodes (
    id SERIAL PRIMARY KEY, empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    fingerprint VARCHAR(64) NOT NULL, titulo VARCHAR(500) NOT NULL,
    entidad_tipo VARCHAR(40), entidad_id VARCHAR(255), severidad_max SMALLINT NOT NULL DEFAULT 1,
    impacto_realizado_eur DOUBLE PRECISION NOT NULL DEFAULT 0,
    impacto_en_riesgo_eur DOUBLE PRECISION NOT NULL DEFAULT 0,
    impacto_capital_eur DOUBLE PRECISION NOT NULL DEFAULT 0,
    impacto_ponderado_eur DOUBLE PRECISION NOT NULL DEFAULT 0,
    estado VARCHAR(20) NOT NULL DEFAULT 'abierto',
    primera_deteccion TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ultima_deteccion TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_agent_episodes_empresa_fingerprint UNIQUE (empresa_id, fingerprint),
    CONSTRAINT ck_agent_episodes_estado CHECK (estado IN ('abierto', 'resuelto', 'descartado'))
);

SELECT pg_temp.registrar_tabla('agent_signal_links');
CREATE TABLE IF NOT EXISTS agent_signal_links (
    id SERIAL PRIMARY KEY, empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    signal_origen_id INTEGER NOT NULL REFERENCES agent_signals(id) ON DELETE CASCADE,
    signal_destino_id INTEGER NOT NULL REFERENCES agent_signals(id) ON DELETE CASCADE,
    tipo_relacion VARCHAR(20) NOT NULL, regla VARCHAR(120) NOT NULL,
    solape_dias INTEGER NOT NULL DEFAULT 0, detalle TEXT NOT NULL DEFAULT '{}',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_agent_signal_links_rule UNIQUE (empresa_id, signal_origen_id, signal_destino_id, regla),
    CONSTRAINT ck_agent_signal_links_tipo CHECK (tipo_relacion IN ('explica', 'agrava', 'duplica', 'contradice'))
);

SELECT pg_temp.registrar_tabla('agent_signal_feedback');
CREATE TABLE IF NOT EXISTS agent_signal_feedback (
    id SERIAL PRIMARY KEY, empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id), signal_id INTEGER NOT NULL REFERENCES agent_signals(id) ON DELETE CASCADE,
    veredicto VARCHAR(20) NOT NULL, motivo TEXT, created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_agent_signal_feedback_veredicto CHECK (veredicto IN ('util', 'ya_conocida', 'no_accionable', 'falso_positivo'))
);

SELECT pg_temp.registrar_tabla('agent_decisions');
CREATE TABLE IF NOT EXISTS agent_decisions (
    id SERIAL PRIMARY KEY, empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    episodio_id INTEGER REFERENCES agent_episodes(id) ON DELETE SET NULL,
    signal_id INTEGER REFERENCES agent_signals(id) ON DELETE SET NULL,
    titulo VARCHAR(500) NOT NULL, descripcion TEXT NOT NULL DEFAULT '',
    responsable VARCHAR(255) NOT NULL DEFAULT 'Sin asignar',
    metrica_objetivo VARCHAR(500) NOT NULL DEFAULT 'Sin métrica definida', valor_objetivo DOUBLE PRECISION,
    horizonte_fecha DATE NOT NULL, origen VARCHAR(20) NOT NULL, estado VARCHAR(20) NOT NULL DEFAULT 'propuesta',
    resultado_texto TEXT, creada_por INTEGER REFERENCES usuarios(id),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, cerrada_en TIMESTAMP,
    CONSTRAINT ck_agent_decisions_origen CHECK (origen IN ('ceo', 'usuario')),
    CONSTRAINT ck_agent_decisions_estado CHECK (estado IN ('propuesta', 'aceptada', 'en_curso', 'completada', 'descartada'))
);

SELECT pg_temp.registrar_indice('ix_agent_signals_empresa_impacto_ponderado');
CREATE INDEX IF NOT EXISTS ix_agent_signals_empresa_impacto_ponderado ON agent_signals (empresa_id, impacto_ponderado_eur DESC);

SELECT pg_temp.registrar_indice('ix_agent_signals_empresa_naturaleza');
CREATE INDEX IF NOT EXISTS ix_agent_signals_empresa_naturaleza ON agent_signals (empresa_id, naturaleza);

SELECT pg_temp.registrar_indice('ix_agent_signal_links_empresa');
CREATE INDEX IF NOT EXISTS ix_agent_signal_links_empresa ON agent_signal_links (empresa_id);

SELECT pg_temp.registrar_indice('ix_agent_episodes_empresa_estado');
CREATE INDEX IF NOT EXISTS ix_agent_episodes_empresa_estado ON agent_episodes (empresa_id, estado);

SELECT pg_temp.registrar_indice('ix_agent_decisions_empresa_estado');
CREATE INDEX IF NOT EXISTS ix_agent_decisions_empresa_estado ON agent_decisions (empresa_id, estado);

SELECT pg_temp.registrar_tabla('empresa_reglas_negocio');
CREATE TABLE IF NOT EXISTS empresa_reglas_negocio (
    id SERIAL PRIMARY KEY, empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    clave VARCHAR(80) NOT NULL, ambito_tipo VARCHAR(20), ambito_id VARCHAR(255),
    valor_num DOUBLE PRECISION, valor_texto VARCHAR(255), valor_json TEXT,
    vigente_desde DATE NOT NULL, vigente_hasta DATE,
    actualizado_por INTEGER REFERENCES usuarios(id), updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_regla_negocio_vigencia UNIQUE (empresa_id, clave, ambito_tipo, ambito_id, vigente_desde),
    CONSTRAINT ck_regla_negocio_clave CHECK (clave IN ('lead_time_dias', 'margen_objetivo_pct', 'cliente_estrategico', 'sku_discontinuado', 'familia_estacional', 'umbral_detector')),
    CONSTRAINT ck_regla_negocio_ambito CHECK (ambito_tipo IN ('empresa', 'familia', 'sku', 'cliente', 'comercial'))
);

SELECT pg_temp.registrar_indice('ix_reglas_negocio_empresa_clave');
CREATE INDEX IF NOT EXISTS ix_reglas_negocio_empresa_clave ON empresa_reglas_negocio (empresa_id, clave);

SELECT pg_temp.registrar_tabla('usuario_onboarding');
CREATE TABLE IF NOT EXISTS usuario_onboarding (
    id SERIAL PRIMARY KEY, usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
    empresa_id INTEGER NOT NULL REFERENCES empresas(id), flujo VARCHAR(80) NOT NULL,
    estado VARCHAR(20) NOT NULL DEFAULT 'pendiente', paso_ultimo INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_usuario_onboarding_flujo UNIQUE (usuario_id, empresa_id, flujo),
    CONSTRAINT ck_usuario_onboarding_estado CHECK (estado IN ('pendiente', 'completado', 'saltado'))
);

SELECT pg_temp.registrar_tabla('usuario_onboarding_eventos');
CREATE TABLE IF NOT EXISTS usuario_onboarding_eventos (
    id SERIAL PRIMARY KEY, onboarding_id INTEGER NOT NULL REFERENCES usuario_onboarding(id) ON DELETE CASCADE,
    evento VARCHAR(30) NOT NULL, paso INTEGER, detalle VARCHAR(500),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

SELECT pg_temp.registrar_indice('ix_usuario_onboarding_usuario_flujo');
CREATE INDEX IF NOT EXISTS ix_usuario_onboarding_usuario_flujo ON usuario_onboarding (usuario_id, empresa_id, flujo);

SELECT pg_temp.registrar_tabla('copilot_chats');
CREATE TABLE IF NOT EXISTS copilot_chats (
	id SERIAL NOT NULL,
	usuario_id INTEGER NOT NULL,
	titulo VARCHAR NOT NULL,
	contexto_analitico TEXT NOT NULL,
	creado_en TIMESTAMP WITHOUT TIME ZONE,
	actualizado_en TIMESTAMP WITHOUT TIME ZONE,
	PRIMARY KEY (id),
	FOREIGN KEY(usuario_id) REFERENCES usuarios (id)
);

SELECT pg_temp.registrar_indice('ix_copilot_chats_id');
CREATE INDEX IF NOT EXISTS ix_copilot_chats_id ON copilot_chats (id);

SELECT pg_temp.registrar_tabla('copilot_messages');
CREATE TABLE IF NOT EXISTS copilot_messages (
	id SERIAL NOT NULL,
	chat_id INTEGER NOT NULL,
	rol VARCHAR NOT NULL,
	contenido VARCHAR NOT NULL,
	creado_en TIMESTAMP WITHOUT TIME ZONE,
	PRIMARY KEY (id),
	FOREIGN KEY(chat_id) REFERENCES copilot_chats (id)
);

SELECT pg_temp.registrar_indice('ix_copilot_messages_id');
CREATE INDEX IF NOT EXISTS ix_copilot_messages_id ON copilot_messages (id);

SELECT pg_temp.registrar_tabla('copilot_turns');
CREATE TABLE IF NOT EXISTS copilot_turns (
	usuario_id INTEGER NOT NULL,
	request_id VARCHAR(36) NOT NULL,
	chat_id INTEGER NOT NULL,
	pregunta_id INTEGER NOT NULL,
	respuesta_id INTEGER,
	opciones TEXT NOT NULL,
	PRIMARY KEY (usuario_id, request_id),
	FOREIGN KEY(usuario_id) REFERENCES usuarios (id),
	FOREIGN KEY(chat_id) REFERENCES copilot_chats (id) ON DELETE CASCADE,
	FOREIGN KEY(pregunta_id) REFERENCES copilot_messages (id) ON DELETE CASCADE,
	FOREIGN KEY(respuesta_id) REFERENCES copilot_messages (id) ON DELETE CASCADE
);

SELECT pg_temp.registrar_indice('ix_copilot_turns_chat_id');
CREATE INDEX IF NOT EXISTS ix_copilot_turns_chat_id ON copilot_turns (chat_id);

SELECT pg_temp.registrar_tabla('copilot_turn_metrics');
CREATE TABLE IF NOT EXISTS copilot_turn_metrics (
	pregunta_id INTEGER NOT NULL,
	respuesta_id INTEGER,
	ruta VARCHAR(16) NOT NULL,
	modelo_efectivo VARCHAR(100),
	esfuerzo VARCHAR(16),
	tokens_entrada INTEGER,
	tokens_cacheados INTEGER,
	tokens_salida INTEGER,
	servicio_narracion VARCHAR(16),
	coste_narracion_usd FLOAT,
	decision_router TEXT,
	origen_turno VARCHAR(16),
	empresa_turno_id INTEGER,
	primera_tarjeta_ms INTEGER,
	total_ms INTEGER NOT NULL,
	reformulo_60s BOOLEAN NOT NULL,
	valoracion VARCHAR(4),
	motivo VARCHAR(32),
	creado_en TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (pregunta_id),
	FOREIGN KEY(pregunta_id) REFERENCES copilot_messages (id) ON DELETE CASCADE,
	UNIQUE (respuesta_id),
	FOREIGN KEY(respuesta_id) REFERENCES copilot_messages (id) ON DELETE CASCADE
);

SELECT pg_temp.registrar_indice('ix_copilot_turn_metrics_creado_en');
CREATE INDEX IF NOT EXISTS ix_copilot_turn_metrics_creado_en ON copilot_turn_metrics (creado_en);

SELECT pg_temp.registrar_tabla('copilot_preguntas_no_reconocidas');
CREATE TABLE IF NOT EXISTS copilot_preguntas_no_reconocidas (
	pregunta_id INTEGER NOT NULL,
	texto_cifrado TEXT NOT NULL,
	usuario_hash VARCHAR(64) NOT NULL,
	creado_en TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (pregunta_id),
	FOREIGN KEY(pregunta_id) REFERENCES copilot_messages (id) ON DELETE CASCADE
);

SELECT pg_temp.registrar_indice('ix_copilot_preguntas_no_reconocidas_creado_en');
CREATE INDEX IF NOT EXISTS ix_copilot_preguntas_no_reconocidas_creado_en ON copilot_preguntas_no_reconocidas (creado_en);

SELECT pg_temp.registrar_tabla('copilot_preferencias');
CREATE TABLE IF NOT EXISTS copilot_preferencias (
	usuario_id INTEGER NOT NULL,
	empresa_id INTEGER NOT NULL,
	briefing_activo BOOLEAN NOT NULL,
	ultima_visita TIMESTAMP WITHOUT TIME ZONE,
	PRIMARY KEY (usuario_id, empresa_id),
	FOREIGN KEY(usuario_id) REFERENCES usuarios (id) ON DELETE CASCADE,
	FOREIGN KEY(empresa_id) REFERENCES empresas (id) ON DELETE CASCADE
);

SELECT pg_temp.registrar_tabla('copilot_vistas_fijadas');
CREATE TABLE IF NOT EXISTS copilot_vistas_fijadas (
	id SERIAL NOT NULL,
	usuario_id INTEGER NOT NULL,
	empresa_id INTEGER NOT NULL,
	origen_id INTEGER NOT NULL,
	contrato TEXT NOT NULL,
	creado_en TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_copilot_vista_origen UNIQUE (empresa_id, usuario_id, origen_id),
	FOREIGN KEY(usuario_id) REFERENCES usuarios (id) ON DELETE CASCADE,
	FOREIGN KEY(empresa_id) REFERENCES empresas (id) ON DELETE CASCADE
);

SELECT pg_temp.registrar_indice('ix_copilot_vistas_fijadas_usuario_id');
CREATE INDEX IF NOT EXISTS ix_copilot_vistas_fijadas_usuario_id ON copilot_vistas_fijadas (usuario_id);

SELECT pg_temp.registrar_tabla('usuario_permisos');
CREATE TABLE IF NOT EXISTS usuario_permisos (
	usuario_id INTEGER NOT NULL,
	secciones JSON NOT NULL,
	PRIMARY KEY (usuario_id),
	FOREIGN KEY(usuario_id) REFERENCES usuarios (id) ON DELETE CASCADE
);

SELECT pg_temp.registrar_tabla('usuario_permisos_eventos');
CREATE TABLE IF NOT EXISTS usuario_permisos_eventos (
	id SERIAL NOT NULL,
	empresa_id INTEGER NOT NULL,
	actor_id INTEGER NOT NULL,
	usuario_id INTEGER NOT NULL,
	anterior JSON NOT NULL,
	nuevo JSON NOT NULL,
	creado_en TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(empresa_id) REFERENCES empresas (id),
	FOREIGN KEY(actor_id) REFERENCES usuarios (id),
	FOREIGN KEY(usuario_id) REFERENCES usuarios (id)
);

SELECT pg_temp.registrar_tabla('agent_executions');
CREATE TABLE IF NOT EXISTS agent_executions (
	empresa_id INTEGER NOT NULL,
	run_id VARCHAR(36) NOT NULL,
	estado VARCHAR(24) NOT NULL,
	etapa VARCHAR(160) NOT NULL,
	agentes_json TEXT NOT NULL,
	inicio TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	actualizado_en TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	informe_id INTEGER,
	PRIMARY KEY (empresa_id),
	FOREIGN KEY(empresa_id) REFERENCES empresas (id)
);

SELECT pg_temp.registrar_tabla('agent_execution_runs');
CREATE TABLE IF NOT EXISTS agent_execution_runs (
	id SERIAL NOT NULL,
	empresa_id INTEGER NOT NULL,
	run_id VARCHAR(36) NOT NULL,
	estado VARCHAR(24) NOT NULL,
	etapa_final VARCHAR(160) NOT NULL,
	inicio TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	fin TIMESTAMP WITHOUT TIME ZONE,
	duracion_ms INTEGER,
	informe_id INTEGER,
	error_code VARCHAR(80),
	PRIMARY KEY (id),
	CONSTRAINT uq_agent_execution_run_company UNIQUE (empresa_id, run_id),
	FOREIGN KEY(empresa_id) REFERENCES empresas (id)
);

SELECT pg_temp.registrar_indice('ix_agent_execution_runs_empresa_id');
CREATE INDEX IF NOT EXISTS ix_agent_execution_runs_empresa_id ON agent_execution_runs (empresa_id);

SELECT pg_temp.registrar_indice('ix_agent_execution_runs_id');
CREATE INDEX IF NOT EXISTS ix_agent_execution_runs_id ON agent_execution_runs (id);

SELECT pg_temp.registrar_indice('ix_agent_execution_runs_run_id');
CREATE INDEX IF NOT EXISTS ix_agent_execution_runs_run_id ON agent_execution_runs (run_id);

SELECT pg_temp.registrar_tabla('agent_execution_members');
CREATE TABLE IF NOT EXISTS agent_execution_members (
	id SERIAL NOT NULL,
	empresa_id INTEGER NOT NULL,
	run_id VARCHAR(36) NOT NULL,
	agent_name VARCHAR(40) NOT NULL,
	estado VARCHAR(24) NOT NULL,
	etapa_final VARCHAR(160) NOT NULL,
	inicio TIMESTAMP WITHOUT TIME ZONE,
	fin TIMESTAMP WITHOUT TIME ZONE,
	duracion_ms INTEGER,
	error_code VARCHAR(80),
	PRIMARY KEY (id),
	CONSTRAINT uq_agent_execution_member UNIQUE (empresa_id, run_id, agent_name),
	FOREIGN KEY(empresa_id) REFERENCES empresas (id)
);

SELECT pg_temp.registrar_indice('ix_agent_execution_members_empresa_id');
CREATE INDEX IF NOT EXISTS ix_agent_execution_members_empresa_id ON agent_execution_members (empresa_id);

SELECT pg_temp.registrar_indice('ix_agent_execution_members_id');
CREATE INDEX IF NOT EXISTS ix_agent_execution_members_id ON agent_execution_members (id);

SELECT pg_temp.registrar_indice('ix_agent_execution_members_run_id');
CREATE INDEX IF NOT EXISTS ix_agent_execution_members_run_id ON agent_execution_members (run_id);

SELECT pg_temp.registrar_tabla('llm_usage_events');
CREATE TABLE IF NOT EXISTS llm_usage_events (
	id SERIAL NOT NULL,
	empresa_id INTEGER NOT NULL,
	usuario_id INTEGER,
	run_id VARCHAR(36),
	agent_name VARCHAR(40),
	feature VARCHAR(80) NOT NULL,
	model VARCHAR(80) NOT NULL,
	input_tokens INTEGER NOT NULL,
	output_tokens INTEGER NOT NULL,
	total_tokens INTEGER NOT NULL,
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(empresa_id) REFERENCES empresas (id),
	FOREIGN KEY(usuario_id) REFERENCES usuarios (id)
);

SELECT pg_temp.registrar_indice('ix_llm_usage_events_created_at');
CREATE INDEX IF NOT EXISTS ix_llm_usage_events_created_at ON llm_usage_events (created_at);

SELECT pg_temp.registrar_indice('ix_llm_usage_events_empresa_id');
CREATE INDEX IF NOT EXISTS ix_llm_usage_events_empresa_id ON llm_usage_events (empresa_id);

SELECT pg_temp.registrar_indice('ix_llm_usage_events_feature');
CREATE INDEX IF NOT EXISTS ix_llm_usage_events_feature ON llm_usage_events (feature);

SELECT pg_temp.registrar_indice('ix_llm_usage_events_id');
CREATE INDEX IF NOT EXISTS ix_llm_usage_events_id ON llm_usage_events (id);

SELECT pg_temp.registrar_indice('ix_llm_usage_events_run_id');
CREATE INDEX IF NOT EXISTS ix_llm_usage_events_run_id ON llm_usage_events (run_id);

SELECT pg_temp.registrar_tabla('agent_decision_steps');
CREATE TABLE IF NOT EXISTS agent_decision_steps (
	id SERIAL NOT NULL,
	empresa_id INTEGER NOT NULL,
	decision_id INTEGER NOT NULL,
	orden INTEGER NOT NULL,
	etiqueta VARCHAR(500) NOT NULL,
	completado BOOLEAN NOT NULL,
	actualizado_en TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_agent_decision_step_order UNIQUE (decision_id, orden),
	FOREIGN KEY(empresa_id) REFERENCES empresas (id),
	FOREIGN KEY(decision_id) REFERENCES agent_decisions (id) ON DELETE CASCADE
);

SELECT pg_temp.registrar_indice('ix_agent_decision_steps_decision_id');
CREATE INDEX IF NOT EXISTS ix_agent_decision_steps_decision_id ON agent_decision_steps (decision_id);

SELECT pg_temp.registrar_indice('ix_agent_decision_steps_empresa_id');
CREATE INDEX IF NOT EXISTS ix_agent_decision_steps_empresa_id ON agent_decision_steps (empresa_id);

SELECT pg_temp.registrar_indice('ix_agent_decision_steps_id');
CREATE INDEX IF NOT EXISTS ix_agent_decision_steps_id ON agent_decision_steps (id);

SELECT pg_temp.registrar_tabla('agent_notification_recipients');
CREATE TABLE IF NOT EXISTS agent_notification_recipients (
	id SERIAL NOT NULL,
	empresa_id INTEGER NOT NULL,
	product_manager VARCHAR(255),
	nombre VARCHAR(255) NOT NULL,
	email VARCHAR(320) NOT NULL,
	activo BOOLEAN NOT NULL,
	creado_en TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	actualizado_en TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_agent_notification_recipient UNIQUE (empresa_id, product_manager, email),
	FOREIGN KEY(empresa_id) REFERENCES empresas (id)
);

SELECT pg_temp.registrar_indice('ix_agent_notification_recipients_empresa_id');
CREATE INDEX IF NOT EXISTS ix_agent_notification_recipients_empresa_id ON agent_notification_recipients (empresa_id);

SELECT pg_temp.registrar_indice('ix_agent_notification_recipients_id');
CREATE INDEX IF NOT EXISTS ix_agent_notification_recipients_id ON agent_notification_recipients (id);

SELECT pg_temp.registrar_indice('ix_agent_notification_recipients_product_manager');
CREATE INDEX IF NOT EXISTS ix_agent_notification_recipients_product_manager ON agent_notification_recipients (product_manager);

SELECT pg_temp.registrar_tabla('agent_notification_logs');
CREATE TABLE IF NOT EXISTS agent_notification_logs (
	id SERIAL NOT NULL,
	empresa_id INTEGER NOT NULL,
	product_manager VARCHAR(255) NOT NULL,
	destinatarios TEXT NOT NULL,
	enviada_por INTEGER NOT NULL,
	enviada_en TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(empresa_id) REFERENCES empresas (id),
	FOREIGN KEY(enviada_por) REFERENCES usuarios (id)
);

SELECT pg_temp.registrar_indice('ix_agent_notification_logs_empresa_id');
CREATE INDEX IF NOT EXISTS ix_agent_notification_logs_empresa_id ON agent_notification_logs (empresa_id);

SELECT pg_temp.registrar_indice('ix_agent_notification_logs_enviada_en');
CREATE INDEX IF NOT EXISTS ix_agent_notification_logs_enviada_en ON agent_notification_logs (enviada_en);

SELECT pg_temp.registrar_indice('ix_agent_notification_logs_id');
CREATE INDEX IF NOT EXISTS ix_agent_notification_logs_id ON agent_notification_logs (id);

SELECT pg_temp.registrar_indice('ix_agent_notification_logs_product_manager');
CREATE INDEX IF NOT EXISTS ix_agent_notification_logs_product_manager ON agent_notification_logs (product_manager);

SELECT pg_temp.registrar_columna('copilot_turn_metrics', 'servicio_narracion');
ALTER TABLE copilot_turn_metrics ADD COLUMN IF NOT EXISTS servicio_narracion VARCHAR(16);

SELECT pg_temp.registrar_columna('copilot_turn_metrics', 'coste_narracion_usd');
ALTER TABLE copilot_turn_metrics ADD COLUMN IF NOT EXISTS coste_narracion_usd FLOAT;

SELECT pg_temp.registrar_columna('copilot_turn_metrics', 'decision_router');
ALTER TABLE copilot_turn_metrics ADD COLUMN IF NOT EXISTS decision_router TEXT;

SELECT pg_temp.registrar_columna('copilot_turn_metrics', 'origen_turno');
ALTER TABLE copilot_turn_metrics ADD COLUMN IF NOT EXISTS origen_turno VARCHAR(16);

SELECT pg_temp.registrar_columna('copilot_turn_metrics', 'empresa_turno_id');
ALTER TABLE copilot_turn_metrics ADD COLUMN IF NOT EXISTS empresa_turno_id INTEGER;

SELECT pg_temp.registrar_columna('copilot_chats', 'contexto_analitico');
ALTER TABLE copilot_chats ADD COLUMN IF NOT EXISTS contexto_analitico TEXT NOT NULL DEFAULT '{}';

SELECT pg_temp.registrar_columna('empresas', 'contexto_negocio');
ALTER TABLE empresas ADD COLUMN IF NOT EXISTS contexto_negocio VARCHAR;

SELECT pg_temp.registrar_columna('agent_insights', 'fase1_maria_md');
ALTER TABLE agent_insights ADD COLUMN IF NOT EXISTS fase1_maria_md VARCHAR;

SELECT pg_temp.registrar_columna('agent_insights', 'fase1_lucia_md');
ALTER TABLE agent_insights ADD COLUMN IF NOT EXISTS fase1_lucia_md VARCHAR;

SELECT pg_temp.registrar_columna('agent_insights', 'fase1_mattia_md');
ALTER TABLE agent_insights ADD COLUMN IF NOT EXISTS fase1_mattia_md VARCHAR;

-- Restricciones de Control IA preexistentes se conservan; comprobar en su tabla.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'public.agent_signals'::regclass
                    AND conname = 'fk_agent_signals_episodio') THEN
        INSERT INTO fivemin_v225_reversion.esquema(sentencia)
        VALUES ('ALTER TABLE public.agent_signals DROP CONSTRAINT fk_agent_signals_episodio RESTRICT');
        ALTER TABLE public.agent_signals ADD CONSTRAINT fk_agent_signals_episodio
        FOREIGN KEY (episodio_id) REFERENCES public.agent_episodes(id) ON DELETE SET NULL;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'public.agent_signals'::regclass
                    AND conname = 'fk_agent_signals_descartada_por') THEN
        INSERT INTO fivemin_v225_reversion.esquema(sentencia)
        VALUES ('ALTER TABLE public.agent_signals DROP CONSTRAINT fk_agent_signals_descartada_por RESTRICT');
        ALTER TABLE public.agent_signals ADD CONSTRAINT fk_agent_signals_descartada_por
        FOREIGN KEY (descartada_por) REFERENCES public.usuarios(id) ON DELETE SET NULL;
    END IF;
END $$;

-- Antes se ejecutaban en cada arranque. Aquí solo una vez, con autorización.
DO $$
DECLARE
    t record;
    a record;
    destinatario text;
BEGIN
    FOR t IN SELECT c.* FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = 'public' AND c.relname IN (
                 'copilot_chats','copilot_messages','copilot_turns','copilot_turn_metrics',
                 'copilot_preguntas_no_reconocidas','copilot_preferencias','copilot_vistas_fijadas',
                 'usuario_permisos','usuario_permisos_eventos')
             ORDER BY c.relname
    LOOP
        IF NOT t.relrowsecurity THEN
            INSERT INTO fivemin_v225_reversion.esquema(sentencia)
            VALUES (format('ALTER TABLE public.%I DISABLE ROW LEVEL SECURITY', t.relname));
            EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t.relname);
        END IF;
        FOR a IN SELECT x.*, r.rolname FROM aclexplode(t.relacl) x
                 LEFT JOIN pg_roles r ON r.oid = x.grantee
                 WHERE x.grantee = 0 OR r.rolname IN ('anon', 'authenticated')
        LOOP
            IF a.grantor <> t.relowner THEN
                RAISE EXCEPTION 'Concesión de un rol no propietario: preparar reversión manual';
            END IF;
            destinatario := CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE quote_ident(a.rolname) END;
            INSERT INTO fivemin_v225_reversion.esquema(sentencia)
            VALUES (format('GRANT %s ON TABLE public.%I TO %s%s', a.privilege_type,
                           t.relname, destinatario, CASE WHEN a.is_grantable THEN ' WITH GRANT OPTION' ELSE '' END));
        END LOOP;
        IF EXISTS (SELECT 1 FROM aclexplode(t.relacl) x WHERE x.grantee = 0) THEN
            EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC', t.relname);
        END IF;
        FOR a IN SELECT DISTINCT r.rolname FROM aclexplode(t.relacl) x
                 JOIN pg_roles r ON r.oid = x.grantee WHERE r.rolname IN ('anon', 'authenticated')
        LOOP
            EXECUTE format('REVOKE ALL ON TABLE public.%I FROM %I', t.relname, a.rolname);
        END LOOP;
    END LOOP;
END $$;

COMMIT;
