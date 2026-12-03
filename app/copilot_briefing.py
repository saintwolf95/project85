"""Vistas de señales para Copilot, sin nueva investigación ni cifras inventadas."""
from math import isfinite

from .agent_signals import ACTIVE_STATES, build_evidence_bundle
from .evidence_contract import verify_report
from .models import AgentSignal


def _consulta(db, empresa_id):
    return db.query(AgentSignal).filter(AgentSignal.empresa_id == empresa_id,
                                       AgentSignal.estado.in_(ACTIVE_STATES))


def _verificar(db, empresa_id, senal):
    try:
        bundle = build_evidence_bundle(db, empresa_id, senal.agente, limit=0, signal_id=senal.id)
    except (TypeError, ValueError):
        return None
    item = bundle.get("senal_contextual")
    if not item or not isinstance(item.get("evidencia"), dict) or not item["evidencia"]:
        return None
    impacto = item.get("impacto_eur")
    if type(impacto) not in (int, float) or not isfinite(impacto) or impacto <= 0:
        return None
    evidencia = {"e1": item}
    importe = f"{impacto:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    linea = f"Impacto estimado: {importe} € [e1]"
    if not verify_report(linea, evidencia)["valid"]:
        return None
    return {"id": senal.id, "titulo": str(senal.entidad_id or senal.detector)[:150],
            "detector": senal.detector, "impacto_eur": impacto, "impacto_tipo": senal.impacto_tipo,
            "periodo": item["periodo"], "cita": f"Control IA · evidencia [e1] · señal {senal.id}",
            "extracto": linea}


def listar_briefing(db, empresa_id, desde, hasta):
    ordenadas = (_consulta(db, empresa_id)
                 .filter(AgentSignal.primera_deteccion > desde, AgentSignal.primera_deteccion <= hasta,
                         AgentSignal.impacto_eur > 0)
                 .order_by(AgentSignal.impacto_eur.desc(), AgentSignal.id).yield_per(30))
    resultado = []
    for senal in ordenadas:
        if item := _verificar(db, empresa_id, senal):
            resultado.append(item)
            if len(resultado) == 3:
                break
    return resultado


def analizar_senal(db, empresa_id, id_):
    senal = _consulta(db, empresa_id).filter(AgentSignal.id == id_).one_or_none()
    return _verificar(db, empresa_id, senal) if senal else None
