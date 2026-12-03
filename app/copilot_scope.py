"""Alcance del historial. Si no consta el origen no se lee ni se escribe."""
from fastapi import Depends, HTTPException, Request
from sqlalchemy import inspect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .database import get_db
from .models import CopilotChat, Usuario


def origen_disponible(inspector) -> bool:
    if not inspector.has_table("copilot_chats"):
        return False
    return any(c["name"] == "empresa_id" and not c["nullable"]
               for c in inspector.get_columns("copilot_chats"))


def requiere_historial_disponible(request: Request, db: Session = Depends(get_db)):
    # La aplicación principal ya comprobó el esquema en el arranque. Los
    # routers montados aisladamente (p. ej. tests) usan su propia conexión.
    estado = getattr(request.app.state, "esquema_disponible", None)
    try:
        disponible = estado["copilot"] if estado is not None else origen_disponible(inspect(db.connection()))
    except SQLAlchemyError:
        disponible = False
    if not disponible:
        raise HTTPException(503, "Historial de Copilot no disponible hasta verificar su empresa de origen.")


def alcance_chat(usuario):
    return (CopilotChat.usuario_id == usuario.id, CopilotChat.empresa_id == usuario.empresa_id)


def comprobar_empresa_activa(db: Session, usuario, *, bloquear: bool = True):
    """Revalida una identidad tomada antes de delegar trabajo o confirmar una reserva."""
    consulta = db.query(Usuario.empresa_id).filter(Usuario.id == usuario.id)
    if bloquear:
        consulta = consulta.with_for_update(read=True)
    empresa = consulta.scalar()
    if empresa is None or empresa != usuario.empresa_id:
        raise HTTPException(404, "El historial no está disponible en esta sesión.")
