"""Traduce decisiones tipadas a rutas de confianza. No construye SQL."""
from calendar import monthrange
from datetime import date, timedelta
from difflib import SequenceMatcher
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from .copilot_business_tools import METRIC_DICTIONARY
from .copilot_orchestrator import (
    DIMENSIONES_MULTIPLES, IntentoSemantico, _periodo_interanual_equivalente,
    normalizar_texto, resolver_periodo_anterior, restaurar_intento,
)
from .models import Cliente, Producto, VentaHistorica

METRICAS = {
    "ventas_eur": ("ventas", "facturación", "euros facturados"),
    "ventas_unidades": ("unidades", "piezas"),
    "margen_eur": ("MG", "margen bruto"),
    "mgd_eur": ("MGD", "margen destino"),
    "margen_pct": ("% MG", "porcentaje de margen bruto"),
    "mgd_pct": ("% MGD", "porcentaje de margen destino"),
    "clientes_activos": ("clientes compradores", "clientes activos"),
}
DIMENSIONES = {
    "cliente": ("cliente", "cuenta compradora"),
    "tipo_cliente": ("tipo de cliente", "segmento de clientes"),
    "familia": ("familia", "categoría de producto"),
    "marca": ("marca", "fabricante"),
    "familia_marca": ("familia/marca",),
    "seccion": ("sección", "subcategoría operativa"),
    "product_manager": ("product manager", "PM"),
    "sku": ("sku", "artículo", "referencia"),
    "comercial_cliente": ("comercial asignado", "responsable de la cuenta"),
    "comercial_factura": ("comercial de factura", "vendedor en factura"),
    "kd": ("kit digital", "KD"),
    "mes": ("mes", "mensual"),
}
assert set(DIMENSIONES) == DIMENSIONES_MULTIPLES
CATALOGOS = {
    **{k: (Producto, getattr(Producto, k), k) for k in (
        "familia", "marca", "familia_marca", "seccion", "product_manager", "sku")},
    "cliente": (Cliente, Cliente.cliente_pk, "cliente_pk"),
    "tipo_cliente": (Cliente, Cliente.tipo_cliente, "tipo_cliente"),
    "comercial_cliente": (Cliente, Cliente.comercial_cliente, "comercial_cliente"),
    "comercial_factura": (VentaHistorica, VentaHistorica.comercial_factura, "comercial_factura"),
    "kd": (VentaHistorica, VentaHistorica.kd, "kd"),
}
Metrica = Literal[tuple(METRICAS)]
Dimension = Literal[tuple(DIMENSIONES)]
CampoFiltro = Literal[tuple(CATALOGOS)]
Tipo = Literal["kpi", "ranking", "desglose", "serie", "puente", "gerencial", "subidas_caidas"]
Direccion = Literal["subidas", "caidas", "ambas"]


class Contrato(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Agrupacion(Contrato):
    dimension: Dimension
    limite: Annotated[int, Field(ge=1, le=50)] | None
    orden: Literal["asc", "desc"] | None
    criterio: Literal[tuple(METRICAS) + ("variacion_eur",)] | None


class Periodo(Contrato):
    tipo: Literal["fechas", "fy", "ultimos_n_dias", "mes", "ytd_fiscal"]
    desde: date | None
    hasta: date | None
    anio: Annotated[int, Field(ge=1900, le=2198)] | None
    mes: Annotated[int, Field(ge=1, le=12)] | None
    dias: Annotated[int, Field(ge=1, le=366)] | None
    corte: Literal["hoy", "ultimo_dato"] | None


class Comparacion(Contrato):
    tipo: Literal["ninguna", "yoy", "periodo_anterior", "fy_vs_fy", "explicita"]
    desde: date | None
    hasta: date | None
    ejercicio: Annotated[int, Field(ge=1900, le=2198)] | None


class Filtro(Contrato):
    dimension: CampoFiltro
    operador: Literal["in", "not_in"]
    valores: Annotated[list[Annotated[str, Field(min_length=1, max_length=160)]], Field(min_length=1, max_length=20)]


class Duda(Contrato):
    campo: Literal["comercial", "periodo", "metrica", "comparacion", "filtro"]


class FueraDeAlcance(Contrato):
    motivo: Literal["no_analitica", "dato_no_disponible", "operacion_no_disponible"]


class PlanSemantico(Contrato):
    modo: Literal["nuevo", "seguimiento"]
    metricas: Annotated[list[Metrica], Field(min_length=1, max_length=4)] | None
    agrupaciones: Annotated[list[Agrupacion], Field(max_length=8)] | None
    periodo: Periodo | None
    comparacion: Comparacion | None
    filtros: Annotated[list[Filtro], Field(max_length=8)] | None
    tipo_respuesta: Tipo | None
    direccion: Direccion | None
    ambiguedades: Annotated[list[Duda], Field(max_length=4)]
    fuera_de_alcance: FueraDeAlcance | None


def _catalogo(db, empresa_id, dimension):
    tabla, columna, _ = CATALOGOS[dimension]
    columnas = [columna, Cliente.nombre] if dimension == "cliente" else [columna]
    stmt = select(*columnas).where(columna.is_not(None)).distinct()
    if tabla is VentaHistorica:
        stmt = stmt.join(Producto, Producto.id == VentaHistorica.producto_id).where(Producto.empresa_id == empresa_id)
    else:
        stmt = stmt.where(tabla.empresa_id == empresa_id)
    return db.execute(stmt.order_by(columna)).yield_per(500)


def esquema_semantico(db=None, empresa_id=None):
    """Esquema de herramienta, más catálogo privado opcional para uso interno.

    El resultado con catálogos no se envía al proveedor ni se expone por HTTP.
    """
    schema = PlanSemantico.model_json_schema()
    schema["description"] = (
        f"Métricas y sinónimos: {METRICAS}. Dimensiones y sinónimos: {DIMENSIONES}. "
        + " ".join(item["definition"] for item in METRIC_DICTIONARY)
    )
    if db is not None and empresa_id is not None:
        enum = {dim: sorted({str(r[0]) for r in _catalogo(db, empresa_id, dim)}) for dim in CATALOGOS}
        schema["x-catalogos-privados"] = {
            dim: {"type": "string", "enum": valores} for dim, valores in enum.items()
        }
    return schema


def ultimo_dato(db, empresa_id):
    return db.scalar(select(func.max(VentaHistorica.fecha_venta)).join(
        Producto, Producto.id == VentaHistorica.producto_id).where(Producto.empresa_id == empresa_id))


class PlanInvalido(ValueError):
    """Código saneado para el único reintento."""


class NoImplementado(PlanInvalido):
    pass


class Aclaracion(Exception):
    def __init__(self, campo, candidatos=(), dimension=None):
        self.campo, self.candidatos, self.dimension = campo, candidatos, dimension
        self.repropuestas = []


def resolver_valor_catalogo(db, empresa_id, dimension, solicitado):
    """Devuelve un único valor exacto; las similitudes requieren confirmación."""
    buscado = normalizar_texto(solicitado)
    exactos, similares = {}, []
    for row in _catalogo(db, empresa_id, dimension):
        valor = str(row[0])
        texto = str(row[1] or valor) if dimension == "cliente" else valor
        if solicitado == valor:
            return valor
        opciones = (normalizar_texto(valor), normalizar_texto(texto))
        if buscado in opciones:
            exactos[valor] = texto
        elif len(buscado) >= 3:
            score = max(SequenceMatcher(None, buscado, o, autojunk=False).ratio() for o in opciones)
            # Al comparar el valor completo, una palabra suelta compartida no
            # basta para sugerir una categoría no relacionada.
            if score >= .72:
                similares.append((score, texto, valor))
                similares = sorted(similares, key=lambda x: (-x[0], x[1], x[2]))[:3]
    if len(exactos) == 1:
        return next(iter(exactos))
    candidatos = tuple((f"{nombre} ({valor})" if nombre != valor else valor, valor)
                       for valor, nombre in (sorted(exactos.items())[:3] if exactos
                                               else [(v, t) for _, t, v in similares]))
    raise Aclaracion("filtro", candidatos, dimension)


def _rango(periodo, hoy, ultimo):
    if periodo.corte == "ultimo_dato" and ultimo is None:
        raise Aclaracion("periodo")
    corte = min(hoy, ultimo) if periodo.corte == "ultimo_dato" and ultimo else hoy
    t = periodo.tipo
    requeridos = {
        "fechas": {"desde", "hasta"}, "fy": set(), "mes": set(),
        "ultimos_n_dias": {"dias"}, "ytd_fiscal": set(),
    }[t]
    permitidos = requeridos | {"fy": {"anio"}, "mes": {"anio", "mes", "corte"},
                              "ytd_fiscal": {"corte"}, "ultimos_n_dias": {"corte"}, "fechas": set()}[t]
    campos = set(periodo.model_dump(exclude_none=True)) - {"tipo"}
    if not requeridos <= campos <= permitidos or (t == "mes" and periodo.mes is None and periodo.anio is not None):
        raise PlanInvalido("periodo.campos_incompatibles")
    if t == "fechas":
        return "rango", periodo.desde, periodo.hasta
    if t == "ultimos_n_dias":
        return "rango", corte - timedelta(days=periodo.dias - 1), corte
    fiscal = periodo.anio or (corte.year if corte.month >= 5 else corte.year - 1)
    if t == "fy":
        return "anio_fiscal", date(fiscal, 5, 1), date(fiscal + 1, 4, 30)
    if t == "ytd_fiscal":
        return "anio_fiscal_actual", date(fiscal, 5, 1), corte
    y = periodo.anio or corte.year
    m = periodo.mes or corte.month
    return "mes_actual" if periodo.mes is None else "rango", date(y, m, 1), (
        corte if periodo.mes is None or periodo.corte and (y, m) == (corte.year, corte.month) else date(y, m, monthrange(y, m)[1]))


def compilar_plan(plan, db, empresa_id, anterior, hoy, ultimo):
    """Devuelve el contrato ejecutable y el diff real sobre el estado previo."""
    base = restaurar_intento(anterior) if plan.modo == "seguimiento" else None
    if plan.modo == "seguimiento" and not base:
        raise Aclaracion("periodo")
    if plan.ambiguedades:
        raise Aclaracion(plan.ambiguedades[0].campo)
    if plan.fuera_de_alcance:
        raise NoImplementado("la consulta solicitada queda fuera del análisis de ventas")
    if base and base.tipo not in {"ventas", "rentabilidad"}:
        raise NoImplementado("el seguimiento de esta vista")
    metricas = tuple(plan.metricas or (base.metricas_solicitadas or (base.medida,) if base else ()))
    if not metricas:
        raise Aclaracion("metrica")
    if not set(metricas) <= METRICAS.keys() or "clientes_activos" in metricas:
        raise NoImplementado("esa métrica en el planificador")
    if len(set(metricas)) != len(metricas):
        raise PlanInvalido("metricas.duplicadas")
    if plan.periodo:
        periodo, ini, fin = _rango(plan.periodo, hoy, ultimo)
    else:
        periodo, ini, fin = (base.periodo, base.fecha_inicio, base.fecha_fin) if base else (None, None, None)
    if not ini or not fin:
        raise Aclaracion("periodo")
    if ini.year < 1900 or fin.year > 2199 or fin < ini:
        raise PlanInvalido("periodo.rango_invalido")

    agr = plan.agrupaciones
    dims = tuple(g.dimension for g in agr) if agr is not None else (
        base.dimensiones or ((base.agrupacion,) if base.agrupacion else ()) if base else ())
    if len(set(dims)) != len(dims) or not set(dims) <= DIMENSIONES.keys():
        raise PlanInvalido("agrupaciones.invalidas_o_duplicadas")
    limites = {g.dimension: g.limite for g in agr if g.limite is not None} if agr is not None else dict(base.limites_dimensiones) if base else {}
    ordenes = {g.dimension: g.orden for g in agr if g.orden is not None} if agr is not None else dict(base.ordenes_dimensiones) if base else {}
    if base and dims and agr is None and len(dims) == 1 and not base.dimensiones:
        if base.limite:
            limites[dims[0]] = base.limite
        ordenes[dims[0]] = base.orden
    tipo = plan.tipo_respuesta or (base.plan_respuesta if base else None) or ("desglose" if dims else "kpi")
    direccion = plan.direccion or (base.plan_direccion if base and tipo == base.plan_respuesta else None)
    comp = plan.comparacion.tipo if plan.comparacion else (base.plan_comparacion if base else None) or (
        "explicita" if base and base.comparacion else "ninguna")
    pre_ini = pre_fin = None
    if plan.comparacion:
        c = plan.comparacion
        esperados = {"explicita": {"desde", "hasta"}, "fy_vs_fy": {"ejercicio"}}.get(comp, set())
        if set(c.model_dump(exclude_none=True)) - {"tipo"} != esperados:
            raise PlanInvalido("comparacion.campos_incompatibles")
        if comp == "explicita":
            pre_ini, pre_fin = c.desde, c.hasta
        if comp == "fy_vs_fy":
            if periodo != "anio_fiscal":
                raise NoImplementado("comparar un tramo parcial con un ejercicio completo")
            pre_ini, pre_fin = date(c.ejercicio, 5, 1), date(c.ejercicio + 1, 4, 30)
    elif base and comp in {"fy_vs_fy", "explicita"}:
        if plan.periodo and (ini, fin) != (base.fecha_inicio, base.fecha_fin):
            raise Aclaracion("comparacion")
        pre_ini, pre_fin = base.fecha_inicio_comparacion, base.fecha_fin_comparacion
    if comp == "yoy":
        pre_ini, pre_fin = _periodo_interanual_equivalente(ini, fin)
    elif comp == "periodo_anterior":
        if plan.periodo and plan.periodo.tipo == "mes" and plan.periodo.mes is not None:
            periodo = "mes_explicito"
            pre_fin = ini - timedelta(days=1)
            pre_ini = pre_fin.replace(day=1)
        else:
            pre_ini, pre_fin = resolver_periodo_anterior(periodo, ini, fin)
    if comp != "ninguna" and pre_ini and pre_fin and pre_ini > fin:
        raise PlanInvalido("comparacion.revisa_tramo_principal_y_base_sin_intercambiar_si_son_explicitos")
    if comp != "ninguna" and (
        not pre_ini or not pre_fin or not date(1900, 1, 1) <= pre_ini <= pre_fin < ini
    ):
        raise NoImplementado("comparaciones que se solapan o no tienen un tramo anterior válido")

    if tipo == "kpi" and (dims or len(metricas) != 1):
        raise NoImplementado("KPI con varias métricas o agrupaciones")
    if "mgd_pct" in metricas and comp != "ninguna":
        raise NoImplementado("comparativas de MGD porcentual con la definición de base absoluta")
    if tipo in {"ranking", "desglose"} and not dims:
        raise PlanInvalido("agrupaciones.obligatorias")
    if len(metricas) > 1 and any(m.endswith("_pct") for m in metricas):
        raise NoImplementado("porcentajes combinados con otras métricas")
    if dims and any(m.endswith("_pct") for m in metricas):
        raise NoImplementado("porcentajes en esta ruta agrupada")
    if direccion and tipo != "subidas_caidas":
        raise PlanInvalido("direccion.solo_subidas_caidas")
    for g in agr or ():
        if g.criterio and len(metricas) > 1:
            raise NoImplementado("un criterio único para varias métricas")
        if g.criterio and g.criterio != ("variacion_eur" if tipo == "subidas_caidas" else metricas[0]):
            raise NoImplementado("ese criterio de ordenación")
    if comp != "ninguna" and tipo in {"ranking", "desglose"} and any(
        ordenes.get(d) == "asc" and d != "mes" for d in dims
    ):
        raise NoImplementado("orden ascendente del valor actual con comparación")
    if "mes" in dims:
        meses = (fin.year - ini.year) * 12 + fin.month - ini.month + 1
        if meses > (12 if comp != "ninguna" else 50) or ordenes.get("mes") == "desc" or "mes" in limites:
            raise NoImplementado("esa ventana, límite u orden de la serie mensual")
    if tipo == "ranking" and "mes" in dims:
        raise NoImplementado("ranking de meses en lugar de serie cronológica")

    filtros_anteriores = {k: v for k, v in (base.parametros if base else {}).items() if not k.startswith("fecha_")}
    filtros = dict(filtros_anteriores) if plan.filtros != [] else {}
    if not set(filtros) <= {d[2] for d in CATALOGOS.values()} | {"nombre_cliente"}:
        raise NoImplementado("un filtro heredado")
    for f in plan.filtros or ():
        if f.operador != "in" or len(f.valores) != 1:
            raise NoImplementado("filtros con exclusiones o varios valores")
    if len({f.dimension for f in plan.filtros or ()}) != len(plan.filtros or ()):
        raise PlanInvalido("filtros.duplicados")
    for f in plan.filtros or ():
        if f.dimension == "cliente":
            filtros.pop("nombre_cliente", None)
        try:
            filtros[CATALOGOS[f.dimension][2]] = resolver_valor_catalogo(db, empresa_id, f.dimension, f.valores[0])
        except Aclaracion as duda:
            for _, valor in duda.candidatos:
                propuesta = plan.model_dump(mode="json")
                for filtro in propuesta["filtros"]:
                    if filtro["dimension"] == f.dimension:
                        filtro["valores"] = [valor]
                duda.repropuestas.append(propuesta)
            raise
    if tipo == "serie":
        if dims not in {(), ("mes",)} or comp != "ninguna" and not dims:
            raise NoImplementado("esa serie temporal")
        if not dims and (set(filtros) - {"familia"} or metricas[0] not in {"ventas_eur", "ventas_unidades", "mgd_eur"}):
            raise NoImplementado("esa métrica o filtro de la serie diaria")
    if tipo == "puente" and (len(dims) != 1 or dims[0] not in {"familia", "marca", "seccion"}
                              or set(filtros) - set(dims) or metricas != ("ventas_eur",) or not pre_ini):
        raise NoImplementado("ese desglose de precio, volumen y mix")
    if tipo == "gerencial" and (dims or filtros or metricas != ("ventas_eur",) or not pre_ini):
        raise NoImplementado("dossier con filtros, grupos o sin un período comparable")
    if tipo == "subidas_caidas":
        from .shared_sales import FILTROS
        if (not dims or set(dims) - {"familia", "cliente", "seccion", "sku"} or
                not direccion or not pre_ini or metricas != ("ventas_eur",) or set(filtros) - set(FILTROS)):
            raise NoImplementado("ese ranking de variaciones")
    if tipo == "subidas_caidas" and ordenes:
        esperado = {"subidas": "desc", "caidas": "asc"}.get(direccion)
        if not esperado or any(orden != esperado for orden in ordenes.values()):
            raise NoImplementado("un orden incompatible con la dirección de la variación")
    if tipo in {"puente", "gerencial"} and ordenes:
        raise NoImplementado("ese orden explícito para el bloque comparativo")
    if (tipo == "puente" and limites) or (tipo == "serie" and not dims and len(metricas) > 1):
        raise NoImplementado("ese límite o combinación de métricas")

    params = {**filtros, "fecha_inicio": ini, "fecha_fin": fin}
    if pre_ini:
        params.update(fecha_inicio_comparacion=pre_ini, fecha_fin_comparacion=pre_fin)
    intento = IntentoSemantico(
        tipo="ventas" if metricas[0].startswith("ventas") else "rentabilidad", medida=metricas[0],
        periodo=periodo, fecha_inicio=ini, fecha_fin=fin, parametros=params, descripcion="Análisis parametrizado",
        agrupacion=dims[0] if tipo == "puente" else None, dimensiones=() if tipo == "puente" else dims,
        comparacion=bool(pre_ini), fecha_inicio_comparacion=pre_ini, fecha_fin_comparacion=pre_fin,
        limites_dimensiones=limites, ordenes_dimensiones=ordenes, metricas_solicitadas=metricas if len(metricas) > 1 else (),
        plan_respuesta=tipo, plan_comparacion=comp, plan_direccion=direccion,
    )
    diff = None
    if base:
        pares = {
            "metricas": (base.metricas_solicitadas or (base.medida,), metricas),
            "periodo": ((base.fecha_inicio, base.fecha_fin), (ini, fin)),
            "comparacion": ((base.fecha_inicio_comparacion, base.fecha_fin_comparacion), (pre_ini, pre_fin)),
            "agrupaciones": (base.dimensiones or ((base.agrupacion,) if base.agrupacion else ()), dims),
            "limites": (base.limites_dimensiones, limites),
            "orden": (base.ordenes_dimensiones, ordenes),
            "filtros": (filtros_anteriores, filtros),
            "tipo_respuesta": (base.plan_respuesta, tipo),
        }
        diff = {"mantenidos": [k for k, (a, b) in pares.items() if a == b],
                "cambiados": [k for k, (a, b) in pares.items() if a != b]}
    return intento, diff
