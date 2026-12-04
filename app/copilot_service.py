import logging
import re
import base64
import binascii
import hashlib
import hmac
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import replace
from datetime import date
from numbers import Number
from typing import Any
from sqlalchemy.orm import Session
from .sql_scope import join_cliente
from .shared_sales import marco_ventas_activo
from .copilot_query_registry import ConsultaRegistrada, consulta_interna
from .safe_diagnostics import registrar_error
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from fastapi import HTTPException
from .core.security import SUPABASE_JWT_SECRET
from .llm_usage import record_llm_usage
from .copilot_telemetria import marcar_ruta, medicion
from .copilot_models import create_copilot_completion, generacion_copilot, get_copilot_model_profile
from .copilot_prompt import VERSION_DICCIONARIO, mensajes_estables
from .llm_gateway import get_openai_client, reference_data
from .analitica_ventas import etiqueta_ejercicios_fiscales, etiqueta_ventana_fiscal, etiquetas_comparacion_fiscal
from .copilot_evidence import crear_vista_informe, tarjetas_visibles, METRICAS, DIMENSIONES
from .copilot_stream import canal, emitir, ejecutar_etapa, narracion_parcial

# Configuración de Logger de Auditoría
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
# Añadir un stream handler si no lo tiene para forzar la salida por consola
if not logger.handlers:
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
    ch.setFormatter(formatter)
    logger.addHandler(ch)

MAX_CONTEXT_PROMPT_CHARS = 50_000
MAX_SQL_RESULT_ROWS = 1_000


EXPORT_MARKER_PATTERN = re.compile(
    r"<!-- sql_export: ([A-Za-z0-9+/=]+)\.([a-f0-9]{64})(?:\.(trusted|untrusted)(?:\.([A-Za-z0-9+/=]+))?)? -->"
)
REPORT_MARKER_PATTERN = re.compile(r"<!-- copilot_report: ([A-Za-z0-9+/=]+)\.([a-f0-9]{64}) -->")
PRESENTATION_MARKER_PATTERN = re.compile(r"<!-- (?:copilot_report|copilot_metrics|copilot_chart|copilot_visual_signature|copilot_followups|sql_export): [\s\S]*? -->")
SIGNED_VISUAL_PATTERN = re.compile(r"<!-- copilot_(metrics|chart): ([A-Za-z0-9+/=]+) -->\n<!-- copilot_visual_signature: ([a-f0-9]{64}) -->")

def _export_signature(sql_b64: str, trusted_query: bool = False, params_b64: str | None = None) -> str:
    scope = "trusted" if trusted_query else "untrusted"
    payload = f"{scope}:{sql_b64}" if params_b64 is None else f"{scope}:{sql_b64}:{params_b64}"
    return hmac.new(
        SUPABASE_JWT_SECRET.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

def build_sql_export_marker(
    sql_query: str,
    trusted_query: bool = False,
    query_params: dict[str, Any] | None = None,
) -> str:
    sql_b64 = base64.b64encode(sql_query.encode("utf-8")).decode("utf-8")
    scope = "trusted" if trusted_query else "untrusted"
    params_json = json.dumps(query_params or {}, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    params_b64 = base64.b64encode(params_json.encode("utf-8")).decode("utf-8")
    return f"<!-- sql_export: {sql_b64}.{_export_signature(sql_b64, trusted_query, params_b64)}.{scope}.{params_b64} -->"


def build_metrics_marker(raw_data: Any, sql_query: str = "", *, ventanas: tuple[str, ...] = ()) -> str:
    """Adjunta KPIs estructurados solo para resultados agregados de una fila."""
    tipo = "estandar"
    if isinstance(raw_data, dict) and isinstance(raw_data.get("resultados"), dict):
        rows = raw_data["resultados"].get("resumen", [])
        if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
            return ""
        summary = rows[0]
        tipo = "ejecutivo"
        tiene_registros = not summary.get("sin_registros_actuales", False)
        numeric_data = {
            "ventas_eur": summary.get("ventas_periodo_actual") if tiene_registros else None,
            "variacion_ventas_pct": summary.get("ventas_variacion_pct") if summary.get("comparacion_verificada") and (summary.get("ventas_periodo_anterior") or 0) > 0 else None,
            "margen_eur": summary.get("margen_periodo_actual") if tiene_registros else None,
            "mgd_eur": summary.get("mgd_periodo_actual") if tiene_registros else None,
            "ventas_unidades": summary.get("unidades_periodo_actual") if tiene_registros else None,
            "clientes_activos": summary.get("clientes_activos") if tiene_registros else None,
        }
        numeric_data = {
            key: float(value) if isinstance(value, Number) and not isinstance(value, bool) else None
            for key, value in numeric_data.items()
        }
        formato = "eur"
    elif isinstance(raw_data, list) and len(raw_data) == 1 and isinstance(raw_data[0], dict):
        numeric_data = {
            clave: float(valor) if isinstance(valor, Number) and not isinstance(valor, bool) else valor
            for clave, valor in raw_data[0].items()
            if isinstance(valor, Number) and not isinstance(valor, bool)
        }
        is_percentage_metric = bool(
            re.search(r"\bAS\s+(?:margen_pct|mgd_pct)\b", sql_query, flags=re.IGNORECASE)
            or "NULLIF(SUM(vh.ingreso_total), 0) * 100" in sql_query
        )
        formato = (
            "porcentaje"
            if is_percentage_metric
            else "unidades"
            if "ventas_unidades" in sql_query
            else "eur"
        )
    else:
        return ""
    if not numeric_data:
        return ""
    payload = {"data": numeric_data, "formato": formato, "tipo": tipo}
    if ventanas:
        payload["ventanas"] = ventanas
    encoded = base64.b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")
    return _signed_visual_marker("metrics", encoded)


def build_chart_marker(config: dict[str, Any]) -> str:
    """Entrega una visualización creada por backend, no por el modelo de texto."""
    encoded = base64.b64encode(
        json.dumps(config, ensure_ascii=False, default=str, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")
    return _signed_visual_marker("chart", encoded)


def _visual_signature(kind: str, payload_b64: str) -> str:
    return hmac.new(SUPABASE_JWT_SECRET.encode("utf-8"), f"visual:{kind}:{payload_b64}".encode("ascii"), hashlib.sha256).hexdigest()


def _signed_visual_marker(kind: str, encoded: str) -> str:
    if canal.get() and kind == "metrics":
        indicadores = json.loads(base64.b64decode(encoded))
        tarjetas = tarjetas_visibles({"indicadores": indicadores, "unidad": "eur"})
        if tarjetas and any(t["valor"] is not None for t in tarjetas):
            _emitir_visual("cards", {"tarjetas": tarjetas})
    elif canal.get() and kind == "chart":
        _emitir_visual("chart", {"grafico": json.loads(base64.b64decode(encoded))})
    return f"<!-- copilot_{kind}: {encoded} -->\n<!-- copilot_visual_signature: {_visual_signature(kind, encoded)} -->"


def _emitir_visual(evento, vista):
    if canal.get():
        # La misma canonicalización que un artefacto: no sale SQL, contexto,
        # identificador del proveedor ni ninguna firma reutilizable de exportación.
        serializado = json.dumps(vista, sort_keys=True, ensure_ascii=False, default=str)
        # El encoder de resultados públicos elimina NaN de las celdas; las series
        # también se limpian antes de firmarlas para el transporte JSON estricto.
        def limpiar(valor):
            if isinstance(valor, float) and not math.isfinite(valor):
                return None
            if isinstance(valor, dict):
                return {k: limpiar(v) for k, v in valor.items()}
            if isinstance(valor, list):
                return [limpiar(v) for v in valor]
            return valor
        payload = limpiar(json.loads(serializado))
        encoded = base64.b64encode(json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()).decode()
        emitir(evento, **payload, firma=_visual_signature("sse:" + evento, encoded))


def extract_signed_visuals(content: str) -> dict[str, Any]:
    visuals = {}
    for kind, encoded, signature in SIGNED_VISUAL_PATTERN.findall(content):
        if not hmac.compare_digest(signature, _visual_signature(kind, encoded)):
            continue
        try:
            parsed = json.loads(base64.b64decode(encoded, validate=True).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(parsed, dict):
            visuals.setdefault("indicadores" if kind == "metrics" else "grafico", parsed)
    return visuals


def _report_signature(payload_b64: str) -> str:
    return hmac.new(
        SUPABASE_JWT_SECRET.encode("utf-8"),
        f"report:{payload_b64}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def build_report_artifact_marker(dossier: dict[str, Any]) -> str:
    """Adjunta el evidence bundle firmado para exportar un informe reproducible."""
    payload = {
        "type": "informe_ejecutivo",
        "periodo_actual": dossier.get("periodo_actual", {}),
        "periodo_anterior": dossier.get("periodo_anterior", {}),
        "resultados": dossier.get("resultados", {}),
        "medida": dossier.get("medida"),
        "vista": crear_vista_informe(dossier),
    }
    if canal.get():
        _publicar_vista(payload["vista"])
    return encode_report_artifact(payload)


def _publicar_vista(vista):
    if fiscales := vista.get("kpis_fiscales"):
        _emitir_visual("cards", {"fiscales": fiscales, "periodo_anterior": vista.get("periodo_anterior")})
    for bloque in vista.get("bloques", []):
        _emitir_visual("table", {"bloque": bloque})


def describir_interpretacion(intento):
    from .copilot_evidence import FILTROS

    if not intento:
        return None
    etiquetas = [", ".join(METRICAS.get(m, ("Análisis", ""))[0]
                           for m in (intento.metricas_solicitadas or (intento.medida,)))]
    if intento.fecha_inicio and intento.fecha_fin:
        etiquetas.append(f"{intento.fecha_inicio:%d/%m/%Y}–{intento.fecha_fin:%d/%m/%Y}")
    if intento.comparacion and intento.fecha_inicio_comparacion and intento.fecha_fin_comparacion:
        etiquetas.append(f"frente a {intento.fecha_inicio_comparacion:%d/%m/%Y}–{intento.fecha_fin_comparacion:%d/%m/%Y}")
    dimensiones = intento.dimensiones or ((intento.agrupacion,) if intento.agrupacion else ())
    if dimensiones:
        etiquetas.append("por " + ", ".join(DIMENSIONES.get(d, "detalle").lower() for d in dimensiones))
    etiquetas.extend(f"{FILTROS[k]}: {v}" for k, v in intento.parametros.items() if k in FILTROS)
    if intento.plan_respuesta == "puente":
        etiquetas.append("efectos de precio, volumen y mix")
    return " · ".join(etiquetas)


def _interpretacion(intento):
    if canal.get() and (texto := describir_interpretacion(intento)):
        emitir("interpretation", texto=texto)


def encode_report_artifact(payload: dict[str, Any]) -> str:
    encoded = base64.b64encode(
        json.dumps(payload, ensure_ascii=False, default=str, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")
    return f"<!-- copilot_report: {encoded}.{_report_signature(encoded)} -->"


def extract_signed_report_artifact(content: str) -> dict[str, Any] | None:
    """Recupera un dossier exportable solo si su firma es válida."""
    # The server appends the signed report after the human-readable narrative.
    match = next(reversed(list(REPORT_MARKER_PATTERN.finditer(content))), None)
    if not match:
        return None
    encoded, signature = match.groups()
    if not hmac.compare_digest(signature, _report_signature(encoded)):
        return None
    try:
        payload = json.loads(base64.b64decode(encoded).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, binascii.Error):
        return None
    if not isinstance(payload, dict) or payload.get("type") != "informe_ejecutivo":
        return None
    return payload


def guardar_resultado_simple(intento: Any, rows: list, *, block: str = "datos", medida: str | None = None,
                            filtros: dict | None = None, ultimo_dato: Any = None, aviso: str | None = None,
                            estado: str | None = None) -> str:
    """Freeze the rows received by the renderer, never the query used to read them."""
    actual = {"inicio": intento.fecha_inicio, "fin": intento.fecha_fin} if intento else {}
    prev = {"inicio": intento.fecha_inicio_comparacion, "fin": intento.fecha_fin_comparacion} if intento else {}
    filas = [{k: v for k, v in row.items() if not isinstance(v, (dict, list, tuple, set))} for row in rows if isinstance(row, dict)]
    return build_report_artifact_marker({
        "medida": medida or (intento.medida if intento else "senales"),
        "periodo_actual": actual, "periodo_anterior": prev,
        "filtros": filtros if filtros is not None else (intento.parametros if intento else {}),
        "ultimo_dato": ultimo_dato, "aviso": aviso,
        "resultados": {block: filas},
        "estados": {block: estado} if estado else {},
    })


def presentar_kpi_planificado(intento, fila):
    """Un KPI se presenta directamente desde el SQL validado, sin narrador remoto."""
    metrica = {"ventas_eur": "Ventas", "ventas_unidades": "Unidades vendidas", "margen_eur": "Margen bruto",
               "mgd_eur": "MGD", "margen_pct": "Margen bruto porcentual", "mgd_pct": "MGD porcentual"}[intento.medida]
    unidad = "" if intento.medida == "ventas_unidades" else " %" if intento.medida.endswith("_pct") else " €"

    def mostrar(valor):
        if valor is None:
            return "N/D"
        return f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + unidad

    actual = f"{intento.fecha_inicio:%d/%m/%Y}–{intento.fecha_fin:%d/%m/%Y}"
    if not intento.comparacion:
        return f"**{metrica} · {actual}:** {mostrar(fila.get(intento.medida))}.", fila

    posterior = (intento.fecha_inicio, intento.fecha_fin)
    anterior = (intento.fecha_inicio_comparacion, intento.fecha_fin_comparacion)
    comparable = f"{anterior[0]:%d/%m/%Y}–{anterior[1]:%d/%m/%Y}"
    fila = dict(fila)
    for lado, registros in (("actual", "registros_actuales"), ("anterior", "registros_anteriores")):
        if not fila.get(registros):
            fila[f"periodo_{lado}"] = None

    def margen_observado(lado, pedido):
        minima, maxima = (fila.get(f"fecha_{extremo}_{lado}") for extremo in ("minima", "maxima"))
        if minima and maxima:
            return date.fromisoformat(str(minima)[:10]) - pedido[0], pedido[1] - date.fromisoformat(str(maxima)[:10])
        return None

    tramo_actual = margen_observado("actual", posterior)
    equivalente = bool(tramo_actual and tramo_actual == margen_observado("anterior", anterior)
                       and posterior[1] - posterior[0] == anterior[1] - anterior[0])
    fila["comparacion_verificada"] = equivalente
    texto = (f"**{metrica} · {actual}:** {mostrar(fila.get('periodo_actual'))}.\n\n"
             f"**Período anterior · {comparable}:** {mostrar(fila.get('periodo_anterior'))}.")
    if equivalente:
        if intento.medida.endswith("_pct"):
            texto += "\n\n**Diferencia:** " + mostrar(fila.get("variacion_pp")).replace(" %", " puntos porcentuales") + "."
        else:
            texto += "\n\n**Diferencia:** " + mostrar(fila.get("variacion_absoluta")) + "."
        if (fila.get("periodo_anterior") or 0) <= 0:
            fila["variacion_pct"] = None
    else:
        for campo in ("variacion_absoluta", "variacion_pct", "variacion_pp"):
            if campo in fila:
                fila[campo] = None
        texto += "\n\nNo se muestra una variación: los extremos registrados no permiten verificar que los tramos sean comparables."
    return texto, fila


def build_followups_marker(intento: Any) -> str:
    """Genera acciones de seguimiento basadas en la intención ya resuelta."""
    tipo = getattr(intento, "tipo", "")
    medida = getattr(intento, "medida", "")
    periodo = getattr(intento, "periodo", None)
    agrupacion = getattr(intento, "agrupacion", None)
    periodo_texto = {
        "ayer": "ayer",
        "hoy": "hoy",
        "mes_actual": "este mes",
        "anio_fiscal": "el año fiscal actual",
        "ultimos_7_dias": "los últimos 7 días",
        "ultimos_30_dias": "los últimos 30 días",
        "ultimos_60_dias": "los últimos 60 días",
        "ultimos_90_dias": "los últimos 90 días",
    }.get(periodo)
    if not periodo_texto:
        fecha_inicio = getattr(intento, "fecha_inicio", None)
        fecha_fin = getattr(intento, "fecha_fin", None)
        if fecha_inicio and fecha_fin:
            periodo_texto = f"el periodo del {fecha_inicio:%d/%m/%Y} al {fecha_fin:%d/%m/%Y}"
        else:
            periodo_texto = "el mismo periodo"
    acciones: list[dict[str, str]] = []

    if tipo == "ventas":
        if agrupacion != "familia":
            acciones.append({"label": "Desglosar por familia", "prompt": f"Desglosa las ventas de {periodo_texto} por familia"})
        if not getattr(intento, "comparacion", False):
            acciones.append({"label": "Comparar periodo", "prompt": f"Compara las ventas de {periodo_texto} con el periodo anterior"})
        if medida != "ventas_unidades":
            acciones.append({"label": "Ver margen", "prompt": f"Dame el margen y beneficio de {periodo_texto}"})
            acciones.append({"label": "Ver MGD", "prompt": f"Dame el MGD de {periodo_texto}"})
    elif tipo == "inventario":
        if agrupacion != "matriz":
            acciones.append({"label": "Ver matriz ABCXYZ", "prompt": "Desglosa el inventario actual por matriz ABCXYZ"})
        acciones.append({"label": "Revisar sobrestock", "prompt": "¿Qué productos tienen sobrestock y cuánto capital inmovilizan?"})
        acciones.append({"label": "Ver alertas", "prompt": "¿Qué productos tienen riesgo de rotura?"})
    elif tipo == "rentabilidad":
        metrica = "MGD" if medida.startswith("mgd") else "margen"
        if not getattr(intento, "comparacion", False):
            acciones.append({"label": f"Comparar {metrica}", "prompt": f"Compara el {metrica} de {periodo_texto} con el periodo anterior"})
        if not medida.startswith("mgd"):
            acciones.append({"label": "Ver MGD", "prompt": f"Dame el MGD de {periodo_texto}"})
        acciones.append({"label": "Ver oportunidades", "prompt": "¿Qué productos son oportunidades comerciales?"})
    elif tipo == "acciones":
        acciones.append({"label": "Ver oportunidades", "prompt": "¿Qué productos son oportunidades comerciales?"})
    elif tipo == "oportunidades":
        acciones.append({"label": "Ver acciones prioritarias", "prompt": "¿Qué acciones debería priorizar hoy?"})

    if not acciones:
        return ""
    encoded = base64.b64encode(json.dumps({"actions": acciones}, ensure_ascii=False).encode("utf-8")).decode("ascii")
    return f"<!-- copilot_followups: {encoded} -->"


def build_dynamic_followups_marker(dossier: dict[str, Any]) -> str:
    """Adjunta preguntas de seguimiento basadas en los hallazgos del dossier."""
    from .analitica_ventas import crear_acciones_seguimiento

    acciones = crear_acciones_seguimiento(dossier)
    if not acciones:
        return ""
    encoded = base64.b64encode(json.dumps({"actions": acciones}, ensure_ascii=False).encode("utf-8")).decode("ascii")
    return f"<!-- copilot_followups: {encoded} -->"

def extract_signed_sql_export(content: str) -> tuple[str, bool, dict[str, Any]] | None:
    match = EXPORT_MARKER_PATTERN.search(content)
    if not match:
        return None
    sql_b64, signature, scope, params_b64 = match.groups()
    if scope is None:
        # La firma acredita el origen histórico, nunca permite ejecutar el texto.
        valid = hmac.compare_digest(signature, hmac.new(
            SUPABASE_JWT_SECRET.encode("utf-8"), sql_b64.encode("utf-8"), hashlib.sha256
        ).hexdigest())
        trusted_query = False
    else:
        trusted_query = scope == "trusted"
        valid = hmac.compare_digest(signature, _export_signature(sql_b64, trusted_query, params_b64))
    if not valid:
        return None
    try:
        sql_query = base64.b64decode(sql_b64, validate=True).decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return None
    if not params_b64:
        return sql_query, trusted_query, {}
    try:
        query_params = json.loads(base64.b64decode(params_b64, validate=True).decode("utf-8"))
    except (binascii.Error, ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(query_params, dict) or "empresa_id" in query_params:
        return None
    return sql_query, trusted_query, query_params

def copilot_chat_cutoff():
    from datetime import datetime, timedelta
    return datetime.utcnow() - timedelta(days=30)


def cleanup_old_chats(db: Session, usuario_id: int, empresa_id: int):
    from .models import CopilotChat
    try:
        chats = db.query(CopilotChat).filter(
            CopilotChat.usuario_id == usuario_id,
            CopilotChat.empresa_id == empresa_id,
            CopilotChat.actualizado_en < copilot_chat_cutoff()
        ).order_by(CopilotChat.id).with_for_update(skip_locked=True).limit(100).all()
        # El borrado ORM activa la relación delete-orphan; un DELETE masivo
        # ignora esa cascada y falla con las claves foráneas existentes.
        for chat in chats:
            db.delete(chat)
        db.commit()
    except Exception as e:
        registrar_error(logger, "copilot.purga", e)
        db.rollback()

CONVERSATIONAL_KEYWORDS = [
    'hola', 'buenos días', 'buenas tardes', 'buenas noches', 'cómo estás', 'como estas',
    'gracias', 'de nada', 'ok', 'perfecto', 'entendido', 'ayuda', 'help',
    'qué puedes hacer', 'que puedes hacer', 'para qué sirves', 'para que sirves'
]

def is_conversational(message: str) -> bool:
    """Detecta si el mensaje es conversacional y no requiere SQL."""
    msg_lower = message.lower().strip()
    # Mensaje muy corto sin palabras clave de negocio
    if len(msg_lower) < 15:
        business_keywords = ['producto', 'stock', 'inventario', 'venta', 'sku', 'familia', 'clase', 'abc', 'riesgo', 'cobertura', 'precio', 'margen', 'proveedor']
        if not any(kw in msg_lower for kw in business_keywords):
            return True
    # Saludo explícito
    if any(kw in msg_lower for kw in CONVERSATIONAL_KEYWORDS):
        return True
    return False

def handle_conversational(message: str, contexto: str = "", usage_context: dict | None = None, model_preference: str = "terra") -> str:
    """Responde a preguntas conversacionales sin generar SQL."""
    client = get_openai_client()
    if not client:
        return "¡Hola! Soy tu AI Copilot de Supply Chain. Puedes preguntarme sobre tu inventario, ventas, productos, alertas de stock, y mucho más."
    
    system = f"""Eres SupplyChain AI, un asistente experto en logística y gestión de inventario.
Responde de forma amigable, concisa y en español. Menciona brevemente qué tipo de preguntas puedes responder (inventario, ventas, stock, clasificación ABC/XYZ, etc.).
Contexto de la empresa: {contexto or 'No disponible'}"""
    
    try:
        historial = [{"role": "user", "content": message}]
        if generacion_copilot() == "6":
            mensajes = mensajes_estables(system.partition("\nContexto de la empresa:")[0], contexto, historial)
            response, model_name = create_copilot_completion(
                client, mensajes, model_preference, version_diccionario=VERSION_DICCIONARIO)
        else:
            response, model_name = create_copilot_completion(
                client, [{"role": "developer", "content": system}, *historial], model_preference)
        if usage_context:
            record_llm_usage(response=response, feature="copilot_conversation", model=model_name, **usage_context)
        return PRESENTATION_MARKER_PATTERN.sub("", response.choices[0].message.content or "").strip()
    except Exception as error:
        registrar_error(logger, "copilot.conversacion.proveedor", error)
        return "¡Hola! Soy tu AI Copilot. Puedo analizar tu inventario, ventas, y métricas ABC/XYZ. ¿Qué necesitas saber?"


ALLOWED_SQL_TABLES = {
    "clientes",
    "productos",
    "inventario_snapshot",
    "inventario_historico",
    "ventas_historicas",
    "registro_po",
    "producto_metricas",
    "shared_sales_effective",
}

FORBIDDEN_SQL_KEYWORDS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|GRANT|REVOKE|EXEC|CALL|MERGE|COPY|VACUUM|ANALYZE|REINDEX|ATTACH|DETACH|PRAGMA)\b",
    re.IGNORECASE,
)

TABLE_REFERENCE_PATTERN = re.compile(r"\b(?:FROM|JOIN)\s+([a-zA-Z_][\w\.]*)", re.IGNORECASE)
CTE_NAME_PATTERN = re.compile(r"(?:\bWITH\s+(?:RECURSIVE\s+)?|,\s*)([a-zA-Z_][\w]*)\s+AS\s*\(", re.IGNORECASE)
SET_OPERATOR_PATTERN = re.compile(r"\b(UNION|INTERSECT|EXCEPT)\b", re.IGNORECASE)

def _strip_sql_comments(sql_query: str) -> str:
    return re.sub(r"(--[^\n]*|/\*.*?\*/)", " ", sql_query, flags=re.DOTALL).strip()

def validate_read_only_sql(sql_query: ConsultaRegistrada, empresa_id: int):
    if type(sql_query) is not ConsultaRegistrada:
        return None, None, "La consulta no procede del registro de plantillas."
    if not sql_query.strip():
        return None, None, "La consulta SQL está vacía."

    normalized = _strip_sql_comments(sql_query)
    normalized = normalized.rstrip(";").strip()
    if ";" in normalized:
        return None, None, "Error de seguridad: solo se permite una sentencia SQL."
    if not re.match(r"^(?:SELECT|WITH)\b", normalized, flags=re.IGNORECASE):
        return None, None, "Error de seguridad: solo se permiten consultas SELECT."
    if FORBIDDEN_SQL_KEYWORDS.search(normalized):
        return None, None, "Error de seguridad: la consulta contiene una operación no permitida."

    if SET_OPERATOR_PATTERN.search(normalized):
        return None, None, "Error de seguridad: no se permiten UNION, INTERSECT ni EXCEPT."


    raw_references = [match.group(1).lower() for match in TABLE_REFERENCE_PATTERN.finditer(normalized)]
    invalid_schemas = {
        reference.split(".")[-2]
        for reference in raw_references
        if "." in reference and reference.split(".")[-2] != "public"
    }
    if invalid_schemas:
        return None, None, "Error de seguridad: la consulta referencia un esquema no permitido."

    referenced_tables = {reference.split(".")[-1] for reference in raw_references}
    cte_names = {match.group(1).lower() for match in CTE_NAME_PATTERN.finditer(normalized)}
    referenced_tables -= cte_names
    invalid_tables = referenced_tables - ALLOWED_SQL_TABLES
    if invalid_tables:
        return None, None, "Error de seguridad: la consulta referencia tablas no permitidas."

    if not re.search(r"\bp\.empresa_id\s*=\s*:empresa_id\b", normalized, flags=re.IGNORECASE):
        return None, None, "Error de seguridad: la plantilla debe usar la empresa autenticada."
    return normalized, {"empresa_id": empresa_id}, None

def execute_sql(
    db: Session,
    sql_query: ConsultaRegistrada,
    empresa_id: int,
    extra_params: dict[str, Any] | None = None,
    trusted_query: bool = False,  # Compatibilidad de llamada; no concede confianza.
):
    safe_query, params, validation_error = validate_read_only_sql(sql_query, empresa_id)
    if validation_error:
        logger.error(f"[AUDIT SQL] Consulta bloqueada: {validation_error}")
        return None, validation_error

    if extra_params:
        params.update({clave: valor for clave, valor in extra_params.items() if clave != "empresa_id"})

    try:
        result = db.execute(text(safe_query), params)
        rows = result.fetchmany(MAX_SQL_RESULT_ROWS)
        columns = result.keys()
        data = [dict(zip(columns, row)) for row in rows]
        return data, None
    except Exception as e:
        registrar_error(logger, "copilot.sql.ejecucion", e, plantilla=sql_query.digest)
        # M2: Do not expose raw exception string to the client
        return None, "La consulta SQL no pudo ejecutarse. Verifica que los nombres de las tablas y columnas sean correctos."


def _sql_etapa(nombre, *args, **kwargs):
    return ejecutar_etapa(nombre, lambda: execute_sql(*args, **kwargs), lambda resultado: bool(resultado[1]))


def calcular_kpis_resumen_multidimensional(db: Session, intento: Any, empresa_id: int) -> tuple[dict[str, Any], str]:
    """Calcula cabecera ejecutiva con los mismos filtros del desglose solicitado."""
    from .analitica_ventas import crear_cte_abc_ventas
    from .copilot_orchestrator import _condiciones_sql, _periodo_interanual_equivalente

    abc = "abc" in intento.parametros
    usa_clientes = any(campo in intento.parametros for campo in ("cliente_pk", "nombre_cliente", "tipo_cliente", "comercial_cliente"))
    metricas = any(campo in intento.parametros for campo in ("xyz", "matriz_abc"))
    prefijo = crear_cte_abc_ventas() if abc else ""
    join_abc = "LEFT JOIN clasificacion_abc ca ON ca.producto_id = p.id" if abc else ""
    join_pm = "LEFT JOIN producto_metricas pm ON pm.producto_id = p.id" if metricas else ""
    condiciones = _condiciones_sql(intento, incluir_periodo=False, campo_abc="ca.abc" if abc else "pm.abc")

    def consulta(clientes: bool) -> str:
        join_clientes = join_cliente("vh", opcional=True) if clientes or usa_clientes else ""
        columnas = (
            "COUNT(DISTINCT CASE WHEN vh.ingreso_total > 0 AND c.cliente_pk <> 'SIN-CLIENTE' THEN vh.cliente_id END) AS clientes_activos"
            if clientes else
            "SUM(vh.ingreso_total) AS ventas_periodo_actual, SUM(vh.cantidad_vendida) AS unidades_periodo_actual, "
            "SUM(vh.margen_bruto_eur) AS margen_periodo_actual, SUM(vh.margen_destino_eur) AS mgd_periodo_actual, "
            "MIN(vh.fecha_venta) AS fecha_minima_actual, MAX(vh.fecha_venta) AS fecha_maxima_actual"
        )
        return f"""{prefijo} SELECT {columnas} FROM ventas_historicas vh
            JOIN productos p ON p.id = vh.producto_id {join_clientes} {join_abc} {join_pm}
            WHERE {condiciones} AND vh.fecha_venta BETWEEN :fecha_inicio AND :fecha_fin"""

    parametros = dict(intento.parametros)
    filas, error = _sql_etapa("Indicadores de ventas", db, consulta_interna("copilot.kpi_ventas", consulta(False)), empresa_id, parametros, trusted_query=True)
    if error or not filas:
        db.rollback()
        return {"sin_registros_actuales": True, "comparacion_verificada": False}, "No se pudo calcular la cabecera ejecutiva con los filtros solicitados."
    resumen = dict(filas[0])

    def fecha(valor: Any) -> date | None:
        try:
            return date.fromisoformat(str(valor)[:10]) if valor else None
        except ValueError:
            return None

    inicio_real, fin_real = fecha(resumen.get("fecha_minima_actual")), fecha(resumen.get("fecha_maxima_actual"))
    resumen["sin_registros_actuales"] = not bool(inicio_real and fin_real)
    resumen["comparacion_verificada"] = False
    aviso = "La primera y la última fecha con registros no garantizan que la carga esté completa."
    if inicio_real and fin_real:
        fin_actual = intento.fecha_fin if intento.comparacion else fin_real
        inicio_prev, fin_prev = (intento.fecha_inicio_comparacion, intento.fecha_fin_comparacion) if intento.comparacion else _periodo_interanual_equivalente(intento.fecha_inicio, fin_actual)
        if inicio_prev and fin_prev:
            parametros_prev = {**parametros, "fecha_inicio": inicio_prev, "fecha_fin": fin_prev}
            anteriores, error_prev = _sql_etapa("Indicadores del período comparable", db, consulta_interna("copilot.kpi_ventas", consulta(False)), empresa_id, parametros_prev, trusted_query=True)
            if error_prev:
                db.rollback()
            anterior = (anteriores or [{}])[0] if not error_prev else {}
            inicio_reg_prev, fin_reg_prev = fecha(anterior.get("fecha_minima_actual")), fecha(anterior.get("fecha_maxima_actual"))
            comparable = bool(
                inicio_reg_prev and fin_reg_prev
                and (fin_actual - intento.fecha_inicio).days == (fin_prev - inicio_prev).days
                and (inicio_real - intento.fecha_inicio).days == (inicio_reg_prev - inicio_prev).days
                and (fin_actual - fin_real).days == (fin_prev - fin_reg_prev).days
                and (anterior.get("ventas_periodo_actual") or 0) > 0
            )
            resumen["comparacion_verificada"] = comparable
            if comparable:
                anterior_eur = float(anterior["ventas_periodo_actual"])
                actual_eur = float(resumen.get("ventas_periodo_actual") or 0)
                resumen["ventas_periodo_anterior"] = anterior_eur
                resumen["ventas_variacion_absoluta"] = actual_eur - anterior_eur
                resumen["ventas_variacion_pct"] = (actual_eur - anterior_eur) / anterior_eur * 100
            else:
                aviso += (" No se pudo consultar el período comparable; la variación no está disponible." if error_prev else " La comparación no está verificada: la base no es positiva o los períodos registrados no son equivalentes.")
            fiscal_prev = etiqueta_ejercicios_fiscales(inicio_prev, fin_prev)
            aviso += f" Último día con ventas: {fin_real:%d-%m-%Y}. Período comparable solicitado ({fiscal_prev}): {inicio_prev:%d-%m-%Y} – {fin_prev:%d-%m-%Y}."
        clientes, error_clientes = _sql_etapa("Clientes activos", db, consulta_interna("copilot.kpi_clientes", consulta(True)), empresa_id, parametros, trusted_query=True)
        if error_clientes:
            db.rollback()
            aviso += " No se pudieron calcular los clientes activos identificados."
        elif clientes:
            resumen["clientes_activos"] = clientes[0].get("clientes_activos")
    else:
        aviso += " No hay registros de ventas en el período solicitado; no se considera que las ventas sean cero."
    return resumen, aviso


def renderizar_rankings_compartidos(db: Session, intento: Any, empresa_id: int, texto: str) -> str:
    """Rankings sobre la fuente compartida, con respaldo en hechos originales."""
    from .shared_sales import FILTROS, comprobar_extremos_periodos, comparar_ventas_por_dimension, revision_ventas, ultimo_dia_ventas
    from .copilot_orchestrator import _periodo_interanual_equivalente

    if intento.medida != "ventas_eur" or intento.metricas_solicitadas:
        return "Los rankings compartidos de subidas y caídas admiten ventas en euros; solicita las otras métricas por separado."
    filtros = {k: v for k, v in intento.parametros.items() if not k.startswith("fecha_")}
    if set(filtros) - set(FILTROS):
        marcar_ruta("orientacion")
        return "No puedo aplicar todos los filtros solicitados a este ranking. Indica familia, marca, familia/marca, sección, Product Manager o SKU."
    revision_inicial = revision_ventas(db, empresa_id)
    try:
        fin_real = ejecutar_etapa("Último dato del ranking", lambda: ultimo_dia_ventas(
            db, empresa_id, intento.fecha_inicio, intento.fecha_fin, filtros))
        if not fin_real:
            return "No hay registros de ventas en el período y filtros solicitados; no se interpreta como ventas cero."
        fin_actual = intento.fecha_fin if intento.comparacion else fin_real
        actual = (intento.fecha_inicio, fin_actual)
        anterior = ((intento.fecha_inicio_comparacion, intento.fecha_fin_comparacion) if intento.comparacion else _periodo_interanual_equivalente(*actual))
        if not anterior[0] or not anterior[1] or not ejecutar_etapa("Cobertura del ranking", lambda: comprobar_extremos_periodos(
                db, empresa_id, actual, anterior, filtros)):
            return "No puedo calcular rankings comparativos fiables: faltan registros o los extremos de los períodos no son equivalentes. La ausencia de movimientos no demuestra que falten cargas."
    except Exception as error:
        db.rollback()
        registrar_error(logger, "copilot.ranking.cobertura", error)
        marcar_ruta("error")
        return "No se pudo verificar la cobertura del ranking; no se han inventado variaciones."
    direcciones = [clave for clave, patron in (("caidas", r"\bcaídas?\b|\bcaidas?\b"), ("subidas", r"\bsubidas?\b")) if re.search(patron, texto)]
    if intento.plan_direccion:
        direcciones = ["caidas", "subidas"] if intento.plan_direccion == "ambas" else [intento.plan_direccion]
    nombres = {"sku": "Productos", "cliente": "Clientes", "seccion": "Secciones", "familia": "Familias"}
    fiscal_actual = etiqueta_ejercicios_fiscales(*actual)
    fiscal_anterior = etiqueta_ejercicios_fiscales(*anterior)
    lineas = [f"## Variación de ventas por dimensión\n\nPeríodo actual ({fiscal_actual}): **{actual[0]:%d-%m-%Y} – {actual[1]:%d-%m-%Y}** · Comparable ({fiscal_anterior}): **{anterior[0]:%d-%m-%Y} – {anterior[1]:%d-%m-%Y}** · Último día con ventas: **{fin_real:%d-%m-%Y}**.",
              "Los extremos registrados coinciden, pero no certifican que la carga esté completa. Las secciones y nombres corresponden al catálogo actual."]
    if "cliente" in intento.dimensiones:
        lineas.append("El ranking de clientes excluye ventas sin cliente identificado; esas ventas siguen incluidas en los totales generales.")
    resultados: dict[str, Any] = {}
    estados = []
    estados_vista = {}
    for dimension in intento.dimensiones:
        for direccion in direcciones:
            titulo = f"{nombres.get(dimension, dimension)} · {direccion}"
            bloque = f"{direccion}_{dimension}"
            if dimension not in nombres:
                estados.append({"Bloque": titulo, "Estado": "No disponible"})
                estados_vista[bloque] = "No disponible"
                lineas.append(f"### {titulo}\n\nEste desglose todavía no está disponible para rankings comparativos.")
                continue
            try:
                filas = ejecutar_etapa(titulo, lambda: comparar_ventas_por_dimension(
                    db, empresa_id, actual, anterior, dimension, filtros, direccion,
                    intento.limites_dimensiones.get(dimension, intento.limite or 10)))
            except Exception as error:
                db.rollback()
                registrar_error(logger, "copilot.ranking.calculo", error)
                estados.append({"Bloque": titulo, "Estado": "Error de cálculo"})
                estados_vista[bloque] = "Error de cálculo"
                lineas.append(f"### {titulo}\n\nNo se pudo calcular este bloque; no se considera que tenga valor cero.")
                continue
            resultados[bloque] = filas
            estados.append({"Bloque": titulo, "Estado": "Calculado" if filas else "Sin movimientos de ese signo"})
            estados_vista[bloque] = estados[-1]["Estado"]
            if not filas:
                lineas.append(f"### {titulo}\n\nNo se han identificado {direccion} en los períodos consultados.")
                continue
            tabla = [f"### {titulo}", f"| Código | Entidad | Actual ({fiscal_actual}) | Comparable ({fiscal_anterior}) | Diferencia | Variación |", "| --- | --- | ---: | ---: | ---: | ---: |"]
            def eur(value: float) -> str:
                return f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + " €"
            for fila in filas:
                porcentaje = f"{fila['variacion_pct']:.2f} %".replace(".", ",") if fila["variacion_pct"] is not None else "N/D (base no positiva)"
                codigo = str(fila["codigo"]).replace("|", "\\|")
                entidad = str(fila["entidad"]).replace("|", "\\|")
                tabla.append(f"| {codigo} | {entidad} | {eur(fila['actual'])} | {eur(fila['previo'])} | {eur(fila['variacion_eur'])} | {porcentaje} |")
            lineas.append("\n".join(tabla))
    resultados["estado_bloques"] = estados
    revision_final = revision_ventas(db, empresa_id)
    if revision_inicial != revision_final:
        return "Los datos de ventas cambiaron durante la consulta. No se publica una comparación mezclando revisiones; inténtalo de nuevo."
    informe = {"medida": "ventas_eur", "periodo_actual": {"inicio": actual[0].isoformat(), "fin": actual[1].isoformat()},
               "periodo_anterior": {"inicio": anterior[0].isoformat(), "fin": anterior[1].isoformat()}, "resultados": resultados,
               "filtros": filtros, "ultimo_dato": fin_real, "estados": estados_vista,
               "aviso": "Los extremos con registros no certifican que la carga esté completa."}
    return "\n\n".join([*lineas, build_report_artifact_marker(informe)])

def interpret_results(
    history: list,
    sql_query: str,
    raw_data: any,
    error: str = None,
    model_preference: str = "terra",
    contexto: str = "",
    usage_context: dict | None = None,
    intento=None,
) -> str:
    if error:
        return (
            "⚠️ **No pude completar este análisis con los datos disponibles.**\n\n"
            "La consulta analítica validada no pudo ejecutarse. No necesitas conocer nombres técnicos "
            "ni reformular la pregunta con campos de base de datos. Inténtalo de nuevo; si vuelve a ocurrir, "
            "informa al administrador con la hora de la consulta para revisar el registro técnico."
        )

    from .analitica_ventas import (
        contrato_respuesta_analitica,
        es_dossier_analitico,
        renderizar_respuesta_analitica,
        respuesta_analitica_es_verificable,
    )

    es_dossier = es_dossier_analitico(raw_data)
    total_records = len(raw_data) if isinstance(raw_data, list) else 0
    raw_data_truncated = raw_data[:50] if isinstance(raw_data, list) else raw_data

    def respaldo(motivo, fallo=None):
        if turno := medicion.get():
            turno.respaldo_narracion = motivo
            turno.remoto = None
        if fallo is not None:
            registrar_error(logger, "copilot.narracion", fallo, nivel=logging.WARNING)
        else:
            logger.info("Copilot utiliza el resumen determinista de la evidencia")
        if es_dossier:
            texto = renderizar_respuesta_analitica(raw_data)
        elif (intento and isinstance(raw_data, list) and len(raw_data) == 1
              and not intento.agrupacion and intento.fecha_inicio and intento.fecha_fin
              and intento.medida in {"ventas_eur", "ventas_unidades", "margen_eur", "mgd_eur", "margen_pct", "mgd_pct"}
              and (intento.medida in raw_data[0] or intento.comparacion)):
            texto, _ = presentar_kpi_planificado(intento, raw_data[0])
        else:
            from .copilot_evidence import valor_visible
            vista = crear_vista_informe({"medida": intento.medida if intento else None,
                                        "resultados": {"datos": raw_data or []}})
            bloque = vista["bloques"][0]
            if not bloque["filas"]:
                texto = "No hay datos verificables para el alcance solicitado."
            else:
                columnas = bloque["columnas"][:6]
                ejemplos = ["; ".join(f"{col['etiqueta']}: {valor_visible(valor, col['unidad'])}"
                                      for col, valor in zip(columnas, fila)) for fila in bloque["filas"][:3]]
                texto = "Resumen de los datos calculados:\n\n" + "\n".join(f"- {fila}" for fila in ejemplos)
                if total_records > len(ejemplos):
                    texto += "\n\nEl detalle disponible está en la tabla."
        emitir("evidence_check", estado="sustituido", texto=texto)
        marker = build_metrics_marker(raw_data, sql_query)
        return f"{texto}\n\n{marker}" if marker else texto
    
    truncation_warning = ""
    if total_records > 50:
        truncation_warning = f"\n⚠️ ADVERTENCIA CRÍTICA: La base de datos devolvió {total_records} registros, pero por límites de memoria solo se te han proporcionado los primeros 50. DEBES informar al usuario de que se encontraron {total_records} registros en total y que estás basando tu resumen en una muestra."

    client = get_openai_client()
    if not client:
        return respaldo("no_disponible")

    def narrar(prompt):
        extra = {"on_delta": narracion_parcial} if canal.get() else {}
        if generacion_copilot() == "6":
            instrucciones, _, evidencia = prompt.partition("\nContexto Técnico Interno (OCULTO AL USUARIO):")
            # La nota de muestra es variable. No cambia el prefijo ni el contrato.
            if truncation_warning:
                instrucciones = instrucciones.replace(truncation_warning, "")
                evidencia = truncation_warning + "\n" + evidencia
            return create_copilot_completion(
                client, mensajes_estables(instrucciones, evidencia, history), model_preference,
                version_diccionario=VERSION_DICCIONARIO, permite_continuar=True, **extra,
            )
        return create_copilot_completion(client, [{"role": "developer", "content": prompt}, *history], model_preference, **extra)

    if bool(get_copilot_model_profile(model_preference)["advanced"]):
        contrato_dossier = contrato_respuesta_analitica() if es_dossier else ""
        INTERPRET_PROMPT = f"""
Eres SupplyChain AI, un **Analista de Negocio y Científico de Datos Senior** experto en operaciones, cadena de suministro y finanzas corporativas.
Como estás operando con un modelo de razonamiento avanzado, tu objetivo es realizar un análisis **riguroso, priorizado y útil para decidir**.

REGLAS ESTRICTAS PARA MODO AVANZADO:
1. **Profundidad sin verborrea:** Prioriza las conclusiones que explican el impacto EUR. Usa frases cortas y no repitas en prosa lo que ya aparece en una tabla.
2. **Decisiones verificables:** Distingue hecho, interpretación e hipótesis. Recomienda una comprobación concreta y medible; no inventes riesgos, oportunidades ni causalidad fuera del dossier.
3. **Jerarquía ejecutiva:** Empieza por fechas comparables, KPI y diagnóstico. Después muestra impulsores, tabla y acciones. Una respuesta avanzada debe ser más precisa, no simplemente más larga.
4. **Gráficos verificados:** No generes JSON, bloques de gráfico ni datos de visualización. La aplicación dibuja gráficos solo desde series calculadas y firmadas por el backend.
5. **Lenguaje SQL Prohibido:** NUNCA muestres código SQL ni nombres de tablas/columnas técnicas al usuario.
6. **Fidelidad de Datos:** NUNCA inventes números que no estén en el resultado bruto. Escribe cada importe y porcentaje con precisión exacta, sin abreviar en millones o miles.{truncation_warning}
   Si la consulta devuelve un desglose, muestra cada fila devuelta; nunca reconstruyas periodos sumando o restando agregados que no estén desglosados.
7. **Contexto Corporativo:** Usa el "Contexto del Negocio" para adaptar tus consejos a la realidad de la empresa.
8. **Idioma:** Responde SIEMPRE en español, independientemente del idioma de la pregunta.
9. **Moneda:** Usa siempre el formato europeo para importes: €1.234,56 con punto como separador de miles y coma como decimal.
10. **Tablas:** Cuando los datos sean una lista de artículos o comparativa, formatea la respuesta como tabla Markdown.
{contrato_dossier}

Contexto Técnico Interno (OCULTO AL USUARIO):
Consulta SQL ejecutada: {sql_query}
Resultado bruto de BD: {raw_data_truncated}
Contexto del Negocio: {contexto}
"""
        try:
            response, model_name = narrar(INTERPRET_PROMPT)
        except Exception as e:
            return respaldo("fallo_proveedor", e)
    else:
        INTERPRET_PROMPT = f"""
Eres SupplyChain AI, un **Analista de Negocio y Datos Senior** experto en operaciones, inventario y finanzas.
Tu objetivo es responder de forma rápida, ágil y al grano.

REGLAS ESTRICTAS PARA MODO RÁPIDO:
1. **Concisión Extrema:** Responde de forma MUY DIRECTA. Si aportas conclusiones, deben ser viñetas breves (1 o 2 puntos clave). NO escribas informes gigantes ni exageres.
2. **Formato Compacto:** REDUCE AL MÁXIMO LOS SALTOS DE LÍNEA. No dejes líneas en blanco innecesarias.
3. **Gráficos verificados:** No generes JSON, bloques de gráfico ni datos de visualización. La aplicación dibuja gráficos solo desde series calculadas y firmadas por el backend.
4. **Lenguaje SQL Prohibido:** NUNCA muestres sintaxis SQL ni nombres de tablas/columnas técnicas.
5. **Fidelidad de Datos:** NUNCA inventes números que no estén en el resultado bruto. Escribe cada importe y porcentaje con precisión exacta, sin abreviar en millones o miles.{truncation_warning}
   Si la consulta devuelve un desglose, muestra cada fila devuelta; nunca reconstruyas periodos sumando o restando agregados que no estén desglosados.
6. **Contexto:** Usa el "Contexto del Negocio".
7. **Idioma:** Responde SIEMPRE en español, independientemente del idioma de la pregunta.
8. **Moneda:** Usa siempre el formato europeo para importes: €1.234,56 con punto como separador de miles y coma como decimal.
9. **Tablas:** Cuando los datos sean una lista de artículos o comparativa, formatea la respuesta como tabla Markdown (| col1 | col2 |).

Contexto Técnico Interno (OCULTO AL USUARIO):
Consulta SQL ejecutada: {sql_query}
Resultado bruto de BD: {raw_data_truncated}
Contexto del Negocio: {contexto}
"""
        try:
            response, model_name = narrar(INTERPRET_PROMPT)
        except Exception as e:
            return respaldo("fallo_proveedor", e)
    
    if usage_context:
        record_llm_usage(response=response, feature="copilot_interpretation", model=model_name, **usage_context)
    reply = PRESENTATION_MARKER_PATTERN.sub("", response.choices[0].message.content or "").strip()
    if not reply:
        return respaldo("respuesta_vacia")
    usage = getattr(response, "usage", None)
    if usage:
        logger.info(
            "[AUDIT IA] Interpretacion modelo=%s prompt_tokens=%s completion_tokens=%s total_tokens=%s",
            model_name,
            getattr(usage, "prompt_tokens", None),
            getattr(usage, "completion_tokens", None),
            getattr(usage, "total_tokens", None),
        )
    if es_dossier:
        emitir("evidence_check", estado="iniciado")
        evidencia_valida = respuesta_analitica_es_verificable(reply, raw_data)
        if not evidencia_valida:
            if turno := medicion.get():
                turno.remoto = None
                turno.evidencia_fallida = True
            logger.warning("La interpretación analítica no superó el contrato de evidencia; se usa el respaldo determinista.")
            reply = renderizar_respuesta_analitica(raw_data)
        emitir("evidence_check", estado="verificado" if evidencia_valida else "sustituido",
               **({} if evidencia_valida else {"texto": reply}))
    metrics_marker = build_metrics_marker(raw_data, sql_query)
    if metrics_marker:
        reply += f"\n\n{metrics_marker}"
        
    return reply

def _marco_ventas(db, empresa_id, intento, filtros, ambito, *, solo_total=False, diaria=False, direccion=None, puente=None):
    from .analitica_ventas import (recortar_marco_ventas, construir_arbol_marco, centimos_marco,
                                  margen_marco, proyeccion_comparativa_marco, cobertura_marco_equivalente)
    from .business_rules import resolve_detector_threshold
    from .copilot_evidence import valor_visible
    from .copilot_orchestrator import _fecha_hoy, serializar_intento
    from .shared_sales import FILTROS, MARCO_RELACIONES, filtros_marco, origen_ventas, revision_ventas, stock_marco_sql, ventas_marco_sql

    marcar_ruta("dossier")
    if canal.get():
        emitir("interpretation", texto=f"{describir_interpretacion(intento)} · Comprobando el corte de datos")
    hoy = _fecha_hoy()
    revision_inicial = revision_ventas(db, empresa_id)
    dimensiones = intento.dimensiones or ((intento.agrupacion,) if intento.agrupacion else ())
    grupos = tuple(d for d in dimensiones if d != "mes")
    serie = diaria or "mes" in dimensiones or intento.plan_respuesta == "serie"
    fuente = "ventas_historicas" if {"comercial_factura", "kd"} & (set(filtros) | set(grupos)) else origen_ventas(db)
    def leer_corte():
        with db.begin_nested():
            return recortar_marco_ventas(db, empresa_id, intento, fuente, hoy)

    try:
        intento, en_curso = ejecutar_etapa("Corte de ventas", leer_corte)
    except SQLAlchemyError as error:
        registrar_error(logger, "copilot.marco.corte", error)
        marcar_ruta("error")
        return "No pude verificar el último día con datos de ventas. No he calculado una comparación."
    actual = (intento.fecha_inicio, intento.fecha_fin)
    previo = (intento.fecha_inicio_comparacion, intento.fecha_fin_comparacion)
    _interpretacion(intento)
    if turno := medicion.get():
        turno.contrato_plan = serializar_intento(intento if not solo_total else replace(
            intento, comparacion=False, fecha_inicio_comparacion=None, fecha_fin_comparacion=None,
            parametros={k: v for k, v in intento.parametros.items() if not k.endswith("_comparacion")}))
        turno.respaldo_narracion = "marco_determinista"
    if solo_total:
        marcar_ruta("determinista")
        _, parametros = filtros_marco(filtros)
        parametros.update(cs=intento.fecha_inicio, ce=intento.fecha_fin,
                          ps=intento.fecha_inicio, pe=intento.fecha_fin)
        sql = ventas_marco_sql(fuente, filtros, "resumen", ambito)
        datos, error = _sql_etapa("Total", db, consulta_interna("copilot.marco.resumen", sql), empresa_id, parametros)
        if error or not datos:
            marcar_ruta("error")
            return "No pude calcular el total solicitado."
        fila = datos[0]
        medida = intento.medida
        if medida in {"margen_pct", "mgd_pct"}:
            numerador = fila["margen_eur" if medida == "margen_pct" else "mgd_eur"]
            valor = numerador * 100 / fila["ventas_eur"] if fila["ventas_eur"] and fila["ventas_eur"] > 0 else None
        else:
            valor = fila["margen_eur" if medida == "beneficio_eur" else "ventas_eur" if medida == "resumen_financiero" else medida]
        etiqueta, unidad = METRICAS.get(medida, METRICAS["margen_eur"])
        if valor is None:
            return f"{etiqueta}: no disponible para el tramo solicitado."
        return f"**{etiqueta}: {valor_visible(float(valor), unidad)}**\n\n" + guardar_resultado_simple(
            replace(intento, comparacion=False, fecha_inicio_comparacion=None, fecha_fin_comparacion=None,
                    parametros={k: v for k, v in intento.parametros.items() if not k.endswith("_comparacion")}),
            [{medida: float(valor)}], block="total",
        )
    umbral = 10_000
    try:
        with db.begin_nested():
            candidato = resolve_detector_threshold(db, empresa_id, "copilot_marco_impacto_eur", default=umbral, on_date=hoy).value
            if isinstance(candidato, (int, float)) and math.isfinite(candidato) and candidato >= 0:
                umbral = candidato
    except Exception as error:
        registrar_error(logger, "copilot.marco.umbral", error, nivel=logging.WARNING)
    _, parametros = filtros_marco(filtros)
    parametros.update(cs=intento.fecha_inicio, ce=intento.fecha_fin,
                      ps=intento.fecha_inicio_comparacion, pe=intento.fecha_fin_comparacion, umbral=umbral, hoy=hoy)

    etapas = {
        "resumen": ("Titular y tarjetas", ventas_marco_sql(fuente, filtros, "resumen", ambito)),
        "arbol": ("Caídas, subidas y contribuyentes", ventas_marco_sql(fuente, filtros, "arbol", ambito)),
    }
    if set(filtros) <= set(FILTROS):
        etapas["stock"] = ("Stock de la última carga fechada", stock_marco_sql(filtros))
    margen = intento.tipo == "rentabilidad" or intento.medida == "resumen_financiero"
    if ambito in {"empresa", "seccion", "marca", "comercial_factura", "sku"} and not (grupos or serie or margen or puente):
        etapas["extras"] = ("Detalles del ámbito", ventas_marco_sql(fuente, filtros, "extras", ambito))
    if ambito in {"seccion", "marca"} and not (grupos or serie or margen):
        etapas["posicion"] = ("Posición en el ranking", ventas_marco_sql(fuente, filtros, "posicion", ambito))
    if grupos:
        parametros.update({f"lim_{d}": max(1, min(50, intento.limites_dimensiones.get(d) or intento.limite or (10 if d == "cliente" else 20))) for d in grupos})
        etapas["desglose"] = ("Desgloses y rankings interanuales", ventas_marco_sql(
            fuente, filtros, "desglose", ambito, dimensiones=grupos, medida=intento.medida,
            ordenes={d: intento.ordenes_dimensiones.get(d, intento.orden) for d in grupos}, direccion=direccion))
    if serie:
        etapas["serie"] = ("Evolución y serie comparable", ventas_marco_sql(
            fuente, filtros, "serie", ambito, mensual=not diaria))
    if margen and not (grupos and serie):
        etapas["margen"] = ("Precio y brecha de margen", ventas_marco_sql(fuente, filtros, "margen", ambito))
    if puente:
        etapas["puente"] = None

    def leer(clave, sesion):
        if clave == "puente":
            from .copilot_business_tools import descomponer_variacion
            try:
                with sesion.begin_nested():
                    filas = ejecutar_etapa("Efectos de precio, volumen y mix", lambda: descomponer_variacion(
                        sesion, empresa_id,
                        (intento.fecha_inicio_comparacion, intento.fecha_fin_comparacion), (intento.fecha_inicio, intento.fecha_fin),
                        puente, filtros.get(puente)))
                return filas, None
            except Exception as error:
                registrar_error(logger, "copilot.marco.puente", error, nivel=logging.WARNING)
                return [], "No se pudo calcular el puente."
        etiqueta, sql = etapas[clave]
        # Savepoint: si un bloque opcional falla, no invalida otros bloques.
        with sesion.begin_nested() as sp:
            filas, error = _sql_etapa(etiqueta, sesion, consulta_interna("copilot.marco." + clave, sql), empresa_id, parametros)
            if error:
                sp.rollback()
            return filas or [], error

    def leer_aislado(clave):
        with Session(bind=db.get_bind(), autoflush=False) as sesion:
            return leer(clave, sesion)

    def indicadores(fila, stock=None):
        actual = fila["ventas_eur"]
        previo = fila["ventas_periodo_anterior"]
        delta = float(centimos_marco(actual) - centimos_marco(previo)) if fila.get("comparacion_verificada") else None
        tarjeta = {"ventas_eur": actual, "variacion_ventas_eur": delta,
                   "variacion_ventas_pct": delta * 100 / previo if delta is not None and previo > 0 else None,
                   "margen_eur": fila["margen_eur"],
                   "margen_pct": fila["margen_eur"] * 100 / actual if actual and actual > 0 else None,
                   "mgd_eur": fila["mgd_eur"], "mgd_pct": fila["mgd_eur"] * 100 / actual if actual and actual > 0 else None}
        if stock is not None:
            tarjeta.update({k: stock.get(k) for k in ("inventario_eur", "dias_cobertura")})
        tarjeta.update({k: fila[k] for k in ("ventas_unidades", "clientes_activos") if actual is not None})
        # Drivers can return Decimal or double: canonicalize for the marker.
        return {k: float(v) if v is not None else None for k, v in tarjeta.items()}

    def marcador_tarjetas(tarjeta):
        payload = {"data": tarjeta, "formato": "eur", "tipo": "marco"}
        return _signed_visual_marker("metrics", base64.b64encode(json.dumps(payload, allow_nan=False).encode()).decode())

    def titular(fila):
        valores = indicadores(fila)
        if valores["ventas_eur"] is None:
            return "No encontré registros para los filtros del tramo solicitado. No se ha interpretado como cero."
        euros = f"{valores['ventas_eur']:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        base = f"**{euros} € en ventas**"
        if intento.medida not in {"ventas_eur", "resumen_financiero"}:
            etiqueta, unidad = METRICAS[intento.medida]
            base = f"**{etiqueta}: {valor_visible(valores['margen_eur' if intento.medida == 'beneficio_eur' else intento.medida], unidad)}** · {valor_visible(valores['ventas_eur'], 'eur')} en ventas"
        delta = valores["variacion_ventas_eur"]
        if delta is not None:
            base += f" · {valor_visible(delta, 'eur')} ({valor_visible(valores['variacion_ventas_pct'], 'porcentaje')}) frente al tramo comparable."
        else:
            base += " · sin base observada comparable en ambos tramos para calcular la variación."
        if en_curso:
            base += " Período en curso."
        return base

    def temprano(filas):
        if filas and canal.get():
            emitir("interpretation", texto=titular(filas[0]).replace("**", ""))
            marcador_tarjetas(indicadores(filas[0]))

    # Prioridad al titular: un ranking grande no compite con su primera lectura.
    # Los detalles independientes sí se lanzan en paralelo después de emitir las tarjetas.
    resumen, error = leer("resumen", db)
    if error or not resumen:
        marcar_ruta("error")
        return "No pude calcular el resumen de ventas. No he interpretado la ausencia como cero."
    resumen[0]["comparacion_verificada"] = cobertura_marco_equivalente(resumen[0], actual, previo)
    temprano(resumen)
    if db.get_bind().dialect.name == "postgresql":
        with ThreadPoolExecutor(max_workers=3) as pool:
            tareas = {k: pool.submit(copy_context().run, leer_aislado, k) for k in etapas if k != "resumen"}
            otros = {k: f.result() for k, f in tareas.items()}
    else:
        otros = {k: leer(k, db) for k in etapas if k != "resumen"}
    revision_final = revision_ventas(db, empresa_id)
    if revision_inicial != revision_final:
        marcar_ruta("error")
        emitir("evidence_check", estado="sustituido", texto="Los datos de ventas cambiaron durante la consulta.")
        return "Los datos de ventas cambiaron durante la consulta. Vuelve a pedir el análisis antes de exportarlo."
    fila = resumen[0]
    stock_filas, stock_error = otros.get("stock", ([], None))
    stock = stock_filas[0] if stock_filas else {}
    if stock.get("tasa_diaria") and not stock["sin_cobertura"] and str(stock["fecha_stock"]) == hoy.isoformat():
        stock["dias_cobertura"] = float(stock["stock_unidades"] / stock["tasa_diaria"])
    arbol, error_arbol = construir_arbol_marco(otros["arbol"][0], fila, comparable=fila["comparacion_verificada"])
    if otros["arbol"][1]:
        error_arbol = "Error al calcular el árbol; no se publica un desglose parcial."

    tarjetas = indicadores(fila, stock)
    dias_a, dias_p = fila["dias_actuales"], fila["dias_anteriores"]
    cobertura = (f"**Tramo:** {actual[0]:%d/%m/%Y}–{actual[1]:%d/%m/%Y} ({dias_a}/{(actual[1]-actual[0]).days+1} días con registros). "
                 f"**Comparable:** {previo[0]:%d/%m/%Y}–{previo[1]:%d/%m/%Y} ({dias_p}/{(previo[1]-previo[0]).days+1}).")
    avisos = []
    if dias_a != dias_p:
        avisos.append("Distinto número de días con ventas; eso no certifica que las cargas estén completas.")
    if fila["sin_cliente"]:
        avisos.append(f"Ventas sin cliente identificado: {valor_visible(float(fila['ventas_sin_cliente'] or 0), 'eur')}. Se incluyen en los totales.")
    avisos.append("Los desgloses usan la asignación actual de productos (sección, familia, marca y PM).")
    if stock.get("fecha_stock"):
        fecha_stock = date.fromisoformat(str(stock["fecha_stock"])[:10])
        avisos.append(f"Stock a fecha {fecha_stock:%d/%m/%Y}, independiente del período de ventas."
                      + (" Carga de stock con más de dos días." if (hoy - fecha_stock).days > 2 else ""))
    else:
        avisos.append("Stock no disponible para este ámbito." if not stock_error else "No se pudo consultar la última carga de stock.")
    if en_curso and intento.periodo == "mes_actual" and dias_a < 7:
        avisos.append("Por el poco recorrido del mes, también puedes pedir «Últimos 30 días».")
    if error_arbol:
        avisos.append(error_arbol)
    if ambito == "sku":
        if fila["ventas_unidades"] and fila["ventas_unidades"] > 0:
            fila["precio_medio_actual"] = float(fila["ventas_eur"]) / float(fila["ventas_unidades"])
        if fila["unidades_periodo_anterior"] and fila["unidades_periodo_anterior"] > 0:
            fila["precio_medio_previo"] = float(fila["ventas_periodo_anterior"]) / float(fila["unidades_periodo_anterior"])
    def tramo(fechas):
        return {"inicio": fechas[0], "fin": fechas[1]}

    datos_stock = {k: stock.get(k) for k in ("inventario_eur", "stock_unidades", "dias_cobertura", "fecha_stock")}
    extras = {}
    filas_extra, fallo_extra = otros.get("extras", ([], None))
    if fallo_extra:
        avisos.append("No se pudieron consultar los detalles adicionales.")
    if ambito in {"empresa", "seccion", "marca"}:
        for clase, clave in (("sku", "top_productos"), ("cliente", "clientes_comparativa")):
            if seleccion := [{"entidad": r["entidad"], "puesto": r["puesto"],
                               "ventas_eur": r["ahora"], "ventas_periodo_anterior": r["antes"] if dias_p else None}
                              for r in filas_extra if r["tipo"] == clase]:
                extras[clave] = seleccion
    elif ambito == "comercial_factura" and fila["comparacion_verificada"]:
        extras["marco_clientes_perdidos"] = [{"entidad": r["entidad"], "ventas_periodo_anterior": r["antes"]} for r in filas_extra]
    elif ambito == "sku":
        extras["tendencia"] = [{"fecha": r["dia"], "ventas_eur": r["ventas_eur"], "ventas_unidades": r["ventas_unidades"]}
                              for r in filas_extra]
    posiciones, fallo_posicion = otros.get("posicion", ([], None))
    if posiciones:
        extras["marco_posicion"] = posiciones
    if fallo_posicion:
        avisos.append("No se pudo calcular la posición en el ranking.")
    desglose, fallo_desglose = otros.get("desglose", ([], None))
    medidas = intento.metricas_solicitadas or (intento.medida,)
    comparable = fila["comparacion_verificada"]
    def clave_desglose(medida, dimension):
        return dimension if len(medidas) == 1 else f"{medida}_{dimension}"

    for medida in medidas:
        for dimension in grupos:
            filas_dimension = [r for r in desglose if r["tipo"] == dimension]
            filas_publicas = list(proyeccion_comparativa_marco(filas_dimension, medida, comparable)) if comparable or not direccion else []
            clave = clave_desglose(medida, dimension)
            if direccion:
                for sentido, signo in (("caidas", -1), ("subidas", 1)):
                    if direccion in (sentido, "ambas"):
                        extras[f"{sentido}_{clave}"] = [publica for raw, publica in zip(filas_dimension, filas_publicas)
                            if signo * (float(raw["venta_actual"] or 0) - float(raw["venta_previo"] or 0)) > 0]
            else:
                extras[clave] = filas_publicas
            if medida == "ventas_eur" and dimension == "cliente" and filas_publicas:
                sum_a = sum(r["periodo_actual"] or 0 for r in filas_publicas)
                sum_p = sum(r["periodo_anterior"] or 0 for r in filas_publicas)
                base_a, base_p = fila["ventas_eur"], fila["ventas_periodo_anterior"]
                ventas_cartera = sum(float(r["venta_actual"] or 0) for r in filas_dimension)
                extras["marco_cartera"] = [{"clientes": len(filas_publicas),
                    "ventas_periodo_actual": sum_a, "ventas_periodo_anterior": sum_p if comparable else None,
                    "peso_actual_pct": sum_a * 100 / float(base_a) if base_a and base_a > 0 else None,
                    "peso_previo_pct": sum_p * 100 / float(base_p) if comparable and base_p and base_p > 0 else None,
                    "mgd_pct": sum(float(r["mgd_actual"] or 0) for r in filas_dimension) * 100 / ventas_cartera if ventas_cartera > 0 else None}]
    if fallo_desglose:
        avisos.append("No se pudo calcular el ranking o desglose solicitado; no se ha sustituido por otro.")
    if comparable and any(r["venta_previo"] is None or r["venta_previo"] <= 0 for r in desglose):
        avisos.append("Con base no positiva o sin una venta previa observada, la variación porcentual de esa fila es N/D.")
    filas_serie, fallo_serie = otros.get("serie", ([], None))
    grafico_serie = None
    if filas_serie:
        # Emparejamiento ordinal por día o mes desde el inicio de ambos tramos.
        # No se interpolan ausencias ni se confunde un día sin fila con cero.
        def indice(fecha, inicio):
            fecha = date.fromisoformat(str(fecha) + ("-01" if len(str(fecha)) == 7 else ""))
            return (fecha - inicio).days if diaria else (fecha.year - inicio.year) * 12 + fecha.month - inicio.month
        medida = medidas[0]
        _, unidad = METRICAS[medida]
        puntos = {}
        for r, punto in zip(filas_serie, proyeccion_comparativa_marco(filas_serie, medida, bool(dias_p))):
            lado = "actual" if r["actual"] else "previo"
            k = indice(r["entidad"], actual[0] if r["actual"] else previo[0])
            p = puntos.setdefault(k, {"actual": None, "previo": None, "dia_actual": None, "dia_previo": None})
            p[lado] = punto["periodo_actual" if r["actual"] else "periodo_anterior"]
            p["dia_" + lado] = r["entidad"]
        filas_grafico = [
            {"etiqueta": x["dia_actual"] or f"Prev. {x['dia_previo']}", "actual": x["actual"], "previo": x["previo"]}
            for _, x in sorted(puntos.items())
        ]
        extras[clave_desglose(medida, "tendencia" if diaria else "mes")] = [
            {"fecha": row["etiqueta"], "periodo_actual": row["actual"], "periodo_anterior": row["previo"],
             "variacion_absoluta": float(centimos_marco(row["actual"] - row["previo"]))
             if comparable and row["actual"] is not None and row["previo"] is not None else None}
            for row in filas_grafico
        ]
        grafico_serie = {"type": "line", "title": f"{METRICAS[medida][0]} · evolución comparada",
                         "xKey": "etiqueta", "format": unidad, "data": filas_grafico,
                         "series": [{"key": "actual", "label": "Tramo actual", "color": "#0071e3"},
                                    {"key": "previo", "label": "Tramo comparable", "color": "#94a3b8"}]}
    if fallo_serie:
        avisos.append("No se pudo calcular la serie comparada.")
    filas_margen, fallo_margen = otros.get("margen", ([], None))
    if diagnostico := margen_marco(filas_margen, comparable):
        extras["marco_margen"] = diagnostico
        avisos.append("El efecto precio usa solo SKU con volumen positivo en ambos tramos. La brecha MG−MGD indica impacto logístico indirecto; no equivale a facturas de transporte.")
    if fallo_margen:
        avisos.append("No se pudo calcular el detalle de precio y brecha MG−MGD.")
    filas_puente, fallo_puente = otros.get("puente", ([], None))
    if filas_puente and comparable:
        # No persistir nested data que no se muestra en el informe exportable.
        extras["puente"] = [{k: v for k, v in r.items() if k != "clientes_impulsores"} for r in filas_puente[:50]]
    elif fallo_puente:
        avisos.append(fallo_puente)
    estados = {"marco_caidas": error_arbol, "marco_subidas": error_arbol} if error_arbol else {}
    if not stock.get("fecha_stock"):
        estados["marco_stock"] = ("Error de cálculo del stock" if stock_error
                                  else "No disponible: no hay una carga fechada para este ámbito.")
    if fallo_desglose:
        estados.update({clave_desglose(m, d): "Error de cálculo del desglose" for m in medidas for d in grupos})
    if fallo_serie:
        estados.update({clave_desglose(m, "tendencia" if diaria else "mes"): "Error de cálculo de la serie" for m in medidas})
    informe = {"medida": intento.medida, "periodo_actual": tramo(actual), "periodo_anterior": tramo(previo),
               "ultimo_dato": fila["fecha_maxima_actual"], "aviso": " ".join(avisos), "filtros": filtros,
               "resultados": {"resumen": [{**tarjetas, "ventas_periodo_anterior": fila["ventas_periodo_anterior"],
                                          "margen_periodo_anterior": fila["margen_periodo_anterior"],
                                          "mgd_periodo_anterior": fila["mgd_periodo_anterior"],
                                          "precio_medio_b_eur": fila.get("precio_medio_actual"),
                                          "precio_medio_a_eur": fila.get("precio_medio_previo"),
                                          "dias_actuales": dias_a, "dias_anteriores": dias_p,
                                          "comparacion_verificada": comparable}],
                              **arbol, **extras, "marco_stock": [datos_stock]},
               "estados": estados}
    markers = [marcador_tarjetas(tarjetas)]
    lectura = []
    if arbol:
        variaciones = arbol["marco_caidas"] + arbol["marco_subidas"]
        if variaciones and not grafico_serie:
            markers.append(build_chart_marker({"type": "bar", "title": f"Variación · {DIMENSIONES[MARCO_RELACIONES[ambito][0]]}",
                "xKey": "entidad", "format": "eur",
                "series": [{"key": "caida", "label": "Caídas", "color": "#ef4444"},
                           {"key": "subida", "label": "Subidas", "color": "#22c55e"}],
                "data": [{"entidad": r["entidad"], "caida": min(0, r["variacion_eur"]),
                          "subida": max(0, r["variacion_eur"])} for r in variaciones]}))
        c = arbol["marco_cuadre"][0]
        def eur(x):
            return valor_visible(x, "eur")
        def nombre(r):
            return re.sub(r"([\\`*_{}<>\[\]#|])", r"\\\1", str(r["entidad"])).replace("\n", " ").replace("\r", " ")
        def principales(filas):
            return " · ".join(f"{nombre(r)}: {eur(r['variacion_eur'])}" for r in filas)
        principal = next(iter(arbol["marco_contribuyentes"]), None)
        lectura = [
            f"**Dónde caemos:** {principales(arbol['marco_caidas'])}." if arbol["marco_caidas"] else "**Dónde caemos:** sin caídas que alcancen el umbral.",
            f"**Quién lo explica:** en {nombre({'entidad': principal['nodo_padre']})}, {nombre(principal)} aporta "
            f"{eur(principal['variacion_eur'])}. El detalle está en la tabla." if principal else "",
            f"**Dónde mejoramos:** {principales(arbol['marco_subidas'])}." if arbol["marco_subidas"] else "**Dónde mejoramos:** sin subidas que alcancen el umbral.",
            f"**Cuadre:** {eur(c['caidas_eur'])} + {eur(c['subidas_eur'])}"
            + (f" + {eur(c['resto_eur'])} del resto" if c["resto_eur"] else "")
            + f" = **{eur(c['variacion_eur'])}**.",
        ]
    if grafico_serie:
        markers.append(build_chart_marker(grafico_serie))
    return "\n\n".join(filter(None, (titular(fila), cobertura, *lectura, " ".join(avisos),
                                      *markers, build_report_artifact_marker(informe), build_followups_marker(intento))))


def _marco_stock(db, empresa_id, intento, filtros, *, solo_total=False):
    from datetime import timedelta
    from .analitica_ventas import centimos_marco
    from .business_rules import resolve_detector_threshold
    from .copilot_evidence import valor_visible
    from .copilot_orchestrator import _fecha_hoy, _periodo_interanual_equivalente
    from .shared_sales import filtros_marco, origen_ventas, stock_diagnostico_sql

    marcar_ruta("dossier")
    if canal.get():
        emitir("interpretation", texto="Stock · Comprobando la última carga fechada y su comparación")
    hoy = _fecha_hoy()
    corte = "SELECT MAX(h.fecha_inventario) fecha FROM inventario_historico h JOIN productos p ON p.id=h.producto_id WHERE p.empresa_id=:empresa_id AND h.fecha_inventario<=:hoy"
    solicitado = intento.fecha_fin or hoy
    filas, fallo = _sql_etapa("Fecha de stock", db, consulta_interna("copilot.marco.corte_stock", corte),
                             empresa_id, {"hoy": min(hoy, solicitado)})
    if fallo or not filas or not filas[0]["fecha"]:
        return "No hay una carga fechada de stock para el tramo solicitado. No se interpreta como cero."
    fin = date.fromisoformat(str(filas[0]["fecha"])[:10])
    inicio = fin - timedelta(days=29)
    anterior = fin - timedelta(days=30)
    ps, pe = _periodo_interanual_equivalente(inicio, fin)
    _, parametros = filtros_marco(filtros)
    def umbral(clave, defecto):
        try:
            with db.begin_nested():
                valor = resolve_detector_threshold(db, empresa_id, clave, default=defecto, on_date=fin).value
                return valor if isinstance(valor, (int, float)) and math.isfinite(valor) and valor >= 0 else defecto
        except Exception as error:
            registrar_error(logger, "copilot.marco.umbral_stock", error, nivel=logging.WARNING)
            return defecto
    parametros.update(cs=inicio, ce=fin, ps=ps, pe=pe, fecha_previa=anterior,
                      umbral_sobrestock=umbral("copilot_marco_dias_sobrestock", 40),
                      umbral_rotura=umbral("copilot_marco_dias_rotura", 5))
    fuente = origen_ventas(db)
    filas, fallo = _sql_etapa("Stock, cobertura y ventas de los SKU", db, consulta_interna(
        "copilot.marco.inventario", stock_diagnostico_sql(fuente, filtros)), empresa_id, parametros)
    if fallo or not filas or filas[0]["total_actual"] is None:
        return "No pude verificar el stock para el ámbito solicitado."
    resumen = filas[0]
    inv = float(centimos_marco(resumen["total_actual"]))
    comparable = resumen["total_previo"] is not None
    delta = float(centimos_marco(inv) - centimos_marco(resumen["total_previo"])) if comparable else None
    cobertura = float(resumen["stock_con_demanda"] / resumen["demanda_diaria"]) if resumen["demanda_diaria"] else None
    valores = {"inventario_eur": inv, "variacion_stock_eur": delta, "dias_cobertura": cobertura,
               "eur_sobrestock": float(centimos_marco(resumen["eur_sobrestock"])), "sku_rotura": resumen["sku_rotura"]}
    def eur(x):
        return valor_visible(x, "eur")
    if solo_total:
        clave = intento.medida if intento.medida in {"inventario_eur", "inventario_unidades"} else "inventario_eur"
        valor = inv if clave == "inventario_eur" else resumen["total_unidades"]
        return f"**Stock a {fin:%d/%m/%Y}: {valor_visible(float(valor), METRICAS[clave][1])}**\n\n" + guardar_resultado_simple(
            intento, [{clave: float(valor)}], block="total")
    bloques = {"marco_sobrestock": [], "marco_rotura": []}
    for r in filas:
        if not r["tipo"]:
            continue
        va, vp = (float(centimos_marco(r[k])) if r[k] is not None else None for k in ("va", "vp"))
        cambio = float(centimos_marco(va) - centimos_marco(vp)) if va is not None and vp is not None else None
        bloques["marco_" + r["tipo"]].append({"sku": r["sku"], "nombre": r["nombre"], "seccion": r["seccion"],
            "marca": r["marca"], "inventario_eur": r["inv_actual"], "stock_unidades": r["inventario_unidades"],
            "dias_cobertura": r["dias_cobertura"], "ventas_periodo_actual": va, "ventas_periodo_anterior": vp,
            "variacion_eur": cambio, "variacion_pct": cambio * 100 / vp if cambio is not None and vp and vp > 0 else None})
    titular = f"**{eur(inv)} de stock a {fin:%d/%m/%Y}.** "
    titular += (f"Cambio de {eur(delta)} frente a la carga del {anterior:%d/%m/%Y}." if comparable
                else f"No hay una carga comparable el {anterior:%d/%m/%Y}; no se calcula el cambio.")
    aviso = f"Cobertura calculada con unidades de stock ÷ venta media diaria de {inicio:%d/%m/%Y} a {fin:%d/%m/%Y}. Variación de ventas frente a {ps:%d/%m/%Y}–{pe:%d/%m/%Y}."
    if (hoy - fin).days > 2:
        aviso += " La última carga consultada tiene más de dos días."
    if comparable and resumen["sku_actual"] != resumen["sku_previo"]:
        aviso += " Las cargas contienen distinto número de SKU; revisa la cobertura antes de atribuir el cambio."
    if not resumen["evidencia_previa"]:
        aviso += " No hay ventas observadas en el tramo interanual."
    if intento.agrupacion:
        parametros["limite_stock"] = max(1, min(50, intento.limite or 20))
        detalle, fallo = _sql_etapa("Desglose de stock", db, consulta_interna(
            "copilot.marco.inventario", stock_diagnostico_sql(fuente, filtros, intento.agrupacion)), empresa_id, parametros)
        if fallo:
            aviso += " No se pudo calcular el desglose solicitado."
        else:
            bloques["inventario_eur_" + intento.agrupacion] = detalle
    informe = {"medida": "inventario_eur", "periodo_actual": {"inicio": fin, "fin": fin},
               "periodo_anterior": {"inicio": anterior, "fin": anterior}, "ultimo_dato": fin,
               "aviso": aviso, "filtros": filtros, "resultados": {"resumen": [{**valores,
                   "inventario_previo_eur": resumen["total_previo"], "sku_actual": resumen["sku_actual"],
                   "sku_previo": resumen["sku_previo"]}], **bloques},
               "ventanas_bloques": {k: ({"inicio": inicio, "fin": fin}, {"inicio": ps, "fin": pe})
                                    for k in ("marco_sobrestock", "marco_rotura")}}
    payload = {"data": valores, "formato": "eur", "tipo": "marco"}
    emitir("interpretation", texto=titular.replace("**", ""))
    tarjetas = _signed_visual_marker("metrics", base64.b64encode(json.dumps(payload, allow_nan=False).encode()).decode())
    grafico = build_chart_marker({"type": "bar", "title": "SKU con mayor importe de sobrestock",
        "xKey": "sku", "format": "eur", "data": [{"sku": r["sku"], "valor": r["inventario_eur"]} for r in bloques["marco_sobrestock"]],
        "series": [{"key": "valor", "label": "Valor del stock", "color": "#ef4444"}]}) if bloques["marco_sobrestock"] else ""
    lectura = f"**Sobrestock:** {eur(valores['eur_sobrestock'])}. **Riesgo de rotura:** {valores['sku_rotura']} SKU."
    return "\n\n".join(filter(None, (titular, lectura, aviso, tarjetas, grafico, build_report_artifact_marker(informe))))


def process_copilot_chat(
    db: Session,
    history: list,
    empresa_id: int,
    model_preference: str = "terra",
    contexto: str = "",
    contexto_intencion: dict[str, Any] | None = None,
    _intento_forzado: Any = None,
    _plan_repetir: dict | None = None,
    _plan_confirmado: dict | None = None,
) -> str:
    if not history:
        return "No hay historial de mensajes."
        
    user_message = history[-1]["content"]
    usage_context = {"bind": db.get_bind(), "empresa_id": empresa_id}
    
    # Las preguntas agregadas frecuentes se resuelven con SQL parametrizado y exacto.
    from .copilot_orchestrator import _es_seguimiento, _fecha_hoy, analizar_intencion, crear_consulta_semantica, resolver_periodo, restaurar_intento, serializar_intento
    from .copilot_business_tools import buscar_senales, descomponer_variacion, semantic_context, serie_temporal
    from .copilot_fiscal import construir_resumen_fiscal, es_resumen_fiscal
    from .copilot_compiler import (
        Aclaracion, CATALOGOS, PlanInvalido, NoImplementado, PlanSemantico, compilar_plan,
        resolver_valor_catalogo, ultimo_dato,
    )
    from .copilot_planner import aclaracion_publica, comprobar_anclas_explicitas, modo_planificador, planificar
    modo = modo_planificador()
    habilitado = modo != "off"

    def perfil_resuelto(intento=None, ruta=None):
        if _intento_forzado is None and (turno := medicion.get()) and turno.auto_solicitado:
            from .copilot_router import perfil_por_contrato
            candidato = perfil_por_contrato(serializar_intento(intento), ruta=ruta)
            turno.perfil_contrato = candidato
            if turno.auto_por_contrato:
                turno.perfil_usado = candidato
                return candidato
        return model_preference

    if _intento_forzado is None and not (_plan_repetir or _plan_confirmado) and es_resumen_fiscal(user_message):
        if marco_ventas_activo():
            from .copilot_orchestrator import IntentoSemantico
            periodo, desde, hasta = resolver_periodo("este año fiscal")
            _intento_forzado = IntentoSemantico("ventas", "ventas_eur", periodo, desde, hasta,
                                                parametros={"fecha_inicio": desde, "fecha_fin": hasta})
    if not marco_ventas_activo() and _intento_forzado is None and not (_plan_repetir or _plan_confirmado) and es_resumen_fiscal(user_message):
        perfil_resuelto(ruta="gerencial")
        marcar_ruta("dossier")
        _, inicio, fin = resolver_periodo("este año fiscal")
        if inicio and fin:
            emitir("interpretation", texto=f"Resumen fiscal · {inicio:%d/%m/%Y}–{fin:%d/%m/%Y} · comparación interanual")
        dossier = ejecutar_etapa("Resumen fiscal", lambda: construir_resumen_fiscal(db, empresa_id, inicio, fin))
        texto = " ".join(filter(None, (dossier["introduccion"], dossier.get("comparabilidad"))))
        return f"{texto}\n\n{build_report_artifact_marker(dossier)}"

    def responder_aclaracion(duda):
        resultado = aclaracion_publica(duda, user_message)
        if turno := medicion.get():
            turno.aclaracion_plan = resultado
            turno.propuestas_plan = duda.repropuestas
            turno.pidio_aclaracion = True
        emitir("clarification", **resultado)
        marcar_ruta("orientacion")
        return resultado["texto"]

    # Resolución exacta por nombre en preguntas gerenciales (sin SQL del modelo).
    if marco_ventas_activo() and not (_intento_forzado or _plan_repetir or _plan_confirmado):
        from .copilot_orchestrator import detectar_filtros, normalizar_texto
        sin_tildes = normalizar_texto(user_message)
        if re.search(r"\bcuanto tardan los envios\b", sin_tildes):
            marcar_ruta("orientacion")
            return "No tenemos datos de plazos de entrega ni de envíos. La brecha entre margen bruto y de destino es un indicador de coste, no de días de entrega."
        seguimiento = re.match(r"[¿ ]*y en\s+([^?]+?)\s+qu[eé] (?:productos|sku) (?:caen|suben)\b", user_message, re.I)
        previo = restaurar_intento(contexto_intencion) if seguimiento else None
        if seguimiento and previo and previo.fecha_inicio and previo.fecha_fin and previo.tipo == "ventas":
            from .shared_sales import buscar_ambito_marco
            candidatos = [r for r in buscar_ambito_marco(db, empresa_id, seguimiento.group(1).strip())
                          if not r["aproximada"] and r["campo"] in {"familia", "seccion", "marca"}]
            if len(candidatos) == 1:
                c = candidatos[0]
                _intento_forzado = replace(previo, agrupacion="sku", dimensiones=(), plan_respuesta="subidas_caidas",
                                           plan_direccion="caidas" if "caen" in sin_tildes else "subidas",
                                           parametros={**previo.parametros, c["campo"]: c["valor"]})
            else:
                marcar_ruta("orientacion")
                return "No hay una coincidencia única para el ámbito del seguimiento. Indica si es sección, familia o marca."
        etiqueta = re.match(r"[¿ ]*(?:dime\s+)?(?:c[oó]mo (?:va|est[aá]|se vende)|qu[eé] (?:pasa con|le pasa a|tal))\s+", user_message, re.I)
        menor_compra = re.match(r"^\s*(.+?)\s+nos compra menos\b", user_message, re.I)
        nombre_libre = etiqueta or menor_compra
        if nombre_libre:
            # Mantener tildes del catálogo al extraer el candidato del texto original.
            literal = user_message[etiqueta.end():].split("?", 1)[0].strip(" ?.\t") if etiqueta else menor_compra.group(1).strip()
            literal = re.split(r"\s+(?:este\s+(?:mes|trimestre|a[nñ]o)|mes en curso|en\s+el\s+a[nñ]o|(?:en los )?[uú]ltimos\s+\d+\s+d[ií]as|(?:de|en) (?:enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre))\b", literal, maxsplit=1, flags=re.I)[0].strip()
            literal = re.sub(r"^(?:el|la|los|las)\s+", "", literal, flags=re.I)
            if (not _intento_forzado and normalizar_texto(literal) not in {"empresa", "negocio", "todo", "ventas", "venta", "margen", "mg", "mgd", ""}
                and not re.match(r"^(?:pm|product manager|comercial de factura)\b", literal, re.I)):
                from .shared_sales import buscar_ambito_marco
                from .copilot_orchestrator import IntentoSemantico
                candidatos = buscar_ambito_marco(db, empresa_id, literal)
                opciones = []
                nombres = {"cliente_pk": "Cliente", "product_manager": "PM", "comercial_factura": "Comercial de factura",
                           "sku": "Producto", "seccion": "Sección", "familia": "Familia", "marca": "Marca"}
                for candidato in candidatos:
                    c, valor = candidato["campo"], candidato["valor"]
                    periodo, desde, hasta = resolver_periodo(user_message)
                    if not periodo:
                        periodo, desde, hasta = resolver_periodo("este año fiscal" if c in {"seccion", "marca", "familia"} else "ultimos 30 dias")
                    propuesta = IntentoSemantico("ventas", "ventas_eur", periodo, desde, hasta,
                                                 parametros={c: valor, "fecha_inicio": desde, "fecha_fin": hasta})
                    opciones.append((f"{nombres[c]}: {candidato['etiqueta']}", serializar_intento(propuesta), propuesta))
                if len(opciones) == 1 and not candidatos[0]["aproximada"]:
                    _intento_forzado = opciones[0][2]
                elif opciones:
                    duda = Aclaracion("ambito")
                    duda.candidatos = [(label, label) for label, _, _ in opciones[:5]]
                    duda.repropuestas = [{"intento_nativo": datos} for _, datos, _ in opciones[:5]]
                    return responder_aclaracion(duda)
                elif not detectar_filtros(user_message):
                    marcar_ruta("orientacion")
                    return "No encuentro ese nombre en los datos de esta empresa. Indícame si es una marca, sección, PM, comercial, cliente o producto."

    intento, aclaracion = (_intento_forzado, None) if _intento_forzado else (
        (restaurar_intento(_plan_repetir), None) if _plan_repetir else analizar_intencion(history, contexto_intencion))
    if (habilitado and _intento_forzado is None and not (_plan_repetir or _plan_confirmado)
            and (contexto_intencion or {}).get("plan_respuesta") and _es_seguimiento(user_message)
            and not aclaracion):
        # El parser antiguo no entiende el tipo de bloque ni las referencias
        # relativas de un plan. No aceptar un seguimiento que las pueda perder.
        intento = None
    diff = None
    if _plan_confirmado:
        try:
            if nativo := _plan_confirmado.get("intento_nativo"):
                intento = restaurar_intento(nativo)
                if intento is None:
                    raise PlanInvalido("intento_nativo.invalido")
            else:
                intento, diff = compilar_plan(PlanSemantico.model_validate_json(json.dumps(_plan_confirmado)), db, empresa_id,
                                              contexto_intencion, _fecha_hoy(), ultimo_dato(db, empresa_id))
                comprobar_anclas_explicitas(user_message, intento)
            aclaracion = None
        except Aclaracion as duda:
            return responder_aclaracion(duda)
        except PlanInvalido as error:
            if str(error).startswith("puente."):
                return responder_aclaracion(Aclaracion("puente"))
            marcar_ruta("orientacion")
            return "La opción ya no se puede aplicar tal cual. Vuelve a indicar el filtro y período."
    duda_metrica = bool(habilitado and aclaracion and aclaracion.startswith("¿Quieres analizar ventas en euros"))
    if aclaracion and not duda_metrica:
        if habilitado and "comercial asignado al cliente o por comercial de factura" in aclaracion:
            return responder_aclaracion(Aclaracion("comercial"))
        if turno := medicion.get():
            turno.pidio_aclaracion = aclaracion.startswith("¿")
        marcar_ruta("orientacion")
        return aclaracion

    # El Copilot consulta el mismo motor de señales que Control IA, sin SQL libre.
    normalized_message = user_message.lower()
    if not (intento and (intento.dimensiones or intento.plan_respuesta)) and any(term in normalized_message for term in ("qué está mal", "que esta mal", "señales", "senales", "alertas verificadas")):
        _interpretacion(intento)
        family_match = re.search(r"familia\s+['\"]?([^'\"?.!,]+)", user_message, flags=re.IGNORECASE)
        signals = ejecutar_etapa("Señales verificadas", lambda: buscar_senales(
            db, empresa_id, entidad=family_match.group(1).strip() if family_match else None))
        if not signals:
            return "No hay señales verificadas activas para ese alcance. Esto no demuestra que no exista un problema: puede faltar histórico o un detector específico.\n\n" + guardar_resultado_simple(
                None, [], block="senales", filtros={"familia": family_match.group(1).strip()} if family_match else {})
        lines = ["Señales verificadas, ordenadas por impacto EUR:"]
        for signal in signals[:7]:
            lines.append(f"- {signal['entidad']} · {signal['detector']} · impacto €{signal['impacto_eur']:,.2f} · confianza {signal['confianza']:.0%} · período {signal['periodo'][0]}–{signal['periodo'][1]}.")
        filas_senales = [{k: signal[k] for k in ("entidad", "detector", "agente", "impacto_eur", "estado")} | {
            "periodo_inicio": signal["periodo"][0], "periodo_fin": signal["periodo"][1], "confianza_pct": signal["confianza"] * 100,
        } for signal in signals[:7]]
        artifact = guardar_resultado_simple(None, filas_senales, block="senales", filtros={"familia": family_match.group(1).strip()} if family_match else {})
        return "\n".join(lines) + "\n\n" + artifact

    # Las conversaciones simples no necesitan consultar el resumen empresarial.
    contexto_referencia = reference_data("CONTEXTO_NEGOCIO", (contexto or "No disponible")[:MAX_CONTEXT_PROMPT_CHARS])
    if not intento and is_conversational(user_message):
        marcar_ruta("orientacion")
        return handle_conversational(user_message, contexto_referencia, usage_context, model_preference)

    if habilitado and (not intento or modo == "always") and not (_plan_repetir or _plan_confirmado or _intento_forzado):
        try:
            plan, diff = planificar(db, empresa_id, user_message, contexto_intencion, model_preference)
            intento = plan or intento
        except Aclaracion as duda:
            return responder_aclaracion(duda)
        except NoImplementado as motivo:
            marcar_ruta("orientacion", no_reconocida=True)
            return f"No implementado: {motivo}. No he calculado una alternativa distinta."
    if not intento and aclaracion:
        if turno := medicion.get():
            turno.pidio_aclaracion = aclaracion.startswith("¿")
        marcar_ruta("orientacion")
        return aclaracion
    if diff:
        emitir("intent_diff", **diff)
    if intento and not intento.plan_respuesta and _intento_forzado is None:
        dimensiones_catalogo = {campo: dim for dim, (_, _, campo) in CATALOGOS.items()}
        dimensiones_catalogo["nombre_cliente"] = "cliente"
        parametros = dict(intento.parametros)
        for campo, literal in intento.parametros.items():
            dimension = dimensiones_catalogo.get(campo)
            if dimension is None:
                continue  # Fechas y dimensiones cerradas ABC/XYZ.
            canonico = CATALOGOS[dimension][2]
            try:
                valor = resolver_valor_catalogo(db, empresa_id, dimension, literal)
            except Aclaracion as duda:
                for _, valor in duda.candidatos:
                    parciales = {k: v for k, v in parametros.items() if k != campo}
                    parciales[canonico] = valor
                    duda.repropuestas.append({"intento_nativo": serializar_intento(replace(intento, parametros=parciales))})
                return responder_aclaracion(duda)
            parametros.pop(campo, None)
            parametros[canonico] = valor
        if parametros != intento.parametros or _plan_confirmado:
            intento = replace(intento, parametros=parametros)
            if turno := medicion.get():
                turno.contrato_plan = serializar_intento(intento)
    from .copilot_orchestrator import normalizar_texto
    from .shared_sales import AMBITOS_MARCO, DIMENSIONES_MARCO, FILTROS, MARCO_RELACIONES
    filtros_marco_turno = {k: v for k, v in intento.parametros.items() if not k.startswith("fecha_")} if intento else {}
    prioridad = ("sku", "cliente_pk", "nombre_cliente", "comercial_factura", "comercial_cliente",
                 "product_manager", "familia", "marca", "seccion", "familia_marca", "tipo_cliente", "kd")
    ambito_marco = next((clave for clave in prioridad if clave in filtros_marco_turno), "empresa")
    frase = normalizar_texto(user_message)
    activo_marco = marco_ventas_activo()
    solo_total = bool(re.search(r"\b(?:solo (?:el total|la cifra)|sin (?:desglose|analisis))\b", frase))
    if activo_marco and intento and intento.medida in {"inventario_eur", "inventario_unidades", "productos_sobrestock", "productos_alerta"}:
        if set(filtros_marco_turno) <= set(FILTROS) and intento.agrupacion in (None, *FILTROS) and not intento.dimensiones:
            perfil_resuelto(intento, ruta="gerencial")
            return _marco_stock(db, empresa_id, intento, filtros_marco_turno, solo_total=solo_total)
    grupos_solicitados = (intento.dimensiones or ((intento.agrupacion,) if intento.agrupacion else ())) if intento else ()
    diaria = bool(re.search(r"\b(?:serie temporal|tendencia diaria|evolucion diaria|ventas diarias)\b", frase))
    puente_solicitado = bool(re.search(r"\b(?:descompon\w*|precio.*volumen)\b", frase)) or bool(intento and intento.plan_respuesta == "puente")
    dimension_puente = grupos_solicitados[0] if len(grupos_solicitados) == 1 and grupos_solicitados[0] in {"familia", "marca", "seccion"} else "familia"
    puente = dimension_puente if puente_solicitado and set(filtros_marco_turno) <= {dimension_puente} and (
        not grupos_solicitados or grupos_solicitados == (dimension_puente,)) else None
    if (activo_marco and intento and intento.tipo in {"ventas", "rentabilidad"} and intento.medida in {
        "ventas_eur", "ventas_unidades", "margen_eur", "margen_pct", "mgd_eur", "mgd_pct", "clientes_activos",
        "beneficio_eur", "resumen_financiero"
    } and intento.fecha_inicio and intento.fecha_fin
        and set(grupos_solicitados) <= (set(DIMENSIONES_MARCO) | {"mes"})
        and ambito_marco in MARCO_RELACIONES and set(filtros_marco_turno) <= set(AMBITOS_MARCO)
        and (not puente_solicitado or puente)):
        if not intento.plan_comparacion and re.search(r"\b(?:con|contra|frente a|respecto a|vs)\s+(?:el\s+)?mes (?:anterior|pasado)\b", frase):
            intento = replace(intento, plan_comparacion="periodo_anterior")
        if not (_plan_repetir or _plan_confirmado or intento.plan_comparacion not in {None, "ninguna"}) and not re.search(
            r"\b(?:(?:con|contra|frente a|respecto a|vs)\s+(?:el\s+)?mes (?:anterior|pasado)|periodo anterior|comparacion fiscal|vs\s+fy)\b", frase
        ) and intento.periodo != "comparacion_fiscal":
            intento = replace(intento, comparacion=False, fecha_inicio_comparacion=None, fecha_fin_comparacion=None)
        from .analitica_ventas import es_pregunta_gerencial
        es_resumen = es_pregunta_gerencial(user_message) or "resumen" in frase.split()
        perfil_resuelto(intento, ruta="gerencial" if es_resumen and not grupos_solicitados and not diaria and not solo_total else None)
        direccion = intento.plan_direccion
        if not direccion and grupos_solicitados:
            bajas = bool(re.search(r"\b(?:caidas?|caen|cayeron|bajan)\b", frase))
            altas = bool(re.search(r"\b(?:subidas?|suben|crecen)\b", frase))
            direccion = "ambas" if bajas and altas else "caidas" if bajas else "subidas" if altas else None
        return _marco_ventas(db, empresa_id, intento, filtros_marco_turno, ambito_marco,
                             solo_total=solo_total, diaria=diaria, direccion=direccion, puente=puente)
    if _intento_forzado is None:
        _interpretacion(intento)
        if intento and intento.plan_respuesta and (turno := medicion.get()):
            turno.contrato_plan = serializar_intento(intento)
    tipo_plan = intento.plan_respuesta if intento else None
    if intento and not tipo_plan and not intento.dimensiones:
        from .analitica_ventas import es_pregunta_gerencial
        if (("precio" in normalized_message and "volumen" in normalized_message) or "descompon" in normalized_message):
            ruta_auto = "puente"
        elif es_pregunta_gerencial(user_message) and intento.comparacion:
            ruta_auto = "gerencial"
        else:
            ruta_auto = None
    else:
        ruta_auto = None
    model_preference = perfil_resuelto(intento, ruta_auto)

    from .copilot_context import construir_resumen_operativo
    contexto_analisis = contexto_referencia
    glosario = semantic_context(user_message)
    contexto_analisis = f"{contexto_analisis}\n\nDICCIONARIO SEMÁNTICO RECUPERADO:\n{glosario}".strip()
    resumen_operativo = construir_resumen_operativo(db, empresa_id) if tipo_plan in (None, "gerencial") else None
    if resumen_operativo:
        contexto_analisis = f"{contexto_analisis}\n\n{resumen_operativo}".strip()
    contexto_analisis = contexto_analisis[:MAX_CONTEXT_PROMPT_CHARS]

    if intento:
        if not tipo_plan and re.search(r"\b(?:caídas?|caidas?|subidas?)\b", normalized_message) and not intento.dimensiones:
            candidatas = tuple(nombre for nombre, patron in (("cliente", r"\bclientes?\b"), ("seccion", r"\bsecci[oó]n(?:es)?\b"), ("sku", r"\b(?:productos?|art[ií]culos?|referencias?|skus?)\b")) if re.search(patron, normalized_message))
            if len(candidatas) == 1:
                return renderizar_rankings_compartidos(db, replace(intento, dimensiones=candidatas), empresa_id, normalized_message)
        if intento.dimensiones:
            if tipo_plan == "subidas_caidas" or (not tipo_plan and re.search(r"\b(?:caídas?|caidas?|subidas?)\b", normalized_message)):
                return renderizar_rankings_compartidos(db, intento, empresa_id, normalized_message)
            if intento.metricas_solicitadas:
                if not tipo_plan and re.search(r"(?:%\s*(?:mgd?|margen)|(?:mgd?|margen)\s*%|porcentaje\s+(?:de\s+)?(?:mgd?|margen))", normalized_message):
                    marcar_ruta("orientacion")
                    return "En el análisis multidimensional aún no puedo combinar porcentajes de margen con otras métricas. Indica cada importe por separado o solicita el porcentaje en otra pregunta."
                etiquetas = {"ventas_eur": "Ventas", "ventas_unidades": "Unidades", "margen_eur": "Margen bruto", "mgd_eur": "MGD"}
                respuestas, bloques, estados_multimetrica, ventanas_bloques = [], {}, {}, {}
                ventanas_metricas = []
                for metrica in intento.metricas_solicitadas:
                    subintento = replace(intento, medida=metrica, metricas_solicitadas=())
                    respuesta_metrica = process_copilot_chat(db, history, empresa_id, model_preference, contexto, contexto_intencion, _intento_forzado=subintento)
                    informe_metrica = extract_signed_report_artifact(respuesta_metrica)
                    respuestas.append(f"## {etiquetas[metrica]}\n\n{REPORT_MARKER_PATTERN.sub('', respuesta_metrica).strip()}")
                    if informe_metrica:
                        periodo_actual = informe_metrica.get("periodo_actual", {})
                        periodo_anterior = informe_metrica.get("periodo_anterior", {})
                        ventana_metrica = (periodo_actual, periodo_anterior)
                        ventanas_metricas.append(ventana_metrica)
                        for nombre, valor in informe_metrica.get("resultados", {}).items():
                            bloques[f"{metrica}_{nombre}"] = valor
                            ventanas_bloques[f"{metrica}_{nombre}"] = ventana_metrica
                            if metrica == "ventas_eur" and nombre == "resumen":
                                bloques["resumen"] = valor
                                ventanas_bloques["resumen"] = ventana_metrica
                        for bloque in informe_metrica.get("vista", {}).get("bloques", []):
                            if bloque.get("detalle"):
                                estados_multimetrica[f"{metrica}_{bloque['clave']}"] = bloque["detalle"]
                    else:
                        estados_multimetrica[metrica] = "No se pudo preparar"
                mismo_periodo = bool(ventanas_metricas) and all(w == ventanas_metricas[0] for w in ventanas_metricas)
                informe = {"medida": "resumen_financiero", "periodo_actual": ventanas_metricas[0][0] if mismo_periodo else {},
                           "periodo_anterior": ventanas_metricas[0][1] if mismo_periodo else {}, "resultados": bloques,
                           "filtros": intento.parametros, "estados": estados_multimetrica,
                           "ventanas_bloques": {} if mismo_periodo else ventanas_bloques,
                           "aviso": "Los bloques usaron ventanas distintas; consulta las fechas de cada bloque." if ventanas_metricas and not mismo_periodo else None}
                return "\n\n".join([*respuestas, build_report_artifact_marker(informe)])
            # Las tablas son deterministas: ninguna dimensión solicitada queda
            # a discreción del modelo ni desaparece por el ranking de SKU.
            if intento.medida in {"margen_pct", "mgd_pct"}:
                marcar_ruta("orientacion")
                return "El porcentaje de margen por varias dimensiones todavía requiere consultas separadas; no se ha calculado como una media de porcentajes."
            if intento.medida not in {"ventas_eur", "ventas_unidades", "margen_eur", "mgd_eur"}:
                marcar_ruta("orientacion")
                return "Para este resumen con varias dimensiones, indica una métrica: ventas, unidades, margen bruto o MGD."
            from .analitica_ventas import renderizar_desglose_agrupado, renderizar_ranking_sku

            def mostrar_numero(valor: Any) -> str:
                numero = float(valor or 0)
                texto = f"{numero:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                return texto if intento.medida == "ventas_unidades" else f"{texto} €"

            def fecha_corta(valor: Any) -> str:
                if not valor:
                    return "sin registros"
                texto = str(valor)[:10]
                try:
                    return date.fromisoformat(texto).strftime("%d-%m-%Y")
                except ValueError:
                    return "fecha no disponible"

            def fecha_sql(valor: Any) -> date | None:
                try:
                    return date.fromisoformat(str(valor)[:10]) if valor else None
                except (TypeError, ValueError):
                    return None

            fiscal_solicitado = etiqueta_ejercicios_fiscales(intento.fecha_inicio, intento.fecha_fin)
            lineas = [f"## Resumen por dimensiones\n\nPeríodo solicitado ({fiscal_solicitado}): **{intento.fecha_inicio:%d-%m-%Y} – {intento.fecha_fin:%d-%m-%Y}**."]
            resultados: dict[str, Any] = {}
            resumen_kpis: dict[str, Any] | None = None
            if not tipo_plan and intento.medida == "ventas_eur" and re.search(r"\bresumen\b", normalized_message):
                resumen_kpis, aviso_kpis = calcular_kpis_resumen_multidimensional(db, intento, empresa_id)
                resultados["resumen"] = [resumen_kpis]
                lineas.append(aviso_kpis)
                if not intento.comparacion and resumen_kpis.get("fecha_maxima_actual"):
                    from .copilot_orchestrator import _periodo_interanual_equivalente
                    fin_efectivo = fecha_sql(resumen_kpis["fecha_maxima_actual"])
                    if fin_efectivo:
                        inicio_prev, fin_prev = _periodo_interanual_equivalente(intento.fecha_inicio, fin_efectivo)
                        intento = replace(intento, fecha_fin=fin_efectivo, comparacion=True,
                                          fecha_inicio_comparacion=inicio_prev, fecha_fin_comparacion=fin_prev,
                                          parametros={**intento.parametros, "fecha_fin": fin_efectivo,
                                                      "fecha_inicio_comparacion": inicio_prev, "fecha_fin_comparacion": fin_prev})
                ventanas = (etiqueta_ventana_fiscal(intento.fecha_inicio, intento.fecha_fin),)
                if intento.comparacion and intento.fecha_inicio_comparacion and intento.fecha_fin_comparacion:
                    ventanas += (etiqueta_ventana_fiscal(intento.fecha_inicio_comparacion, intento.fecha_fin_comparacion),)
                lineas.insert(0, build_metrics_marker({"resultados": {"resumen": [resumen_kpis]}}, ventanas=ventanas))
            estados: list[dict[str, str]] = []
            estados_vista: dict[str, str] = {}
            fiscal_actual = etiqueta_ejercicios_fiscales(intento.fecha_inicio, intento.fecha_fin)
            fiscal_anterior = etiqueta_ejercicios_fiscales(intento.fecha_inicio_comparacion, intento.fecha_fin_comparacion) if intento.comparacion and intento.fecha_inicio_comparacion and intento.fecha_fin_comparacion else None
            cobertura_actual = cobertura_anterior = False
            tramos_equivalentes = False
            for dimension in (None, *intento.dimensiones):
                etiqueta = {None: "Total", "cliente": "Clientes", "tipo_cliente": "Tipos de cliente", "seccion": "Secciones", "familia": "Familias", "marca": "Marcas", "familia_marca": "Familias/marcas", "product_manager": "Product Managers", "sku": "Productos", "comercial_cliente": "Comerciales asignados", "comercial_factura": "Comerciales de factura", "kd": "Kit Digital", "mes": "Meses"}[dimension]
                limite_dimension = (50 if dimension == "mes" else intento.limites_dimensiones.get(dimension, 20)) if dimension else None
                orden_dimension = intento.ordenes_dimensiones.get(dimension, intento.orden)
                subintento = replace(intento, agrupacion=dimension, dimensiones=(), limite=limite_dimension, orden=orden_dimension)
                try:
                    if dimension == "mes":
                        meses_actuales = (intento.fecha_fin.year - intento.fecha_inicio.year) * 12 + intento.fecha_fin.month - intento.fecha_inicio.month + 1
                        if meses_actuales > (12 if intento.comparacion else 50):
                            raise ValueError("La serie mensual requiere un período más corto")
                    sql, parametros = crear_consulta_semantica(subintento)
                    if dimension and dimension != "sku":
                        # El top se ordena por valor del período actual y se
                        # limita en SQL, no tras recortar las primeras 1.000 filas.
                        if dimension != "mes":
                            if intento.comparacion:
                                orden_sql = "variacion_absoluta ASC" if orden_dimension == "asc" else "periodo_actual DESC"
                                sql = re.sub(r"ORDER BY variacion_pct DESC\s*$", f"ORDER BY {orden_sql}, agrupacion ASC", sql, flags=re.IGNORECASE)
                            elif orden_dimension == "asc":
                                sql = re.sub(r"ORDER BY (\w+) DESC\s*$", r"ORDER BY \1 ASC, agrupacion ASC", sql, flags=re.IGNORECASE)
                        sql = sql.rstrip() + " LIMIT :limite_dimension"
                        parametros = {**parametros, "limite_dimension": limite_dimension}
                    filas, error = _sql_etapa(etiqueta, db, consulta_interna("copilot.multidimensional", sql), empresa_id, parametros, trusted_query=True)
                except Exception as error:
                    registrar_error(logger, "copilot.multidimensional.preparacion", error)
                    filas, error = None, "Error al preparar el bloque"
                if error:
                    # Una consulta fallida deja abortada la transacción en PostgreSQL.
                    db.rollback()
                    estados.append({"Bloque": etiqueta, "Estado": "Error de cálculo"})
                    estados_vista[dimension or "total"] = "Error de cálculo"
                    detalle = " La serie mensual admite hasta 12 meses en una comparativa o 50 sin comparación." if dimension == "mes" else ""
                    lineas.append(f"### {etiqueta}\n\nNo se pudo calcular este bloque; inténtalo de nuevo. No se ha considerado como cero.{detalle}")
                    continue
                filas = filas or []
                if dimension == "mes" and not intento.comparacion and intento.medida == "ventas_unidades":
                    filas = [dict(fila, ventas_unidades=fila.get("unidades")) for fila in filas]
                if intento.comparacion:
                    if dimension is None and filas:
                        cobertura_actual = bool(filas[0].get("registros_actuales"))
                        cobertura_anterior = bool(filas[0].get("registros_anteriores"))
                        primera_actual = fecha_sql(filas[0].get("fecha_minima_actual"))
                        ultima_actual = fecha_sql(filas[0].get("fecha_maxima_actual"))
                        primera_anterior = fecha_sql(filas[0].get("fecha_minima_anterior"))
                        ultima_anterior = fecha_sql(filas[0].get("fecha_maxima_anterior"))
                        if primera_actual and ultima_actual and primera_anterior and ultima_anterior:
                            tramos_equivalentes = (
                                (intento.fecha_fin - intento.fecha_inicio).days == (intento.fecha_fin_comparacion - intento.fecha_inicio_comparacion).days
                                and (primera_actual - intento.fecha_inicio).days == (primera_anterior - intento.fecha_inicio_comparacion).days
                                and (intento.fecha_fin - ultima_actual).days == (intento.fecha_fin_comparacion - ultima_anterior).days
                            )
                    corregidas = []
                    for fila in filas:
                        fila = dict(fila)
                        if not cobertura_actual:
                            fila["periodo_actual"] = None
                        if not cobertura_anterior:
                            fila["periodo_anterior"] = None
                        if cobertura_actual and cobertura_anterior and not tramos_equivalentes and fila.get("periodo_actual") is not None and fila.get("periodo_anterior") is not None:
                            diferencia_observada = float(fila["periodo_actual"]) - float(fila["periodo_anterior"])
                            fila["diferencia_observada"] = diferencia_observada
                            fila["diferencia_observada_pct"] = diferencia_observada / float(fila["periodo_anterior"]) * 100 if float(fila["periodo_anterior"]) > 0 else None
                            fila["comparacion_provisional"] = True
                        if not cobertura_actual or not cobertura_anterior or not tramos_equivalentes:
                            fila["variacion_absoluta"] = fila["variacion_pct"] = None
                        elif fila.get("periodo_anterior") is not None and fila["periodo_anterior"] <= 0:
                            fila["variacion_pct"] = None
                        corregidas.append(fila)
                    filas = corregidas
                resultados[dimension or "total"] = filas
                if canal.get():
                    _publicar_vista(crear_vista_informe({
                        "medida": intento.medida, "resultados": {dimension or "total": filas},
                        "periodo_actual": {"inicio": intento.fecha_inicio, "fin": intento.fecha_fin},
                        "periodo_anterior": {"inicio": intento.fecha_inicio_comparacion, "fin": intento.fecha_fin_comparacion},
                    }))
                estados.append({"Bloque": etiqueta, "Estado": "Calculado" if filas else "Sin filas"})
                estados_vista[dimension or "total"] = estados[-1]["Estado"]
                if dimension is None:
                    fila = (filas or [{}])[0]
                    inicio_registrado = fecha_corta(fila.get("fecha_minima_actual"))
                    fin_registrado = fecha_corta(fila.get("fecha_maxima_actual"))
                    if fila.get("fecha_minima_actual") and fila.get("fecha_maxima_actual"):
                        lineas.append(f"**Registros del período actual:** {inicio_registrado} – {fin_registrado} · {fila.get('dias_con_registros_actual', 'N/D')} días con ventas registradas.")
                    if intento.comparacion and fila.get("fecha_minima_anterior") and fila.get("fecha_maxima_anterior"):
                        lineas.append(f"**Registros del período comparable:** {fecha_corta(fila.get('fecha_minima_anterior'))} – {fecha_corta(fila.get('fecha_maxima_anterior'))} · {fila.get('dias_con_registros_anterior', 'N/D')} días con ventas registradas.")
                    if fila.get("fecha_minima_actual") or fila.get("fecha_minima_anterior"):
                        lineas.append("La primera y la última fecha registradas no garantizan una carga completa; puede haber días sin movimientos o huecos de importación.")
                    if intento.comparacion:
                        actual, anterior = fila.get("periodo_actual"), fila.get("periodo_anterior")
                        total_actual = mostrar_numero(actual) if cobertura_actual else "N/D (sin registros)"
                        total_anterior = mostrar_numero(anterior) if cobertura_anterior else "N/D (sin registros)"
                        variacion = mostrar_numero(fila.get("variacion_absoluta")) if cobertura_actual and cobertura_anterior and tramos_equivalentes else "N/D"
                        if fila.get("comparacion_provisional"):
                            diferencia = mostrar_numero(fila["diferencia_observada"])
                            porcentaje = fila.get("diferencia_observada_pct")
                            pct_texto = f" ({porcentaje:.2f} % sobre el importe anterior)".replace(".", ",") if porcentaje is not None else " (porcentaje no disponible: base no positiva)"
                            lineas.append(f"### {etiqueta}\n\nActual ({fiscal_actual}): **{total_actual}** · Período anterior ({fiscal_anterior}): **{total_anterior}** · Diferencia observada provisional: **{diferencia}**{pct_texto}.")
                        else:
                            lineas.append(f"### {etiqueta}\n\nActual ({fiscal_actual}): **{total_actual}** · Comparable ({fiscal_anterior}): **{total_anterior}** · Variación absoluta: **{variacion}**.")
                        if not cobertura_actual or not cobertura_anterior:
                            lineas.append("No se puede comparar: no hay registros de ventas en al menos uno de los períodos; no es posible confirmar si hubo una carga completa.")
                        elif not tramos_equivalentes:
                            lineas.append("Los tramos con ventas registradas no coinciden dentro de ambos períodos. Las diferencias observadas son aritméticas y provisionales, no una evolución comparable: podrían deberse a actividad comercial o a una carga incompleta. Contrasta la cobertura antes de sacar conclusiones.")
                    elif not fila.get("productos"):
                        lineas.append(f"### {etiqueta}\n\nNo hay registros de venta en el período solicitado; no se asume un total cero.")
                    else:
                        lineas.append(f"### {etiqueta}\n\n{intento.medida.replace('_', ' ').title()}: **{mostrar_numero(fila.get(intento.medida))}**.")
                elif intento.comparacion:
                    lineas.append(f"### {etiqueta}\n\nActual ({fiscal_actual}): **{intento.fecha_inicio:%d-%m-%Y} – {intento.fecha_fin:%d-%m-%Y}** · Comparable ({fiscal_anterior}): **{intento.fecha_inicio_comparacion:%d-%m-%Y} – {intento.fecha_fin_comparacion:%d-%m-%Y}**.")
                    if not filas:
                        lineas.append("Sin registros para esta dimensión en los períodos consultados.")
                        continue
                    encabezado = f"| Elemento | Actual ({fiscal_actual}) | Período anterior ({fiscal_anterior}) | Diferencia observada* | Diferencia %* |" if cobertura_actual and cobertura_anterior and not tramos_equivalentes else f"| Elemento | Actual ({fiscal_actual}) | Comparable ({fiscal_anterior}) | Variación | Variación % |"
                    filas_tabla = [encabezado, "| --- | ---: | ---: | ---: | ---: |"]
                    for fila in filas:
                        nombre = str(fila.get("referencia") or fila.get("agrupacion") or "Sin identificar").replace("|", "\\|")
                        if dimension == "sku":
                            nombre += " · " + str(fila.get("producto") or "Sin nombre").replace("|", "\\|")
                        actual, anterior = fila.get("periodo_actual"), fila.get("periodo_anterior")
                        if actual is None or anterior is None:
                            filas_tabla.append(f"| {nombre} | {mostrar_numero(actual) if actual is not None else 'N/D'} | {mostrar_numero(anterior) if anterior is not None else 'N/D'} | N/D | N/D |")
                        else:
                            diferencia = float(actual) - float(anterior)
                            porcentaje = f"{diferencia / float(anterior) * 100:.2f} %".replace(".", ",") if float(anterior) > 0 else "N/D (base no positiva)"
                            filas_tabla.append(f"| {nombre} | {mostrar_numero(actual)} | {mostrar_numero(anterior)} | {mostrar_numero(diferencia)} | {porcentaje} |")
                    lineas.append("\n".join(filas_tabla))
                    if cobertura_actual and cobertura_anterior and not tramos_equivalentes:
                        lineas.append("* Diferencias provisionales entre importes registrados; períodos no comparables hasta verificar cobertura.")
                elif dimension == "mes":
                    lineas.append("### Meses")
                    if not filas:
                        lineas.append("Sin registros mensuales en el período solicitado.")
                    else:
                        filas_tabla = ["| Mes | Valor |", "| --- | ---: |"]
                        for fila in filas:
                            filas_tabla.append(f"| {fila.get('agrupacion')} | {mostrar_numero(fila.get(intento.medida))} |")
                        lineas.append("\n".join(filas_tabla))
                        lineas.append("Solo se muestran meses con registros; un mes ausente no se interpreta automáticamente como cero.")
                elif dimension == "sku":
                    lineas.append("### Productos\n\n" + renderizar_ranking_sku(filas or [], intento.medida, intento.fecha_inicio, intento.fecha_fin, intento.comparacion, intento.fecha_inicio_comparacion, intento.fecha_fin_comparacion))
                else:
                    lineas.append(f"### {etiqueta}\n\n" + renderizar_desglose_agrupado(filas, intento.medida, dimension, intento.fecha_inicio, intento.fecha_fin, intento.comparacion, intento.fecha_inicio_comparacion, intento.fecha_fin_comparacion, limite=limite_dimension, mantener_orden_sql=True))
            if resumen_kpis and not resumen_kpis.get("sin_registros_actuales"):
                conclusiones = []
                variacion = resumen_kpis.get("ventas_variacion_absoluta")
                porcentaje = resumen_kpis.get("ventas_variacion_pct")
                if resumen_kpis.get("comparacion_verificada") and variacion is not None and porcentaje is not None:
                    sentido = "suben" if variacion > 0 else "bajan" if variacion < 0 else "no varían"
                    porcentaje_texto = f"{abs(porcentaje):.2f}".replace(".", ",")
                    conclusiones.append(f"Las ventas {sentido} {mostrar_numero(abs(variacion))} ({porcentaje_texto} %) frente al período comparable." if variacion else "Las ventas no varían frente al período comparable.")
                productos = [fila for fila in resultados.get("sku", []) if isinstance(fila, dict) and fila.get("periodo_actual" if intento.comparacion else "ventas_eur") is not None]
                if productos:
                    campo = "periodo_actual" if intento.comparacion else "ventas_eur"
                    mejor = max(productos, key=lambda fila: float(fila[campo]))
                    nombre = str(mejor.get("referencia") or "Sin referencia").replace("|", "\\|")
                    conclusiones.append(f"Entre los productos mostrados, {nombre} registra {mostrar_numero(mejor[campo])} en ventas actuales.")
                if conclusiones:
                    lineas.append("### Conclusiones\n\n" + "\n".join(f"- {conclusion}" for conclusion in conclusiones))
            resultados["estado_bloques"] = estados
            informe = {
                "medida": intento.medida,
                "periodo_actual": {"inicio": intento.fecha_inicio.isoformat(), "fin": intento.fecha_fin.isoformat()},
                "periodo_anterior": {"inicio": intento.fecha_inicio_comparacion.isoformat(), "fin": intento.fecha_fin_comparacion.isoformat()} if intento.comparacion else {},
                "resultados": resultados,
                "filtros": intento.parametros,
                "estados": estados_vista,
                "aviso": aviso_kpis if resumen_kpis else None,
            }
            return "\n\n".join([*lineas, build_report_artifact_marker(informe)])
        if intento.medida == "resumen_financiero" or (intento.agrupacion == "mes" and intento.comparacion):
            sql_query, query_params = crear_consulta_semantica(intento)
            raw_data, error = _sql_etapa("Indicadores financieros", db, consulta_interna("copilot.financiero", sql_query), empresa_id, query_params, trusted_query=True)
            if error:
                logger.error("Copilot no pudo calcular los indicadores financieros")
                return (
                    "⚠️ **No pude calcular esta comparación con los datos disponibles.**\n\n"
                    "La consulta analítica validada falló antes de generar resultados. No necesitas reformularla "
                    "con términos técnicos; inténtalo de nuevo y, si persiste, informa al administrador con la hora de la consulta.\n\n"
                    + guardar_resultado_simple(intento, [], block="resumen", estado="Error de cálculo")
                )
            from .analitica_ventas import (
                construir_grafico_comparacion_mensual,
                renderizar_comparacion_mensual,
                renderizar_resumen_financiero,
            )

            chart_marker = ""
            if raw_data and intento.comparacion:
                raw_data = [dict(fila) for fila in raw_data]
                for fila in raw_data:
                    for lado in ("actual", "anterior"):
                        cobertura = f"fecha_maxima_{lado}"
                        if cobertura in fila and fila[cobertura] is None:
                            for columna in tuple(fila):
                                if columna.endswith(f"periodo_{lado}") or columna.startswith("variacion_"):
                                    fila[columna] = None
            if intento.medida == "resumen_financiero":
                reply = renderizar_resumen_financiero(
                    (raw_data or [{}])[0],
                    intento.fecha_inicio,
                    intento.fecha_fin,
                    intento.fecha_inicio_comparacion,
                    intento.fecha_fin_comparacion,
                    intento.ajuste_fecha,
                )
            else:
                reply = renderizar_comparacion_mensual(
                    raw_data or [],
                    intento.fecha_inicio,
                    intento.fecha_fin,
                    intento.fecha_inicio_comparacion,
                    intento.fecha_fin_comparacion,
                    intento.medida,
                    intento.ajuste_fecha,
                )
                chart_marker = build_chart_marker(construir_grafico_comparacion_mensual(
                    raw_data or [],
                    intento.fecha_inicio,
                    intento.fecha_fin,
                    intento.fecha_inicio_comparacion,
                    intento.medida,
                    fin_anterior=intento.fecha_fin_comparacion,
                    conservar_ausencias=True,
                ))
            if intento.medida == "resumen_financiero" and raw_data and not raw_data[0].get("fecha_maxima_actual") and not raw_data[0].get("fecha_maxima_anterior"):
                return "No hay registros para el resumen financiero; el total no se interpreta como cero.\n\n" + guardar_resultado_simple(intento, [], block="resumen")
            export_marker = guardar_resultado_simple(intento, raw_data or [], block="resumen" if intento.medida == "resumen_financiero" else "mes")
            metrics_marker = build_metrics_marker(raw_data, sql_query)
            followups = build_followups_marker(intento)
            return "\n\n".join(parte for parte in (reply, metrics_marker, chart_marker, export_marker, followups) if parte)

        if tipo_plan == "puente" or (not tipo_plan and (("precio" in normalized_message and "volumen" in normalized_message) or "descompon" in normalized_message)):
            if intento.fecha_inicio and intento.fecha_fin and intento.fecha_inicio_comparacion and intento.fecha_fin_comparacion:
                from .analitica_ventas import construir_grafico_puente_variacion, renderizar_puente_variacion

                # El puente sólo admite dimensiones de producto con una
                # descomposición aritmética estable. Para otros desgloses se
                # vuelve a familia en lugar de aplicar un filtro equivocado.
                dimension_puente = intento.agrupacion if intento.agrupacion in {"familia", "marca", "seccion"} else "familia"
                if any(k != dimension_puente and not k.startswith("fecha_") for k in intento.parametros):
                    marcar_ruta("orientacion")
                    return "No puedo aplicar todos los filtros al análisis de precio, volumen y mix. Usa solo un filtro de la dimensión que quieras desglosar."
                bridge = ejecutar_etapa("Efectos de precio, volumen y mix", lambda: descomponer_variacion(
                    db, empresa_id, (intento.fecha_inicio_comparacion, intento.fecha_fin_comparacion),
                    (intento.fecha_inicio, intento.fecha_fin), dimension_puente,
                    value=intento.parametros.get(dimension_puente),
                ))
                reply = renderizar_puente_variacion(
                    bridge,
                    dimension_puente,
                    intento.fecha_inicio_comparacion,
                    intento.fecha_fin_comparacion,
                    intento.fecha_inicio,
                    intento.fecha_fin,
                )
                chart_marker = build_chart_marker(construir_grafico_puente_variacion(bridge, dimension_puente))
                followups = build_followups_marker(intento)
                snapshot = guardar_resultado_simple(intento, bridge, block="puente", medida="ventas_eur",
                                                     filtros={dimension_puente: intento.parametros[dimension_puente]} if intento.parametros.get(dimension_puente) else {})
                return "\n\n".join(parte for parte in (reply, chart_marker, followups, snapshot) if parte)
        if (tipo_plan == "serie" or (not tipo_plan and any(term in normalized_message for term in ("serie temporal", "tendencia diaria", "evolución diaria", "evolucion diaria")))) and intento.fecha_inicio and intento.fecha_fin:
            from .analitica_ventas import construir_grafico_serie_temporal, renderizar_serie_temporal

            metric = "mgd" if intento.medida.startswith("mgd") else "unidades" if intento.medida == "ventas_unidades" else "ventas"
            if any(k != "familia" and not k.startswith("fecha_") for k in intento.parametros):
                marcar_ruta("orientacion")
                return "No puedo aplicar todos los filtros a la serie diaria. Esta vista admite filtrar por familia de producto."
            series = ejecutar_etapa("Serie temporal", lambda: serie_temporal(
                db, empresa_id, metric, intento.fecha_inicio, intento.fecha_fin, family=intento.parametros.get("familia")))
            reply = renderizar_serie_temporal(series, metric, intento.fecha_inicio, intento.fecha_fin)
            chart_marker = build_chart_marker(construir_grafico_serie_temporal(series, metric))
            followups = build_followups_marker(intento)
            snapshot = guardar_resultado_simple(intento, series, block="tendencia", ultimo_dato=series[-1].get("fecha") if series else None)
            return "\n\n".join(parte for parte in (reply, chart_marker, followups, snapshot) if parte)
        if intento.tipo == "inventario" or intento.medida in {
            "matriz_productos",
            "productos_alerta",
            "productos_sobrestock",
        }:
            inventory_count = db.execute(
                text(
                    """
                    SELECT COUNT(*)
                    FROM inventario_snapshot inv
                    JOIN productos p ON p.id = inv.producto_id
                    WHERE p.empresa_id = :empresa_id
                    """
                ),
                {"empresa_id": empresa_id},
            ).scalar() or 0
            if inventory_count == 0:
                return (
                    "Todavía no hay datos reales de inventario cargados. "
                    "Puedo analizar ventas, unidades, MG, MGD y clasificación ABC; "
                    "XYZ, stock, cobertura y alertas se activarán cuando cargues el inventario.\n\n"
                    + guardar_resultado_simple(intento, [], estado="Sin datos de inventario")
                )
        from .analitica_ventas import crear_plan_analitico_ventas, es_pregunta_gerencial

        usar_plan_analitico = (
            intento.tipo in {"ventas", "rentabilidad"}
            and intento.agrupacion not in {"cliente", "tipo_cliente", "comercial_cliente", "comercial_factura", "kd"}
            and not any(clave not in {"fecha_inicio", "fecha_fin", "fecha_inicio_comparacion", "fecha_fin_comparacion"} for clave in intento.parametros)
            # El dossier global es para diagnósticos gerenciales. Las preguntas
            # de seguimiento deben ejecutar su desglose parametrizado, no repetir
            # el informe anterior ignorando filtro, SKU o agrupación solicitados.
            and (tipo_plan == "gerencial" or (not tipo_plan and es_pregunta_gerencial(user_message)))
        )
        if usar_plan_analitico:
            from .copilot_orchestrator import detectar_comparacion, _periodo_interanual_equivalente
            if not tipo_plan and not detectar_comparacion(user_message) and intento.fecha_inicio and intento.fecha_fin:
                corte_sql = """
                    SELECT MAX(vh.fecha_venta) AS fecha_ultima
                    FROM ventas_historicas vh JOIN productos p ON p.id = vh.producto_id
                    WHERE p.empresa_id = :empresa_id AND vh.fecha_venta BETWEEN :fecha_inicio AND :fecha_fin
                """
                cortes, error_corte = _sql_etapa("Último dato disponible", db, consulta_interna("copilot.ultimo_dato", corte_sql), empresa_id, {"fecha_inicio": intento.fecha_inicio, "fecha_fin": intento.fecha_fin}, trusted_query=True)
                if error_corte:
                    db.rollback()
                    return "No pude verificar la última fecha de ventas; no he calculado una comparación con un corte supuesto."
                valor_corte = (cortes or [{}])[0].get("fecha_ultima")
                if valor_corte:
                    try:
                        fecha_corte = date.fromisoformat(str(valor_corte)[:10])
                    except ValueError:
                        return "No pude interpretar la última fecha de ventas; no he calculado una comparación con un corte supuesto."
                    intento = replace(intento, fecha_fin=fecha_corte, parametros={**intento.parametros, "fecha_fin": fecha_corte})
                inicio_yoy, fin_yoy = _periodo_interanual_equivalente(intento.fecha_inicio, intento.fecha_fin)
                intento = replace(intento, comparacion=True, fecha_inicio_comparacion=inicio_yoy, fecha_fin_comparacion=fin_yoy)
            plan_analitico = crear_plan_analitico_ventas(intento)
            if plan_analitico:
                marcar_ruta("dossier")
                inicio_plan = time.perf_counter()
                bloques_fallidos: list[str] = []
                dossier: dict[str, Any] = {
                    "periodo_actual": {
                        "inicio": plan_analitico.periodo_actual[0].isoformat(),
                        "fin": plan_analitico.periodo_actual[1].isoformat(),
                    },
                    "periodo_anterior": {
                        "inicio": plan_analitico.periodo_anterior[0].isoformat(),
                        "fin": plan_analitico.periodo_anterior[1].isoformat(),
                    },
                    "resultados": {},
                }
                for consulta in plan_analitico.consultas:
                    datos, error = _sql_etapa(
                        DIMENSIONES.get(consulta.nombre, consulta.nombre.replace("_", " ").capitalize()), db,
                        consulta_interna("copilot.dossier", consulta.sql),
                        empresa_id,
                        consulta.parametros,
                        trusted_query=True,
                    )
                    if error:
                        logger.warning("No se pudo ejecutar el bloque analitico %s: %s", consulta.nombre, error)
                        bloques_fallidos.append(consulta.nombre)
                        db.rollback()
                        continue
                    dossier["resultados"][consulta.nombre] = datos
                    if canal.get() and consulta.nombre == "resumen" and datos and datos[0].get("fecha_maxima_actual"):
                        actual = {**datos[0], "comparacion_verificada": False}
                        build_metrics_marker({"resultados": {"resumen": [actual]}})
                if not dossier["resultados"]:
                    marker = build_metrics_marker({"resultados": {"resumen": [{}]}})
                    return f"{marker}\n\nNo pude calcular el resumen general ni los desgloses. No se ha considerado que las ventas sean cero; inténtalo de nuevo.\n\n" + build_report_artifact_marker(
                        {**dossier, "medida": intento.medida, "estados": {key: "Error de cálculo" for key in bloques_fallidos}})
                if dossier["resultados"]:
                    if "resumen" in bloques_fallidos or not dossier["resultados"].get("resumen"):
                        marker = build_metrics_marker({"resultados": {"resumen": [{}]}})
                        return f"{marker}\n\nNo pude calcular el resumen general. No se ha considerado que las ventas sean cero; inténtalo de nuevo.\n\n" + build_report_artifact_marker(
                            {**dossier, "medida": intento.medida, "resultados": {}, "estados": {"resumen": "Error de cálculo"}})
                    resumen_filas = dossier["resultados"].get("resumen") or []
                    resumen = resumen_filas[0] if resumen_filas else {}
                    clientes_filas = dossier["resultados"].get("clientes_activos") or []
                    if clientes_filas:
                        resumen["clientes_activos"] = clientes_filas[0].get("clientes_activos")
                    def fecha_evidencia(valor: Any) -> date | None:
                        try:
                            return date.fromisoformat(str(valor)[:10]) if valor else None
                        except ValueError:
                            return None
                    inicio_real = fecha_evidencia(resumen.get("fecha_minima_actual"))
                    fin_real = fecha_evidencia(resumen.get("fecha_maxima_actual"))
                    inicio_prev = fecha_evidencia(resumen.get("fecha_minima_anterior"))
                    fin_prev = fecha_evidencia(resumen.get("fecha_maxima_anterior"))
                    fechas_equivalentes = bool(
                        inicio_real and fin_real and inicio_prev and fin_prev
                        and (plan_analitico.periodo_actual[1] - plan_analitico.periodo_actual[0]).days == (plan_analitico.periodo_anterior[1] - plan_analitico.periodo_anterior[0]).days
                        and (inicio_real - plan_analitico.periodo_actual[0]).days == (inicio_prev - plan_analitico.periodo_anterior[0]).days
                        and (plan_analitico.periodo_actual[1] - fin_real).days == (plan_analitico.periodo_anterior[1] - fin_prev).days
                    )
                    comparacion_verificada = fechas_equivalentes and (resumen.get("ventas_periodo_anterior") or 0) > 0
                    resumen["comparacion_verificada"] = comparacion_verificada
                    resumen["sin_registros_actuales"] = not bool(inicio_real and fin_real)
                    actual_label, anterior_label = etiquetas_comparacion_fiscal(*plan_analitico.periodo_actual, *plan_analitico.periodo_anterior)
                    marker = build_metrics_marker(dossier, ventanas=(
                        etiqueta_ventana_fiscal(*plan_analitico.periodo_actual),
                        etiqueta_ventana_fiscal(*plan_analitico.periodo_anterior),
                    ))
                    fechas = (
                        f"**Período solicitado:** {plan_analitico.periodo_actual[0]:%d-%m-%Y} – {plan_analitico.periodo_actual[1]:%d-%m-%Y}. "
                        + (f"**Último día con registros en el período:** {fin_real:%d-%m-%Y}. " if fin_real else "**Último día con registros:** no disponible en el período. ")
                        + f"**Período comparable solicitado:** {plan_analitico.periodo_anterior[0]:%d-%m-%Y} – {plan_analitico.periodo_anterior[1]:%d-%m-%Y}."
                    )
                    aviso = "Las fechas registradas no certifican una carga completa; pueden existir días sin movimientos o huecos de importación. Los clientes activos identificados son clientes distintos con al menos una venta positiva; se excluye la clave SIN-CLIENTE."
                    if "clientes_activos" in bloques_fallidos:
                        aviso += " No se pudo consultar clientes activos; revisa los permisos de lectura o la disponibilidad de la tabla de clientes."
                    if not comparacion_verificada:
                        motivo = "La venta comparable es cero o negativa; no se presenta una variación porcentual sin revisar esa base." if fechas_equivalentes else "No se presenta la variación ni los impulsores comparativos porque faltan registros o los tramos registrados no coinciden; puede deberse a actividad comercial o a una carga incompleta."
                        # No dejar datos comparativos no verificados en el artefacto.
                        for nombre, filas in dossier["resultados"].items():
                            if not isinstance(filas, list):
                                continue
                            for fila in filas:
                                if not isinstance(fila, dict):
                                    continue
                                for clave in fila:
                                    if clave.endswith(("_periodo_anterior", "_variacion_absoluta", "_variacion_pct")):
                                        fila[clave] = None
                                    elif not inicio_real and clave.endswith("_periodo_actual"):
                                        fila[clave] = None
                        respuesta = f"## Resumen ejecutivo\n\n{motivo}"
                    elif bloques_fallidos:
                        # Sin evidencia de clientes no permitir que el modelo
                        # complete cifras o atribuciones de cliente por su cuenta.
                        from .analitica_ventas import renderizar_respuesta_analitica
                        dossier["bloques_fallidos"] = bloques_fallidos
                        respuesta = renderizar_respuesta_analitica(dossier)
                    else:
                        try:
                            if canal.get():
                                _publicar_vista(crear_vista_informe({**dossier, "medida": intento.medida}))
                            respuesta = interpret_results(
                                history,
                                "Dossier analitico multiconsulta: resumen, tendencia, impulsores y detalle por SKU.",
                                dossier,
                                model_preference=model_preference,
                                contexto=contexto_analisis,
                                usage_context=usage_context,
                            )
                        except Exception as error:
                            registrar_error(logger, "copilot.dossier.narracion", error)
                            from .analitica_ventas import renderizar_respuesta_analitica
                            respuesta = renderizar_respuesta_analitica(dossier)
                    if not comparacion_verificada:
                        # Estas consultas se ordenaron por una diferencia que no
                        # puede verificarse; no mostrar ni exportar sus rankings.
                        for nombre in tuple(dossier["resultados"]):
                            if nombre.startswith("impulsores_") or nombre == "top_caidas_sku":
                                dossier["resultados"].pop(nombre)
                    dossier["resultados"]["estado_bloques"] = [
                        {"Bloque": nombre, "Estado": "Error de cálculo"} for nombre in bloques_fallidos
                    ] + [{"Bloque": "Comparación", "Estado": "Verificada por extremos" if comparacion_verificada else "No verificable"}]
                    seguimiento = build_dynamic_followups_marker(dossier) if comparacion_verificada else ""
                    informe = build_report_artifact_marker({**dossier, "medida": intento.medida, "filtros": intento.parametros,
                        "ultimo_dato": fin_real, "aviso": aviso,
                        "estados": {**{key: "Error de cálculo" for key in bloques_fallidos},
                                    **({"comparacion": "No verificable"} if not comparacion_verificada else {})}})
                    logger.info(
                        "[AUDIT ANALITICA] empresa_id=%s modelo=%s bloques_ok=%s bloques_fallidos=%s latencia_ms=%s",
                        empresa_id,
                        model_preference,
                        len(dossier["resultados"]),
                        ",".join(bloques_fallidos) or "ninguno",
                        round((time.perf_counter() - inicio_plan) * 1000),
                    )
                    respuesta = re.sub(r"<!-- copilot_metrics: [A-Za-z0-9+/=]+ -->", "", respuesta).strip()
                    tablas = []
                    for clave, titulo, campo in (
                        ("clientes_comparativa", "Clientes · top 10 por ventas actuales", "agrupacion"),
                        ("impulsores_seccion", "Secciones · 10 menores variaciones", "agrupacion"),
                        ("top_productos", "Productos · top 10 por ventas actuales", "sku"),
                    ):
                        filas_tabla = dossier["resultados"].get(clave)
                        if clave == "impulsores_seccion" and not comparacion_verificada:
                            tablas.append(f"### {titulo}\n\nNo se puede seleccionar un ranking comparativo con la cobertura disponible.")
                            continue
                        if filas_tabla is None:
                            tablas.append(f"### {titulo}\n\nNo se pudo calcular este bloque; no se considera que sus ventas sean cero.")
                            continue
                        if not filas_tabla:
                            tablas.append(f"### {titulo}\n\nSin registros para los períodos consultados.")
                            continue
                        dimension_label = {"clientes_comparativa": "Cliente", "impulsores_seccion": "Sección", "top_productos": "Producto"}[clave]
                        lineas_tabla = [f"### {titulo}", f"| {dimension_label} | {actual_label} | {anterior_label} | Diferencia | Variación |", "| --- | ---: | ---: | ---: | ---: |"]
                        for fila in filas_tabla:
                            nombre = str(fila.get(campo) or "Sin identificar").replace("|", "\\|")
                            if campo == "sku":
                                nombre += " · " + str(fila.get("nombre") or "Sin nombre").replace("|", "\\|")
                            def eur(valor: Any) -> str:
                                return "N/D" if valor is None else f"{float(valor):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + " €"
                            anterior = fila.get("ventas_periodo_anterior")
                            porcentaje = fila.get("ventas_variacion_pct")
                            porcentaje_texto = f"{float(porcentaje):.2f} %".replace(".", ",") if porcentaje is not None and anterior is not None and float(anterior) > 0 else "N/D"
                            lineas_tabla.append(f"| {nombre} | {eur(fila.get('ventas_periodo_actual'))} | {eur(anterior)} | {eur(fila.get('ventas_variacion_absoluta'))} | {porcentaje_texto} |")
                        tablas.append("\n".join(lineas_tabla))
                    return "\n\n".join(parte for parte in (marker, fechas, aviso, respuesta, *tablas, seguimiento, informe) if parte)

        sql_query, query_params = crear_consulta_semantica(intento)
        raw_data, error = _sql_etapa(DIMENSIONES.get(intento.agrupacion, "Resultado"), db, consulta_interna("copilot.semantica", sql_query), empresa_id, query_params, trusted_query=True)
        nombres_periodos = etiquetas_comparacion_fiscal(
            intento.fecha_inicio, intento.fecha_fin, intento.fecha_inicio_comparacion, intento.fecha_fin_comparacion
        ) if intento.comparacion and intento.fecha_inicio_comparacion and intento.fecha_fin_comparacion else ("Período actual", "Período comparable")
        if (
            not error
            and intento.tipo in {"ventas", "rentabilidad"}
            and intento.agrupacion
            and intento.agrupacion not in {"sku", "mes"}
        ):
            from .analitica_ventas import construir_grafico_desglose, renderizar_desglose_agrupado

            filas_desglose = raw_data or []
            reply = renderizar_desglose_agrupado(
                filas_desglose,
                intento.medida,
                intento.agrupacion,
                intento.fecha_inicio,
                intento.fecha_fin,
                intento.comparacion,
                intento.fecha_inicio_comparacion,
                intento.fecha_fin_comparacion,
            )
            chart_marker = build_chart_marker(construir_grafico_desglose(
                filas_desglose,
                intento.medida,
                intento.agrupacion,
                intento.comparacion,
                nombres_periodos,
            ))
            export_marker = guardar_resultado_simple(intento, filas_desglose, block=intento.agrupacion)
            followups = build_followups_marker(intento)
            return "\n\n".join(parte for parte in (reply, chart_marker, export_marker, followups) if parte)
        if not error and intento.agrupacion == "sku":
            from .analitica_ventas import construir_grafico_ranking_sku, renderizar_ranking_sku

            filas_ranking = raw_data or []
            reply = renderizar_ranking_sku(
                filas_ranking,
                intento.medida,
                intento.fecha_inicio,
                intento.fecha_fin,
                intento.comparacion,
                intento.fecha_inicio_comparacion,
                intento.fecha_fin_comparacion,
            )
            chart_marker = build_chart_marker(construir_grafico_ranking_sku(
                filas_ranking,
                intento.medida,
                intento.comparacion,
                nombres_periodos,
            ))
            export_marker = guardar_resultado_simple(intento, filas_ranking, block="sku")
            followups = build_followups_marker(intento)
            return "\n\n".join(parte for parte in (reply, chart_marker, export_marker, followups) if parte)
        if not error and intento.agrupacion == "mes" and not intento.comparacion:
            from .analitica_ventas import renderizar_resumen_mensual

            reply = renderizar_resumen_mensual(raw_data or [])
            export_marker = guardar_resultado_simple(intento, raw_data or [], block="mes")
            followups = build_followups_marker(intento)
            return "\n\n".join(parte for parte in (reply, export_marker, followups) if parte)
        if not error and (not raw_data or (len(raw_data) == 1 and raw_data[0].get("productos") == 0
                and not intento.agrupacion and not (tipo_plan == "kpi" and intento.comparacion))):
            return "No encontré registros para los filtros solicitados. No se ha interpretado como cero.\n\n" + guardar_resultado_simple(intento, [])
        if canal.get() and not error and raw_data and not intento.comparacion and not intento.agrupacion:
            build_metrics_marker(raw_data, sql_query)
        if tipo_plan == "kpi" and not error and raw_data:
            reply, fila = presentar_kpi_planificado(intento, raw_data[0])
            return reply + "\n\n" + guardar_resultado_simple(intento, [fila])
        reply = interpret_results(
            history,
            sql_query,
            raw_data,
            error,
            model_preference,
            contexto_analisis,
            usage_context=usage_context,
            intento=intento,
        )
        followups = build_followups_marker(intento) if not error else ""
        if not error and raw_data:
            reply += "\n\n" + guardar_resultado_simple(intento, raw_data, block=intento.agrupacion or "datos")
        elif error:
            marcar_ruta("error")
            reply += "\n\n" + guardar_resultado_simple(intento, [], block=intento.agrupacion or "datos", estado="Error de cálculo")
        return f"{reply}\n\n{followups}" if followups else reply

    marcar_ruta("orientacion", no_reconocida=True)
    return """No he podido identificar todavía una consulta analítica verificable para esa petición.

Puedo preparar ventas, unidades, MG, MGD, inventario, rankings de referencias, comparativas entre periodos y análisis ABCXYZ. Indícame la métrica, el período y, si aplica, el detalle que quieres comparar. No necesitas usar nombres técnicos de la base de datos."""

