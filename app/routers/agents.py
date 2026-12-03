import json
import csv
from io import StringIO
import os
import re
import smtplib
from datetime import datetime, timedelta
from email.message import EmailMessage
from statistics import median

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import or_
from sqlalchemy.orm import Session
import logging
from ..database import get_db
from ..safe_diagnostics import registrar_error
from ..models import AgentDecision, AgentDecisionStep, AgentEpisode, AgentSettings, AgentInsights, AgentNotificationLog, AgentNotificationRecipient, AgentSignal, AgentSignalFeedback, AgentSignalLink, Empresa, EmpresaReglaNegocio, Producto, Usuario, UsuarioOnboarding, UsuarioOnboardingEvento
from ..api.deps import get_current_user, get_current_active_admin
from ..api.access import requiere_seccion
from ..schemas import AgentDecisionCreateRequest, AgentDecisionStepUpdateRequest, AgentDecisionUpdateRequest, AgentDiscardRequest, AgentInsightResponse, AgentInvestigationRequest, AgentNotificationRecipientRequest, AgentOfficeAlertActionRequest, AgentSignalFeedbackRequest, BusinessRuleRequest, OnboardingProgressRequest
from ..agents_service import ensure_daily_agent_insight, execute_agents_workflow, get_daily_agent_insight
from ..agent_metrics import build_agent_dossier, build_agent_followups, build_company_data_readiness
from ..agent_studies import ALLOWED_STUDY_AGENTS, ensure_agent_study_snapshot
from ..core.rate_limit import limiter
from ..agent_investigations import run_investigation
from ..agent_correlation import serialize_episode
from ..business_rules import ensure_no_overlap, validate_rule_payload
from ..agent_execution import ExecutionBusy, read_execution, read_execution_history
from ..office_viva_service import DEAD_STOCK_DETECTOR, build_office_viva_data, dead_inventory_rows, office_filter_options, office_viva_drill

router = APIRouter(dependencies=[Depends(requiere_seccion("ai-control"))])
logger = logging.getLogger(__name__)
MAX_AGENT_INSIGHTS_HISTORY = 100
MAX_AGENT_CHAT_MESSAGES = 100
MAX_AGENT_MODEL_MESSAGES = 20
ALLOWED_AGENT_NAMES = {"maria", "maría", "lucia", "lucía", "mattia", "ceo"}
ALLOWED_ONBOARDING_FLOWS = {"control_ia_tour", "control_ia_setup"}

def validate_agent_name(agent_name: str) -> str:
    normalized = agent_name.lower()
    if normalized not in ALLOWED_AGENT_NAMES:
        raise HTTPException(status_code=404, detail="Agente no encontrado")
    return normalized


def _signal_or_404(db: Session, empresa_id: int, signal_id: int) -> AgentSignal:
    signal = db.query(AgentSignal).filter(AgentSignal.id == signal_id, AgentSignal.empresa_id == empresa_id).first()
    if not signal:
        raise HTTPException(status_code=404, detail="Señal no encontrada")
    return signal


def _decision_or_404(db: Session, empresa_id: int, decision_id: int) -> AgentDecision:
    decision = db.query(AgentDecision).filter(AgentDecision.id == decision_id, AgentDecision.empresa_id == empresa_id).first()
    if not decision:
        raise HTTPException(status_code=404, detail="Decisión no encontrada")
    return decision


def _serialize_signal(db: Session, signal: AgentSignal) -> dict:
    links = db.query(AgentSignalLink).filter(
        AgentSignalLink.empresa_id == signal.empresa_id,
        or_(AgentSignalLink.signal_origen_id == signal.id, AgentSignalLink.signal_destino_id == signal.id),
    ).all()
    feedback = db.query(AgentSignalFeedback).filter(
        AgentSignalFeedback.empresa_id == signal.empresa_id,
        AgentSignalFeedback.signal_id == signal.id,
    ).order_by(AgentSignalFeedback.created_at.desc()).all()
    return {
        "id": signal.id, "agente": signal.agente, "detector": signal.detector,
        "entidad_tipo": signal.entidad_tipo, "entidad_id": signal.entidad_id,
        "periodo_inicio": str(signal.periodo_inicio), "periodo_fin": str(signal.periodo_fin),
        "severidad": signal.severidad, "impacto_eur": signal.impacto_eur,
        "impacto_tipo": signal.impacto_tipo, "impacto_ponderado_eur": signal.impacto_ponderado_eur,
        "naturaleza": signal.naturaleza,
        "confianza": signal.confianza, "valor_actual": signal.valor_actual,
        "valor_esperado": signal.valor_esperado, "desviacion": signal.desviacion,
        "evidencia": signal.evidencia, "estado": signal.estado, "episodio_id": signal.episodio_id,
        "primera_deteccion": signal.primera_deteccion, "ultima_deteccion": signal.ultima_deteccion,
        "descartada_por": signal.descartada_por, "descartada_motivo": signal.descartada_motivo,
        "descartada_en": signal.descartada_en, "office_status": signal.office_status, "office_owner": signal.office_owner,
        "enlaces": [{"id": link.id, "origen_id": link.signal_origen_id, "destino_id": link.signal_destino_id, "tipo_relacion": link.tipo_relacion, "regla": link.regla, "solape_dias": link.solape_dias, "detalle": link.detalle} for link in links],
        "feedback": [{"id": row.id, "usuario_id": row.usuario_id, "veredicto": row.veredicto, "motivo": row.motivo, "created_at": row.created_at} for row in feedback],
    }


def _serialize_business_rule(rule: EmpresaReglaNegocio) -> dict:
    return {
        "id": rule.id, "clave": rule.clave, "ambito_tipo": rule.ambito_tipo, "ambito_id": rule.ambito_id,
        "valor_num": rule.valor_num, "valor_texto": rule.valor_texto, "valor_json": rule.valor_json,
        "vigente_desde": str(rule.vigente_desde), "vigente_hasta": str(rule.vigente_hasta) if rule.vigente_hasta else None,
        "actualizado_por": rule.actualizado_por, "updated_at": rule.updated_at,
    }


def _onboarding_or_404(flow: str) -> str:
    if flow not in ALLOWED_ONBOARDING_FLOWS:
        raise HTTPException(status_code=404, detail="Flujo de puesta en marcha no encontrado")
    return flow


def _serialize_onboarding(row: UsuarioOnboarding | None, flow: str) -> dict:
    return {
        "flujo": flow,
        "estado": row.estado if row else "pendiente",
        "paso_ultimo": row.paso_ultimo if row else 0,
        "updated_at": row.updated_at if row else None,
    }


def _active_business_rules(db: Session, empresa_id: int) -> list[EmpresaReglaNegocio]:
    today = datetime.utcnow().date()
    return db.query(EmpresaReglaNegocio).filter(
        EmpresaReglaNegocio.empresa_id == empresa_id,
        EmpresaReglaNegocio.vigente_desde <= today,
        (EmpresaReglaNegocio.vigente_hasta.is_(None) | (EmpresaReglaNegocio.vigente_hasta >= today)),
    ).all()


def _is_true_business_rule(rule: EmpresaReglaNegocio) -> bool:
    return str(rule.valor_texto or "").strip().lower() in {"true", "1", "si", "sí", "yes"}


@router.get("/agents/setup-checklist")
def get_setup_checklist(current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    rules = _active_business_rules(db, current_user.empresa_id)
    by_key = lambda key: [rule for rule in rules if rule.clave == key]
    empresa = db.query(Empresa).filter(Empresa.id == current_user.empresa_id).first()
    first_episode = db.query(AgentEpisode.id).filter(
        AgentEpisode.empresa_id == current_user.empresa_id,
        AgentEpisode.estado == "abierto",
    ).order_by(AgentEpisode.impacto_ponderado_eur.desc()).first()
    items = [
        {"id": "lead_time", "bloqueante": True, "completado": any(rule.ambito_tipo in {"familia", "sku"} for rule in by_key("lead_time_dias")), "destino": "/ai-control/reglas", "texto": "Configura los plazos de reposición por familia o producto. Sin esto se usa un mínimo genérico de 7 días y las alertas de cobertura serán engañosas."},
        {"id": "margin_target", "bloqueante": True, "completado": any(rule.ambito_tipo == "familia" for rule in by_key("margen_objetivo_pct")), "destino": "/ai-control/reglas", "texto": "Configura los márgenes objetivo por familia. Sin esto no se detecta cuándo un margen está por debajo de lo que debería."},
        {"id": "discontinued", "bloqueante": True, "completado": any(rule.ambito_tipo == "sku" and _is_true_business_rule(rule) for rule in by_key("sku_discontinuado")), "destino": "/ai-control/reglas", "texto": "Marca los productos discontinuados, para que dejen de generar alertas de rotura de algo que ya no vas a reponer."},
        {"id": "strategic_customers", "bloqueante": False, "completado": any(_is_true_business_rule(rule) for rule in by_key("cliente_estrategico")), "destino": "/ai-control/reglas", "texto": "Marca tus clientes estratégicos, cuyas incidencias suben un nivel de prioridad."},
        {"id": "seasonality", "bloqueante": False, "completado": bool(by_key("familia_estacional")), "destino": "/ai-control/reglas", "texto": "Indica qué familias son estacionales y en qué meses."},
        {"id": "business_context", "bloqueante": False, "completado": bool((empresa.contexto_negocio if empresa else "") or ""), "destino": "/ai-control/analistas", "texto": "Escribe el contexto de negocio: a qué se dedica la empresa, qué es normal y qué no."},
        {"id": "first_discard", "bloqueante": False, "completado": db.query(AgentSignalFeedback.id).filter(AgentSignalFeedback.empresa_id == current_user.empresa_id, AgentSignalFeedback.usuario_id == current_user.id, AgentSignalFeedback.veredicto.in_(("no_accionable", "falso_positivo"))).first() is not None, "destino": f"/ai-control/episodio/{first_episode[0]}" if first_episode else "/ai-control", "texto": "Descarta tu primera señal con un motivo, para ver cómo el sistema aprende de ello."},
        {"id": "first_decision", "bloqueante": False, "completado": db.query(AgentDecision.id).filter(AgentDecision.empresa_id == current_user.empresa_id, AgentDecision.creada_por == current_user.id).first() is not None, "destino": f"/ai-control/episodio/{first_episode[0]}" if first_episode else "/ai-control", "texto": "Crea tu primera decisión a partir de un episodio."},
        {"id": "weekly_summary", "bloqueante": False, "completado": False, "disponible": False, "destino": "/ai-control/guia#rutina", "texto": "Activa el resumen semanal y elige destinatarios y día de envío."},
    ]
    return {"items": items, "bloqueantes_completados": all(item["completado"] for item in items if item["bloqueante"])}


@router.get("/agents/onboarding/{flow}")
def get_onboarding(flow: str, current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    normalized = _onboarding_or_404(flow)
    row = db.query(UsuarioOnboarding).filter(
        UsuarioOnboarding.usuario_id == current_user.id,
        UsuarioOnboarding.empresa_id == current_user.empresa_id,
        UsuarioOnboarding.flujo == normalized,
    ).first()
    return _serialize_onboarding(row, normalized)


@router.put("/agents/onboarding/{flow}")
def update_onboarding(flow: str, payload: OnboardingProgressRequest, current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    normalized = _onboarding_or_404(flow)
    row = db.query(UsuarioOnboarding).filter(
        UsuarioOnboarding.usuario_id == current_user.id,
        UsuarioOnboarding.empresa_id == current_user.empresa_id,
        UsuarioOnboarding.flujo == normalized,
    ).first()
    if row is None:
        row = UsuarioOnboarding(usuario_id=current_user.id, empresa_id=current_user.empresa_id, flujo=normalized)
        db.add(row)
        db.flush()
    row.estado = payload.estado
    row.paso_ultimo = payload.paso_ultimo
    db.add(UsuarioOnboardingEvento(onboarding_id=row.id, evento=payload.evento, paso=payload.paso_ultimo or None, detalle=payload.detalle))
    db.commit()
    db.refresh(row)
    return _serialize_onboarding(row, normalized)


@router.get("/agents/business-rules")
def list_business_rules(current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    rules = db.query(EmpresaReglaNegocio).filter(EmpresaReglaNegocio.empresa_id == current_user.empresa_id).order_by(
        EmpresaReglaNegocio.clave, EmpresaReglaNegocio.ambito_tipo, EmpresaReglaNegocio.vigente_desde.desc(),
    ).all()
    return {"items": [_serialize_business_rule(rule) for rule in rules]}


@router.post("/agents/business-rules")
def create_business_rule(payload: BusinessRuleRequest, current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        validate_rule_payload(payload.clave, payload.ambito_tipo, payload.ambito_id, payload.valor_num, payload.valor_texto, payload.valor_json)
        if payload.vigente_hasta and payload.vigente_hasta < payload.vigente_desde:
            raise ValueError("La vigencia final no puede ser anterior a la inicial")
        rule = EmpresaReglaNegocio(empresa_id=current_user.empresa_id, actualizado_por=current_user.id, **payload.model_dump())
        ensure_no_overlap(db, rule)
        db.add(rule)
        db.commit()
        db.refresh(rule)
        return _serialize_business_rule(rule)
    except ValueError as error:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(error))


@router.patch("/agents/business-rules/{rule_id}")
def update_business_rule(rule_id: int, payload: BusinessRuleRequest, current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    rule = db.query(EmpresaReglaNegocio).filter(
        EmpresaReglaNegocio.id == rule_id,
        EmpresaReglaNegocio.empresa_id == current_user.empresa_id,
    ).first()
    if not rule:
        raise HTTPException(status_code=404, detail="Regla de negocio no encontrada")
    try:
        validate_rule_payload(payload.clave, payload.ambito_tipo, payload.ambito_id, payload.valor_num, payload.valor_texto, payload.valor_json)
        if payload.vigente_hasta and payload.vigente_hasta < payload.vigente_desde:
            raise ValueError("La vigencia final no puede ser anterior a la inicial")
        for field, value in payload.model_dump().items():
            setattr(rule, field, value)
        rule.actualizado_por = current_user.id
        ensure_no_overlap(db, rule, exclude_id=rule.id)
        db.commit()
        db.refresh(rule)
        return _serialize_business_rule(rule)
    except ValueError as error:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(error))


@router.delete("/agents/business-rules/{rule_id}")
def delete_business_rule(rule_id: int, current_user: Usuario = Depends(get_current_active_admin), db: Session = Depends(get_db)):
    rule = db.query(EmpresaReglaNegocio).filter(EmpresaReglaNegocio.id == rule_id, EmpresaReglaNegocio.empresa_id == current_user.empresa_id).first()
    if not rule:
        raise HTTPException(status_code=404, detail="Regla de negocio no encontrada")
    db.delete(rule)
    db.commit()
    return {"deleted": rule_id}


def _serialize_decision(decision: AgentDecision) -> dict:
    return {
        "id": decision.id, "episodio_id": decision.episodio_id, "signal_id": decision.signal_id,
        "titulo": decision.titulo, "descripcion": decision.descripcion, "responsable": decision.responsable,
        "metrica_objetivo": decision.metrica_objetivo, "valor_objetivo": decision.valor_objetivo,
        "horizonte_fecha": str(decision.horizonte_fecha), "origen": decision.origen,
        "estado": decision.estado, "resultado_texto": decision.resultado_texto,
        "creada_por": decision.creada_por, "created_at": decision.created_at,
        "updated_at": decision.updated_at, "cerrada_en": decision.cerrada_en,
    }


def _episode_diff_since_previous_execution(db: Session, empresa_id: int) -> dict:
    history = db.query(AgentInsights).filter(AgentInsights.empresa_id == empresa_id).order_by(AgentInsights.fecha.desc()).limit(2).all()
    if len(history) < 2:
        return {"nuevos": 0, "empeoran": 0, "resueltos": 0, "disponible": False}
    def episodes(row: AgentInsights) -> dict[int, float]:
        try:
            items = json.loads(row.fase1_raw_json or "[]")
        except json.JSONDecodeError:
            return {}
        result: dict[int, float] = {}
        for item in items:
            episode_id = item.get("episodio_id")
            if not episode_id:
                continue
            value = item.get("episodio_impacto_ponderado_eur")
            if value is not None:
                result[int(episode_id)] = float(value)
            else:
                # Históricos anteriores a episodios: conserva una aproximación sin duplicar facetas.
                result[int(episode_id)] = max(result.get(int(episode_id), 0), float(item.get("impacto_ponderado_eur") or 0))
        return result
    current, previous = episodes(history[0]), episodes(history[1])
    return {
        "nuevos": len(set(current) - set(previous)),
        "empeoran": sum(current[key] > previous[key] for key in set(current) & set(previous)),
        "resueltos": len(set(previous) - set(current)),
        "disponible": True,
    }

@router.post("/agents/run")
@limiter.limit("2/minute")
def run_agents(request: Request, current_user: Usuario = Depends(get_current_active_admin), db: Session = Depends(get_db)):
    try:
        settings = db.query(AgentSettings).filter(AgentSettings.empresa_id == current_user.empresa_id).first()
        if not settings:
            settings = AgentSettings(empresa_id=current_user.empresa_id, fase1_active=False, fase2_active=False)
            db.add(settings)
            db.commit()
            db.refresh(settings)
            
        insight = execute_agents_workflow(db, current_user.empresa_id, settings.fase1_active, settings.fase2_active)
        return insight
    except ExecutionBusy as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        db.rollback()
        registrar_error(logger, "agentes.ejecucion", e)
        raise HTTPException(status_code=500, detail="Error interno ejecutando agentes.")

@router.get("/agents/execution")
def get_execution(current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    return read_execution(db, current_user.empresa_id)


@router.get("/agents/executions/history")
def get_execution_history(
    limit: int = Query(default=20, ge=1, le=100),
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return read_execution_history(db, current_user.empresa_id, limit)


@router.get("/agents/insights", response_model=AgentInsightResponse)
def get_latest_insight(current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    insight = db.query(AgentInsights).filter(AgentInsights.empresa_id == current_user.empresa_id).order_by(AgentInsights.fecha.desc()).first()
    if not insight:
        raise HTTPException(status_code=404, detail="No hay insights generados aún.")
    return insight

@router.get("/agents/readiness")
def get_agents_readiness(current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    return build_company_data_readiness(db, current_user.empresa_id)


@router.get("/agents/office-viva")
@limiter.limit("30/minute")
def get_office_viva(
    request: Request, pm: str | None = Query(default=None, max_length=120),
    seccion: str | None = Query(default=None, max_length=120), marca: str | None = Query(default=None, max_length=120),
    articulo: str | None = Query(default=None, max_length=120),
    current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db),
):
    return build_office_viva_data(
        db, current_user.empresa_id, pm=pm, seccion=seccion, marca=marca, articulo=articulo,
    )


@router.get("/agents/office-viva/filter-options")
@limiter.limit("30/minute")
def get_office_viva_filter_options(
    request: Request, article_query: str | None = Query(default=None, max_length=120),
    current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db),
):
    return office_filter_options(db, current_user.empresa_id, article_query)


@router.get("/agents/office-viva/drill")
@limiter.limit("30/minute")
def get_office_viva_drill(
    request: Request, chart: str = Query(..., min_length=1, max_length=32), key: str = Query(..., min_length=1, max_length=255),
    pm: str | None = Query(default=None, max_length=120), seccion: str | None = Query(default=None, max_length=120),
    marca: str | None = Query(default=None, max_length=120), articulo: str | None = Query(default=None, max_length=120),
    current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db),
):
    try:
        return office_viva_drill(
            db, current_user.empresa_id, chart=chart, key=key,
            pm=pm, seccion=seccion, marca=marca, articulo=articulo,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/agents/office-viva/inventory-export")
def export_office_viva_dead_inventory(current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    output = StringIO()
    fields = ["sku", "articulo", "familia", "product_manager", "unidades", "inventario_eur", "ultima_venta", "dias_sin_venta"]
    writer = csv.DictWriter(output, fieldnames=fields)
    from ..export_safety import spreadsheet_records
    writer.writeheader(); writer.writerows(spreadsheet_records(dead_inventory_rows(db, current_user.empresa_id)))
    return Response(output.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": "attachment; filename=aging_muerto_mas_180_dias.csv"})


@router.patch("/agents/office-viva/dead-stock")
@limiter.limit("20/minute")
def update_office_viva_dead_stock_group(
    request: Request, payload: AgentOfficeAlertActionRequest,
    product_manager: str = Query(..., min_length=1, max_length=120),
    current_user: Usuario = Depends(get_current_active_admin), db: Session = Depends(get_db),
):
    """Aplica una acción administrativa al grupo de stock muerto de un PM."""
    normalized_pm = product_manager.strip()
    sku_rows = db.query(Producto.sku).filter(
        Producto.empresa_id == current_user.empresa_id,
        Producto.product_manager == normalized_pm,
    ).all()
    skus = [row[0] for row in sku_rows]
    signals = db.query(AgentSignal).filter(
        AgentSignal.empresa_id == current_user.empresa_id,
        AgentSignal.agente == "maria", AgentSignal.detector == DEAD_STOCK_DETECTOR,
        AgentSignal.entidad_tipo == "sku", AgentSignal.entidad_id.in_(skus),
    ).all() if skus else []
    if not signals:
        raise HTTPException(status_code=404, detail="No hay alertas de stock muerto para este PM.")
    for signal in signals:
        if payload.status is not None:
            signal.office_status = payload.status
        if payload.owner is not None:
            signal.office_owner = payload.owner.strip() or None
        if payload.feedback is not None:
            verdict = "util" if payload.feedback == "util" else "no_accionable"
            db.add(AgentSignalFeedback(empresa_id=current_user.empresa_id, usuario_id=current_user.id, signal_id=signal.id, veredicto=verdict, motivo=None if verdict == "util" else "Marcada como no útil desde Oficina Viva."))
    db.commit()
    return {"updated": len(signals)}


@router.get("/agents/signals")
@limiter.limit("30/minute")
def list_signals(
    request: Request,
    agente: str | None = None,
    estado: str | None = None,
    impacto_tipo: str | None = None,
    severidad_minima: int | None = Query(default=None, ge=1, le=5),
    con_episodio: bool | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(AgentSignal).filter(AgentSignal.empresa_id == current_user.empresa_id)
    if agente:
        query = query.filter(AgentSignal.agente == validate_agent_name(agente).replace("í", "i"))
    if estado:
        query = query.filter(AgentSignal.estado == estado)
    if impacto_tipo:
        if impacto_tipo not in {"realizado", "en_riesgo", "capital"}:
            raise HTTPException(status_code=422, detail="Tipo de impacto no válido")
        query = query.filter(AgentSignal.impacto_tipo == impacto_tipo)
    if severidad_minima is not None:
        query = query.filter(AgentSignal.severidad >= severidad_minima)
    if con_episodio is True:
        query = query.filter(AgentSignal.episodio_id.isnot(None))
    elif con_episodio is False:
        query = query.filter(AgentSignal.episodio_id.is_(None))
    total = query.count()
    rows = query.order_by(AgentSignal.impacto_ponderado_eur.desc(), AgentSignal.severidad.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return {"page": page, "page_size": page_size, "total": total, "items": [_serialize_signal(db, row) for row in rows]}


@router.get("/agents/signals/{signal_id}")
def get_signal(signal_id: int, current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    signal = _signal_or_404(db, current_user.empresa_id, signal_id)
    payload = _serialize_signal(db, signal)
    if signal.episodio_id:
        episode = db.query(AgentEpisode).filter(AgentEpisode.id == signal.episodio_id, AgentEpisode.empresa_id == current_user.empresa_id).first()
        if episode:
            payload["episodio"] = serialize_episode(db, episode)
    return payload


@router.post("/agents/signals/{signal_id}/feedback")
@limiter.limit("20/minute")
def create_signal_feedback(request: Request, signal_id: int, payload: AgentSignalFeedbackRequest, current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    if payload.veredicto != "util" and not (payload.motivo or "").strip():
        raise HTTPException(status_code=422, detail="El motivo es obligatorio para este veredicto")
    signal = _signal_or_404(db, current_user.empresa_id, signal_id)
    feedback = AgentSignalFeedback(
        empresa_id=current_user.empresa_id,
        usuario_id=current_user.id,
        signal_id=signal.id,
        veredicto=payload.veredicto,
        motivo=(payload.motivo or "").strip() or None,
    )
    db.add(feedback)
    db.commit()
    db.refresh(feedback)
    return {"id": feedback.id, "veredicto": feedback.veredicto, "motivo": feedback.motivo, "created_at": feedback.created_at}


@router.post("/agents/signals/{signal_id}/discard")
@limiter.limit("20/minute")
def discard_signal(request: Request, signal_id: int, payload: AgentDiscardRequest, current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    motivo = payload.motivo.strip()
    if not motivo:
        raise HTTPException(status_code=422, detail="El motivo es obligatorio para descartar una señal")
    signal = _signal_or_404(db, current_user.empresa_id, signal_id)
    signal.estado = "descartada"
    signal.descartada_por = current_user.id
    signal.descartada_motivo = motivo
    signal.descartada_en = datetime.utcnow()
    db.add(AgentSignalFeedback(
        empresa_id=current_user.empresa_id,
        usuario_id=current_user.id,
        signal_id=signal.id,
        veredicto=payload.veredicto,
        motivo=motivo,
    ))
    db.commit()
    return _serialize_signal(db, signal)


@router.get("/agents/episodes")
@limiter.limit("30/minute")
def list_episodes(
    request: Request,
    estado: str = "abierto",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(AgentEpisode).filter(AgentEpisode.empresa_id == current_user.empresa_id)
    if estado:
        query = query.filter(AgentEpisode.estado == estado)
    total = query.count()
    rows = query.order_by(AgentEpisode.impacto_ponderado_eur.desc(), AgentEpisode.severidad_max.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return {"page": page, "page_size": page_size, "total": total, "items": [serialize_episode(db, row) for row in rows], "diff_diario": _episode_diff_since_previous_execution(db, current_user.empresa_id)}


@router.get("/agents/episodes/{episode_id}")
def get_episode(episode_id: int, current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    episode = db.query(AgentEpisode).filter(AgentEpisode.id == episode_id, AgentEpisode.empresa_id == current_user.empresa_id).first()
    if not episode:
        raise HTTPException(status_code=404, detail="Episodio no encontrado")
    payload = serialize_episode(db, episode)
    decisions = db.query(AgentDecision).filter(AgentDecision.empresa_id == current_user.empresa_id, AgentDecision.episodio_id == episode.id).order_by(AgentDecision.created_at.desc()).all()
    payload["decisiones"] = [_serialize_decision(decision) for decision in decisions]
    return payload


@router.get("/agents/decisions")
@limiter.limit("30/minute")
def list_decisions(
    request: Request,
    estado: str | None = None,
    responsable: str | None = None,
    horizonte_hasta: datetime | None = None,
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(AgentDecision).filter(AgentDecision.empresa_id == current_user.empresa_id)
    if estado:
        query = query.filter(AgentDecision.estado == estado)
    if responsable:
        query = query.filter(AgentDecision.responsable.ilike(f"%{responsable.strip()}%"))
    if horizonte_hasta:
        query = query.filter(AgentDecision.horizonte_fecha <= horizonte_hasta.date())
    rows = query.order_by(AgentDecision.horizonte_fecha.asc(), AgentDecision.updated_at.desc()).all()
    return {"items": [_serialize_decision(decision) for decision in rows]}


@router.post("/agents/decisions")
@limiter.limit("10/minute")
def create_decision(request: Request, payload: AgentDecisionCreateRequest, current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    if payload.episodio_id is None and payload.signal_id is None:
        raise HTTPException(status_code=422, detail="Una decisión debe estar vinculada a una señal o episodio")
    if payload.episodio_id is not None and not db.query(AgentEpisode.id).filter(AgentEpisode.id == payload.episodio_id, AgentEpisode.empresa_id == current_user.empresa_id).first():
        raise HTTPException(status_code=404, detail="Episodio no encontrado")
    if payload.signal_id is not None:
        _signal_or_404(db, current_user.empresa_id, payload.signal_id)
    decision = AgentDecision(
        empresa_id=current_user.empresa_id, episodio_id=payload.episodio_id, signal_id=payload.signal_id,
        titulo=payload.titulo.strip(), descripcion=payload.descripcion.strip(), responsable=payload.responsable.strip() or "Sin asignar",
        metrica_objetivo=payload.metrica_objetivo.strip() or "Sin métrica definida", valor_objetivo=payload.valor_objetivo,
        horizonte_fecha=payload.horizonte_fecha, origen="usuario", estado="propuesta", creada_por=current_user.id,
    )
    db.add(decision)
    db.commit()
    db.refresh(decision)
    return _serialize_decision(decision)


@router.patch("/agents/decisions/{decision_id}")
@limiter.limit("20/minute")
def update_decision(request: Request, decision_id: int, payload: AgentDecisionUpdateRequest, current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    decision = _decision_or_404(db, current_user.empresa_id, decision_id)
    for field in ("estado", "responsable", "metrica_objetivo", "valor_objetivo", "horizonte_fecha", "resultado_texto"):
        value = getattr(payload, field)
        if value is not None:
            setattr(decision, field, value.strip() if isinstance(value, str) else value)
    if decision.estado in {"completada", "descartada"}:
        decision.cerrada_en = datetime.utcnow()
    db.commit()
    db.refresh(decision)
    return _serialize_decision(decision)


@router.get("/agents/decisions/{decision_id}/steps")
def list_decision_steps(decision_id: int, current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    _decision_or_404(db, current_user.empresa_id, decision_id)
    rows = db.query(AgentDecisionStep).filter(AgentDecisionStep.empresa_id == current_user.empresa_id, AgentDecisionStep.decision_id == decision_id).order_by(AgentDecisionStep.orden).all()
    return {"items": [{"id": row.id, "label": row.etiqueta, "done": row.completado} for row in rows]}


@router.patch("/agents/decisions/{decision_id}/steps/{step_id}")
def update_decision_step(decision_id: int, step_id: int, payload: AgentDecisionStepUpdateRequest, current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    decision = _decision_or_404(db, current_user.empresa_id, decision_id)
    step = db.query(AgentDecisionStep).filter(AgentDecisionStep.id == step_id, AgentDecisionStep.empresa_id == current_user.empresa_id, AgentDecisionStep.decision_id == decision.id).first()
    if not step:
        raise HTTPException(status_code=404, detail="Paso no encontrado")
    step.completado = payload.completado
    if payload.completado and db.query(AgentDecisionStep).filter(AgentDecisionStep.empresa_id == current_user.empresa_id, AgentDecisionStep.decision_id == decision.id, AgentDecisionStep.completado.is_(False), AgentDecisionStep.id != step.id).count() == 0:
        decision.estado, decision.cerrada_en = "completada", datetime.utcnow()
    elif not payload.completado and decision.estado == "completada":
        decision.estado, decision.cerrada_en = "en_curso", None
    db.commit()
    return {"id": step.id, "label": step.etiqueta, "done": step.completado, "decision_status": decision.estado}


@router.patch("/agents/signals/{signal_id}/office")
def update_signal_from_office(signal_id: int, payload: AgentOfficeAlertActionRequest, current_user: Usuario = Depends(get_current_active_admin), db: Session = Depends(get_db)):
    signal = _signal_or_404(db, current_user.empresa_id, signal_id)
    if payload.status is not None:
        signal.office_status = payload.status
    if payload.owner is not None:
        signal.office_owner = payload.owner.strip() or None
    if payload.feedback is not None:
        verdict = "util" if payload.feedback == "util" else "no_accionable"
        db.add(AgentSignalFeedback(empresa_id=current_user.empresa_id, usuario_id=current_user.id, signal_id=signal.id, veredicto=verdict, motivo=None if verdict == "util" else "Marcada como no útil desde Oficina Viva."))
    db.commit()
    return _serialize_signal(db, signal)


def _recipient_payload(row: AgentNotificationRecipient) -> dict:
    return {"id": row.id, "product_manager": row.product_manager, "nombre": row.nombre, "email": row.email, "activo": row.activo}


@router.get("/agents/notification-recipients")
def list_notification_recipients(current_user: Usuario = Depends(get_current_active_admin), db: Session = Depends(get_db)):
    rows = db.query(AgentNotificationRecipient).filter(AgentNotificationRecipient.empresa_id == current_user.empresa_id).order_by(AgentNotificationRecipient.product_manager, AgentNotificationRecipient.nombre).all()
    return {"items": [_recipient_payload(row) for row in rows]}


@router.get("/agents/notification-recipients/product-managers")
def list_notification_product_managers(current_user: Usuario = Depends(get_current_active_admin), db: Session = Depends(get_db)):
    rows = db.query(Producto.product_manager).filter(Producto.empresa_id == current_user.empresa_id, Producto.product_manager.isnot(None), Producto.product_manager != "").distinct().order_by(Producto.product_manager).all()
    return {"items": [row[0] for row in rows]}


@router.post("/agents/notification-recipients")
def create_notification_recipient(payload: AgentNotificationRecipientRequest, current_user: Usuario = Depends(get_current_active_admin), db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(status_code=422, detail="Correo electrónico no válido")
    pm = (payload.product_manager or "").strip() or None
    row = AgentNotificationRecipient(empresa_id=current_user.empresa_id, product_manager=pm, nombre=payload.nombre.strip(), email=email, activo=payload.activo)
    db.add(row)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(status_code=409, detail="Ese destinatario ya está configurado para esta cartera")
    db.refresh(row)
    return _recipient_payload(row)


@router.delete("/agents/notification-recipients/{recipient_id}")
def delete_notification_recipient(recipient_id: int, current_user: Usuario = Depends(get_current_active_admin), db: Session = Depends(get_db)):
    row = db.query(AgentNotificationRecipient).filter(AgentNotificationRecipient.id == recipient_id, AgentNotificationRecipient.empresa_id == current_user.empresa_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Destinatario no encontrado")
    db.delete(row); db.commit()
    return {"deleted": recipient_id}


@router.post("/agents/notifications/product-manager/{product_manager}")
def notify_product_manager(product_manager: str, current_user: Usuario = Depends(get_current_active_admin), db: Session = Depends(get_db)):
    pm = product_manager.strip()
    if not pm:
        raise HTTPException(status_code=422, detail="Cartera de PM no válida")
    rows = db.query(AgentNotificationRecipient).filter(AgentNotificationRecipient.empresa_id == current_user.empresa_id, AgentNotificationRecipient.activo.is_(True), (AgentNotificationRecipient.product_manager == pm) | (AgentNotificationRecipient.product_manager.is_(None))).all()
    recipients = sorted({row.email for row in rows})
    if not recipients:
        raise HTTPException(status_code=422, detail="No hay destinatarios configurados para esta cartera")
    host = os.getenv("SMTP_HOST", "").strip()
    sender = os.getenv("SMTP_FROM", "").strip()
    if not host or not sender:
        raise HTTPException(status_code=503, detail="El correo no está configurado. Define SMTP_HOST y SMTP_FROM antes de enviar avisos.")
    message = EmailMessage()
    message["Subject"] = f"Five Minutes · revisión solicitada · {pm}"
    message["From"], message["To"] = sender, ", ".join(recipients)
    message.set_content(f"Se ha solicitado una revisión de la cartera de Product Manager «{pm}» desde Oficina Viva. Accede a Five Minutes para revisar los datos y las acciones abiertas.")
    try:
        with smtplib.SMTP(host, int(os.getenv("SMTP_PORT", "587")), timeout=15) as smtp:
            if os.getenv("SMTP_STARTTLS", "true").lower() in {"1", "true", "yes"}: smtp.starttls()
            user, password = os.getenv("SMTP_USER", ""), os.getenv("SMTP_PASSWORD", "")
            if user: smtp.login(user, password)
            smtp.send_message(message)
    except Exception as error:
        registrar_error(logger, "agentes.aviso_pm", error)
        raise HTTPException(status_code=502, detail="No se pudo enviar el aviso por correo") from error
    db.add(AgentNotificationLog(empresa_id=current_user.empresa_id, product_manager=pm, destinatarios=json.dumps(recipients), enviada_por=current_user.id))
    db.commit()
    return {"product_manager": pm, "sent_at": datetime.utcnow(), "recipients": len(recipients)}


@router.get("/agents/quality")
@limiter.limit("10/minute")
def get_quality(request: Request, dias: int = Query(default=90, ge=7, le=365), current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    since = datetime.utcnow() - timedelta(days=dias)
    signals = db.query(AgentSignal).filter(AgentSignal.empresa_id == current_user.empresa_id, AgentSignal.primera_deteccion >= since).all()
    feedback_rows = db.query(AgentSignalFeedback).filter(AgentSignalFeedback.empresa_id == current_user.empresa_id, AgentSignalFeedback.created_at >= since).all()
    feedback_by_signal: dict[int, list[AgentSignalFeedback]] = {}
    for feedback in feedback_rows:
        feedback_by_signal.setdefault(feedback.signal_id, []).append(feedback)
    decisions = db.query(AgentDecision).filter(AgentDecision.empresa_id == current_user.empresa_id, AgentDecision.created_at >= since).all()
    output = []
    for detector in sorted({signal.detector for signal in signals}):
        scoped = [signal for signal in signals if signal.detector == detector]
        scoped_feedback = [feedback for signal in scoped for feedback in feedback_by_signal.get(signal.id, [])]
        first_feedback_days = [
            (min(row.created_at for row in feedback_by_signal[signal.id]) - signal.primera_deteccion).total_seconds() / 86400
            for signal in scoped if feedback_by_signal.get(signal.id)
        ]
        covered = sum(signal.impacto_eur or 0 for signal in scoped if any(
            decision.signal_id == signal.id or decision.episodio_id == signal.episodio_id for decision in decisions
        ))
        by_type = {impact_type: sum((signal.impacto_eur or 0) for signal in scoped if signal.impacto_tipo == impact_type) for impact_type in ("realizado", "en_riesgo", "capital")}
        total_feedback = len(scoped_feedback)
        output.append({
            "detector": detector, "senales_emitidas": len(scoped),
            "activas": sum(signal.estado in {"nueva", "persistente"} for signal in scoped),
            "resueltas": sum(signal.estado == "resuelta" for signal in scoped),
            "descartadas": sum(signal.estado == "descartada" for signal in scoped),
            "feedback_registros": total_feedback,
            "conclusivo": total_feedback >= 5,
            "tasa_falso_positivo": (sum(row.veredicto == "falso_positivo" for row in scoped_feedback) / total_feedback) if total_feedback else None,
            "tasa_feedback": (len({row.signal_id for row in scoped_feedback}) / len(scoped)) if scoped else None,
            "dias_medianos_primer_feedback": median(first_feedback_days) if first_feedback_days else None,
            "euros_senalados": by_type, "euros_cubiertos_decision": covered,
        })
    return {"desde": since.date().isoformat(), "hasta": datetime.utcnow().date().isoformat(), "dias": dias, "por_detector": output}

@router.get("/agents/daily", response_model=AgentInsightResponse)
def get_daily_report(current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    insight = get_daily_agent_insight(db, current_user.empresa_id)
    if not insight:
        raise HTTPException(status_code=404, detail="El informe diario todavía no está preparado")
    return insight

@router.post("/agents/daily/ensure", response_model=AgentInsightResponse)
@limiter.limit("2/minute")
def ensure_daily_report(request: Request, current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        return ensure_daily_agent_insight(db, current_user.empresa_id)
    except ExecutionBusy as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as error:
        registrar_error(logger, "agentes.informe_diario", error)
        raise HTTPException(status_code=500, detail="No se pudo preparar el informe diario")

@router.get("/agents/{agent_name}/studies")
@limiter.limit("10/minute")
def get_agent_studies(request: Request, agent_name: str, current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    normalized = validate_agent_name(agent_name).replace("í", "i")
    if normalized not in ALLOWED_STUDY_AGENTS:
        raise HTTPException(status_code=404, detail="Centro de estudios no disponible")
    try:
        return ensure_agent_study_snapshot(db, current_user.empresa_id, normalized)
    except Exception as error:
        registrar_error(logger, "agentes.estudios", error)
        raise HTTPException(status_code=500, detail="No se pudieron preparar los estudios analíticos")

@router.post("/agents/{agent_name}/investigations")
@limiter.limit("3/minute")
def investigate_agent(request: Request, agent_name: str, payload: AgentInvestigationRequest, current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    normalized = validate_agent_name(agent_name).replace("í", "i")
    if normalized not in ALLOWED_STUDY_AGENTS:
        raise HTTPException(status_code=422, detail="Las investigaciones están disponibles para María, Lucía y Mattia.")
    try:
        result = run_investigation(db, current_user.empresa_id, normalized, payload.question)
        if result["mode"] == "blocked":
            raise HTTPException(status_code=422, detail="La redacción no superó la verificación contra la evidencia.")
        return result
    except HTTPException:
        raise
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error))
    except Exception as error:
        registrar_error(logger, "agentes.investigacion", error)
        raise HTTPException(status_code=500, detail="No se pudo completar la investigación")

from typing import List
@router.get("/agents/insights/history", response_model=List[AgentInsightResponse])
def get_all_insights(current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    insights = db.query(AgentInsights).filter(
        AgentInsights.empresa_id == current_user.empresa_id
    ).order_by(AgentInsights.fecha.desc()).limit(MAX_AGENT_INSIGHTS_HISTORY).all()
    return insights

from ..models import AgentChat, AgentMessage
from ..schemas import AgentChatRequest
from ..agents_service import process_agent_chat

@router.get("/agents/{agent_name}/chat")
def get_agent_chat(agent_name: str, current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    agent_name = validate_agent_name(agent_name)
    chat = db.query(AgentChat).filter(
        AgentChat.usuario_id == current_user.id,
        AgentChat.agent_name == agent_name
    ).first()
    if not chat:
        return []
    
    mensajes = db.query(AgentMessage).filter(
        AgentMessage.chat_id == chat.id
    ).order_by(AgentMessage.creado_en.desc()).limit(MAX_AGENT_CHAT_MESSAGES).all()
    mensajes.reverse()
    return [{"role": m.rol, "content": m.contenido} for m in mensajes]

@router.post("/agents/{agent_name}/chat")
@limiter.limit("5/minute")
def chat_with_agent(request: Request, agent_name: str, payload: AgentChatRequest, current_user: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    agent_name = validate_agent_name(agent_name)
    chat = db.query(AgentChat).filter(
        AgentChat.usuario_id == current_user.id,
        AgentChat.agent_name == agent_name
    ).first()
    
    if not chat:
        chat = AgentChat(usuario_id=current_user.id, agent_name=agent_name)
        db.add(chat)
        db.commit()
        db.refresh(chat)

    nuevo_mensaje = payload.history[-1]
    if nuevo_mensaje.role != "user":
        raise HTTPException(status_code=422, detail="El último mensaje debe ser del usuario")
    
    user_msg = AgentMessage(chat_id=chat.id, rol=nuevo_mensaje.role, contenido=nuevo_mensaje.content)
    db.add(user_msg)
    db.commit()

    mensajes_previos = db.query(AgentMessage).filter(
        AgentMessage.chat_id == chat.id
    ).order_by(AgentMessage.creado_en.desc()).limit(MAX_AGENT_MODEL_MESSAGES).all()
    mensajes_previos.reverse()
    history_dicts = [{"role": m.rol, "content": m.contenido} for m in mensajes_previos]

    dossier = build_agent_dossier(db, current_user.empresa_id, agent_name)
    reply = process_agent_chat(
        db,
        current_user.empresa_id,
        agent_name,
        history_dicts,
        dossier=dossier,
        signal_id=payload.signal_id,
    )

    assistant_msg = AgentMessage(chat_id=chat.id, rol="assistant", contenido=reply)
    db.add(assistant_msg)
    db.commit()

    return {"reply": reply, "suggestions": build_agent_followups(dossier, agent_name)}
