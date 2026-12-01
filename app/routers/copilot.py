from fastapi import APIRouter, Depends, Request, UploadFile, File, HTTPException
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError, OperationalError
from pydantic import BaseModel, Field
from typing import Any, List, Literal, Optional
from datetime import datetime, timezone
from uuid import UUID
import logging
import re
import json
from ..database import get_db
from ..copilot_service import (
    process_copilot_chat,
    cleanup_old_chats,
    copilot_chat_cutoff,
    extract_signed_report_artifact,
    extract_signed_sql_export,
    encode_report_artifact,
    REPORT_MARKER_PATTERN,
    PRESENTATION_MARKER_PATTERN,
    extract_signed_visuals,
)
from ..models import Usuario, CopilotChat, CopilotMessage, CopilotTurn
from ..copilot_evidence import tarjetas_visibles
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
    history: List[ChatMessage] = Field(..., min_length=1, max_length=MAX_CHAT_CONTEXT_MESSAGES)
    # Se aceptan valores heredados mientras los clientes con caché se actualizan;
    # el servicio los normaliza a Luna, Terra o Sol antes de llamar a OpenAI.
    model_preference: Literal["luna", "terra", "sol", "fast", "thinking", "ultra_thinking"] = "terra"
    libreria_doc_ids: Optional[List[int]] = Field(default=None, max_length=MAX_LIBRERIA_DOCS_PER_QUERY)

class ChatResponse(BaseModel):
    reply: str
    chat_id: int
    message_id: int
    user_message_id: int
    resultado: dict[str, Any] | None = None
    pregunta: str | None = None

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


@router.get("/capabilities", response_model=CopilotCapabilitiesResponse)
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
        logger.error(f"[COPILOT UPLOAD] Error processing file {raw_filename}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error procesando el archivo. Comprueba que el formato sea correcto.")

def _chats_legibles(db: Session, current_user: Usuario):
    propios = CopilotChat.usuario_id == current_user.id
    alcance = propios
    if current_user.rol == "admin":
        alcance = or_(propios, and_(
            Usuario.empresa_id == current_user.empresa_id,
            Usuario.rol != "admin",
            CopilotChat.actualizado_en >= copilot_chat_cutoff(),
        ))
    # Esta consulta solo autoriza lectura. Las mutaciones y exportaciones mantienen el filtro por propietario.
    return db.query(CopilotChat, Usuario.nombre).join(CopilotChat.usuario).filter(alcance)


@router.get("/chats")
def get_chats(db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    cleanup_old_chats(db, current_user.id)
    chats = _chats_legibles(db, current_user).order_by(
        CopilotChat.actualizado_en.desc().nulls_last(), CopilotChat.id.desc(),
    ).limit(MAX_CHAT_LIST).all()
    return [
        {"id": chat.id, "titulo": chat.titulo, "actualizado_en": chat.actualizado_en,
         **({"nombre_usuario": nombre or "Usuario"} if chat.usuario_id != current_user.id else {})}
        for chat, nombre in chats
    ]

@router.post("/chats")
def create_chat(db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    new_chat = CopilotChat(usuario_id=current_user.id, titulo="Nuevo Chat")
    db.add(new_chat)
    db.commit()
    db.refresh(new_chat)
    return {"id": new_chat.id, "titulo": new_chat.titulo, "actualizado_en": new_chat.actualizado_en}

@router.get("/chats/{chat_id}")
def get_chat_history(chat_id: int, structured: bool = False, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    # El historial es persistencia de la aplicacion, no una consulta analitica
    # generada por la IA. Leerlo con la sesion normal evita depender de grants
    # RO sobre tablas de chat creadas despues de configurar DATABASE_RO_URL.
    acceso = _chats_legibles(db, current_user).filter(CopilotChat.id == chat_id).first()
    if acceso is None:
        raise HTTPException(status_code=404, detail="Chat no encontrado")
    chat, _ = acceso
    propio = chat.usuario_id == current_user.id
    mensajes = db.query(CopilotMessage, CopilotTurn).outerjoin(CopilotTurn, and_(
        CopilotTurn.pregunta_id == CopilotMessage.id,
        CopilotTurn.chat_id == chat.id,
        CopilotTurn.usuario_id == current_user.id,
    )).filter(CopilotMessage.chat_id == chat_id).order_by(
        CopilotMessage.creado_en.desc(), CopilotMessage.id.desc()
    ).limit(MAX_CHAT_HISTORY_MESSAGES).all()
    mensajes.reverse()
    history = []
    for message, turn in mensajes:
        item = {"id": message.id, "role": message.rol, "content": message.contenido, "creado_en": _fecha_mensaje_api(message.creado_en)}
        if (structured or not propio) and message.rol == "assistant":
            item["content"], vista = _presentar_resultado(message.contenido)
            if not propio:
                item["content"] = PRESENTATION_MARKER_PATTERN.sub("", item["content"]).strip()
            if vista:
                item["resultado"] = vista if propio else {**vista, "actualizable": False}
        if propio and turn is not None:
            item["request_id"] = turn.request_id
            if turn.respuesta_id is None:
                item["pending_turn"] = {"request_id": turn.request_id, **_opciones_publicas(json.loads(turn.opciones))}
        history.append(item)
    return history

@router.get("/chats/{chat_id}/export")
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
        CopilotChat.usuario_id == current_user.id,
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

@router.put("/chats/{chat_id}")
def rename_chat(chat_id: int, payload: RenameChatRequest, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    chat = db.query(CopilotChat).filter(
        CopilotChat.id == chat_id,
        CopilotChat.usuario_id == current_user.id,
    ).first()
    if not chat:
        raise HTTPException(status_code=404, detail="Chat no encontrado")
    chat.titulo = payload.titulo.strip()
    chat.actualizado_en = datetime.utcnow()
    db.commit()
    db.refresh(chat)
    return {"id": chat.id, "titulo": chat.titulo, "actualizado_en": chat.actualizado_en}

@router.delete("/chats/{chat_id}")
def delete_chat(chat_id: int, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    chat = db.query(CopilotChat).filter(CopilotChat.id == chat_id, CopilotChat.usuario_id == current_user.id).first()
    if chat:
        db.delete(chat)
        db.commit()
    return {"success": True}

_VISTA_MARKER = re.compile(r"<!-- copilot_(?:metrics|chart|visual_signature): [A-Za-z0-9+/=]+ -->")


def _presentar_resultado(content: str) -> tuple[str, dict | None]:
    informe = extract_signed_report_artifact(content)
    if not informe or not isinstance(vista := informe.get("vista"), dict) or vista.get("version") != 1:
        return content, None
    return _VISTA_MARKER.sub("", REPORT_MARKER_PATTERN.sub("", content)).strip(), {
        **vista, "tarjetas": tarjetas_visibles(vista), "actualizable": "repetir" in informe,
    }


def _opciones_publicas(options: dict) -> dict:
    return {key: options[key] for key in ("model_preference", "libreria_doc_ids", "refresh_message_id") if key in options}


def _leer_contexto_intencion(raw: str | None) -> dict:
    try:
        value = json.loads(raw or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


def _reserve_copilot_question(db: Session, payload: ChatRequest, usuario_id: int) -> tuple[CopilotChat, CopilotMessage, CopilotTurn | None]:
    """Commit the question once, including when the first send creates a chat."""
    nuevo = payload.history[-1]
    key = (usuario_id, str(payload.request_id)) if payload.request_id else None
    opciones = {
        "model_preference": payload.model_preference,
        "libreria_doc_ids": sorted(set(payload.libreria_doc_ids or [])),
        **({"refresh_message_id": payload.refresh_message_id} if payload.refresh_message_id else {}),
    }
    turn = db.get(CopilotTurn, key) if key else None
    if turn is None:
        if payload.chat_id is None:
            chat = CopilotChat(usuario_id=usuario_id, titulo=nuevo.content[:30] + "...")
            db.add(chat)
            db.flush()
        else:
            chat = db.query(CopilotChat).filter_by(id=payload.chat_id, usuario_id=usuario_id).one_or_none()
            if chat is None:
                raise HTTPException(status_code=404, detail="Chat no encontrado")
            chat.actualizado_en = datetime.utcnow()
        message = CopilotMessage(chat_id=chat.id, rol="user", contenido=nuevo.content)
        db.add(message)
        db.flush()
        if not key:
            db.commit()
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
            turn = db.get(CopilotTurn, key)
            if turn is None:
                raise

    consulta = db.query(CopilotTurn).filter_by(usuario_id=usuario_id, request_id=str(payload.request_id))
    try:
        if db.get_bind().dialect.name == "sqlite":
            # SQLite does not support row locks; use its transactional writer lock.
            consulta.update({CopilotTurn.respuesta_id: CopilotTurn.respuesta_id}, synchronize_session=False)
        turn = consulta.with_for_update(nowait=True).populate_existing().one_or_none()
    except OperationalError as error:
        if getattr(error.orig, "pgcode", getattr(error.orig, "sqlstate", None)) == "55P03" or (
            db.get_bind().dialect.name == "sqlite" and "database is locked" in str(error.orig)
        ):
            raise HTTPException(status_code=409, detail="La solicitud todavía se está procesando. Reintenta en unos segundos para recuperar la respuesta.") from error
        raise
    if turn is None:
        raise HTTPException(status_code=404, detail="Chat no encontrado")
    chat = db.query(CopilotChat).filter_by(id=turn.chat_id, usuario_id=usuario_id).one_or_none()
    message = turn.pregunta
    if chat is None or message is None:
        raise HTTPException(status_code=404, detail="Chat no encontrado")
    if payload.chat_id not in (None, chat.id) or message.contenido != nuevo.content or _opciones_publicas(json.loads(turn.opciones)) != opciones:
        raise HTTPException(status_code=409, detail="Esta solicitud ya identifica otra pregunta o configuración. Envía los cambios como una pregunta nueva.")
    return chat, message, turn


@router.post("/chat", response_model=ChatResponse)
@limiter.limit("5/minute")
def copilot_chat(request: Request, payload: ChatRequest, db: Session = Depends(get_db), current_user: Usuario = Depends(get_current_user)):
    try:
        refresh = None
        if payload.refresh_message_id:
            if not payload.request_id or not payload.chat_id:
                raise HTTPException(status_code=422, detail="Para actualizar, indica la conversación y un identificador de solicitud.")
            original = db.query(CopilotMessage).join(CopilotChat).filter(
                CopilotMessage.id == payload.refresh_message_id, CopilotMessage.rol == "assistant",
                CopilotMessage.chat_id == payload.chat_id, CopilotChat.usuario_id == current_user.id,
            ).one_or_none()
            if original is None:
                raise HTTPException(status_code=404, detail="Resultado no encontrado en esta conversación.")
            old_report = extract_signed_report_artifact(original.contenido)
            refresh = (old_report or {}).get("repetir")
            if not refresh:
                raise HTTPException(status_code=409, detail="Este resultado antiguo no guarda su consulta original; vuelve a enviarla desde el chat.")
            prompt = db.query(CopilotMessage).filter_by(id=refresh["pregunta_id"], chat_id=original.chat_id, rol="user").one_or_none()
            if prompt is None:
                raise HTTPException(status_code=409, detail="No está disponible la pregunta original.")
            payload = payload.model_copy(update={
                "history": [ChatMessage(role="user", content=prompt.contenido)],
                "model_preference": refresh["modelo"], "libreria_doc_ids": refresh["documentos"],
            })
        if payload.libreria_doc_ids:
            comprobar_secciones(current_user, db, "libreria")
        chat, user_msg_db, turn = _reserve_copilot_question(db, payload, current_user.id)
        chat_id, user_message_id = chat.id, user_msg_db.id
        if turn is not None and turn.respuesta_id is not None:
            saved = turn.respuesta
            content, vista = _presentar_resultado(saved.contenido) if payload.structured else (saved.contenido, None)
            return {"reply": content, "resultado": vista, "chat_id": chat_id, "message_id": saved.id, "user_message_id": user_message_id, "pregunta": user_msg_db.contenido}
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
                logger.warning(f"Error cargando docs LibrerIA: {e_lib}")

        # DB RO para queries analíticas de la IA
        if refresh:
            contexto_intencion = refresh["contexto"]
        elif turn is not None:
            # Older pending turns did not save their starting context. Use their
            # preceding messages, never the contract from a newer turn.
            contexto_intencion = json.loads(turn.opciones).get("contexto_base", {})
        else:
            contexto_intencion = _leer_contexto_intencion(chat.contexto_analitico)
        from ..database import SessionLocalRO
        db_ro = SessionLocalRO()
        try:
            reply = process_copilot_chat(
                db=db_ro, 
                history=history_dicts, 
                empresa_id=current_user.empresa_id,
                model_preference=payload.model_preference,
                contexto=contexto_negocio,
                contexto_intencion=contexto_intencion,
            )
        finally:
            db_ro.close()

        # El siguiente turno reutiliza este contrato validado, no la prosa de
        # la respuesta. Si la petición no era analítica se conserva el último
        # contrato para que «lo mismo» siga siendo interpretable.
        from ..copilot_orchestrator import analizar_intencion, serializar_intento
        intento_actual, _ = analizar_intencion(history_dicts, contexto_intencion)
        informe = extract_signed_report_artifact(reply)
        bloques = ((informe or {}).get("vista") or {}).get("bloques") or []
        if intento_actual and (not bloques or any(block.get("estado") in {"calculado", "sin_datos"} for block in bloques)):
            # Distinct requests can complete out of order. Serialize the context
            # update per chat and leave the contract of a newer completed turn intact.
            chat = db.query(CopilotChat).filter_by(id=chat_id, usuario_id=current_user.id).with_for_update().populate_existing().one_or_none()
            if chat is None:
                raise HTTPException(status_code=404, detail="Chat no encontrado")
            newer = db.query(CopilotTurn.pregunta_id).filter(
                CopilotTurn.chat_id == chat_id, CopilotTurn.pregunta_id > user_message_id, CopilotTurn.respuesta_id.is_not(None),
            ).first()
            if newer is None:
                chat.contexto_analitico = json.dumps(serializar_intento(intento_actual), ensure_ascii=False)

        if informe and informe.get("vista"):
            informe["repetir"] = refresh or {"pregunta_id": user_message_id, "modelo": payload.model_preference,
                                              "documentos": payload.libreria_doc_ids or [], "contexto": contexto_intencion}
            informe["vista"].update(extract_signed_visuals(reply))
            reply = REPORT_MARKER_PATTERN.sub("", reply).strip() + "\n\n" + encode_report_artifact(informe)
            
        # Guardar respuesta IA
        assistant_msg_db = CopilotMessage(chat_id=chat_id, rol="assistant", contenido=reply)
        db.add(assistant_msg_db)
        db.flush()
        if turn is not None:
            turn.respuesta_id = assistant_msg_db.id
        message_id = assistant_msg_db.id
        db.commit()

        content, vista = _presentar_resultado(reply) if payload.structured else (reply, None)
        return {"reply": content, "resultado": vista, "chat_id": chat_id, "message_id": message_id, "user_message_id": user_message_id, "pregunta": user_msg_db.contenido}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"[COPILOT CHAT] Error procesando chat: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error interno procesando el chat.")

@router.get("/chat/message/{message_id}/export")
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
        CopilotChat.usuario_id == current_user.id
    ).first()
    
    if not msg or msg.rol != "assistant":
        raise HTTPException(status_code=404, detail="Mensaje no encontrado")

    informe = extract_signed_report_artifact(msg.contenido)
    if informe:
        if isinstance(vista := informe.get("vista"), dict) and vista.get("version") == 1:
            from ..copilot_downloads import exportar_resultado_guardado
            return exportar_resultado_guardado(vista, message_id, format)
        return _exportar_informe_ejecutivo(informe, message_id, format)
        
    # 2. Extraer el SQL firmado
    signed_export = extract_signed_sql_export(msg.contenido)
    if not signed_export:
        raise HTTPException(status_code=400, detail="Este mensaje no contiene datos exportables.")
    sql_query, trusted_query, query_params = signed_export
    parametros_requeridos = set(re.findall(r":([A-Za-z_][A-Za-z0-9_]*)", sql_query)) - {"empresa_id"}
    if parametros_requeridos and not query_params:
        raise HTTPException(
            status_code=409,
            detail="Esta respuesta se generó antes de guardar los parámetros de exportación. Repite la consulta para descargarla.",
        )
        
    # 3. Re-ejecutar SQL en read-only
    db_ro = SessionLocalRO()
    try:
        raw_data, error = execute_sql(
            db_ro,
            sql_query,
            current_user.empresa_id,
            query_params,
            trusted_query=trusted_query,
        )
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
