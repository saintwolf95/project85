"""Los mensajes y tracebacks de excepciones externas pueden contener datos."""

from contextlib import contextmanager
from contextvars import ContextVar
import logging
import re
from uuid import UUID, uuid4
from .copilot_query_registry import hash_sql


_correlacion = ContextVar("diagnostico_correlacion", default=None)


@contextmanager
def correlacion_turno(request_id=None):
    try:
        identificador = str(UUID(str(request_id)))
    except (ValueError, TypeError):
        identificador = str(uuid4())
    token = _correlacion.set(identificador)
    try:
        yield
    finally:
        _correlacion.reset(token)


def registrar_error(logger, operacion, error, *, plantilla=None, nivel=logging.ERROR):
    original = getattr(error, "orig", None) or error
    sqlstate = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
    if not isinstance(sqlstate, str) or not re.fullmatch(r"[A-Z0-9]{5}", sqlstate):
        sqlstate = "-"
    if not isinstance(plantilla, str) or not re.fullmatch(r"[a-f0-9]{64}", plantilla):
        sentencia = getattr(error, "statement", None)
        plantilla = hash_sql(sentencia) if isinstance(sentencia, str) else "-"
    logger.log(nivel, "%s tipo=%s sqlstate=%s correlacion=%s plantilla_sha256=%s",
               operacion, type(error).__name__, sqlstate, _correlacion.get() or str(uuid4()), plantilla)
