"""Comprobación de arranque, sin reparar ni crear objetos en la base."""
import logging

from fastapi import HTTPException, Request
from sqlalchemy import inspect, text

from . import models
from .copilot_scope import origen_disponible
from .safe_diagnostics import registrar_error

logger = logging.getLogger(__name__)

_BASE = "usuarios empresas"
_ACCESO = _BASE + " usuario_permisos usuario_permisos_eventos"
_VENTAS = _ACCESO + " productos ventas_historicas clientes"
_INVENTARIO = _ACCESO + " productos inventario_snapshot inventario_historico"
_AGENTES = (_VENTAS + " inventario_snapshot inventario_historico agent_settings agent_insights agent_study_snapshots "
            "agent_executions agent_execution_runs agent_execution_members agent_signals agent_episodes "
            "agent_signal_links agent_signal_feedback agent_decisions agent_decision_steps agent_notification_recipients "
            "agent_notification_logs agent_chats agent_messages llm_usage_events empresa_reglas_negocio "
            "libreria_documentos usuario_onboarding usuario_onboarding_eventos")
_COPILOT = ("copilot_chats copilot_messages copilot_turns copilot_turn_metrics "
            "copilot_preguntas_no_reconocidas copilot_preferencias copilot_vistas_fijadas")
REQUISITOS = {nombre: frozenset(tablas.split()) for nombre, tablas in {
    "base": _BASE, "acceso": _ACCESO, "contexto": _ACCESO, "copilot": _VENTAS + " " + _COPILOT,
    "datos_copilot": _VENTAS + " inventario_snapshot producto_metricas",
    "briefing": _ACCESO + " copilot_preferencias agent_signals",
    "analitica": _VENTAS + " inventario_snapshot inventario_historico producto_metricas agent_insights",
    "inventario": _INVENTARIO + " producto_metricas registro_po empresa_estadisticas",
    "configuracion": _ACCESO + " agent_settings", "agentes": _AGENTES,
    "libreria": _ACCESO + " libreria_documentos",
    "importacion": _VENTAS + " inventario_snapshot inventario_historico producto_metricas registro_po",
    "margen": _VENTAS,
}.items()}

_PRIVADAS = frozenset((_COPILOT + " usuario_permisos usuario_permisos_eventos").split())
_PRIVILEGIOS_INSEGUROS = text("""
    SELECT c.relname
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = current_schema() AND c.relname = ANY(:tablas)
       AND (NOT c.relrowsecurity
          OR EXISTS (SELECT 1 FROM aclexplode(c.relacl) a WHERE a.grantee = 0)
          OR EXISTS (SELECT 1 FROM pg_attribute col CROSS JOIN LATERAL aclexplode(col.attacl) a
                     WHERE col.attrelid = c.oid AND a.grantee = 0)
          OR EXISTS (SELECT 1 FROM pg_roles r WHERE r.rolname IN ('anon', 'authenticated')
                      AND (has_any_column_privilege(r.oid, c.oid, 'SELECT,INSERT,UPDATE,REFERENCES')
                        OR has_table_privilege(r.oid, c.oid, 'DELETE,TRUNCATE,TRIGGER'))))
""")


def comprobar_esquema(engine) -> dict[str, bool]:
    try:
        with engine.connect() as conn:
            if conn.dialect.name == "postgresql":
                conn.execute(text("SET TRANSACTION READ ONLY"))
            inspector = inspect(conn)
            inspeccionadas = {tabla: {c["name"] for c in cols}
                               for (_, tabla), cols in inspector.get_multi_columns().items()}
            seguras = {tabla for tabla, columnas in inspeccionadas.items()
                       if tabla in models.Base.metadata.tables
                       and set(models.Base.metadata.tables[tabla].columns.keys()) <= columnas}
            if conn.dialect.name == "postgresql":
                seguras.difference_update(conn.execute(
                    _PRIVILEGIOS_INSEGUROS, {"tablas": sorted(_PRIVADAS)},
                ).scalars())
                inmutables = dict(conn.execute(text("""
                    SELECT c.relname, t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = current_schema() AND NOT t.tgisinternal AND t.tgenabled IN ('O', 'A')
                      AND t.tgname IN ('copilot_chats_empresa_origen_v225', 'copilot_vistas_empresa_origen_v225')
                """)).all())
                for tabla, trigger in (("copilot_chats", "copilot_chats_empresa_origen_v225"),
                                       ("copilot_vistas_fijadas", "copilot_vistas_empresa_origen_v225")):
                    if inmutables.get(tabla) != trigger:
                        seguras.discard(tabla)
            if not origen_disponible(inspector):
                seguras.discard("copilot_chats")
            for tabla, columna in (("copilot_turn_metrics", "empresa_turno_id"), ("copilot_vistas_fijadas", "empresa_id")):
                if tabla in seguras and any(c["name"] == columna and c["nullable"] for c in inspector.get_columns(tabla)):
                    seguras.discard(tabla)
    except Exception as error:
        registrar_error(logger, "database.startup.verificacion_solo_lectura", error)
        seguras = set()
    estado = {nombre: tablas <= seguras for nombre, tablas in REQUISITOS.items()}
    for nombre, operativo in estado.items():
        if not operativo:
            logger.warning("[STARTUP] Función desactivada: %s. Revisar esquema/permisos y migraciones aprobadas.", nombre)
    return estado


def exigir_funcion(nombre):
    def verificar(request: Request):
        estado = getattr(request.app.state, "esquema_disponible", None)
        if estado is not None and not estado[nombre]:
            raise HTTPException(503, "Función no disponible: esquema o permisos pendientes de verificación.")
    return verificar
