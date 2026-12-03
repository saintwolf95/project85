from fastapi import APIRouter, Depends, Request, UploadFile, File, HTTPException
from fastapi.responses import PlainTextResponse, StreamingResponse
from collections import Counter
from dataclasses import asdict
from starlette.concurrency import run_in_threadpool
import asyncio
from threading import BoundedSemaphore, Event
from types import SimpleNamespace
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError, OperationalError
from pydantic import BaseModel, Field
from typing import Any, List, Literal, Optional
from datetime import datetime, timedelta, timezone
from uuid import UUID
from time import perf_counter
from hashlib import sha256
import logging
import re
import json
from ..database import get_db
from ..arranque_esquema import exigir_funcion
from ..copilot_scope import alcance_chat, comprobar_empresa_activa, requiere_historial_disponible
from ..copilot_query_registry import referencia_legacy, resolver_exportacion
from ..safe_diagnostics import correlacion_turno, registrar_error
from ..copilot_service import (
    process_copilot_chat,
    cleanup_old_chats,
    extract_signed_report_artifact,
    extract_signed_sql_export,
    encode_report_artifact,
    REPORT_MARKER_PATTERN,
    PRESENTATION_MARKER_PATTERN,
    extract_signed_visuals,
    guardar_resultado_simple,
)
from ..models import Usuario, CopilotChat, CopilotMessage, CopilotTurn
from ..copilot_evidence import tarjetas_visibles
from ..copilot_telemetria import MedicionTurno, guardar_medicion, medicion
from ..copilot_models import continuidad_remota_habilitada
from ..copilot_models import LEGACY_COPILOT_PREFERENCES
from .. import copilot_router as router_auto
from .. import copilot_interactions as interacciones
from ..copilot_briefing import analizar_senal, listar_briefing
from ..copilot_stream import CanalCopilot, canal
from ..api.deps import get_current_user
from ..api.access import comprobar_secciones, requiere_seccion
from ..core.rate_limit import limiter
from .. import models
from ..export_safety import spreadsheet_records
from ..llm_gateway import reference_data
from ..upload_validation import validate_reference_upload

router = APIRouter(prefix="/copilot", tags=["copilot"], dependencies=[Depends(requiere_seccion("copilot"))])
context_router = APIRouter(prefix="/copilot", tags=["copilot"], dependencies=[Depends(requiere_seccion("copilot", "ai-control"))])
logger = logging.getLogger(__name__)
MAX_CONTEXT_FILE_SIZE = 1_048_576
MAX_CONTEXT_CHARS = 200_000
MAX_CHAT_CONTEXT_MESSAGES = 20
MAX_CHAT_HISTORY_MESSAGES = 100
MAX_CHAT_LIST = 100
MAX_LIBRERIA_DOCS_PER_QUERY = 10
MAX_DOCUMENT_PAGES = 50


def _filas_informe(valor: Any) -> list[dict[str, Any]]:
    if isinstance(valor, list):
        return [fila for fila in valor if isinstance(fila, dict)]
    if isinstance(valor, dict):
        return [valor]
    return []


def _nombre_hoja_informe(nombre: str, existentes: set[str]) -> str:
    """Devuelve un nombre de hoja Excel estable y válido (máximo 31 caracteres)."""
    base = re.sub(r"[\\/*?:\[\]]", "_", nombre.replace("_", " ").strip().title())[:31] or "Evidencia"
    candidato, indice = base, 2
    while candidato in existentes:
        sufijo = f" {indice}"
        candidato = f"{base[:31 - len(sufijo)]}{sufijo}"
        indice += 1
    existentes.add(candidato)
    return candidato


def _numero_informe(valor: Any) -> float:
    try:
        return float(valor or 0)
    except (TypeError, ValueError):
        return 0.0


def _eur_informe(valor: Any) -> str:
    return f"€{_numero_informe(valor):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _kpis_informe(informe: dict[str, Any]) -> list[dict[str, str]]:
    """Resume métricas ya calculadas, sin volver a derivarlas desde la prosa."""
    resultados = informe.get("resultados") if isinstance(informe.get("resultados"), dict) else {}
    resumen = _filas_informe(resultados.get("resumen"))
    fila = resumen[0] if resumen else {}
    ventas_actuales = fila.get("ventas_periodo_actual")
    ventas_anteriores = fila.get("ventas_periodo_anterior")
    variacion = fila.get("ventas_variacion_absoluta")
    variacion_pct = fila.get("ventas_variacion_pct")
    metricas = []
    if ventas_actuales is not None:
        metricas.append({"Métrica": "Ventas actuales", "Valor": _eur_informe(ventas_actuales)})
    if ventas_anteriores is not None:
        metricas.append({"Métrica": "Ventas comparables", "Valor": _eur_informe(ventas_anteriores)})
    if variacion is not None:
        texto_pct = f" ({_numero_informe(variacion_pct):.2f} %)".replace(".", ",") if variacion_pct is not None else ""
        metricas.append({"Métrica": "Variación de ventas", "Valor": f"{_eur_informe(variacion)}{texto_pct}"})
    for clave, etiqueta in (("margen_periodo_actual", "Margen bruto actual"), ("mgd_periodo_actual", "MGD actual")):
        if fila.get(clave) is not None:
            metricas.append({"Métrica": etiqueta, "Valor": _eur_informe(fila[clave])})
    return metricas


def _exportar_informe_ejecutivo(informe: dict[str, Any], message_id: int, formato: str):
    """Construye un artefacto reproducible desde el evidence bundle firmado."""
    import io
    from fastapi.responses import StreamingResponse

    if formato == "xlsx":
        import pandas as pd
        from openpyxl.styles import Alignment, Font, PatternFill

        salida = io.BytesIO()
        resultados = informe.get("resultados") if isinstance(informe.get("resultados"), dict) else {}
        with pd.ExcelWriter(salida, engine="openpyxl") as writer:
            resumen = pd.DataFrame(spreadsheet_records([
                {"Campo": "Tipo", "Valor": "Informe ejecutivo verificable"},
                {"Campo": "Período actual", "Valor": f"{informe.get('periodo_actual', {}).get('inicio', 'N/D')} a {informe.get('periodo_actual', {}).get('fin', 'N/D')}"},
                {"Campo": "Período comparable", "Valor": f"{informe.get('periodo_anterior', {}).get('inicio', 'N/D')} a {informe.get('periodo_anterior', {}).get('fin', 'N/D')}"},
                {"Campo": "Trazabilidad", "Valor": f"Mensaje Copilot {message_id}"},
            ]))
            resumen.to_excel(writer, sheet_name="Resumen", index=False)
            kpis = _kpis_informe(informe)
            if kpis:
                pd.DataFrame(spreadsheet_records(kpis)).to_excel(writer, sheet_name="Resumen", index=False, startrow=len(resumen) + 3)
            hojas = {"Resumen"}
            for nombre, valor in resultados.items():
                filas = _filas_informe(valor)
                if filas:
                    pd.DataFrame(spreadsheet_records(filas)).to_excel(writer, sheet_name=_nombre_hoja_informe(str(nombre), hojas), index=False)
            for worksheet in writer.book.worksheets:
                for cell in worksheet[1]:
                    cell.font = Font(bold=True, color="FFFFFF")
                    cell.fill = PatternFill("solid", fgColor="0071E3")
                for columna in worksheet.columns:
                    ancho = min(max(len(str(cell.value or "")) for cell in columna) + 2, 42)
                    worksheet.column_dimensions[columna[0].column_letter].width = ancho
                for fila in worksheet.iter_rows():
                    for cell in fila:
                        cell.alignment = Alignment(vertical="top", wrap_text=True)
        salida.seek(0)
        return StreamingResponse(
            salida,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=informe_copilot_{message_id}.xlsx"},
        )

    if formato == "pdf":
        try:
            from ..copilot_pdf import generar_pdf_informe
        except ImportError as error:
            raise HTTPException(status_code=503, detail="La generación de PDF no está disponible en este servidor.") from error
        return StreamingResponse(
            generar_pdf_informe(informe, message_id),
            media_type="application/pdf",
            headers={"Content-Disposition": f"attachment; filename=informe_copilot_{message_id}.pdf"},
        )
    raise HTTPException(status_code=400, detail="El informe ejecutivo se puede descargar en PDF o XLSX.")


def _fecha_mensaje_api(fecha: datetime) -> str:
    """Expone los timestamps históricos como UTC inequívoco para el navegador."""
    if fecha.tzinfo is None:
        fecha = fecha.replace(tzinfo=timezone.utc)
    return fecha.isoformat()

class ChatMessage(BaseModel):
    role: Literal["user"]
    content: str = Field(..., max_length=2000)

class ChatRequest(BaseModel):
    chat_id: Optional[int] = None
    request_id: UUID | None = None
    structured: bool = False
    refresh_message_id: int | None = Field(default=None, gt=0)
    perfil_reintento: Literal["terra", "sol"] | None = None
    aclaracion_message_id: int | None = Field(default=None, gt=0)
    aclaracion_indice: int | None = Field(default=None, ge=0, le=3)
    accion_message_id: int | None = Field(default=None, gt=0)
    accion_id: str | None = Field(default=None, min_length=3, max_length=80, pattern=r"^[a-z0-9_.]+$")
    vista_fijada_id: int | None = Field(default=None, gt=0)
    senal_id: int | None = Field(default=None, gt=0)
    history: List[ChatMessage] = Field(..., min_length=1, max_length=MAX_CHAT_CONTEXT_MESSAGES)
    # Se aceptan valores heredados mientras los clientes con caché se actualizan;
    # el servicio los normaliza a Luna, Terra o Sol antes de llamar a OpenAI.
    model_preference: Literal["auto", "luna", "terra", "sol", "fast", "thinking", "ultra_thinking"] = "terra"
    libreria_doc_ids: Optional[List[int]] = Field(default=None, max_length=MAX_LIBRERIA_DOCS_PER_QUERY)

class ChatResponse(BaseModel):
    reply: str
    chat_id: int
    message_id: int
    user_message_id: int
    resultado: dict[str, Any] | None = None
    pregunta: str | None = None
    aclaracion: dict[str, Any] | None = None
    ejecucion: dict[str, Any] | None = None


class BriefingPreferencia(BaseModel):
    activo: bool


class FijarVista(BaseModel):
    message_id: int = Field(gt=0)

class RenameChatRequest(BaseModel):
    titulo: str = Field(..., min_length=1, max_length=100)

class ContextoRequest(BaseModel):
    contexto_negocio: str = Field(..., max_length=MAX_CONTEXT_CHARS)


class CopilotCapabilitiesResponse(BaseModel):
    inventario_disponible: bool
    ventas_disponibles: bool
    abc_ventas_disponible: bool

@context_router.get("/context")
def get_context(db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    empresa = db.query(models.Empresa).filter(models.Empresa.id == current_user.empresa_id).first()
    if not empresa:
        return {"contexto_negocio": ""}
    return {"contexto_negocio": empresa.contexto_negocio or ""}


@router.get("/capabilities", response_model=CopilotCapabilitiesResponse, dependencies=[Depends(exigir_funcion("datos_copilot"))])
def get_capabilities(db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    """Expone solo la disponibilidad de datos necesaria para orientar el Copilot."""
    inventario_disponible = db.query(models.InventarioSnapshot.producto_id).join(
        models.Producto, models.Producto.id == models.InventarioSnapshot.producto_id
    ).filter(models.Producto.empresa_id == current_user.empresa_id).first() is not None
    ventas_disponibles = db.query(models.VentaHistorica.id).join(
        models.Producto, models.Producto.id == models.VentaHistorica.producto_id
    ).filter(models.Producto.empresa_id == current_user.empresa_id).first() is not None
    return {
        "inventario_disponible": inventario_disponible,
        "ventas_disponibles": ventas_disponibles,
        "abc_ventas_disponible": ventas_disponibles,
    }

@context_router.put("/context")
def update_context(payload: ContextoRequest, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    empresa = db.query(models.Empresa).filter(models.Empresa.id == current_user.empresa_id).first()
    if not empresa:
        raise HTTPException(status_code=404, detail="Empresa no encontrada")
    empresa.contexto_negocio = payload.contexto_negocio.strip()
    db.commit()
    return {"success": True}

@context_router.post("/context/upload")
async def upload_context_document(file: UploadFile = File(...), db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    raw_filename = file.filename or "documento"
    if file.size and file.size > MAX_CONTEXT_FILE_SIZE:
        raise HTTPException(status_code=400, detail="El archivo excede el tamaño máximo permitido de 1MB.")
        
    content = await file.read(MAX_CONTEXT_FILE_SIZE + 1)
    if len(content) > MAX_CONTEXT_FILE_SIZE:
        raise HTTPException(status_code=400, detail="El archivo excede el tamaño máximo permitido de 1MB.")
        
    filename = raw_filename.lower()
    if not filename.endswith((".txt", ".csv", ".pdf", ".docx")):
        raise HTTPException(status_code=400, detail="Formato de archivo no soportado. Usa .txt, .csv, .pdf o .docx")
    validate_reference_upload(filename, content)
    text_content = ""
    
    try:
        if filename.endswith(".txt") or filename.endswith(".csv"):
            text_content = content.decode("utf-8")
        elif filename.endswith(".pdf"):
            from pypdf import PdfReader
            import io
            reader = PdfReader(io.BytesIO(content))
            if len(reader.pages) > MAX_DOCUMENT_PAGES:
                raise HTTPException(status_code=400, detail="El documento supera el máximo de 50 páginas.")
            for page in reader.pages:
                text_content += (page.extract_text() or "") + "\n"
        elif filename.endswith(".docx"):
            from docx import Document
            import io
            doc = Document(io.BytesIO(content))
            for para in doc.paragraphs:
                text_content += para.text + "\n"
        else:
            raise HTTPException(status_code=400, detail="Formato de archivo no soportado. Usa .txt, .csv, .pdf o .docx")
            
        new_context = ""
        empresa = db.query(models.Empresa).filter(models.Empresa.id == current_user.empresa_id).first()
        if empresa:
            current_context = empresa.contexto_negocio or ""
            new_context = current_context + f"\n\n--- Contenido de {raw_filename} ---\n{text_content.strip()}"
            if len(new_context) > MAX_CONTEXT_CHARS:
                raise HTTPException(status_code=400, detail="El contexto del negocio no puede superar 200.000 caracteres.")
            empresa.contexto_negocio = new_context
            db.commit()
            
        return {"success": True, "extracted_text": text_content, "full_context": new_context}
    except HTTPException:
        raise
    except Exception as e:
        registrar_error(logger, "copilot.documento.procesamiento", e)
        raise HTTPException(status_code=500, detail="Error procesando el archivo. Comprueba que el formato sea correcto.")

def _chats_legibles(db: Session, current_user: Usuario):
    return db.query(CopilotChat).join(CopilotChat.usuario).filter(
        *alcance_chat(current_user), Usuario.empresa_id == current_user.empresa_id,
    )


@router.get("/chats", dependencies=[Depends(requiere_historial_disponible)])
def get_chats(db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    comprobar_empresa_activa(db, current_user, bloquear=False)
    cleanup_old_chats(db, current_user.id, current_user.empresa_id)
    chats = _chats_legibles(db, current_user).order_by(
        CopilotChat.actualizado_en.desc().nulls_last(), CopilotChat.id.desc(),
    ).limit(MAX_CHAT_LIST).all()
    return [
        {"id": chat.id, "titulo": chat.titulo, "actualizado_en": chat.actualizado_en}
        for chat in chats
    ]

@router.post("/chats", dependencies=[Depends(requiere_historial_disponible)])
def create_chat(db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    comprobar_empresa_activa(db, current_user)
    new_chat = CopilotChat(usuario_id=current_user.id, empresa_id=current_user.empresa_id, titulo="Nuevo Chat")
    db.add(new_chat)
    db.commit()
    db.refresh(new_chat)
    return {"id": new_chat.id, "titulo": new_chat.titulo, "actualizado_en": new_chat.actualizado_en}

@router.get("/chats/{chat_id}", dependencies=[Depends(requiere_historial_disponible)])
def get_chat_history(chat_id: int, structured: bool = False, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    # El historial es persistencia de la aplicacion, no una consulta analitica
    # generada por la IA. Leerlo con la sesion normal evita depender de grants
    # RO sobre tablas de chat creadas despues de configurar DATABASE_RO_URL.
    chat = _chats_legibles(db, current_user).filter(CopilotChat.id == chat_id).first()
    if chat is None:
        raise HTTPException(status_code=404, detail="Chat no encontrado")
    mensajes = db.query(CopilotMessage, CopilotTurn).outerjoin(CopilotTurn, and_(
        CopilotTurn.pregunta_id == CopilotMessage.id,
        CopilotTurn.chat_id == chat.id,
        CopilotTurn.usuario_id == current_user.id,
    )).filter(CopilotMessage.chat_id == chat_id).order_by(
        CopilotMessage.creado_en.desc(), CopilotMessage.id.desc()
    ).limit(MAX_CHAT_HISTORY_MESSAGES).all()
    mensajes.reverse()
    opiniones, opciones_respuestas = {}, {}
    if structured and mensajes:
        ids = [m.id for m, _ in mensajes if m.rol == "assistant"]
        opiniones = {r.respuesta_id: {"valor": r.valoracion, "motivo": r.motivo}
                     for r in db.query(models.CopilotTurnMetrics).filter(
                         models.CopilotTurnMetrics.respuesta_id.in_(ids),
                         models.CopilotTurnMetrics.empresa_turno_id == current_user.empresa_id).all()}
        opciones_respuestas = {r.respuesta_id: json.loads(r.opciones)
                               for r in db.query(CopilotTurn).filter_by(chat_id=chat.id, usuario_id=current_user.id)
                               .filter(CopilotTurn.respuesta_id.in_(ids)).all()}
    history = []
    for message, turn in mensajes:
        item = {"id": message.id, "role": message.rol, "content": message.contenido, "creado_en": _fecha_mensaje_api(message.creado_en)}
        if message.id in opiniones:
            item["opinion"] = opiniones[message.id]
        opciones = opciones_respuestas.get(message.id, {})
        if opciones.get("aclaracion_plan"):
            item["aclaracion"] = opciones["aclaracion_plan"]
        if opciones.get("ejecucion"):
            item["ejecucion"] = opciones["ejecucion"]
        if structured and message.rol == "assistant":
            item["content"], vista = _presentar_resultado(message.contenido)
            if vista:
                item["resultado"] = vista
        if turn is not None:
            item["request_id"] = turn.request_id
            if turn.respuesta_id is None:
                item["pending_turn"] = {"request_id": turn.request_id, **_opciones_publicas(json.loads(turn.opciones))}
        history.append(item)
    return history

@router.get("/chats/{chat_id}/export", dependencies=[Depends(requiere_historial_disponible)])
def export_chat(
    chat_id: int,
    format: Literal["csv", "xlsx", "pdf"] = "pdf",
    db: Session = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """Exporta el historial visible de un chat, sin marcadores internos de IA."""
    import csv
    import html
    import io
    from fastapi.responses import StreamingResponse

    chat = db.query(CopilotChat).filter(
        CopilotChat.id == chat_id,
        *alcance_chat(current_user),
    ).first()
    if not chat:
        raise HTTPException(status_code=404, detail="Chat no encontrado")

    mensajes = db.query(CopilotMessage).filter(
        CopilotMessage.chat_id == chat.id,
    ).order_by(CopilotMessage.creado_en.asc()).all()
    if not mensajes:
        raise HTTPException(status_code=400, detail="El chat no tiene mensajes para exportar")

    def limpiar_contenido(contenido: str) -> str:
        return PRESENTATION_MARKER_PATTERN.sub("", contenido).strip()

    filas = spreadsheet_records([
        {
            "Fecha": mensaje.creado_en.strftime("%H:%M %d-%m-%Y"),
            "Rol": "Usuario" if mensaje.rol == "user" else "AI Copilot",
            "Mensaje": limpiar_contenido(mensaje.contenido),
        }
        for mensaje in mensajes
    ])
    nombre_base = f"conversacion_copilot_{chat.id}"

    if format == "csv":
        output = io.StringIO()
        output.write("\ufeff")
        writer = csv.DictWriter(output, fieldnames=("Fecha", "Rol", "Mensaje"))
        writer.writeheader()
        writer.writerows(filas)
        return StreamingResponse(
            iter([output.getvalue()]),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f"attachment; filename={nombre_base}.csv"},
        )

    if format == "xlsx":
        import pandas as pd

        output = io.BytesIO()
        with pd.ExcelWriter(output, engine="openpyxl") as writer:
            pd.DataFrame(filas).to_excel(writer, index=False, sheet_name="Conversación")
            worksheet = writer.book["Conversación"]
            worksheet.column_dimensions["A"].width = 20
            worksheet.column_dimensions["B"].width = 16
            worksheet.column_dimensions["C"].width = 100
            for cell in worksheet[1]:
                cell.font = __import__("openpyxl").styles.Font(bold=True)
            for row in worksheet.iter_rows(min_row=2, min_col=3, max_col=3):
                row[0].alignment = __import__("openpyxl").styles.Alignment(wrap_text=True, vertical="top")
        output.seek(0)
        return StreamingResponse(
            output,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename={nombre_base}.xlsx"},
        )

    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    output = io.BytesIO()
    document = SimpleDocTemplate(output, pagesize=A4, rightMargin=1.6 * cm, leftMargin=1.6 * cm, topMargin=1.6 * cm, bottomMargin=1.6 * cm)
    styles = getSampleStyleSheet()
    titulo = ParagraphStyle("CopilotTitle", parent=styles["Title"], textColor=HexColor("#0F172A"), fontSize=18, leading=22)
    meta = ParagraphStyle("CopilotMeta", parent=styles["Normal"], textColor=HexColor("#64748B"), fontSize=8, leading=11)
    usuario = ParagraphStyle("CopilotUser", parent=styles["BodyText"], backColor=HexColor("#DBEAFE"), textColor=HexColor("#172554"), borderPadding=8, leading=14, spaceAfter=4)
    asistente = ParagraphStyle("CopilotAssistant", parent=styles["BodyText"], backColor=HexColor("#F1F5F9"), textColor=HexColor("#0F172A"), borderPadding=8, leading=14, spaceAfter=4)
    historia = [Paragraph(html.escape(chat.titulo), titulo), Spacer(1, 0.25 * cm)]
    for fila in filas:
        historia.append(Paragraph(f"{fila['Rol']} · {fila['Fecha']}", meta))
        texto = html.escape(fila["Mensaje"]).replace("\n", "<br/>")
        historia.append(Paragraph(texto or "—", usuario if fila["Rol"] == "Usuario" else asistente))
        historia.append(Spacer(1, 0.18 * cm))
    document.build(historia)
    output.seek(0)
    return StreamingResponse(
        output,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={nombre_base}.pdf"},
    )

@router.put("/chats/{chat_id}", dependencies=[Depends(requiere_historial_disponible)])
def rename_chat(chat_id: int, payload: RenameChatRequest, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    chat = db.query(CopilotChat).filter(
        CopilotChat.id == chat_id,
        *alcance_chat(current_user),
    ).first()
    if not chat:
        raise HTTPException(status_code=404, detail="Chat no encontrado")
    chat.titulo = payload.titulo.strip()
    chat.actualizado_en = datetime.utcnow()
    db.commit()
    db.refresh(chat)
    return {"id": chat.id, "titulo": chat.titulo, "actualizado_en": chat.actualizado_en}

@router.delete("/chats/{chat_id}", dependencies=[Depends(requiere_historial_disponible)])
def delete_chat(chat_id: int, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    chat = db.query(CopilotChat).filter(CopilotChat.id == chat_id, *alcance_chat(current_user)).first()
    if chat:
        db.delete(chat)
        db.commit()
    return {"success": True}

_VISTA_MARKER = re.compile(r"<!-- copilot_(?:metrics|chart|visual_signature): [A-Za-z0-9+/=]+ -->")


def _presentar_resultado(content: str) -> tuple[str, dict | None]:
    informe = extract_signed_report_artifact(content)
    if not informe or not isinstance(vista := informe.get("vista"), dict) or vista.get("version") != 1:
        return content, None
    resultado = {**vista, "tarjetas": tarjetas_visibles(vista), "actualizable": "repetir" in informe}
    if informe.get("contrato_interactivo"):
        _, ui = interacciones.acciones(informe)
        ui.pop("candidatos", None)
        resultado["interaccion"] = {**ui, "sugerencias": informe.get("sugerencias", [])}
    return _VISTA_MARKER.sub("", REPORT_MARKER_PATTERN.sub("", content)).strip(), resultado


def _opciones_publicas(options: dict) -> dict:
    return {key: options[key] for key in ("model_preference", "libreria_doc_ids", "refresh_message_id",
                                         "perfil_reintento", "aclaracion_message_id", "aclaracion_indice",
                                         "accion_message_id", "accion_id", "vista_fijada_id", "senal_id") if key in options}


def _leer_contexto_intencion(raw: str | None) -> dict:
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


def _turnos_propios(db, usuario):
    chat_propio = db.query(CopilotChat.id).filter(
        CopilotChat.id == CopilotTurn.chat_id, *alcance_chat(usuario),
    ).exists()
    return db.query(CopilotTurn).filter(CopilotTurn.usuario_id == usuario.id, chat_propio)


def _reserve_copilot_question(db: Session, payload: ChatRequest, usuario) -> tuple[CopilotChat, CopilotMessage, CopilotTurn | None]:
    """Commit the question once, including when the first send creates a chat."""
    nuevo = payload.history[-1]
    usuario_id = usuario.id
    key = (usuario_id, str(payload.request_id)) if payload.request_id else None
    opciones = {
        "model_preference": payload.model_preference,
        "libreria_doc_ids": sorted(set(payload.libreria_doc_ids or [])),
        **({"refresh_message_id": payload.refresh_message_id} if payload.refresh_message_id else {}),
        **({"perfil_reintento": payload.perfil_reintento} if payload.perfil_reintento else {}),
        **({"aclaracion_message_id": payload.aclaracion_message_id, "aclaracion_indice": payload.aclaracion_indice}
           if payload.aclaracion_message_id else {}),
        **({"accion_message_id": payload.accion_message_id, "accion_id": payload.accion_id} if payload.accion_message_id else {}),
        **({"vista_fijada_id": payload.vista_fijada_id} if payload.vista_fijada_id else {}),
        **({"senal_id": payload.senal_id} if payload.senal_id else {}),
    }
    consulta = _turnos_propios(db, usuario).filter(CopilotTurn.request_id == key[1]) if key else None
    turn = consulta.one_or_none() if consulta is not None else None
    if turn is None:
        if payload.chat_id is None:
            chat = CopilotChat(usuario_id=usuario_id, empresa_id=usuario.empresa_id, titulo=nuevo.content[:30] + "...")
            db.add(chat)
            db.flush()
        else:
            chat = db.query(CopilotChat).filter(CopilotChat.id == payload.chat_id, *alcance_chat(usuario)).one_or_none()
            if chat is None:
                raise HTTPException(status_code=404, detail="Chat no encontrado")
            chat.actualizado_en = datetime.utcnow()
        message = CopilotMessage(chat_id=chat.id, rol="user", contenido=nuevo.content)
        db.add(message)
        db.flush()
        if not key:
            db.commit()
            comprobar_empresa_activa(db, usuario)
            return chat, message, None
        stored_options = {**opciones, "contexto_base": _leer_contexto_intencion(chat.contexto_analitico)}
        turn = CopilotTurn(usuario_id=usuario_id, request_id=key[1], chat_id=chat.id, pregunta_id=message.id,
                           opciones=json.dumps(stored_options, sort_keys=True, ensure_ascii=False))
        db.add(turn)
        try:
            db.commit()
        except IntegrityError:
            # A concurrent submission may have created the winning chat/message.
            # Rolling back this whole reservation removes any provisional copy.
            db.rollback()
            comprobar_empresa_activa(db, usuario)
            turn = consulta.one_or_none()
            if turn is None:
                raise HTTPException(404, "Chat no encontrado") from None
        else:
            comprobar_empresa_activa(db, usuario)

    # La reserva se confirma antes de procesar. Comprueba el payload incluso
    # cuando otro worker tiene el bloqueo y no podemos esperar su respuesta.
    if (payload.chat_id not in (None, turn.chat_id) or turn.pregunta is None
            or turn.pregunta.chat_id != turn.chat_id or turn.pregunta.contenido != nuevo.content
            or _opciones_publicas(json.loads(turn.opciones)) != opciones):
        raise HTTPException(status_code=409, detail="Esta solicitud ya identifica otra pregunta o configuración. Envía los cambios como una pregunta nueva.")
    try:
        if db.get_bind().dialect.name == "sqlite":
            # SQLite does not support row locks; use its transactional writer lock.
            consulta.update({CopilotTurn.respuesta_id: CopilotTurn.respuesta_id}, synchronize_session=False)
        turn = consulta.with_for_update(nowait=True).populate_existing().one_or_none()
    except OperationalError as error:
        if getattr(error.orig, "pgcode", getattr(error.orig, "sqlstate", None)) == "55P03" or (
            db.get_bind().dialect.name == "sqlite" and "database is locked" in str(error.orig)
        ):
            raise HTTPException(status_code=409, detail="La solicitud todavía se está procesando. Reintenta en unos segundos para recuperar la respuesta.",
                                headers={"Retry-After": "2"}) from error
        raise
    if turn is None:
        raise HTTPException(status_code=404, detail="Chat no encontrado")
    chat = db.query(CopilotChat).filter(CopilotChat.id == turn.chat_id, *alcance_chat(usuario)).one_or_none()
    message = turn.pregunta
    if chat is None or message is None or message.chat_id != chat.id:
        raise HTTPException(status_code=404, detail="Chat no encontrado")
    if payload.chat_id not in (None, chat.id) or message.contenido != nuevo.content or _opciones_publicas(json.loads(turn.opciones)) != opciones:
        raise HTTPException(status_code=409, detail="Esta solicitud ya identifica otra pregunta o configuración. Envía los cambios como una pregunta nueva.")
    return chat, message, turn


@router.post("/chat", response_model=ChatResponse, dependencies=[Depends(requiere_historial_disponible)])
@limiter.shared_limit("5/minute", scope="copilot-chat")
def copilot_chat(request: Request, payload: ChatRequest, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    return _procesar_chat(payload, db, current_user)


_CUPOS_SSE = BoundedSemaphore(8)


@router.post("/chat/stream", response_class=StreamingResponse, dependencies=[Depends(requiere_historial_disponible)])
@limiter.shared_limit("5/minute", scope="copilot-chat")
async def copilot_chat_stream(request: Request, payload: ChatRequest, db: Session = Depends(get_db),
                             current_user: Usuario = Depends(get_current_user)):
    if not payload.request_id:
        raise HTTPException(422, "Para abrir el flujo se requiere request_id.")
    bind = db.get_bind()
    usuario = SimpleNamespace(id=current_user.id, empresa_id=current_user.empresa_id, rol=current_user.rol)
    # La lectura de autenticación no ocupa una conexión durante todo el SSE.
    await run_in_threadpool(db.close)

    async def eventos():
        if not _CUPOS_SSE.acquire(blocking=False):
            yield 'event: transport_unavailable\ndata: {}\n\n'
            return
        loop = asyncio.get_running_loop()
        cola = asyncio.Queue(maxsize=256)
        cerrado = Event()
        def publicar(nombre, datos):
            def agregar():
                if cerrado.is_set():
                    return
                if cola.full():
                    # El resultado definitivo es autocontenido. Si el lector va
                    # muy lento, no acumulamos indefinidamente vistas parciales.
                    cola.get_nowait()
                cola.put_nowait((nombre, datos))
            if not cerrado.is_set():
                try:
                    loop.call_soon_threadsafe(agregar)
                except RuntimeError:
                    pass

        def trabajo():
            token = canal.set(CanalCopilot(publicar))
            try:
                # La sesión de la petición puede cerrarse al caer la red. Esta
                # sesión independiente conserva el turno hasta guardar/rollback.
                with Session(bind=bind, autoflush=False) as sesion:
                    resultado = _procesar_chat(payload, sesion, usuario)
                    publicar("done", ChatResponse.model_validate(resultado).model_dump(mode="json"))
            except HTTPException as error:
                publicar("request_error", {"status": error.status_code, "detail": error.detail,
                                            "pendiente": bool((error.headers or {}).get("Retry-After"))})
            except Exception:
                logger.warning("Falló el procesamiento del flujo de Copilot")
                publicar("request_error", {"status": 500, "detail": "No se pudo completar el turno."})
            finally:
                canal.reset(token)
                _CUPOS_SSE.release()

        try:
            loop.run_in_executor(None, trabajo)
        except RuntimeError:
            _CUPOS_SSE.release()
            yield 'event: transport_unavailable\ndata: {}\n\n'
            return
        try:
            yield ": conexión abierta\n\n"
            while True:
                try:
                    nombre, datos = await asyncio.wait_for(cola.get(), timeout=12)
                except asyncio.TimeoutError:
                    yield ": conexión activa\n\n"
                    continue
                yield f"event: {nombre}\ndata: {json.dumps(datos, ensure_ascii=False, allow_nan=False)}\n\n"
                if nombre in {"done", "request_error"}:
                    break
        finally:
            cerrado.set()

    return StreamingResponse(eventos(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"})


@router.get("/chat/turns/{request_id}", response_model=ChatResponse | None, dependencies=[Depends(requiere_historial_disponible)])
@limiter.limit("30/minute")
def recuperar_turno_chat(request: Request, request_id: UUID, structured: bool = True,
                         db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    turno = _turnos_propios(db, current_user).filter(CopilotTurn.request_id == str(request_id)).one_or_none()
    if turno is None:
        raise HTTPException(404, "Turno no encontrado.")
    if turno.respuesta is None:
        return None
    if turno.respuesta.chat_id != turno.chat_id or turno.pregunta is None or turno.pregunta.chat_id != turno.chat_id:
        raise HTTPException(404, "Turno no encontrado.")
    content, vista = _presentar_resultado(turno.respuesta.contenido) if structured else (turno.respuesta.contenido, None)
    opciones = json.loads(turno.opciones)
    return {"reply": content, "resultado": vista, "chat_id": turno.chat_id, "message_id": turno.respuesta_id,
            "user_message_id": turno.pregunta_id, "pregunta": turno.pregunta.contenido,
            "aclaracion": opciones.get("aclaracion_plan"), "ejecucion": opciones.get("ejecucion")}


@router.get("/router/informe-semanal", dependencies=[Depends(requiere_historial_disponible)])
@limiter.limit("10/minute")
def informe_semanal_router(request: Request, db: Session = Depends(get_db),
                           current_user: Usuario = Depends(get_current_user),
                           formato: Literal["json", "md"] = "json"):
    """Agregado móvil de siete días, sin preguntas, respuestas ni IDs de usuarios."""
    if current_user.rol != "admin":
        raise HTTPException(403, "Solo un administrador puede consultar este informe.")
    fin = datetime.now(timezone.utc).replace(tzinfo=None)
    inicio = fin - timedelta(days=7)
    metricas = models.CopilotTurnMetrics
    filas = (db.query(metricas.decision_router)
             .join(CopilotMessage, CopilotMessage.id == metricas.pregunta_id)
             .join(CopilotChat, CopilotChat.id == CopilotMessage.chat_id)
             .join(Usuario, Usuario.id == CopilotChat.usuario_id)
             .filter(Usuario.empresa_id == current_user.empresa_id, CopilotChat.empresa_id == current_user.empresa_id,
                     metricas.empresa_turno_id == current_user.empresa_id, metricas.decision_router.is_not(None),
                     metricas.creado_en >= inicio, metricas.creado_en <= fin).yield_per(500))
    estados, pares, perfiles = Counter(), Counter(), Counter()
    muestras, discrepancias, coste = 0, 0, 0.0
    desacuerdo_aclaracion = desacuerdo_seguimiento = 0
    costes_conocidos = 0
    for (raw,) in filas:
        d = _leer_contexto_intencion(raw)
        if d.get("empresa_id") != current_user.empresa_id:
            continue
        estados[d.get("estado", "invalido")] += 1
        perfiles[d.get("perfil_aplicado") or "sin_perfil"] += 1
        if isinstance(d.get("coste_usd"), (float, int)):
            costes_conocidos += 1
            coste += d["coste_usd"]
        if d.get("estado") == "ok" and d.get("ruta") and d.get("ruta_final"):
            muestras += 1
            pares[d["ruta"], d["ruta_final"]] += 1
            discrepancias += d["ruta"] != d["ruta_final"]
            desacuerdo_aclaracion += d.get("requiere_aclaracion") != d.get("pidio_aclaracion", False)
            desacuerdo_seguimiento += d.get("seguimiento") != (d["ruta_final"] == "seguimiento")
    origenes = dict(db.query(metricas.origen_turno, func.count()).filter(
        metricas.empresa_turno_id == current_user.empresa_id, metricas.creado_en >= inicio, metricas.creado_en <= fin,
        metricas.respuesta_id.is_not(None), metricas.origen_turno.is_not(None),
    ).group_by(metricas.origen_turno).all())
    con_origen = sum(origenes.values())
    clics = sum(origenes.get(k, 0) for k in ("explorar", "senal", "vista"))
    salida = {"desde": _fecha_mensaje_api(inicio), "hasta": _fecha_mensaje_api(fin),
            "estados": dict(estados), "perfiles_aplicados": dict(perfiles), "comparables": muestras,
            "discrepancias": discrepancias, "discrepancias_aclaracion": desacuerdo_aclaracion,
            "discrepancias_seguimiento": desacuerdo_seguimiento, "coste_decisions_observado_usd": round(coste, 8),
            "decisiones_con_coste_conocido": costes_conocidos,
            "rutas": [{"estimada": a, "observada": b, "turnos": n} for (a, b), n in sorted(pares.items())],
            "interacciones": {"origenes": origenes, "turnos_con_origen": con_origen, "turnos_clic": clics,
                              "pct_clic": round(100 * clics / con_origen, 2) if con_origen else None}}
    if formato == "json":
        return salida
    lineas = ["# Copilot · enrutado de los últimos 7 días", "",
              f"Ventana UTC: {salida['desde']} a {salida['hasta']}.", "",
              f"- Turnos Auto registrados: {sum(estados.values())}.",
              f"- Rutas comparables: {muestras}. Discrepancias de ruta: {discrepancias}.",
              f"- Discrepancias de aclaración: {desacuerdo_aclaracion}; de seguimiento: {desacuerdo_seguimiento}.",
              f"- Coste de Decisions con uso conocido: USD {coste:.8f} ({costes_conocidos} turnos). "
              "Las respuestas sin uso no equivalen a coste cero.",
              f"- Turnos iniciados mediante acción visual: {clics}/{con_origen} "
              + (f"({salida['interacciones']['pct_clic']:.2f} %)." if con_origen else "(sin muestra)."),
              "", "## Estado del router", "", *[f"- {k}: {v}" for k, v in sorted(estados.items())],
              "", "| Ruta estimada | Ruta observada | Turnos |", "| --- | --- | ---: |"]
    lineas.extend(f"| {a} | {b} | {n} |" for (a, b), n in sorted(pares.items()))
    return PlainTextResponse("\n".join(lineas) + "\n", media_type="text/markdown",
                             headers={"Content-Disposition": "attachment; filename=copilot-router-semanal.md",
                                      "Cache-Control": "no-store"})


def _respuesta_propia(db, usuario, message_id, chat_id=None):
    q = db.query(CopilotMessage).join(CopilotChat).filter(
        CopilotMessage.id == message_id, CopilotMessage.rol == "assistant", *alcance_chat(usuario))
    if chat_id is not None:
        q = q.filter(CopilotMessage.chat_id == chat_id)
    return q.one_or_none()


def _vistas_propias(db, usuario):
    modelo = models.CopilotVistaFijada
    origen_ajeno = db.query(CopilotMessage.id).join(CopilotChat).filter(
        CopilotMessage.id == modelo.origen_id,
        or_(CopilotChat.usuario_id != usuario.id, CopilotChat.empresa_id != usuario.empresa_id),
    ).exists()
    # Una vista de la misma empresa sobrevive a la caducidad de su chat.
    return db.query(modelo).filter_by(empresa_id=usuario.empresa_id, usuario_id=usuario.id).filter(~origen_ajeno)


def _vista_propia(db, usuario, id_):
    return _vistas_propias(db, usuario).filter(models.CopilotVistaFijada.id == id_).one_or_none()


def _titulo_vista(plan):
    grupos = ", ".join(interacciones.DIM[g["dimension"]] for g in plan["agrupaciones"])
    from ..copilot_evidence import METRICAS
    nombre = " / ".join(METRICAS.get(m, ("Análisis",))[0] for m in plan["metricas"])
    return f"{nombre}{f' por {grupos}' if grupos else ''} · {plan['periodo']['desde']} a {plan['periodo']['hasta']}"


def _vista_publica(v):
    contrato = _leer_contexto_intencion(v.contrato)
    return {"id": v.id, "refresh_message_id": v.origen_id, "titulo": _titulo_vista(contrato),
            "filtros": [{"nombre": interacciones.DIM[f["dimension"]], "valor": f["valores"][0]} for f in contrato["filtros"]]}


def _compilar_interactivo(db, empresa_id, plan):
    from ..copilot_compiler import Aclaracion, PlanInvalido, PlanSemantico, compilar_plan
    from ..copilot_orchestrator import _fecha_hoy, serializar_intento
    try:
        validado = PlanSemantico.model_validate_json(json.dumps(plan, ensure_ascii=False))
        contrato, _ = compilar_plan(validado, db, empresa_id, None, _fecha_hoy(), None)
    except (Aclaracion, PlanInvalido, ValueError):
        raise HTTPException(422, "La combinación o el filtro ya no se puede ejecutar con el catálogo actual.") from None
    return serializar_intento(contrato)


@router.get("/vistas", dependencies=[Depends(requiere_historial_disponible)])
def listar_vistas(db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    filas = _vistas_propias(db, current_user)
    return [_vista_publica(v) for v in filas.order_by(models.CopilotVistaFijada.id.desc()).limit(30)]


@router.post("/vistas", dependencies=[Depends(requiere_historial_disponible)])
@limiter.limit("15/minute")
def fijar_vista(request: Request, payload: FijarVista, db: Session = Depends(get_db),
               current_user: Usuario = Depends(get_current_user)):
    msg = _respuesta_propia(db, current_user, payload.message_id)
    if not msg:
        raise HTTPException(404, "Respuesta no encontrada.")
    informe = extract_signed_report_artifact(msg.contenido) or {}
    base = informe.get("contrato_interactivo")
    if not base or informe.get("empresa_interactiva") != current_user.empresa_id:
        raise HTTPException(422, "Esta respuesta no tiene un contrato reproducible.")
    _compilar_interactivo(db, current_user.empresa_id, base)
    # Serializa la cuota de vistas para este usuario en PostgreSQL.
    db.query(Usuario.id).filter_by(id=current_user.id).with_for_update().first()
    q = db.query(models.CopilotVistaFijada).filter_by(usuario_id=current_user.id, empresa_id=current_user.empresa_id)
    if anterior := q.filter_by(origen_id=msg.id).one_or_none():
        return _vista_publica(anterior)
    if q.count() >= 30:
        raise HTTPException(409, "Ya tienes 30 vistas fijadas. Quita una para guardar otra.")
    vista = models.CopilotVistaFijada(usuario_id=current_user.id, empresa_id=current_user.empresa_id,
                                    origen_id=msg.id, contrato=json.dumps(base, ensure_ascii=False))
    db.add(vista)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        vista = q.filter_by(origen_id=msg.id).one()
    return _vista_publica(vista)


@router.delete("/vistas/{vista_id}", dependencies=[Depends(requiere_historial_disponible)])
def quitar_vista(vista_id: int, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    vista = _vista_propia(db, current_user, vista_id)
    if not vista:
        raise HTTPException(404, "Vista fijada no encontrada.")
    db.delete(vista)
    db.commit()
    return {"quitada": True}


def _preferencia(db, usuario):
    cls = models.CopilotPreferencia
    identidad = {"usuario_id": usuario.id, "empresa_id": usuario.empresa_id}
    q = db.query(cls).filter_by(**identidad).with_for_update()
    if pref := q.one_or_none():
        return pref
    try:
        with db.begin_nested():
            pref = cls(**identidad, briefing_activo=True)
            db.add(pref)
            db.flush()
    except IntegrityError:
        return q.one()
    return pref


@router.post("/briefing/visita", dependencies=[Depends(exigir_funcion("briefing"))])
@limiter.limit("10/minute")
def abrir_briefing(request: Request, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    comprobar_secciones(current_user, db, "ai-control")
    pref = _preferencia(db, current_user)
    ahora = datetime.now(timezone.utc).replace(tzinfo=None)
    primera = pref.ultima_visita is None
    desde = pref.ultima_visita or ahora - timedelta(days=7)
    items = listar_briefing(db, current_user.empresa_id, desde, ahora) if pref.briefing_activo else []
    respuesta = {"activo": pref.briefing_activo, "primera_visita": primera, "senales": items}
    if pref.briefing_activo:
        pref.ultima_visita = ahora
    db.commit()
    return respuesta


@router.put("/briefing/preferencia", dependencies=[Depends(exigir_funcion("briefing"))])
def cambiar_briefing(payload: BriefingPreferencia, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    comprobar_secciones(current_user, db, "ai-control")
    pref = _preferencia(db, current_user)
    pref.briefing_activo = payload.activo
    db.commit()
    return {"activo": payload.activo}


def _respuesta_senal(s):
    datos = {k: s[k] for k in ("detector", "impacto_eur")}
    datos.update(entidad=s["titulo"], evidencia=s["cita"])
    return (f"**Señal de Control IA:** {s['titulo']} · {s['detector']}.\n\n{s['extracto']}."
            f"\n\nFuente: {s['cita']}. La señal no demuestra por sí sola la causa del cambio.\n\n"
            + guardar_resultado_simple(None, [datos], block="senales"))


def _procesar_chat(payload: ChatRequest, db: Session, current_user: Usuario):
    with correlacion_turno(payload.request_id):
        return _procesar_chat_con_correlacion(payload, db, current_user)


def _procesar_chat_con_correlacion(payload: ChatRequest, db: Session, current_user: Usuario):
    medida_turno = MedicionTurno(perf_counter(), empresa_id=current_user.empresa_id)
    user_message_id = None
    try:
        comprobar_empresa_activa(db, current_user)
        refresh = None
        confirmado = None
        mutado, senal = None, None
        if payload.accion_message_id or payload.accion_id or payload.vista_fijada_id or payload.senal_id:
            if (not payload.request_id or payload.aclaracion_message_id or payload.aclaracion_indice is not None
                    or payload.perfil_reintento or (bool(payload.accion_message_id) != bool(payload.accion_id))
                    or sum(bool(x) for x in (payload.accion_message_id, payload.vista_fijada_id, payload.senal_id)) != 1
                    or (payload.refresh_message_id is not None) != bool(payload.vista_fijada_id)):
                raise HTTPException(422, "Indica solo una acción visual válida por turno.")
            guardado = _turnos_propios(db, current_user).filter(CopilotTurn.request_id == str(payload.request_id)).one_or_none()
            if guardado and guardado.respuesta_id:
                if (guardado.respuesta is None or guardado.respuesta.chat_id != guardado.chat_id
                        or guardado.pregunta is None or guardado.pregunta.chat_id != guardado.chat_id):
                    raise HTTPException(404, "Turno no encontrado.")
                anterior = json.loads(guardado.opciones)
                claves = ("accion_message_id", "accion_id", "vista_fijada_id", "senal_id",
                          "refresh_message_id", "model_preference")
                if (anterior.get("empresa_origen_visual") != current_user.empresa_id
                        or payload.chat_id not in (None, guardado.chat_id)
                        or any(anterior.get(clave) != getattr(payload, clave) for clave in claves)):
                    raise HTTPException(409, "La solicitud identifica otra acción.")
                content, vista = _presentar_resultado(guardado.respuesta.contenido) if payload.structured else (
                    guardado.respuesta.contenido, None)
                return {"reply": content, "resultado": vista, "chat_id": guardado.chat_id,
                        "message_id": guardado.respuesta_id, "user_message_id": guardado.pregunta_id,
                        "pregunta": guardado.pregunta.contenido, "aclaracion": anterior.get("aclaracion_plan"),
                        "ejecucion": anterior.get("ejecucion")}
            if payload.accion_message_id:
                origen = _respuesta_propia(db, current_user, payload.accion_message_id, payload.chat_id)
                if not origen or payload.chat_id is None:
                    raise HTTPException(404, "La respuesta no pertenece a esta conversación.")
                informe = extract_signed_report_artifact(origen.contenido) or {}
                if informe.get("empresa_interactiva") != current_user.empresa_id:
                    raise HTTPException(404, "La acción no está disponible en esta empresa.")
                internas, _ = interacciones.acciones(informe)
                opcion = internas.get(payload.accion_id)
                if not opcion:
                    raise HTTPException(404, "La acción no está disponible en esta evidencia.")
                texto, plan = opcion
                mutado = _compilar_interactivo(db, current_user.empresa_id, plan)
                medida_turno.origen_turno = "explorar"
            elif payload.vista_fijada_id:
                fija = _vista_propia(db, current_user, payload.vista_fijada_id)
                if not fija or fija.origen_id != payload.refresh_message_id:
                    raise HTTPException(404, "Vista fijada no encontrada.")
                plan = _leer_contexto_intencion(fija.contrato)
                mutado = _compilar_interactivo(db, current_user.empresa_id, plan)
                texto = f"Actualizar vista fijada: {_titulo_vista(plan)}"
                medida_turno.origen_turno = "vista"
            else:
                comprobar_secciones(current_user, db, "ai-control")
                senal = analizar_senal(db, current_user.empresa_id, payload.senal_id)
                if not senal:
                    raise HTTPException(404, "La señal ya no está disponible con evidencia verificada.")
                texto = f"Analizar señal de Control IA: {senal['titulo']}"
                medida_turno.origen_turno = "senal"
            payload = payload.model_copy(update={"history": [ChatMessage(role="user", content=texto)],
                                                 "libreria_doc_ids": []})
        if payload.perfil_reintento and not payload.refresh_message_id:
            raise HTTPException(422, "Para reintentar con otro perfil indica la respuesta original.")
        if payload.aclaracion_message_id is not None or payload.aclaracion_indice is not None:
            if not (payload.chat_id and payload.request_id and payload.aclaracion_message_id) or payload.aclaracion_indice is None or payload.refresh_message_id:
                raise HTTPException(422, "Indica una opción de aclaración válida para este chat.")
            origen = db.query(CopilotTurn).join(CopilotChat).filter(
                CopilotTurn.respuesta_id == payload.aclaracion_message_id, CopilotTurn.chat_id == payload.chat_id,
                CopilotTurn.usuario_id == current_user.id, *alcance_chat(current_user),
            ).one_or_none()
            opciones = json.loads(origen.opciones) if origen else {}
            propuestas = opciones.get("propuestas_plan") or []
            publicas = (opciones.get("aclaracion_plan") or {}).get("opciones", [])
            i = payload.aclaracion_indice
            if i >= min(len(propuestas), len(publicas)) or publicas[i].get("pregunta") != payload.history[-1].content:
                raise HTTPException(404, "La opción de aclaración ya no está disponible.")
            confirmado = (propuestas[i], opciones.get("contexto_plan") or {})
        if payload.refresh_message_id and not payload.vista_fijada_id:
            if not payload.request_id or not payload.chat_id:
                raise HTTPException(status_code=422, detail="Para actualizar, indica la conversación y un identificador de solicitud.")
            original = db.query(CopilotMessage).join(CopilotChat).filter(
                CopilotMessage.id == payload.refresh_message_id, CopilotMessage.rol == "assistant",
                CopilotMessage.chat_id == payload.chat_id, *alcance_chat(current_user),
            ).one_or_none()
            if original is None:
                raise HTTPException(status_code=404, detail="Resultado no encontrado en esta conversación.")
            old_report = extract_signed_report_artifact(original.contenido)
            refresh = (old_report or {}).get("repetir")
            if not refresh and payload.perfil_reintento:
                anterior_turno = db.query(CopilotTurn).filter_by(
                    respuesta_id=original.id, chat_id=original.chat_id, usuario_id=current_user.id,
                ).one_or_none()
                opciones = json.loads(anterior_turno.opciones) if anterior_turno else {}
                if payload.perfil_reintento in (opciones.get("ejecucion") or {}).get("reintentos", []):
                    refresh = opciones.get("repetir_sin_informe")
            if not refresh and not payload.perfil_reintento and (
                extract_signed_sql_export(original.contenido) or (old_report or {}).get("consulta_exportacion")
            ):
                turno_original = db.query(CopilotTurn).filter_by(
                    respuesta_id=original.id, chat_id=original.chat_id, usuario_id=current_user.id,
                ).one_or_none()
                anterior = turno_original.pregunta if turno_original else db.query(CopilotMessage).filter(
                    CopilotMessage.chat_id == original.chat_id, CopilotMessage.id < original.id,
                ).order_by(CopilotMessage.id.desc()).first()
                if anterior and anterior.rol == "user" and anterior.chat_id == original.chat_id:
                    contexto = json.loads(turno_original.opciones).get("contexto_base", {}) if turno_original else {}
                    refresh = {"pregunta_id": anterior.id, "modelo": payload.model_preference,
                               "documentos": [], "contexto": contexto}
            if not refresh:
                raise HTTPException(status_code=409, detail="Este resultado antiguo no guarda su consulta original; vuelve a enviarla desde el chat.")
            prompt = db.query(CopilotMessage).filter_by(id=refresh["pregunta_id"], chat_id=original.chat_id, rol="user").one_or_none()
            if prompt is None:
                raise HTTPException(status_code=409, detail="No está disponible la pregunta original.")
            payload = payload.model_copy(update={
                "history": [ChatMessage(role="user", content=prompt.contenido)],
                "model_preference": payload.perfil_reintento or refresh["modelo"], "libreria_doc_ids": refresh["documentos"],
            })
        if payload.libreria_doc_ids:
            comprobar_secciones(current_user, db, "libreria")
        chat, user_msg_db, turn = _reserve_copilot_question(db, payload, current_user)
        chat_id, user_message_id = chat.id, user_msg_db.id
        if turn is not None and turn.respuesta_id is not None:
            saved = turn.respuesta
            if saved is None or saved.chat_id != chat_id:
                raise HTTPException(404, "Turno no encontrado.")
            content, vista = _presentar_resultado(saved.contenido) if payload.structured else (saved.contenido, None)
            opciones = json.loads(turn.opciones)
            return {"reply": content, "resultado": vista, "chat_id": chat_id, "message_id": saved.id,
                    "user_message_id": user_message_id, "pregunta": user_msg_db.contenido,
                    "aclaracion": opciones.get("aclaracion_plan"), "ejecucion": opciones.get("ejecucion")}
        before_message_id = refresh["pregunta_id"] if refresh else user_message_id
        mensajes_previos = db.query(CopilotMessage).filter(
            CopilotMessage.chat_id == chat_id, CopilotMessage.id < before_message_id
        ).order_by(CopilotMessage.id.desc()).limit(MAX_CHAT_CONTEXT_MESSAGES).all()
        mensajes_previos.reverse()

        history_dicts = [{"role": m.rol, "content": PRESENTATION_MARKER_PATTERN.sub("", m.contenido).strip() if m.rol == "assistant" else m.contenido} for m in mensajes_previos]
        history_dicts.append({"role": "user", "content": user_msg_db.contenido})

        # Obtener contexto de negocio
        empresa = db.query(models.Empresa).filter(models.Empresa.id == current_user.empresa_id).first()
        contexto_negocio = empresa.contexto_negocio if empresa else ""

        if payload.libreria_doc_ids:
            try:
                from ..models import LibreriaDocumento
                libreria_docs = db.query(LibreriaDocumento).filter(
                    LibreriaDocumento.empresa_id == current_user.empresa_id,
                    LibreriaDocumento.id.in_(payload.libreria_doc_ids)
                ).all()
                if libreria_docs:
                    lib_ctx = "\n\n=== DOCUMENTOS DE REFERENCIA (LibrerIA) ===\nUsa estos documentos como base de conocimiento, terminologia y contexto del negocio:\n\n"
                    for doc in libreria_docs:
                        lib_ctx += reference_data(f"DOCUMENTO_{doc.id}", f"Fuente: {doc.filename} ({doc.department})\n{doc.content_text[:3000]}")
                    contexto_negocio = (contexto_negocio or "") + lib_ctx
            except Exception as e_lib:
                registrar_error(logger, "copilot.libreria.lectura", e_lib, nivel=logging.WARNING)

        # DB RO para queries analíticas de la IA
        if refresh:
            contexto_intencion = refresh["contexto"]
        elif confirmado:
            contexto_intencion = confirmado[1]
        elif turn is not None:
            # Older pending turns did not save their starting context. Use their
            # preceding messages, never the contract from a newer turn.
            contexto_intencion = json.loads(turn.opciones).get("contexto_base", {})
        else:
            contexto_intencion = _leer_contexto_intencion(chat.contexto_analitico)
        perfil = LEGACY_COPILOT_PREFERENCES.get(payload.model_preference, payload.model_preference)
        sombra = None
        if perfil == "auto":
            modo = router_auto.modo_decisions()
            # No reenviar a Decisions texto generado a partir de filas, señales,
            # vistas, ni una pregunta ya autorizada para refresco o aclaración.
            externo = not (mutado or senal or refresh or confirmado)
            medida_turno.auto_solicitado = True
            medida_turno.auto_por_contrato = (modo != "on" or not externo) and router_auto.modo_perfil_auto() == "contract"
            if modo == "on" and externo:
                decision = router_auto.decidir(user_msg_db.contenido, contexto_intencion)
            elif modo == "shadow" and externo:
                sombra, estado = router_auto.lanzar_sombra(user_msg_db.contenido, contexto_intencion)
                decision = router_auto.DecisionCopilot(estado, 0)
            else:
                decision = router_auto.DecisionCopilot("desactivado" if externo else "no_aplica", 0)
            medida_turno.decision_router = {**asdict(decision), "modo": modo}
            perfil = decision.perfil_aplicado
        medida_turno.perfil_usado = perfil
        medida_turno.puede_encadenar = bool(
            turn is not None and not (refresh or mutado or senal) and not payload.libreria_doc_ids and continuidad_remota_habilitada()
        )
        if medida_turno.puede_encadenar:
            medida_turno.alcance_remoto = sha256((contexto_negocio or "").encode()).hexdigest()
            ultimo = mensajes_previos[-1] if mensajes_previos else None
            if ultimo and ultimo.rol == "assistant":
                anterior = db.query(CopilotTurn).filter_by(
                    usuario_id=current_user.id, chat_id=chat_id, respuesta_id=ultimo.id,
                ).one_or_none()
                if anterior and not _opciones_publicas(json.loads(anterior.opciones)).get("libreria_doc_ids"):
                    estado = json.loads(anterior.opciones).get("narracion_remota")
                    if isinstance(estado, dict) and estado.get("empresa_id") == current_user.empresa_id:
                        medida_turno.anterior_remoto = estado
        from ..database import SessionLocalRO
        db_ro = SessionLocalRO()
        token_medicion = medicion.set(medida_turno)
        try:
            reply = _respuesta_senal(senal) if senal else process_copilot_chat(
                db=db_ro, 
                history=history_dicts, 
                empresa_id=current_user.empresa_id,
                model_preference=perfil,
                contexto=contexto_negocio,
                contexto_intencion=contexto_intencion,
                **({"_plan_repetir": refresh["plan_compilado"]} if refresh and refresh.get("plan_compilado") else {}),
                **({"_plan_confirmado": confirmado[0]} if confirmado else {}),
                **({"_plan_repetir": mutado} if mutado else {}),
            )
        finally:
            medicion.reset(token_medicion)
            db_ro.close()
        perfil = medida_turno.perfil_usado or perfil

        # El siguiente turno reutiliza este contrato validado, no la prosa de
        # la respuesta. Si la petición no era analítica se conserva el último
        # contrato para que «lo mismo» siga siendo interpretable.
        from ..copilot_orchestrator import analizar_intencion, restaurar_intento, serializar_intento
        from ..copilot_service import describir_interpretacion
        intento_actual, _ = (None, None) if medida_turno.contrato_plan or medida_turno.aclaracion_plan else analizar_intencion(history_dicts, contexto_intencion)
        contrato = medida_turno.contrato_plan or serializar_intento(intento_actual)
        informe = extract_signed_report_artifact(reply)
        medida_turno.ruta_semantica = router_auto.observar_ruta(medida_turno, contrato, informe, user_msg_db.contenido, contexto_intencion)
        bloques = ((informe or {}).get("vista") or {}).get("bloques") or []
        if contrato and medida_turno.ruta not in {"orientacion", "error"} and (not bloques or any(block.get("estado") in {"calculado", "sin_datos"} for block in bloques)):
            # Distinct requests can complete out of order. Serialize the context
            # update per chat and leave the contract of a newer completed turn intact.
            chat = db.query(CopilotChat).filter(CopilotChat.id == chat_id, *alcance_chat(current_user)).with_for_update().populate_existing().one_or_none()
            if chat is None:
                raise HTTPException(status_code=404, detail="Chat no encontrado")
            newer = db.query(CopilotTurn.pregunta_id).filter(
                CopilotTurn.chat_id == chat_id, CopilotTurn.pregunta_id > user_message_id, CopilotTurn.respuesta_id.is_not(None),
            ).first()
            if newer is None:
                chat.contexto_analitico = json.dumps(contrato, ensure_ascii=False)

        repeticion = {**(refresh or {"pregunta_id": user_message_id,
                                    "documentos": payload.libreria_doc_ids or [], "contexto": contexto_intencion}),
                      "modelo": perfil,
                      **({"plan_compilado": medida_turno.contrato_plan} if medida_turno.contrato_plan else {})}
        reintentos, motivo_reintento = [], None
        if perfil == "luna" and medida_turno.evidencia_fallida:
            reintentos, motivo_reintento = ["terra", "sol"], "evidencia"
        elif perfil == "luna" and medida_turno.ruta == "orientacion" and medida_turno.no_reconocida and turn:
            reintentos, motivo_reintento = ["terra", "sol"], "alcance"
        elif perfil != "sol" and informe and informe.get("vista"):
            reintentos = ["sol"]
        ejecucion = {"perfil": perfil, "reintentos": reintentos, "motivo": motivo_reintento}
        if medida_turno.respaldo_narracion:
            ejecucion["resumen_determinista"] = True
        if medida_turno.contrato_plan and medida_turno.contrato_plan.get("plan_respuesta"):
            ejecucion["interpretacion"] = describir_interpretacion(restaurar_intento(medida_turno.contrato_plan))
            ejecucion["pregunta_id"] = user_message_id
        if informe and informe.get("vista"):
            informe["repetir"] = repeticion
            informe["vista"].update(extract_signed_visuals(reply))
            if base_interactiva := interacciones.base_analitica(informe, contrato, medida_turno.ruta_semantica):
                informe["contrato_interactivo"] = base_interactiva
                informe["empresa_interactiva"] = current_user.empresa_id
                _, ui = interacciones.acciones(informe)
                informe["sugerencias"] = interacciones.sugerir(ui["candidatos"])
            reply = REPORT_MARKER_PATTERN.sub("", reply).strip() + "\n\n" + encode_report_artifact(informe)
            
        # Guardar respuesta IA
        assistant_msg_db = CopilotMessage(chat_id=chat_id, rol="assistant", contenido=reply)
        db.add(assistant_msg_db)
        db.flush()
        if turn is not None:
            turn.respuesta_id = assistant_msg_db.id
            opciones_turno = json.loads(turn.opciones)
            opciones_turno["ejecucion"] = ejecucion
            if medida_turno.origen_turno != "texto":
                opciones_turno["empresa_origen_visual"] = current_user.empresa_id
            if motivo_reintento and not (informe and informe.get("vista")):
                opciones_turno["repetir_sin_informe"] = repeticion
            if medida_turno.remoto:
                opciones_turno["narracion_remota"] = {
                    **medida_turno.remoto, "empresa_id": current_user.empresa_id,
                }
            if medida_turno.aclaracion_plan:
                opciones_turno["aclaracion_plan"] = medida_turno.aclaracion_plan
            if medida_turno.propuestas_plan:
                opciones_turno.update(propuestas_plan=medida_turno.propuestas_plan, contexto_plan=contexto_intencion)
            if medida_turno.latencia_planificador_ms is not None:
                opciones_turno["planificador_ms"] = medida_turno.latencia_planificador_ms
                opciones_turno["planificador_tramos"] = medida_turno.detalles_planificador
                opciones_turno["modelo_planificador"] = medida_turno.modelo_planificador
            if medida_turno.respaldo_narracion:
                opciones_turno["respaldo_narracion"] = medida_turno.respaldo_narracion
            turn.opciones = json.dumps(opciones_turno, sort_keys=True, ensure_ascii=False)
        message_id = assistant_msg_db.id
        guardar_medicion(db, medida_turno, user_msg_db, current_user.id, message_id, es_actualizacion=bool(refresh or payload.vista_fijada_id))
        db.commit()
        if sombra is not None:
            router_auto.persistir_sombra(sombra, db.get_bind(), user_message_id, medida_turno.empresa_id)

        content, vista = _presentar_resultado(reply) if payload.structured else (reply, None)
        return {"reply": content, "resultado": vista, "chat_id": chat_id, "message_id": message_id,
                "user_message_id": user_message_id, "pregunta": user_msg_db.contenido,
                "aclaracion": medida_turno.aclaracion_plan, "ejecucion": ejecucion}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        if user_message_id is not None:
            try:
                pregunta = db.get(CopilotMessage, user_message_id)
                if pregunta is not None:
                    medida_turno.ruta, medida_turno.no_reconocida = "error", False
                    guardar_medicion(db, medida_turno, pregunta, current_user.id, es_actualizacion=bool(refresh))
                    db.commit()
            except Exception:
                db.rollback()
        registrar_error(logger, "copilot.turno", e)
        raise HTTPException(status_code=500, detail="Error interno procesando el chat.")


def _metrica_propia(db, message_id, usuario):
    fila = (db.query(models.CopilotTurnMetrics)
            .join(CopilotMessage, CopilotMessage.id == models.CopilotTurnMetrics.respuesta_id)
            .join(CopilotChat, CopilotChat.id == CopilotMessage.chat_id)
            .filter(CopilotMessage.id == message_id, *alcance_chat(usuario),
                    models.CopilotTurnMetrics.empresa_turno_id == usuario.empresa_id)
            .one_or_none())
    if fila is None:
        raise HTTPException(status_code=404, detail="Respuesta no disponible para valoración o medición.")
    return fila


@router.put("/chat/message/{message_id}/contrato-erroneo", status_code=204, dependencies=[Depends(requiere_historial_disponible)])
@limiter.limit("20/minute")
def marcar_contrato_erroneo(request: Request, message_id: int, db: Session = Depends(get_db),
                           current_user: Usuario = Depends(get_current_user)):
    """Señal privada e idempotente: un clic por turno, sin motivos ni texto libre."""
    metrica = _metrica_propia(db, message_id, current_user)
    if metrica.empresa_turno_id != current_user.empresa_id:
        raise HTTPException(404, "Interpretación no disponible.")
    turno = db.query(CopilotTurn).filter_by(
        respuesta_id=message_id, pregunta_id=metrica.pregunta_id, usuario_id=current_user.id,
    ).with_for_update().one_or_none()
    opciones = json.loads(turno.opciones) if turno else {}
    if not (opciones.get("ejecucion") or {}).get("interpretacion"):
        raise HTTPException(404, "Interpretación no disponible.")
    if opciones.get("contrato_erroneo") is not True:
        opciones["contrato_erroneo"] = True
        turno.opciones = json.dumps(opciones, ensure_ascii=False, sort_keys=True)
        db.commit()


class OpinionCopilot(BaseModel):
    valor: Literal["bien", "mal"]
    motivo: Literal["util", "no_respondio", "cifra", "periodo", "otro"] | None = None


@router.put("/chat/message/{message_id}/opinion", dependencies=[Depends(requiere_historial_disponible)])
@limiter.limit("20/minute")
def valorar_respuesta(request: Request, message_id: int, payload: OpinionCopilot, db: Session = Depends(get_db),
                      current_user: Usuario = Depends(get_current_user)):
    fila = _metrica_propia(db, message_id, current_user)
    fila.valoracion, fila.motivo = payload.valor, payload.motivo
    db.commit()
    return payload


class PrimeraTarjetaCopilot(BaseModel):
    milisegundos: int = Field(ge=0, le=600_000)


@router.put("/chat/message/{message_id}/primera-tarjeta", status_code=204, dependencies=[Depends(requiere_historial_disponible)])
@limiter.limit("20/minute")
def anotar_primera_tarjeta(request: Request, message_id: int, payload: PrimeraTarjetaCopilot,
                          db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    fila = _metrica_propia(db, message_id, current_user)
    db.query(models.CopilotTurnMetrics).filter(
        models.CopilotTurnMetrics.pregunta_id == fila.pregunta_id,
        models.CopilotTurnMetrics.primera_tarjeta_ms.is_(None),
    ).update({"primera_tarjeta_ms": payload.milisegundos})
    db.commit()

@router.get("/chat/message/{message_id}/export", dependencies=[Depends(requiere_historial_disponible)])
def download_message_export(
    message_id: int,
    format: str = "csv",
    current_user: Usuario = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    import io
    import csv
    from fastapi.responses import StreamingResponse
    from ..database import SessionLocalRO
    from ..copilot_service import execute_sql
    
    # 1. Recuperar el mensaje asegurando que pertenece a un chat del usuario
    msg = db.query(CopilotMessage).join(CopilotChat).filter(
        CopilotMessage.id == message_id,
        CopilotMessage.rol == "assistant", *alcance_chat(current_user)
    ).first()
    
    if not msg or msg.rol != "assistant":
        raise HTTPException(status_code=404, detail="Mensaje no encontrado")

    informe = extract_signed_report_artifact(msg.contenido)
    if informe:
        if isinstance(vista := informe.get("vista"), dict) and vista.get("version") == 1:
            from ..copilot_downloads import exportar_resultado_guardado
            return exportar_resultado_guardado(vista, message_id, format)
        if "consulta_exportacion" not in informe:
            return _exportar_informe_ejecutivo(informe, message_id, format)

    # Una firma no convierte el SQL histórico en una plantilla de confianza.
    # Si hay texto antiguo, se usa exclusivamente para buscar su huella exacta.
    if informe:
        referencia = informe.get("consulta_exportacion")
        resuelta = resolver_exportacion(
            (referencia.get("id"), referencia.get("version"), referencia.get("sha256")),
            referencia.get("parametros"),
        ) if isinstance(referencia, dict) else None
    else:
        signed_export = extract_signed_sql_export(msg.contenido)
        if not signed_export:
            raise HTTPException(status_code=400, detail="Este mensaje no contiene datos exportables.")
        sql_legacy, _, query_params = signed_export
        resuelta = resolver_exportacion(referencia_legacy(sql_legacy), query_params)
    if resuelta is None:
        raise HTTPException(
            status_code=409,
            detail={"mensaje": "La consulta histórica no coincide con una plantilla aprobada o no conserva sus parámetros.",
                    "accion": "Regenerar con datos actuales", "refresh_message_id": message_id},
        )
    consulta, query_params = resuelta

    # Solo se ejecuta la cadena canónica emitida por el registro.
    db_ro = SessionLocalRO()
    try:
        with correlacion_turno():
            raw_data, error = execute_sql(db_ro, consulta, current_user.empresa_id, query_params, trusted_query=True)
        if error or not raw_data:
            raise HTTPException(status_code=500, detail="Error ejecutando la consulta original o sin datos.")
        datos_exportables = spreadsheet_records(raw_data)
            
        if format == "xlsx":
            import pandas as pd
            
            output = io.BytesIO()
            if len(raw_data) > 0:
                df = pd.DataFrame(datos_exportables)
                df.to_excel(output, index=False, engine='openpyxl')
            
            output.seek(0)
            return StreamingResponse(
                output, 
                media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", 
                headers={"Content-Disposition": f"attachment; filename=exportacion_ia_{message_id}.xlsx"}
            )
        else:
            # Default to CSV
            output = io.StringIO()
            output.write('\ufeff') # BOM (Byte Order Mark) para que Excel lea UTF-8 correctamente (tildes/ñ)
            if len(raw_data) > 0:
                writer = csv.DictWriter(output, fieldnames=datos_exportables[0].keys())
                writer.writeheader()
                for row in datos_exportables:
                    writer.writerow(row)
                    
            output.seek(0)
            return StreamingResponse(
                output, 
                media_type="text/csv", 
                headers={"Content-Disposition": f"attachment; filename=exportacion_ia_{message_id}.csv"}
            )
    finally:
        db_ro.close()
