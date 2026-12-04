"""Registro de SQL interno. Las plantillas históricas nunca se registran desde un mensaje."""

import hashlib
import re
from datetime import date
from types import MappingProxyType


def canonico(sql: str) -> str:
    # No normalizar espacios internos: pueden formar parte de un literal SQL.
    return sql.replace("\r\n", "\n").strip()


def hash_sql(sql: str) -> str:
    return hashlib.sha256(canonico(sql).encode("utf-8")).hexdigest()


_EMISOR = object()


class ConsultaRegistrada(str):
    """Cadena inmutable emitida por el registro; str ordinario no es ejecutable."""

    def __new__(cls, emisor, plantilla, version, sql):
        if emisor is not _EMISOR:
            raise TypeError("Solo el registro puede emitir consultas")
        query = super().__new__(cls, canonico(sql))
        object.__setattr__(query, "plantilla", plantilla)
        object.__setattr__(query, "version", version)
        return query

    def __setattr__(self, _name, _value):
        raise AttributeError("Consulta inmutable")

    @property
    def digest(self):
        return hash_sql(self)


_INTERNAS = MappingProxyType(dict.fromkeys((
    "copilot.kpi_ventas", "copilot.kpi_clientes", "copilot.multidimensional",
    "copilot.financiero", "copilot.ultimo_dato", "copilot.dossier", "copilot.semantica",
    "copilot.marco.resumen", "copilot.marco.arbol", "copilot.marco.stock",
    "copilot.marco.extras", "copilot.marco.posicion",
    "copilot.marco.desglose", "copilot.marco.serie", "copilot.marco.margen", "copilot.marco.inventario",
    "copilot.marco.corte_stock",
), 1))


def consulta_interna(plantilla: str, sql_compilado: str) -> ConsultaRegistrada:
    """Solo para callsites revisados que componen SQL desde el código."""
    return ConsultaRegistrada(_EMISOR, plantilla, _INTERNAS[plantilla], sql_compilado)


# Compatibilidad explícita: ID/versión y SQL literal revisado. No añadir SQL
# leído de copilot_messages. Una edición requiere una nueva versión.
_VENTAS_HISTORICAS_V1 = "\n".join((
    "SELECT COALESCE(SUM(vh.ingreso_total), 0) AS ventas_eur,",
    "                          COUNT(DISTINCT vh.producto_id) AS productos,",
    "                          MIN(vh.fecha_venta) AS fecha_minima_actual,",
    "                          MAX(vh.fecha_venta) AS fecha_maxima_actual,",
    "                          COUNT(DISTINCT vh.fecha_venta) AS dias_con_registros_actual",
    "                   FROM ventas_historicas vh",
    "                   JOIN productos p ON p.id = vh.producto_id",
    *(" " * 19,) * 3,
    "                   WHERE p.empresa_id = :empresa_id",
    "                  AND vh.fecha_venta BETWEEN :fecha_inicio AND :fecha_fin",
))
_EXPORTABLES = MappingProxyType({
    ("catalogo.skus", 1): ConsultaRegistrada(
        _EMISOR, "catalogo.skus", 1,
        "SELECT p.sku FROM productos p WHERE p.empresa_id = :empresa_id",
    ),
    ("ventas.total_periodo", 1): ConsultaRegistrada(
        _EMISOR, "ventas.total_periodo", 1, _VENTAS_HISTORICAS_V1,
    ),
})
_POR_HASH = MappingProxyType({consulta.digest: clave for clave, consulta in _EXPORTABLES.items()})


def referencia_legacy(sql: str):
    clave = _POR_HASH.get(hash_sql(sql))
    return (*clave, _EXPORTABLES[clave].digest) if clave else None


def resolver_exportacion(referencia, parametros):
    if not referencia or not isinstance(parametros, dict):
        return None
    plantilla, version, digest = referencia
    if not isinstance(plantilla, str) or type(version) is not int or not isinstance(digest, str):
        return None
    consulta = _EXPORTABLES.get((plantilla, version))
    if consulta is None or consulta.digest != digest:
        return None
    requeridos = set(re.findall(r":([A-Za-z_][A-Za-z0-9_]*)", consulta)) - {"empresa_id"}
    # La empresa proviene de la autenticación, no del mensaje.
    parametros = {clave: valor for clave, valor in parametros.items() if clave != "empresa_id"}
    if set(parametros) != requeridos:
        return None
    if plantilla == "ventas.total_periodo":
        try:
            parametros = {clave: date.fromisoformat(valor) for clave, valor in parametros.items()}
        except (ValueError, TypeError):
            return None
        if parametros["fecha_inicio"] > parametros["fecha_fin"]:
            return None
    return consulta, parametros
