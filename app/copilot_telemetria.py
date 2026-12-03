"""Métricas por turno sin texto de negocio y catálogo privado de orientación."""
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from time import perf_counter

from cryptography.fernet import Fernet

from .models import CopilotMessage, CopilotPreguntaNoReconocida, CopilotTurnMetrics

logger = logging.getLogger(__name__)


@dataclass
class MedicionTurno:
    inicio: float
    ruta: str = "determinista"
    no_reconocida: bool = False
    modelo: str | None = None
    esfuerzo: str | None = None
    entrada: int | None = None
    cacheados: int | None = None
    salida: int | None = None
    empresa_id: int | None = None
    puede_encadenar: bool = False
    alcance_remoto: str = ""
    anterior_remoto: dict | None = None
    remoto: dict | None = None
    servicio_narracion: str | None = None
    coste_narracion_usd: float | None = None
    contrato_plan: dict | None = None
    aclaracion_plan: dict | None = None
    propuestas_plan: list[dict] | None = None
    latencia_planificador_ms: int | None = None
    modelo_planificador: str | None = None
    detalles_planificador: list[dict] = field(default_factory=list)
    respaldo_narracion: str | None = None
    decision_router: dict | None = None
    perfil_usado: str | None = None
    auto_solicitado: bool = False
    auto_por_contrato: bool = False
    perfil_contrato: str | None = None
    evidencia_fallida: bool = False
    ruta_semantica: str | None = None
    pidio_aclaracion: bool = False
    origen_turno: str = "texto"


medicion = ContextVar("copilot_medicion_turno", default=None)


def marcar_ruta(ruta, *, no_reconocida=False):
    turno = medicion.get()
    if turno is not None:
        turno.ruta = ruta
        turno.no_reconocida = no_reconocida


def medir_modelo(respuesta, modelo, esfuerzo):
    turno = medicion.get()
    if turno is None:
        return
    turno.modelo = (getattr(respuesta, "model", None) or modelo)[:100]
    turno.esfuerzo = esfuerzo
    uso = getattr(respuesta, "usage", None)
    if uso is not None:
        turno.entrada = (turno.entrada or 0) + (getattr(uso, "prompt_tokens", 0) or 0)
        detalle = getattr(uso, "prompt_tokens_details", None)
        turno.cacheados = (turno.cacheados or 0) + (getattr(detalle, "cached_tokens", 0) or 0)
        turno.salida = (turno.salida or 0) + (getattr(uso, "completion_tokens", 0) or 0)


def medir_responses(respuesta, modelo, esfuerzo):
    turno = medicion.get()
    if turno is None:
        return
    turno.modelo = (getattr(respuesta, "model", None) or modelo)[:100]
    turno.esfuerzo = esfuerzo
    uso = getattr(respuesta, "usage", None)
    if uso is not None:
        turno.entrada = (turno.entrada or 0) + (getattr(uso, "input_tokens", 0) or 0)
        detalle = getattr(uso, "input_tokens_details", None)
        turno.cacheados = (turno.cacheados or 0) + (getattr(detalle, "cached_tokens", 0) or 0)
        turno.salida = (turno.salida or 0) + (getattr(uso, "output_tokens", 0) or 0)

def estimar_narracion_sol(respuesta, modelo):
    efectivo = getattr(respuesta, "model", None) or modelo
    if efectivo != "gpt-6.2-sol" and not re.fullmatch(r"gpt-6\.2-sol-\d{4}-\d{2}-\d{2}", efectivo):
        return None, None
    nivel = getattr(respuesta, "service_tier", None)
    precios = {"default": (2, .10, 10, 2.50), "fast": (4, .20, 20, 5), "priority": (4, .20, 20, 5)}
    tarifas = precios.get(nivel)
    uso = getattr(respuesta, "usage", None)
    if tarifas is None or uso is None:
        return nivel if nivel in {"default", "fast", "priority", "ultrafast", "flex", "scale"} else None, None
    detalle = getattr(uso, "prompt_tokens_details", None)
    entrada, salida = getattr(uso, "prompt_tokens", 0) or 0, getattr(uso, "completion_tokens", 0) or 0
    cacheados, escritos = getattr(detalle, "cached_tokens", 0) or 0, getattr(detalle, "cache_write_tokens", 0) or 0
    normal = max(0, entrada - cacheados - escritos)
    return nivel, (normal * tarifas[0] + cacheados * tarifas[1] + salida * tarifas[2] + escritos * tarifas[3]) / 1e6


def medir_narracion_sol(respuesta, modelo):
    turno = medicion.get()
    if turno is None:
        return
    nivel, coste = estimar_narracion_sol(respuesta, modelo)
    if nivel:
        turno.servicio_narracion = "mixto" if turno.servicio_narracion not in (None, nivel) else nivel
    if coste is not None:
        turno.coste_narracion_usd = (turno.coste_narracion_usd or 0) + coste


def _catalogar(db, pregunta, usuario_id):
    # Clave dedicada obligatoria para habilitar texto; sin clave no se guarda en claro.
    clave = os.getenv("COPILOT_CATALOG_KEY", "").encode()
    if len(clave) < 32 or db.get(CopilotPreguntaNoReconocida, pregunta.id):
        return
    clave_cifrado = hmac.digest(clave, b"fivemin:copilot:catalogo:texto:v1", "sha256")
    clave_usuario = hmac.digest(clave, b"fivemin:copilot:catalogo:usuario:v1", "sha256")
    cifrado = Fernet(base64.urlsafe_b64encode(clave_cifrado))
    db.add(CopilotPreguntaNoReconocida(
        pregunta_id=pregunta.id, texto_cifrado=cifrado.encrypt(pregunta.contenido.encode()).decode(),
        usuario_hash=hmac.new(clave_usuario, str(usuario_id).encode(), hashlib.sha256).hexdigest(),
    ))


def _posible_reformulacion(anterior, nueva):
    a, b = [set(re.findall(r"\w+", texto.casefold())) for texto in (anterior, nueva)]
    return bool(a and b and (a == b or (len(a & b) >= 3 and len(a & b) / len(a | b) >= .65)
                             or re.match(r"^(no[, ]|me refer[ií]a|quise decir)", nueva.strip().casefold())))


def guardar_medicion(db, turno, pregunta, usuario_id, respuesta_id=None, *, es_actualizacion=False):
    # Si falla la observabilidad no invalida el turno ni deja texto en los logs.
    try:
        with db.begin_nested():
            fila = db.get(CopilotTurnMetrics, pregunta.id)
            if fila is None:
                fila = CopilotTurnMetrics(pregunta_id=pregunta.id)
                db.add(fila)
            fila.respuesta_id = respuesta_id
            fila.ruta = turno.ruta
            fila.modelo_efectivo = turno.modelo
            fila.esfuerzo = turno.esfuerzo
            fila.tokens_entrada = turno.entrada
            fila.tokens_cacheados = turno.cacheados
            fila.tokens_salida = turno.salida
            fila.servicio_narracion = turno.servicio_narracion
            fila.coste_narracion_usd = turno.coste_narracion_usd
            fila.origen_turno = turno.origen_turno
            fila.empresa_turno_id = turno.empresa_id
            if turno.decision_router is not None:
                fila.decision_router = json.dumps({**turno.decision_router, "empresa_id": turno.empresa_id,
                    "perfil_contrato": turno.perfil_contrato,
                    "perfil_aplicado": turno.perfil_usado, "ruta_final": turno.ruta_semantica or turno.ruta,
                    "evidencia_fallida": turno.evidencia_fallida, "pidio_aclaracion": turno.pidio_aclaracion},
                    ensure_ascii=False, allow_nan=False)
            fila.total_ms = round((perf_counter() - turno.inicio) * 1000)
            fila.creado_en = datetime.utcnow()
            if turno.no_reconocida:
                _catalogar(db, pregunta, usuario_id)
            if es_actualizacion:
                return
            limite = pregunta.creado_en - timedelta(seconds=60)
            previa = (db.query(CopilotTurnMetrics, CopilotMessage.contenido)
                      .join(CopilotMessage, CopilotMessage.id == CopilotTurnMetrics.pregunta_id)
                      .filter(CopilotMessage.chat_id == pregunta.chat_id, CopilotMessage.id < pregunta.id,
                              CopilotTurnMetrics.creado_en >= limite,
                              CopilotTurnMetrics.creado_en <= pregunta.creado_en)
                      .order_by(CopilotMessage.id.desc()).first())
            if previa and _posible_reformulacion(previa[1], pregunta.contenido):
                previa[0].reformulo_60s = True
    except Exception:
        logger.warning("No se pudo guardar la medición del turno de Copilot")


def limpiar_catalogo_y_metricas(factory, ahora=None):
    corte = (ahora or datetime.utcnow()) - timedelta(days=30)
    with factory.begin() as db:
        for tabla in (CopilotPreguntaNoReconocida, CopilotTurnMetrics):
            db.query(tabla).filter(tabla.creado_en < corte).delete(synchronize_session=False)


async def ciclo_retencion_copilot(factory):
    while True:
        try:
            await asyncio.to_thread(limpiar_catalogo_y_metricas, factory)
        except Exception:
            logger.warning("No se pudo ejecutar la retención del catálogo de Copilot")
        await asyncio.sleep(3600)
