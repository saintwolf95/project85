from sqlalchemy import Column, Integer, String, Float, Boolean, ForeignKey, Date, DateTime, Text, UniqueConstraint, Index, JSON, func
from sqlalchemy.orm import declarative_base, relationship
from datetime import datetime

Base = declarative_base()

class Empresa(Base):
    __tablename__ = "empresas"
    id = Column(Integer, primary_key=True, index=True)
    nombre = Column(String, nullable=False)
    contexto_negocio = Column(String, nullable=True)
    productos = relationship("Producto", back_populates="empresa")

class Usuario(Base):
    __tablename__ = "usuarios"
    id = Column(Integer, primary_key=True, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False)
    email = Column(String, unique=True, index=True, nullable=False)
    supabase_uid = Column(String, unique=True, index=True, nullable=False)
    nombre = Column(String, nullable=False)
    rol = Column(String, default="user")

    empresa = relationship("Empresa")


class UsuarioPermisos(Base):
    __tablename__ = "usuario_permisos"
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)
    secciones = Column(JSON, nullable=False)


class UsuarioPermisosEvento(Base):
    __tablename__ = "usuario_permisos_eventos"
    id = Column(Integer, primary_key=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False)
    actor_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    anterior = Column(JSON, nullable=False)
    nuevo = Column(JSON, nullable=False)
    creado_en = Column(DateTime(timezone=True), nullable=False, server_default=func.now())


class UsuarioOnboarding(Base):
    __tablename__ = "usuario_onboarding"
    __table_args__ = (
        UniqueConstraint("usuario_id", "empresa_id", "flujo", name="uq_usuario_onboarding_flujo"),
    )

    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False, index=True)
    flujo = Column(String(80), nullable=False)
    estado = Column(String(20), nullable=False, default="pendiente")
    paso_ultimo = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class UsuarioOnboardingEvento(Base):
    __tablename__ = "usuario_onboarding_eventos"

    id = Column(Integer, primary_key=True, index=True)
    onboarding_id = Column(Integer, ForeignKey("usuario_onboarding.id", ondelete="CASCADE"), nullable=False, index=True)
    evento = Column(String(30), nullable=False)
    paso = Column(Integer, nullable=True)
    detalle = Column(String(500), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class Cliente(Base):
    __tablename__ = "clientes"
    __table_args__ = (
        UniqueConstraint("empresa_id", "cliente_pk", name="uq_clientes_empresa_cliente_pk"),
    )

    id = Column(Integer, primary_key=True, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False, index=True)
    cliente_pk = Column(String(120), nullable=False, index=True)
    nombre = Column(String(255), nullable=False)
    tipo_cliente = Column(String(120), nullable=True)
    comercial_cliente = Column(String(255), nullable=True)

class Producto(Base):
    __tablename__ = "productos"
    id = Column(Integer, primary_key=True, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"))
    sku = Column(String, index=True, nullable=False)
    nombre = Column(String, nullable=False)
    costo_unitario = Column(Float, nullable=False)
    precio_venta = Column(Float, nullable=False)
    lead_time_dias = Column(Integer, nullable=False, default=7)
    part_number = Column(String, index=True, nullable=True)
    ean = Column(String, index=True, nullable=True)
    peso = Column(Float, nullable=True)
    familia = Column(String, nullable=True)
    marca = Column(String, nullable=True)
    familia_marca = Column(String, nullable=True)
    product_manager = Column(String, nullable=True)
    seccion = Column(String, nullable=True)
    
    empresa = relationship("Empresa", back_populates="productos")
    inventario = relationship("InventarioSnapshot", back_populates="producto", uselist=False)

class InventarioSnapshot(Base):
    __tablename__ = "inventario_snapshot"
    producto_id = Column(Integer, ForeignKey("productos.id"), primary_key=True)
    stock_disponible = Column(Integer, nullable=False, default=0)
    inventario_eur = Column(Float, nullable=False, default=0.0)
    
    producto = relationship("Producto", back_populates="inventario")


class InventarioHistorico(Base):
    """Valor y unidades de inventario observados para un SKU en una fecha."""
    __tablename__ = "inventario_historico"
    __table_args__ = (
        UniqueConstraint("producto_id", "fecha_inventario", name="uq_inventario_historico_producto_fecha"),
    )

    id = Column(Integer, primary_key=True, index=True)
    producto_id = Column(Integer, ForeignKey("productos.id", ondelete="CASCADE"), nullable=False, index=True)
    fecha_inventario = Column(Date, nullable=False, index=True)
    inventario_eur = Column(Float, nullable=False, default=0.0)
    unidades_inventario = Column(Integer, nullable=False, default=0)

    producto = relationship("Producto")

class Registro_PO(Base):
    __tablename__ = "registro_po"
    id = Column(Integer, primary_key=True, index=True)
    producto_id = Column(Integer, ForeignKey("productos.id"), nullable=False)
    fecha_orden = Column(Date, nullable=False)
    cantidad_sugerida_algoritmo = Column(Integer, nullable=False)
    cantidad_aprobada_usuario = Column(Integer, nullable=False)
    motivo_modificacion = Column(String, nullable=True)
    estado = Column(String, nullable=False, default="Pendiente")
    
    producto = relationship("Producto")

class VentaHistorica(Base):
    __tablename__ = "ventas_historicas"
    id = Column(Integer, primary_key=True, index=True)
    producto_id = Column(Integer, ForeignKey("productos.id"))
    cliente_id = Column(Integer, ForeignKey("clientes.id"), nullable=True, index=True)
    fecha_venta = Column(Date, nullable=False)
    cantidad_vendida = Column(Integer, nullable=False)
    precio_unitario = Column(Float, nullable=False)
    ingreso_total = Column(Float, nullable=False)
    margen_bruto_eur = Column(Float, nullable=False, default=0.0)
    margen_bruto_pct = Column(Float, nullable=True)
    margen_destino_eur = Column(Float, nullable=False, default=0.0)
    margen_destino_pct = Column(Float, nullable=True)
    kd = Column(String(120), nullable=True)
    comercial_factura = Column(String(255), nullable=True)
    stock_disponible = Column(Integer, nullable=False, default=0)

    cliente = relationship("Cliente")

class CopilotChat(Base):
    __tablename__ = "copilot_chats"
    __table_args__ = (Index("ix_copilot_chats_empresa_usuario", "empresa_id", "usuario_id"),)
    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False)
    titulo = Column(String, nullable=False, default="Nuevo Chat")
    # Contrato estructurado del último análisis válido. Evita reconstruir una
    # comparativa desde el texto narrativo del modelo en los turnos siguientes.
    contexto_analitico = Column(Text, nullable=False, default="{}")
    creado_en = Column(DateTime, default=datetime.utcnow)
    actualizado_en = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    usuario = relationship("Usuario")
    mensajes = relationship("CopilotMessage", back_populates="chat", cascade="all, delete-orphan")
    turnos = relationship("CopilotTurn", cascade="all, delete-orphan")

class CopilotMessage(Base):
    __tablename__ = "copilot_messages"
    id = Column(Integer, primary_key=True, index=True)
    chat_id = Column(Integer, ForeignKey("copilot_chats.id"), nullable=False)
    rol = Column(String, nullable=False) # 'user' o 'assistant'
    contenido = Column(String, nullable=False)
    creado_en = Column(DateTime, default=datetime.utcnow)
    chat = relationship("CopilotChat", back_populates="mensajes")

class CopilotTurn(Base):
    __tablename__ = "copilot_turns"
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), primary_key=True)
    request_id = Column(String(36), primary_key=True)
    chat_id = Column(Integer, ForeignKey("copilot_chats.id", ondelete="CASCADE"), nullable=False, index=True)
    pregunta_id = Column(Integer, ForeignKey("copilot_messages.id", ondelete="CASCADE"), nullable=False)
    respuesta_id = Column(Integer, ForeignKey("copilot_messages.id", ondelete="CASCADE"))
    opciones = Column(Text, nullable=False)
    pregunta = relationship("CopilotMessage", foreign_keys=[pregunta_id])
    respuesta = relationship("CopilotMessage", foreign_keys=[respuesta_id])

class CopilotTurnMetrics(Base):
    __tablename__ = "copilot_turn_metrics"
    __table_args__ = (Index("ix_copilot_metricas_empresa_fecha", "empresa_turno_id", "creado_en"),)
    pregunta_id = Column(Integer, ForeignKey("copilot_messages.id", ondelete="CASCADE"), primary_key=True)
    respuesta_id = Column(Integer, ForeignKey("copilot_messages.id", ondelete="CASCADE"), unique=True)
    ruta = Column(String(16), nullable=False)
    modelo_efectivo = Column(String(100))
    esfuerzo = Column(String(16))
    tokens_entrada = Column(Integer)
    tokens_cacheados = Column(Integer)
    tokens_salida = Column(Integer)
    servicio_narracion = Column(String(16))
    coste_narracion_usd = Column(Float)
    decision_router = Column(Text)
    origen_turno = Column(String(16))
    empresa_turno_id = Column(Integer, ForeignKey("empresas.id"), nullable=False)
    primera_tarjeta_ms = Column(Integer)
    total_ms = Column(Integer, nullable=False)
    reformulo_60s = Column(Boolean, nullable=False, default=False)
    valoracion = Column(String(4))
    motivo = Column(String(32))
    creado_en = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)


class CopilotPreferencia(Base):
    __tablename__ = "copilot_preferencias"
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id", ondelete="CASCADE"), primary_key=True)
    briefing_activo = Column(Boolean, nullable=False, default=True)
    ultima_visita = Column(DateTime)


class CopilotVistaFijada(Base):
    __tablename__ = "copilot_vistas_fijadas"
    __table_args__ = (
        UniqueConstraint("empresa_id", "usuario_id", "origen_id", name="uq_copilot_vista_origen"),
        Index("ix_copilot_vistas_empresa_usuario", "empresa_id", "usuario_id"),
    )
    id = Column(Integer, primary_key=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id", ondelete="CASCADE"), nullable=False)
    # Referencia de refresco sin FK: una vista sobrevive a la caducidad del chat.
    origen_id = Column(Integer, nullable=False)
    contrato = Column(Text, nullable=False)
    creado_en = Column(DateTime, nullable=False, default=datetime.utcnow)


class CopilotPreguntaNoReconocida(Base):
    __tablename__ = "copilot_preguntas_no_reconocidas"
    pregunta_id = Column(Integer, ForeignKey("copilot_messages.id", ondelete="CASCADE"), primary_key=True)
    texto_cifrado = Column(Text, nullable=False)
    usuario_hash = Column(String(64), nullable=False)
    creado_en = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)


class ProductoMetricas(Base):
    __tablename__ = "producto_metricas"
    producto_id = Column(Integer, ForeignKey("productos.id"), primary_key=True)
    abc = Column(String)
    xyz = Column(String)
    matriz_abc = Column(String)
    dias_cobertura = Column(Integer)
    riesgo_rotura = Column(Boolean, default=False)
    
    producto = relationship("Producto")

class EmpresaConfiguracion(Base):
    __tablename__ = "empresa_configuraciones"
    empresa_id = Column(Integer, ForeignKey("empresas.id"), primary_key=True)
    contexto_negocio = Column(String, default="")


class EmpresaReglaNegocio(Base):
    """Parámetros verificables que modifican detectores sin depender del texto libre."""
    __tablename__ = "empresa_reglas_negocio"
    __table_args__ = (
        UniqueConstraint("empresa_id", "clave", "ambito_tipo", "ambito_id", "vigente_desde", name="uq_regla_negocio_vigencia"),
    )

    id = Column(Integer, primary_key=True, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False, index=True)
    clave = Column(String(80), nullable=False, index=True)
    ambito_tipo = Column(String(20), nullable=True)
    ambito_id = Column(String(255), nullable=True)
    valor_num = Column(Float, nullable=True)
    valor_texto = Column(String(255), nullable=True)
    valor_json = Column(Text, nullable=True)
    vigente_desde = Column(Date, nullable=False)
    vigente_hasta = Column(Date, nullable=True)
    actualizado_por = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    
class AgentSettings(Base):
    __tablename__ = "agent_settings"
    empresa_id = Column(Integer, ForeignKey("empresas.id"), primary_key=True)
    fase1_active = Column(Boolean, default=False)
    fase2_active = Column(Boolean, default=False)

class AgentExecution(Base):
    """Última ejecución observable por empresa; el run_id protege frente a procesos antiguos."""
    __tablename__ = "agent_executions"
    empresa_id = Column(Integer, ForeignKey("empresas.id"), primary_key=True)
    run_id = Column(String(36), nullable=False)
    estado = Column(String(24), nullable=False)
    etapa = Column(String(160), nullable=False)
    agentes_json = Column(Text, nullable=False)
    inicio = Column(DateTime, nullable=False)
    actualizado_en = Column(DateTime, nullable=False)
    informe_id = Column(Integer, nullable=True)


class AgentExecutionRun(Base):
    """Historial durable de cada ejecución del equipo, aislado por empresa."""
    __tablename__ = "agent_execution_runs"
    __table_args__ = (UniqueConstraint("empresa_id", "run_id", name="uq_agent_execution_run_company"),)

    id = Column(Integer, primary_key=True, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False, index=True)
    run_id = Column(String(36), nullable=False, index=True)
    estado = Column(String(24), nullable=False)
    etapa_final = Column(String(160), nullable=False)
    inicio = Column(DateTime, nullable=False)
    fin = Column(DateTime, nullable=True)
    duracion_ms = Column(Integer, nullable=True)
    informe_id = Column(Integer, nullable=True)
    error_code = Column(String(80), nullable=True)


class AgentExecutionMember(Base):
    """Resultado individual de un agente dentro de una ejecución."""
    __tablename__ = "agent_execution_members"
    __table_args__ = (UniqueConstraint("empresa_id", "run_id", "agent_name", name="uq_agent_execution_member"),)

    id = Column(Integer, primary_key=True, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False, index=True)
    run_id = Column(String(36), nullable=False, index=True)
    agent_name = Column(String(40), nullable=False)
    estado = Column(String(24), nullable=False)
    etapa_final = Column(String(160), nullable=False)
    inicio = Column(DateTime, nullable=True)
    fin = Column(DateTime, nullable=True)
    duracion_ms = Column(Integer, nullable=True)
    error_code = Column(String(80), nullable=True)


class LlmUsageEvent(Base):
    """Telemetría de consumo sin prompts, respuestas ni datos empresariales."""
    __tablename__ = "llm_usage_events"

    id = Column(Integer, primary_key=True, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False, index=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    run_id = Column(String(36), nullable=True, index=True)
    agent_name = Column(String(40), nullable=True)
    feature = Column(String(80), nullable=False, index=True)
    model = Column(String(80), nullable=False)
    input_tokens = Column(Integer, nullable=False, default=0)
    output_tokens = Column(Integer, nullable=False, default=0)
    total_tokens = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class AgentInsights(Base):
    __tablename__ = "agent_insights"
    id = Column(Integer, primary_key=True, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False)
    fecha = Column(DateTime, default=datetime.utcnow)
    fase1_raw_json = Column(String, nullable=True) # JSON con las alertas de los 3 agentes (Legacy)
    fase1_maria_md = Column(String, nullable=True) # Informe de María (Inventario)
    fase1_lucia_md = Column(String, nullable=True) # Informe de Lucía (Ventas)
    fase1_mattia_md = Column(String, nullable=True) # Informe de Mattia (Finanzas)
    fase2_ceo_markdown = Column(String, nullable=True) # Informe final del CEO

class AgentStudySnapshot(Base):
    __tablename__ = "agent_study_snapshots"
    __table_args__ = (
        UniqueConstraint("empresa_id", "agent_name", "report_date", name="uq_agent_study_company_agent_day"),
    )

    id = Column(Integer, primary_key=True, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False, index=True)
    agent_name = Column(String(40), nullable=False)
    report_date = Column(Date, nullable=False, index=True)
    source_date = Column(Date, nullable=True)
    payload_json = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class AgentSignal(Base):
    """Hallazgo determinista persistente; la IA solo puede narrar su evidencia."""
    __tablename__ = "agent_signals"
    __table_args__ = (
        UniqueConstraint("empresa_id", "fingerprint", name="uq_agent_signals_empresa_fingerprint"),
    )

    id = Column(Integer, primary_key=True, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False, index=True)
    agente = Column(String(40), nullable=False, index=True)
    detector = Column(String(120), nullable=False, index=True)
    entidad_tipo = Column(String(40), nullable=True)
    entidad_id = Column(String(255), nullable=True)
    periodo_inicio = Column(Date, nullable=True)
    periodo_fin = Column(Date, nullable=True)
    severidad = Column(Integer, nullable=False, default=1)
    impacto_eur = Column(Float, nullable=False, default=0.0)
    impacto_tipo = Column(String(20), nullable=False, default="en_riesgo")
    impacto_ponderado_eur = Column(Float, nullable=False, default=0.0)
    naturaleza = Column(String(20), nullable=False, default="riesgo", index=True)
    confianza = Column(Float, nullable=False, default=0.0)
    valor_actual = Column(Float, nullable=True)
    valor_esperado = Column(Float, nullable=True)
    desviacion = Column(Float, nullable=True)
    evidencia = Column(Text, nullable=False, default="{}")
    fingerprint = Column(String(64), nullable=False)
    estado = Column(String(20), nullable=False, default="nueva")
    primera_deteccion = Column(DateTime, default=datetime.utcnow, nullable=False)
    ultima_deteccion = Column(DateTime, default=datetime.utcnow, nullable=False)
    episodio_id = Column(Integer, ForeignKey("agent_episodes.id"), nullable=True, index=True)
    descartada_por = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    descartada_motivo = Column(Text, nullable=True)
    descartada_en = Column(DateTime, nullable=True)
    office_status = Column(String(20), nullable=False, default="abierta")
    office_owner = Column(String(255), nullable=True)


class AgentSignalLink(Base):
    __tablename__ = "agent_signal_links"
    __table_args__ = (
        UniqueConstraint("empresa_id", "signal_origen_id", "signal_destino_id", "regla", name="uq_agent_signal_links_rule"),
    )

    id = Column(Integer, primary_key=True, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False, index=True)
    signal_origen_id = Column(Integer, ForeignKey("agent_signals.id", ondelete="CASCADE"), nullable=False, index=True)
    signal_destino_id = Column(Integer, ForeignKey("agent_signals.id", ondelete="CASCADE"), nullable=False, index=True)
    tipo_relacion = Column(String(20), nullable=False)
    regla = Column(String(120), nullable=False)
    solape_dias = Column(Integer, nullable=False, default=0)
    detalle = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class AgentEpisode(Base):
    __tablename__ = "agent_episodes"
    __table_args__ = (
        UniqueConstraint("empresa_id", "fingerprint", name="uq_agent_episodes_empresa_fingerprint"),
    )

    id = Column(Integer, primary_key=True, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False, index=True)
    fingerprint = Column(String(64), nullable=False)
    titulo = Column(String(500), nullable=False)
    entidad_tipo = Column(String(40), nullable=True)
    entidad_id = Column(String(255), nullable=True)
    severidad_max = Column(Integer, nullable=False, default=1)
    impacto_realizado_eur = Column(Float, nullable=False, default=0.0)
    impacto_en_riesgo_eur = Column(Float, nullable=False, default=0.0)
    impacto_capital_eur = Column(Float, nullable=False, default=0.0)
    impacto_ponderado_eur = Column(Float, nullable=False, default=0.0)
    estado = Column(String(20), nullable=False, default="abierto")
    primera_deteccion = Column(DateTime, default=datetime.utcnow, nullable=False)
    ultima_deteccion = Column(DateTime, default=datetime.utcnow, nullable=False)


class AgentSignalFeedback(Base):
    __tablename__ = "agent_signal_feedback"

    id = Column(Integer, primary_key=True, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False, index=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False, index=True)
    signal_id = Column(Integer, ForeignKey("agent_signals.id", ondelete="CASCADE"), nullable=False, index=True)
    veredicto = Column(String(20), nullable=False)
    motivo = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class AgentDecision(Base):
    __tablename__ = "agent_decisions"

    id = Column(Integer, primary_key=True, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False, index=True)
    episodio_id = Column(Integer, ForeignKey("agent_episodes.id", ondelete="SET NULL"), nullable=True, index=True)
    signal_id = Column(Integer, ForeignKey("agent_signals.id", ondelete="SET NULL"), nullable=True, index=True)
    titulo = Column(String(500), nullable=False)
    descripcion = Column(Text, nullable=False, default="")
    responsable = Column(String(255), nullable=False, default="Sin asignar")
    metrica_objetivo = Column(String(500), nullable=False, default="Sin métrica definida")
    valor_objetivo = Column(Float, nullable=True)
    horizonte_fecha = Column(Date, nullable=False)
    origen = Column(String(20), nullable=False)
    estado = Column(String(20), nullable=False, default="propuesta")
    resultado_texto = Column(Text, nullable=True)
    creada_por = Column(Integer, ForeignKey("usuarios.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    cerrada_en = Column(DateTime, nullable=True)


class AgentDecisionStep(Base):
    """Paso verificable de una decisión; no se infiere del texto del informe."""
    __tablename__ = "agent_decision_steps"
    __table_args__ = (UniqueConstraint("decision_id", "orden", name="uq_agent_decision_step_order"),)

    id = Column(Integer, primary_key=True, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False, index=True)
    decision_id = Column(Integer, ForeignKey("agent_decisions.id", ondelete="CASCADE"), nullable=False, index=True)
    orden = Column(Integer, nullable=False)
    etiqueta = Column(String(500), nullable=False)
    completado = Column(Boolean, nullable=False, default=False)
    actualizado_en = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class AgentNotificationRecipient(Base):
    """Destinatario configurado por administración para los avisos de una cartera PM."""
    __tablename__ = "agent_notification_recipients"
    __table_args__ = (UniqueConstraint("empresa_id", "product_manager", "email", name="uq_agent_notification_recipient"),)

    id = Column(Integer, primary_key=True, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False, index=True)
    product_manager = Column(String(255), nullable=True, index=True)
    nombre = Column(String(255), nullable=False)
    email = Column(String(320), nullable=False)
    activo = Column(Boolean, nullable=False, default=True)
    creado_en = Column(DateTime, default=datetime.utcnow, nullable=False)
    actualizado_en = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class AgentNotificationLog(Base):
    __tablename__ = "agent_notification_logs"

    id = Column(Integer, primary_key=True, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False, index=True)
    product_manager = Column(String(255), nullable=False, index=True)
    destinatarios = Column(Text, nullable=False)
    enviada_por = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    enviada_en = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)

class EmpresaEstadisticas(Base):
    __tablename__ = "empresa_estadisticas"
    empresa_id = Column(Integer, ForeignKey("empresas.id"), primary_key=True)
    total_skus = Column(Integer, default=0)
    volumen_total = Column(Integer, default=0)
    costo_promedio = Column(Float, default=0.0)
    familia_top = Column(String, nullable=True)
    valor_total_inventario = Column(Float, default=0.0)
    total_alertas_criticas = Column(Integer, default=0)
    salud_stock_clase_a = Column(Integer, default=0)
    abc_data = Column(String, nullable=True) # JSON array serialized
    family_data = Column(String, nullable=True) # JSON array serialized
    actualizado_en = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    empresa = relationship("Empresa")

class AgentChat(Base):
    __tablename__ = "agent_chats"
    id = Column(Integer, primary_key=True, index=True)
    usuario_id = Column(Integer, ForeignKey("usuarios.id"), nullable=False)
    agent_name = Column(String, nullable=False) # 'maria', 'lucia', 'mattia', 'ceo'
    creado_en = Column(DateTime, default=datetime.utcnow)
    actualizado_en = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    usuario = relationship("Usuario")
    mensajes = relationship("AgentMessage", back_populates="chat", cascade="all, delete-orphan")

class AgentMessage(Base):
    __tablename__ = "agent_messages"
    id = Column(Integer, primary_key=True, index=True)
    chat_id = Column(Integer, ForeignKey("agent_chats.id"), nullable=False)
    rol = Column(String, nullable=False) # 'user' o 'assistant'
    contenido = Column(String, nullable=False)
    creado_en = Column(DateTime, default=datetime.utcnow)
    
    chat = relationship("AgentChat", back_populates="mensajes")

class LibreriaDocumento(Base):
    __tablename__ = "libreria_documentos"
    id = Column(Integer, primary_key=True, index=True)
    empresa_id = Column(Integer, ForeignKey("empresas.id"), nullable=False)
    filename = Column(String, nullable=False)
    department = Column(String, nullable=False)
    content_text = Column(String, nullable=False)
    upload_date = Column(DateTime, default=datetime.utcnow)
    
    empresa = relationship("Empresa")
