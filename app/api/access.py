from fastapi import Depends, HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .deps import get_current_user
from ..database import get_db
from ..models import Usuario, UsuarioPermisos


SECCIONES = {
    "dashboard": "Dashboard",
    "sales": "Ventas",
    "inventory": "Intelligence ABCXYZ",
    "forecast": "Predicción Demanda",
    "copilot": "AI Copilot",
    "ai-control": "Control IA",
    "marginalidad": "Marginalidad",
    "integrations": "Data Engineering",
    "import-guide": "Guía de Importación",
    "libreria": "LibrerIA",
    "powerbi": "Power BI Services",
}
CLIENTE_PREDETERMINADO = tuple(k for k in SECCIONES if k not in {"integrations", "forecast", "import-guide"})


def secciones_efectivas(usuario: Usuario, db: Session) -> list[str]:
    if usuario.rol == "admin":
        return list(SECCIONES)
    try:
        fila = db.get(UsuarioPermisos, usuario.id)
    except SQLAlchemyError as error:
        raise HTTPException(503, "No se pudieron comprobar los permisos.") from error
    permisos = fila.secciones if fila is not None and isinstance(fila.secciones, list) else []
    return [k for k in SECCIONES if k in permisos]


def comprobar_secciones(usuario: Usuario, db: Session, *secciones: str) -> None:
    if not any(k in secciones_efectivas(usuario, db) for k in secciones):
        raise HTTPException(403, "No tienes acceso a esta sección.")


def requiere_seccion(*secciones: str):
    if not secciones or any(k not in SECCIONES for k in secciones):
        raise ValueError("Sección de acceso desconocida")

    def verificar(usuario: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
        comprobar_secciones(usuario, db, *secciones)
        return usuario

    return verificar
