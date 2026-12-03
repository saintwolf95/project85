from fastapi import FastAPI, Depends, HTTPException, status, Request
from typing import List
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from .api.deps import get_current_active_admin
from .core.security import IS_PRODUCTION
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from .safe_diagnostics import registrar_error
from .arranque_esquema import comprobar_esquema, exigir_funcion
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


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Incluso con una variable equivocada, PostgreSQL no se modifica al iniciar
    # la API. El bootstrap automático es solo para SQLite de desarrollo.
    inicializar_demo = ALLOW_SCHEMA_INIT and not IS_PRODUCTION and engine.dialect.name == "sqlite"
    if inicializar_demo:
        models.Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            try:
                if not db.query(models.Usuario.id).first():
                    seed_data.crear_datos_demo(db)
            except Exception as error:
                registrar_error(logger, "database.startup.demo_local", error)
    elif ALLOW_SCHEMA_INIT:
        logger.warning("[STARTUP] ALLOW_SCHEMA_INIT ignorado fuera de SQLite de desarrollo; aplicar migraciones aprobadas.")

    app.state.esquema_disponible = comprobar_esquema(engine)
    tareas = []
    if inicializar_demo:
        from .copilot_telemetria import ciclo_retencion_copilot
        from .shared_sales_materialized import ciclo_materializacion

        tareas.append(asyncio.create_task(ciclo_retencion_copilot(SessionLocal)))
        tareas.append(asyncio.create_task(ciclo_materializacion(SessionLocal)))
        if ENABLE_DAILY_AGENT_REPORTS:
            from .daily_agents import daily_reports_loop
            tareas.append(asyncio.create_task(daily_reports_loop()))
    else:
        logger.info("[STARTUP] Solo lectura; los trabajos de escritura requieren operación separada.")
    try:
        yield
    finally:
        for tarea in tareas:
            tarea.cancel()
        if tareas:
            await asyncio.gather(*tareas, return_exceptions=True)

app = FastAPI(
    title="API de Supply Chain",
    description="Backend Multi-Tenant con FastAPI y SQLite in-memory",
    version="2.25.0",
    lifespan=lifespan,
    docs_url=None if IS_PRODUCTION else "/docs",
    redoc_url=None if IS_PRODUCTION else "/redoc",
    openapi_url=None if IS_PRODUCTION else "/openapi.json",
)

@app.exception_handler(SQLAlchemyError)
async def error_de_base_de_datos(_request: Request, error: SQLAlchemyError):
    # Evita que el servidor HTTP emita una traza con SQL y parámetros.
    registrar_error(logger, "database.peticion", error)
    return JSONResponse(status_code=500, content={"detail": "Error interno de base de datos."})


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
        estado = getattr(request.app.state, "esquema_disponible", {})
        return {
            "status": "degraded" if estado and not all(estado.values()) else "ok",
            "database": "postgresql" if IS_POSTGRES else "sqlite",
            "copilot_read_only": True,
        }
    except Exception as error:
        registrar_error(logger, "database.health", error)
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

app.include_router(access.router, prefix="/api/v1", dependencies=[Depends(exigir_funcion("acceso"))])
app.include_router(copilot.context_router, prefix="/api/v1", dependencies=[Depends(exigir_funcion("contexto"))])
app.include_router(analytics.router, prefix="/api/v1", dependencies=[Depends(exigir_funcion("analitica"))])
app.include_router(copilot.router, prefix="/api/v1", dependencies=[Depends(exigir_funcion("acceso"))])
app.include_router(inventory.router, prefix="/api/v1", dependencies=[Depends(exigir_funcion("inventario"))])
app.include_router(settings.router, prefix="/api/v1", dependencies=[Depends(exigir_funcion("configuracion"))])
app.include_router(agents.router, prefix="/api/v1", dependencies=[Depends(exigir_funcion("agentes"))])
app.include_router(libreria.router, prefix="/api/v1/libreria", dependencies=[Depends(exigir_funcion("libreria"))])
app.include_router(data_import.router, prefix="/api/v1", dependencies=[Depends(exigir_funcion("importacion"))])
app.include_router(margin.router, prefix="/api/v1", dependencies=[Depends(exigir_funcion("margen"))])

@app.post("/api/v1/seed", status_code=status.HTTP_201_CREATED, dependencies=[Depends(exigir_funcion("importacion"))])
@limiter.limit("1/minute")
def seed_database(
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_active_admin)
):
    """Rellena la base de datos con datos de demostración si está vacía."""
    if IS_PRODUCTION or engine.dialect.name != "sqlite":
        raise HTTPException(404, "Operación no disponible.")
    from . import seed_data
    try:
        if db.query(models.Producto).count() > 0:
            return {"message": "La base de datos ya contiene datos. Usa otro endpoint para limpiar si es necesario."}
        
        seed_data.crear_datos_demo(db)
        return {"message": "Datos de demostración generados con éxito."}
    except Exception:
        raise HTTPException(status_code=500, detail="Error interno durante la generación de datos.")

@app.get("/api/v1/empresas", response_model=List[dict], dependencies=[Depends(exigir_funcion("base"))])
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
    expose_headers=["Retry-After"],
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=8080) # nosec B104
