from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from ..api.access import CLIENTE_PREDETERMINADO, SECCIONES, secciones_efectivas
from ..api.deps import get_current_active_admin, get_current_user
from ..database import get_db
from ..models import Empresa, Usuario, UsuarioPermisos, UsuarioPermisosEvento


router = APIRouter(prefix="/access", tags=["Accesos"])


class PermisosRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    secciones: list[str] = Field(max_length=len(SECCIONES))


class VincularRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    uid: UUID
    email: str = Field(min_length=3, max_length=254)
    nombre: str = Field(min_length=1, max_length=120)


def perfil(usuario: Usuario, db: Session) -> dict:
    return {"id": usuario.id, "nombre": usuario.nombre, "email": usuario.email,
            "es_admin": usuario.rol == "admin", "secciones": secciones_efectivas(usuario, db)}


@router.get("/me")
def acceso_actual(usuario: Usuario = Depends(get_current_user), db: Session = Depends(get_db)):
    empresa = db.get(Empresa, usuario.empresa_id)
    return {**perfil(usuario, db), "empresa": empresa.nombre if empresa else "", "empresa_id": usuario.empresa_id}


@router.get("/users")
def listar_usuarios(admin: Usuario = Depends(get_current_active_admin), db: Session = Depends(get_db)):
    usuarios = db.query(Usuario).filter(Usuario.empresa_id == admin.empresa_id).order_by(Usuario.nombre, Usuario.id)
    return {"usuarios": [perfil(usuario, db) for usuario in usuarios],
            "catalogo": [{"id": k, "nombre": v} for k, v in SECCIONES.items()]}


def _correo_supabase(db: Session, uid: UUID) -> str | None:
    # Consulta por UID exclusivamente; no se modifican las tablas de Supabase Auth.
    if db.get_bind().dialect.name != "postgresql":
        raise HTTPException(503, "La vinculación requiere la base de datos de Supabase.")
    try:
        # Refuse onboarding if PostgREST's web roles could bypass the app.
        # Treat table/column grants conservatively even if RLS might narrow them.
        acceso_directo = db.execute(text("""
            SELECT EXISTS (
                SELECT 1 FROM pg_roles AS r
                CROSS JOIN (VALUES
                    ('usuarios', true), ('usuario_permisos', true), ('usuario_permisos_eventos', true),
                    ('ventas_historicas', false), ('inventario_historico', false), ('inventario_snapshot', false),
                    ('productos', false), ('clientes', false), ('producto_metricas', false)
                ) AS tablas(nombre, privada)
                JOIN pg_namespace n ON n.nspname = 'public'
                JOIN pg_class c ON c.relnamespace = n.oid AND c.relname = tablas.nombre
                WHERE r.rolname IN ('anon', 'authenticated')
                  AND (has_any_column_privilege(r.oid, c.oid, 'INSERT, UPDATE, REFERENCES')
                       OR has_table_privilege(r.oid, c.oid, 'DELETE, TRUNCATE, TRIGGER')
                       OR (tablas.privada AND has_any_column_privilege(r.oid, c.oid, 'SELECT')))
            )
        """)).scalar_one()
        if acceso_directo:
            raise HTTPException(503, "No se puede vincular el cliente: hay permisos directos de Supabase que deben revisarse primero.")
        return db.execute(text("""
            SELECT email FROM auth.users
            WHERE id = CAST(:uid AS uuid) AND deleted_at IS NULL
        """), {"uid": str(uid)}).scalar_one_or_none()
    except SQLAlchemyError as error:
        raise HTTPException(503, "No se pudo verificar la identidad en Supabase.") from error


def _guardar_permisos(db: Session, admin: Usuario, usuario: Usuario, nuevos: list[str]):
    anteriores = secciones_efectivas(usuario, db)
    fila = db.get(UsuarioPermisos, usuario.id)
    if fila is None:
        db.add(UsuarioPermisos(usuario_id=usuario.id, secciones=nuevos))
    else:
        fila.secciones = nuevos
    db.add(UsuarioPermisosEvento(empresa_id=admin.empresa_id, actor_id=admin.id, usuario_id=usuario.id,
                                 anterior=anteriores, nuevo=nuevos))


@router.post("/users", status_code=201)
def vincular_usuario(payload: VincularRequest, admin: Usuario = Depends(get_current_active_admin), db: Session = Depends(get_db)):
    email = _correo_supabase(db, payload.uid)
    if not email or email.casefold() != payload.email.casefold():
        raise HTTPException(422, "El UID y el correo no coinciden con un usuario de Supabase.")
    usuario = Usuario(empresa_id=admin.empresa_id, supabase_uid=str(payload.uid), email=email,
                      nombre=payload.nombre, rol="cliente")
    try:
        db.add(usuario)
        db.flush()
        _guardar_permisos(db, admin, usuario, list(CLIENTE_PREDETERMINADO))
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(409, "La identidad ya está vinculada a la aplicación.") from error
    return perfil(usuario, db)


@router.put("/users/{usuario_id}")
def actualizar_permisos(usuario_id: int, payload: PermisosRequest,
                         admin: Usuario = Depends(get_current_active_admin), db: Session = Depends(get_db)):
    if any(k not in SECCIONES for k in payload.secciones):
        raise HTTPException(422, "Hay una sección desconocida.")
    usuario = db.query(Usuario).filter(Usuario.id == usuario_id, Usuario.empresa_id == admin.empresa_id).with_for_update().one_or_none()
    if usuario is None:
        raise HTTPException(404, "Usuario no encontrado.")
    if usuario.rol == "admin":
        raise HTTPException(409, "El acceso de los administradores no se modifica desde este panel.")
    _guardar_permisos(db, admin, usuario, [k for k in SECCIONES if k in payload.secciones])
    db.commit()
    return perfil(usuario, db)
