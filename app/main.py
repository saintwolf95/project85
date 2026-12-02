from fastapi import FastAPI, Depends, HTTPException, status, Request
from typing import List
from fastapi.middleware.cors import CORSMiddleware
from .api.deps import get_current_active_admin
from .core.security import IS_PRODUCTION
from sqlalchemy.orm import Session
from contextlib import asynccontextmanager
import asyncio
import os
import logging
import uvicorn
from dotenv import load_dotenv
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from .core.rate_limit import limiter

# Cargar variables de entorno (ej: OPENAI_API_KEY)
load_dotenv()

from . import models, seed_data
from .database import engine, engine_ro, get_db, SessionLocal, IS_POSTGRES
from .routers import access, analytics, copilot, data_import, inventory, settings, agents, libreria, margin

logger = logging.getLogger(__name__)
ALLOW_SCHEMA_INIT = os.getenv("ALLOW_SCHEMA_INIT", "false" if IS_PRODUCTION else "true").strip().lower() in {"1", "true", "yes"}
ENABLE_DAILY_AGENT_REPORTS = os.getenv("ENABLE_DAILY_AGENT_REPORTS", "true" if IS_PRODUCTION else "false").strip().lower() in {"1", "true", "yes"}


def ensure_inventory_history_schema() -> None:
    """Crea el soporte mínimo de histórico de inventario en PostgreSQL de forma idempotente."""
    if not IS_POSTGRES:
        return
    from sqlalchemy import text

    with engine.begin() as connection:
        connection.execute(text("""
            CREATE TABLE IF NOT EXISTS inventario_historico (
                id SERIAL PRIMARY KEY,
                producto_id INTEGER NOT NULL REFERENCES productos(id) ON DELETE CASCADE,
                fecha_inventario DATE NOT NULL,
                inventario_eur DOUBLE PRECISION NOT NULL DEFAULT 0,
                unidades_inventario INTEGER NOT NULL DEFAULT 0,
                CONSTRAINT uq_inventario_historico_producto_fecha UNIQUE (producto_id, fecha_inventario)
            )
        """))
        connection.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_inventario_historico_producto_fecha
            ON inventario_historico (producto_id, fecha_inventario)
        """))
        connection.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_inventario_historico_fecha
            ON inventario_historico (fecha_inventario)
        """))


def ensure_dashboard_schema() -> None:
    """Completa de forma idempotente las columnas que utiliza el Dashboard."""
    if not IS_POSTGRES:
        return
    from sqlalchemy import text

    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE productos ADD COLUMN IF NOT EXISTS marca VARCHAR"))
        connection.execute(text("ALTER TABLE productos ADD COLUMN IF NOT EXISTS familia_marca VARCHAR"))
        connection.execute(text("ALTER TABLE productos ADD COLUMN IF NOT EXISTS product_manager VARCHAR"))
        connection.execute(text("ALTER TABLE productos ADD COLUMN IF NOT EXISTS seccion VARCHAR"))
        connection.execute(text("""
            CREATE TABLE IF NOT EXISTS clientes (
                id SERIAL PRIMARY KEY,
                empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
                cliente_pk VARCHAR(120) NOT NULL,
                nombre VARCHAR(255) NOT NULL,
                tipo_cliente VARCHAR(120),
                comercial_cliente VARCHAR(255),
                CONSTRAINT uq_clientes_empresa_cliente_pk UNIQUE (empresa_id, cliente_pk)
            )
        """))
        connection.execute(text("ALTER TABLE ventas_historicas ADD COLUMN IF NOT EXISTS margen_bruto_eur DOUBLE PRECISION NOT NULL DEFAULT 0"))
        connection.execute(text("ALTER TABLE ventas_historicas ADD COLUMN IF NOT EXISTS margen_destino_eur DOUBLE PRECISION NOT NULL DEFAULT 0"))
        connection.execute(text("ALTER TABLE ventas_historicas ADD COLUMN IF NOT EXISTS cliente_id INTEGER REFERENCES clientes(id) ON DELETE SET NULL"))
        connection.execute(text("ALTER TABLE ventas_historicas ADD COLUMN IF NOT EXISTS comercial_factura VARCHAR(255)"))
        connection.execute(text("""
            CREATE TABLE IF NOT EXISTS producto_metricas (
                producto_id INTEGER PRIMARY KEY REFERENCES productos(id),
                abc VARCHAR, xyz VARCHAR, matriz_abc VARCHAR,
                dias_cobertura INTEGER, riesgo_rotura BOOLEAN DEFAULT FALSE
            )
        """))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_clientes_empresa_id ON clientes (empresa_id)"))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_ventas_historicas_cliente_id ON ventas_historicas (cliente_id)"))


def ensure_agent_signals_schema() -> None:
    """Crea las señales persistentes también cuando producción omite create_all."""
    if not IS_POSTGRES:
        return
    from sqlalchemy import text
    with engine.begin() as connection:
        connection.execute(text("""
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
            )
        """))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_agent_signals_empresa_estado ON agent_signals (empresa_id, estado)"))
        connection.execute(text("ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS impacto_tipo VARCHAR(20) NOT NULL DEFAULT 'en_riesgo'"))
        connection.execute(text("ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS impacto_ponderado_eur DOUBLE PRECISION NOT NULL DEFAULT 0"))
        connection.execute(text("ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS naturaleza VARCHAR(20) NOT NULL DEFAULT 'riesgo'"))
        connection.execute(text("ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS episodio_id INTEGER"))
        connection.execute(text("ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS descartada_por INTEGER"))
        connection.execute(text("ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS descartada_motivo TEXT"))
        connection.execute(text("ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS descartada_en TIMESTAMP"))
        connection.execute(text("ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS office_status VARCHAR(20) NOT NULL DEFAULT 'abierta'"))
        connection.execute(text("ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS office_owner VARCHAR(255)"))
        connection.execute(text("""
            UPDATE agent_signals
            SET impacto_tipo = CASE detector
                WHEN 'caida_facturacion_familia' THEN 'realizado'
                WHEN 'precio_volumen_familia' THEN 'realizado'
                WHEN 'erosion_mgd_familia' THEN 'realizado'
                WHEN 'rotura_stock_clase_a' THEN 'en_riesgo'
                WHEN 'cobertura_vs_lead_time' THEN 'en_riesgo'
                WHEN 'concentracion_clientes' THEN 'en_riesgo'
                WHEN 'exceso_cobertura' THEN 'capital'
                WHEN 'stock_muerto_90d' THEN 'capital'
                WHEN 'stock_muerto_180d' THEN 'capital'
                ELSE 'en_riesgo'
            END
        """))
        connection.execute(text("""
            UPDATE agent_signals
            SET impacto_ponderado_eur = impacto_eur * CASE impacto_tipo
                WHEN 'realizado' THEN 1.00
                WHEN 'capital' THEN 0.30
                ELSE 0.60
            END
        """))
        connection.execute(text("""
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
            )
        """))
        connection.execute(text("""
            CREATE TABLE IF NOT EXISTS agent_signal_links (
                id SERIAL PRIMARY KEY, empresa_id INTEGER NOT NULL REFERENCES empresas(id),
                signal_origen_id INTEGER NOT NULL REFERENCES agent_signals(id) ON DELETE CASCADE,
                signal_destino_id INTEGER NOT NULL REFERENCES agent_signals(id) ON DELETE CASCADE,
                tipo_relacion VARCHAR(20) NOT NULL, regla VARCHAR(120) NOT NULL,
                solape_dias INTEGER NOT NULL DEFAULT 0, detalle TEXT NOT NULL DEFAULT '{}',
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT uq_agent_signal_links_rule UNIQUE (empresa_id, signal_origen_id, signal_destino_id, regla),
                CONSTRAINT ck_agent_signal_links_tipo CHECK (tipo_relacion IN ('explica', 'agrava', 'duplica', 'contradice'))
            )
        """))
        connection.execute(text("""
            CREATE TABLE IF NOT EXISTS agent_signal_feedback (
                id SERIAL PRIMARY KEY, empresa_id INTEGER NOT NULL REFERENCES empresas(id),
                usuario_id INTEGER NOT NULL REFERENCES usuarios(id), signal_id INTEGER NOT NULL REFERENCES agent_signals(id) ON DELETE CASCADE,
                veredicto VARCHAR(20) NOT NULL, motivo TEXT, created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT ck_agent_signal_feedback_veredicto CHECK (veredicto IN ('util', 'ya_conocida', 'no_accionable', 'falso_positivo'))
            )
        """))
        connection.execute(text("""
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
            )
        """))
        connection.execute(text("""
            DO $$ BEGIN
                IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_agent_signals_episodio') THEN
                    ALTER TABLE agent_signals ADD CONSTRAINT fk_agent_signals_episodio
                    FOREIGN KEY (episodio_id) REFERENCES agent_episodes(id) ON DELETE SET NULL;
                END IF;
                IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_agent_signals_descartada_por') THEN
                    ALTER TABLE agent_signals ADD CONSTRAINT fk_agent_signals_descartada_por
                    FOREIGN KEY (descartada_por) REFERENCES usuarios(id) ON DELETE SET NULL;
                END IF;
            END $$;
        """))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_agent_signals_empresa_impacto_ponderado ON agent_signals (empresa_id, impacto_ponderado_eur DESC)"))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_agent_signals_empresa_naturaleza ON agent_signals (empresa_id, naturaleza)"))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_agent_signal_links_empresa ON agent_signal_links (empresa_id)"))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_agent_episodes_empresa_estado ON agent_episodes (empresa_id, estado)"))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_agent_decisions_empresa_estado ON agent_decisions (empresa_id, estado)"))
        connection.execute(text("""
            CREATE TABLE IF NOT EXISTS empresa_reglas_negocio (
                id SERIAL PRIMARY KEY, empresa_id INTEGER NOT NULL REFERENCES empresas(id),
                clave VARCHAR(80) NOT NULL, ambito_tipo VARCHAR(20), ambito_id VARCHAR(255),
                valor_num DOUBLE PRECISION, valor_texto VARCHAR(255), valor_json TEXT,
                vigente_desde DATE NOT NULL, vigente_hasta DATE,
                actualizado_por INTEGER REFERENCES usuarios(id), updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT uq_regla_negocio_vigencia UNIQUE (empresa_id, clave, ambito_tipo, ambito_id, vigente_desde),
                CONSTRAINT ck_regla_negocio_clave CHECK (clave IN ('lead_time_dias', 'margen_objetivo_pct', 'cliente_estrategico', 'sku_discontinuado', 'familia_estacional', 'umbral_detector')),
                CONSTRAINT ck_regla_negocio_ambito CHECK (ambito_tipo IN ('empresa', 'familia', 'sku', 'cliente', 'comercial'))
            )
        """))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_reglas_negocio_empresa_clave ON empresa_reglas_negocio (empresa_id, clave)"))
        connection.execute(text("""
            CREATE TABLE IF NOT EXISTS usuario_onboarding (
                id SERIAL PRIMARY KEY, usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
                empresa_id INTEGER NOT NULL REFERENCES empresas(id), flujo VARCHAR(80) NOT NULL,
                estado VARCHAR(20) NOT NULL DEFAULT 'pendiente', paso_ultimo INTEGER NOT NULL DEFAULT 0,
                updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT uq_usuario_onboarding_flujo UNIQUE (usuario_id, empresa_id, flujo),
                CONSTRAINT ck_usuario_onboarding_estado CHECK (estado IN ('pendiente', 'completado', 'saltado'))
            )
        """))
        connection.execute(text("""
            CREATE TABLE IF NOT EXISTS usuario_onboarding_eventos (
                id SERIAL PRIMARY KEY, onboarding_id INTEGER NOT NULL REFERENCES usuario_onboarding(id) ON DELETE CASCADE,
                evento VARCHAR(30) NOT NULL, paso INTEGER, detalle VARCHAR(500),
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_usuario_onboarding_usuario_flujo ON usuario_onboarding (usuario_id, empresa_id, flujo)"))


def ensure_copilot_schema() -> None:
    """Añade de forma aditiva el contexto y el registro de envíos de Copilot."""
    from sqlalchemy import inspect, text

    with engine.begin() as connection:
        if connection.dialect.name == "postgresql":
            connection.execute(text("SELECT pg_advisory_xact_lock(409247, 1)"))
        models.CopilotChat.__table__.create(bind=connection, checkfirst=True)
        models.CopilotMessage.__table__.create(bind=connection, checkfirst=True)
        models.CopilotTurn.__table__.create(bind=connection, checkfirst=True)
        columnas = {columna["name"] for columna in inspect(connection).get_columns("copilot_chats")}
        if "contexto_analitico" not in columnas:
            connection.execute(text("ALTER TABLE copilot_chats ADD COLUMN contexto_analitico TEXT NOT NULL DEFAULT '{}'"))
            logger.info("[STARTUP] Contexto analítico persistente del Copilot inicializado.")
        if connection.dialect.name == "postgresql":
            # El aislamiento por usuario/empresa se aplica en FastAPI, no en la Data API.
            tablas_privadas = ("copilot_chats", "copilot_messages", "copilot_turns")
            for tabla in tablas_privadas:
                connection.execute(text(f"ALTER TABLE {tabla} ENABLE ROW LEVEL SECURITY"))
            tablas_sql = ", ".join(tablas_privadas)
            connection.execute(text(f"REVOKE ALL ON TABLE {tablas_sql} FROM PUBLIC"))
            for rol in connection.execute(text("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")).scalars():
                connection.execute(text(f"REVOKE ALL ON TABLE {tablas_sql} FROM {rol}"))

def ensure_access_schema() -> None:
    from sqlalchemy import text

    with engine.begin() as connection:
        if connection.dialect.name == "postgresql":
            connection.execute(text("SELECT pg_advisory_xact_lock(409247, 2)"))
        models.UsuarioPermisos.__table__.create(bind=connection, checkfirst=True)
        models.UsuarioPermisosEvento.__table__.create(bind=connection, checkfirst=True)
        if connection.dialect.name == "postgresql":
            # Supabase can grant API roles access to new public tables by default.
            connection.execute(text("ALTER TABLE usuario_permisos ENABLE ROW LEVEL SECURITY"))
            connection.execute(text("ALTER TABLE usuario_permisos_eventos ENABLE ROW LEVEL SECURITY"))
            connection.execute(text("REVOKE ALL ON usuario_permisos, usuario_permisos_eventos FROM PUBLIC"))
            for role in connection.execute(text("SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')")).scalars():
                connection.execute(text(f"REVOKE ALL ON usuario_permisos, usuario_permisos_eventos FROM {role}"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Tabla aditiva necesaria también cuando producción omite create_all.
    models.AgentExecution.__table__.create(bind=engine, checkfirst=True)
    models.AgentExecutionRun.__table__.create(bind=engine, checkfirst=True)
    models.AgentExecutionMember.__table__.create(bind=engine, checkfirst=True)
    models.LlmUsageEvent.__table__.create(bind=engine, checkfirst=True)
    models.AgentDecisionStep.__table__.create(bind=engine, checkfirst=True)
    models.AgentNotificationRecipient.__table__.create(bind=engine, checkfirst=True)
    models.AgentNotificationLog.__table__.create(bind=engine, checkfirst=True)
    ensure_copilot_schema()
    ensure_access_schema()
    from .shared_sales_materialized import ciclo_materializacion
    shared_sales_task = asyncio.create_task(ciclo_materializacion(SessionLocal))
    daily_task = None
    if ENABLE_DAILY_AGENT_REPORTS:
        from .daily_agents import daily_reports_loop
        daily_task = asyncio.create_task(daily_reports_loop())

    if IS_PRODUCTION and not ALLOW_SCHEMA_INIT:
        try:
            ensure_inventory_history_schema()
            ensure_dashboard_schema()
            ensure_agent_signals_schema()
            logger.info("[STARTUP] Esquema analítico y de histórico verificado.")
        except Exception:
            logger.exception("[STARTUP] No se pudo verificar el esquema de histórico de inventario.")
        logger.info("[STARTUP] Produccion: se omiten create_all, auto-seed y sincronizacion de arranque.")
        try:
            yield
        finally:
            if daily_task:
                daily_task.cancel()
            shared_sales_task.cancel()
        return

    # Inicializa las tablas al iniciar la aplicación
    models.Base.metadata.create_all(bind=engine)
    
    # Auto-seed: si la base de datos está vacía, inyectar datos de demo
    db = SessionLocal()
    try:
        user_count = db.query(models.Usuario).count()
        print(f"[STARTUP] Usuarios en BD: {user_count}", flush=True)
        if user_count == 0:
            print("[STARTUP] BD vacía detectada. Ejecutando seed automático...", flush=True)
            seed_data.crear_datos_demo(db)
            print("[STARTUP] Seed completado exitosamente.", flush=True)
        else:
            correct_uid = os.getenv("ADMIN_SUPABASE_UID")
            admin = db.query(models.Usuario).filter(models.Usuario.email == "admin@demo.com").first()
            if admin and correct_uid and admin.supabase_uid != correct_uid:
                print("[STARTUP] Reparando UID admin configurado.", flush=True)
                admin.supabase_uid = correct_uid
                db.commit()
            print("[STARTUP] BD ya tiene datos.", flush=True)
            
        # Migración manual: Asegurar que exista la columna contexto_negocio (por si no se creó de cero)
        from sqlalchemy import text
        try:
            db.execute(text("SELECT contexto_negocio FROM empresas LIMIT 1"))
        except Exception:
            db.rollback()
            try:
                db.execute(text("ALTER TABLE empresas ADD COLUMN contexto_negocio VARCHAR"))
                db.commit()
                print("[STARTUP] Migración: Columna contexto_negocio añadida a empresas.", flush=True)
            except Exception as e:
                db.rollback()
                print(f"[STARTUP] Error añadiendo columna contexto_negocio: {e}", flush=True)
        # Migración manual: Añadir columnas markdown a agent_insights
        try:
            db.execute(text("SELECT fase1_maria_md FROM agent_insights LIMIT 1"))
        except Exception:
            db.rollback()
            try:
                db.execute(text("ALTER TABLE agent_insights ADD COLUMN fase1_maria_md VARCHAR"))
                db.execute(text("ALTER TABLE agent_insights ADD COLUMN fase1_lucia_md VARCHAR"))
                db.execute(text("ALTER TABLE agent_insights ADD COLUMN fase1_mattia_md VARCHAR"))
                db.commit()
                print("[STARTUP] Migración: Columnas MD añadidas a agent_insights.", flush=True)
            except Exception as e:
                db.rollback()
                print(f"[STARTUP] Error añadiendo columnas MD a agent_insights: {e}", flush=True)

        # Sincronizar métricas ABC/XYZ para el Copilot
        from .services import sync_metrics_to_db
        print("[STARTUP] Sincronizando métricas ABC/XYZ (Data Mart)...", flush=True)
        # Sincronizar cada empresa de forma independiente.
        empresas = db.query(models.Empresa).all()
        for empresa in empresas:
            sync_metrics_to_db(db, empresa.id)
        print(f"[STARTUP] Sincronización completada para {len(empresas)} empresa(s).", flush=True)
            
    except Exception as e:
        print(f"[STARTUP] Error durante auto-seed: {e}", flush=True)
    finally:
        db.close()
    
    try:
        yield
    finally:
        if daily_task:
            daily_task.cancel()
        shared_sales_task.cancel()
    # No eliminamos las tablas al cerrar para persistir durante la vida de la app

app = FastAPI(
    title="API de Supply Chain",
    description="Backend Multi-Tenant con FastAPI y SQLite in-memory",
    version="2.20.0",
    lifespan=lifespan,
    docs_url=None if IS_PRODUCTION else "/docs",
    redoc_url=None if IS_PRODUCTION else "/redoc",
    openapi_url=None if IS_PRODUCTION else "/openapi.json",
)

@app.get("/health")
@limiter.limit("30/minute")
def health_check(request: Request):
    """Health check sin credenciales ni detalles internos de conexión."""
    from sqlalchemy import text

    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        with engine_ro.connect() as connection_ro:
            connection_ro.execute(text("SELECT 1"))
            if IS_POSTGRES:
                transaction_setting = connection_ro.execute(text("SHOW transaction_read_only")).scalar()
                has_write_privileges = connection_ro.execute(text(
                    """
                    SELECT has_schema_privilege(current_user, 'public', 'CREATE')
                       OR EXISTS (
                           SELECT 1
                           FROM pg_class c
                           JOIN pg_namespace n ON n.oid = c.relnamespace
                           WHERE n.nspname = 'public'
                             AND c.relkind IN ('r', 'p')
                             AND (
                                 has_table_privilege(current_user, c.oid, 'INSERT')
                                 OR has_table_privilege(current_user, c.oid, 'UPDATE')
                                 OR has_table_privilege(current_user, c.oid, 'DELETE')
                                 OR has_table_privilege(current_user, c.oid, 'TRUNCATE')
                             )
                       )
                    """
                )).scalar()
                read_only_confirmed = (
                    str(transaction_setting).lower() in ("on", "true", "1")
                    or not bool(has_write_privileges)
                )
            else:
                read_only_confirmed = True
        if not read_only_confirmed:
            logger.error("[HEALTH] RO connection has write privileges.")
            raise RuntimeError("La conexión RO no está en modo read-only")
        return {
            "status": "ok",
            "database": "postgresql" if IS_POSTGRES else "sqlite",
            "copilot_read_only": True,
        }
    except Exception:
        logger.exception("[HEALTH] Database readiness check failed")
        raise HTTPException(status_code=503, detail="Servicio temporalmente no disponible")

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)

@app.middleware("http")
async def add_security_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    if IS_PRODUCTION:
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
    return response

DEFAULT_CORS_ORIGINS = (
    ["https://fivemin-xi.vercel.app"]
    if IS_PRODUCTION
    else [
        "http://localhost:3000",
        "http://localhost:4000",
        "http://localhost:5173",
        "https://fivemin-xi.vercel.app",
    ]
)
CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", ",".join(DEFAULT_CORS_ORIGINS)).split(",")
    if origin.strip()
]
if "*" in CORS_ORIGINS:
    raise RuntimeError("CORS_ORIGINS no puede contener '*' cuando se usan credenciales.")

app.include_router(access.router, prefix="/api/v1")
app.include_router(copilot.context_router, prefix="/api/v1")
app.include_router(analytics.router, prefix="/api/v1")
app.include_router(copilot.router, prefix="/api/v1")
app.include_router(inventory.router, prefix="/api/v1")
app.include_router(settings.router, prefix="/api/v1")
app.include_router(agents.router, prefix="/api/v1")
app.include_router(libreria.router, prefix="/api/v1/libreria")
app.include_router(data_import.router, prefix="/api/v1")
app.include_router(margin.router, prefix="/api/v1")

@app.post("/api/v1/seed", status_code=status.HTTP_201_CREATED)
@limiter.limit("1/minute")
def seed_database(
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_active_admin)
):
    """Rellena la base de datos con datos de demostración si está vacía."""
    from . import seed_data
    try:
        if db.query(models.Producto).count() > 0:
            return {"message": "La base de datos ya contiene datos. Usa otro endpoint para limpiar si es necesario."}
        
        seed_data.crear_datos_demo(db)
        return {"message": "Datos de demostración generados con éxito."}
    except Exception:
        raise HTTPException(status_code=500, detail="Error interno durante la generación de datos.")

@app.get("/api/v1/empresas", response_model=List[dict])
def get_empresas(
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_active_admin)
):
    empresas = db.query(models.Empresa).all()
    return [{"id": e.id, "nombre": e.nombre} for e in empresas]

# CORS debe envolver también el manejador de errores de FastAPI. De otro modo
# un 500 pierde las cabeceras y el navegador lo presenta como un error CORS.
app = CORSMiddleware(
    app=app,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=8080) # nosec B104
