"""Canal opcional del turno: nunca modifica sus resultados ni habilita SQL."""
from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import Lock
from typing import Callable


@dataclass
class CanalCopilot:
    enviar: Callable[[str, dict], None]
    bloque: int = 0
    lock: Lock = field(default_factory=Lock)


canal = ContextVar("copilot_eventos", default=None)


def emitir(evento: str, **datos):
    if activo := canal.get():
        activo.enviar(evento, datos)


def ejecutar_etapa(nombre, consulta, fallo=lambda resultado: False):
    activo = canal.get()
    if activo is None:
        return consulta()
    with activo.lock:
        activo.bloque += 1
        detalles = {"id": activo.bloque, "nombre": nombre}
        emitir("block_started", **detalles)
    try:
        datos = consulta()
    except Exception:
        emitir("block_failed", **detalles)
        raise
    emitir("block_failed" if fallo(datos) else "block_done", **detalles)
    return datos


def narracion_parcial(texto):
    if texto:
        emitir("narrative_delta", texto=texto)
