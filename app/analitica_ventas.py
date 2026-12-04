"""Definiciones reutilizables para la analitica de ventas del Copilot.

Esta capa no depende de inventario. En particular, la clasificacion ABC se
calcula siempre desde las ventas reales de los ultimos 90 dias.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
import re
import unicodedata
from typing import Any
from .sql_scope import join_cliente

from .semantic_metrics import CORTE_PRINCIPAL, CORTE_SECUNDARIO, DIAS_CLASIFICACION_ABC


def etiqueta_ejercicios_fiscales(inicio: date, fin: date) -> str:
    """El ejercicio se nombra por su año de inicio (1 de mayo)."""
    primero = inicio.year if inicio.month >= 5 else inicio.year - 1
    ultimo = fin.year if fin.month >= 5 else fin.year - 1
    return f"FY{primero}" if primero == ultimo else f"FY{primero}–FY{ultimo}"


def etiqueta_ventana_fiscal(inicio: date, fin: date) -> str:
    return f"{etiqueta_ejercicios_fiscales(inicio, fin)} · {inicio:%d-%m-%Y} a {fin:%d-%m-%Y}"


def etiquetas_comparacion_fiscal(inicio: date, fin: date, inicio_anterior: date, fin_anterior: date) -> tuple[str, str]:
    actual = etiqueta_ejercicios_fiscales(inicio, fin)
    anterior = etiqueta_ejercicios_fiscales(inicio_anterior, fin_anterior)
    if actual == anterior:
        return (f"{actual} · {inicio:%d/%m}–{fin:%d/%m}", f"{anterior} · {inicio_anterior:%d/%m}–{fin_anterior:%d/%m}")
    return actual, anterior


METRICAS_VENTAS = {
    "ventas_eur": {
        "expresion": "vh.ingreso_total",
        "etiqueta": "Ventas",
        "formato": "eur",
    },
    "ventas_unidades": {
        "expresion": "vh.cantidad_vendida",
        "etiqueta": "Unidades vendidas",
        "formato": "unidades",
    },
    "margen_eur": {
        "expresion": "vh.margen_bruto_eur",
        "etiqueta": "Margen bruto",
        "formato": "eur",
    },
    "mgd_eur": {
        "expresion": "vh.margen_destino_eur",
        "etiqueta": "Margen en destino",
        "formato": "eur",
    },
}


DIMENSIONES_VENTAS = {
    "familia": "COALESCE(p.familia, 'Sin familia')",
    "marca": "COALESCE(p.marca, 'Sin marca')",
    "familia_marca": "COALESCE(p.familia_marca, 'Sin familia/marca')",
    "seccion": "COALESCE(p.seccion, 'Sin seccion')",
    "product_manager": "COALESCE(p.product_manager, 'Sin Product Manager')",
}

ENCABEZADOS_RESPUESTA_ANALITICA = (
    "Resumen ejecutivo",
    "Qué explica el cambio",
    "Top 5 movimientos",
    "Lectura ABC",
    "Qué haría ahora",
    "Calidad del análisis",
)

# Solo se validan importes y porcentajes: son las cifras que sustentan una
# decisión económica. Las fechas, títulos y el ordinal de una lista no entran
# en este control para no confundir el formato con una afirmación analítica.
PATRON_CIFRAS_ECONOMICAS = re.compile(r"(?:-?€\d{1,3}(?:\.\d{3})*(?:,\d+)?|-?\d+(?:[.,]\d+)?%)")


@dataclass(frozen=True)
class ConsultaAnalitica:
    nombre: str
    sql: str
    parametros: dict[str, Any]


@dataclass(frozen=True)
class PlanAnaliticoVentas:
    periodo_actual: tuple[date, date]
    periodo_anterior: tuple[date, date]
    consultas: tuple[ConsultaAnalitica, ...]


def recortar_marco_ventas(db, empresa_id, intento, fuente, hoy):
    """Un corte de carga empresarial evita confundir inactividad del filtro con falta de carga."""
    from dataclasses import replace
    from .copilot_orchestrator import _periodo_interanual_equivalente
    from sqlalchemy import text

    inicio, fin = intento.fecha_inicio, intento.fecha_fin
    en_curso = fin >= hoy and intento.periodo != "hoy"
    if en_curso:
        ultima = db.execute(text(f"""
            SELECT MAX(v.fecha_venta) FROM {fuente} v JOIN productos p ON p.id=v.producto_id
            WHERE p.empresa_id=:empresa_id AND v.fecha_venta BETWEEN :inicio AND :fin
        """), {"empresa_id": empresa_id, "inicio": inicio, "fin": hoy}).scalar()
        if ultima:
            fin = date.fromisoformat(str(ultima)[:10])
            if (intento.periodo or "").startswith("ultimos_"):
                inicio = fin - (intento.fecha_fin - intento.fecha_inicio)
        else:
            fin = min(fin, hoy)
    if intento.plan_comparacion == "periodo_anterior" and intento.periodo == "mes_actual":
        fin_mes_previo = inicio - timedelta(days=1)
        inicio_mes_previo = fin_mes_previo.replace(day=1)
        previo = (inicio_mes_previo, fin_mes_previo)
    elif intento.comparacion and intento.fecha_inicio_comparacion and intento.plan_comparacion != "yoy":
        previo = (intento.fecha_inicio_comparacion, intento.fecha_fin_comparacion)
    else:
        previo = _periodo_interanual_equivalente(inicio, fin)
    parametros = {**intento.parametros, "fecha_inicio": inicio, "fecha_fin": fin,
                  "fecha_inicio_comparacion": previo[0], "fecha_fin_comparacion": previo[1]}
    tipo_comparacion = intento.plan_comparacion if intento.plan_comparacion not in {None, "ninguna"} else (
        "explicita" if intento.comparacion and intento.fecha_inicio_comparacion else "yoy"
    )
    return replace(intento, fecha_inicio=inicio, fecha_fin=fin, comparacion=True, plan_comparacion=tipo_comparacion,
                   fecha_inicio_comparacion=previo[0], fecha_fin_comparacion=previo[1],
                   parametros=parametros), en_curso


def centimos_marco(valor):
    from decimal import Decimal, ROUND_HALF_UP
    return Decimal(str(valor or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def cobertura_marco_equivalente(resumen, actual, previo):
    """No convierte dos periodos con cargas parciales distintas en variación comercial."""
    def extremos(sufijo, fechas):
        dias = [resumen.get(f"fecha_{tipo}_{sufijo}") for tipo in ("minima", "maxima")]
        if not all(dias):
            return None
        minimo, maximo = (date.fromisoformat(str(dia)[:10]) for dia in dias)
        return (minimo - fechas[0]).days, (fechas[1] - maximo).days
    a, b = extremos("actual", actual), extremos("anterior", previo)
    if a is None or b is None or a != b:
        return False
    dias_posibles_diferencia = (actual[1] - actual[0]).days - (previo[1] - previo[0]).days
    return abs(resumen["dias_actuales"] - resumen["dias_anteriores"]) <= abs(dias_posibles_diferencia)


def construir_arbol_marco(filas, resumen, *, comparable=True):
    """Cierra sobre totales calculados independientemente; no publica un árbol incoherente."""
    if not filas or not resumen["dias_actuales"] or not resumen["dias_anteriores"]:
        return {}, "No disponible: faltan ventas observadas en uno de los tramos."
    if not comparable:
        return {}, "No verificable: la cobertura de ventas observada no es equivalente entre los dos tramos."
    primera = filas[0]
    actual, anterior = (centimos_marco(resumen[k]) for k in ("ventas_eur", "ventas_periodo_anterior"))
    if (centimos_marco(primera["total_actual"]) != actual or centimos_marco(primera["total_previo"]) != anterior):
        return {}, "Error de cuadre: no se publican los desgloses."
    bajas, altas, hijos, padres = [], [], [], {}

    def fila(nombre, actual, previo):
        actual, previo = centimos_marco(actual), centimos_marco(previo)
        delta = actual - previo
        return {"entidad": nombre, "ventas_periodo_actual": float(actual),
                "ventas_periodo_anterior": float(previo), "variacion_eur": float(delta),
                "variacion_pct": float(delta * 100 / previo) if previo > 0 else None}

    for r in filas:
        if r["padre"] is None:
            continue
        if r["padre"] not in padres:
            padre = fila(r["padre"], r["ahora"], r["antes"])
            padres[r["padre"]] = padre["variacion_eur"]
            (bajas if padre["variacion_eur"] < 0 else altas).append(padre)
        if r["hijo"] is not None and padres[r["padre"]]:
            hijo = fila(r["hijo"], r["hijo_actual"], r["hijo_previo"])
            hijos.append({"nodo_padre": r["padre"], **hijo,
                          "aporte_pct": 100 * hijo["variacion_eur"] / padres[r["padre"]]})

    caidas = sum((centimos_marco(r["variacion_eur"]) for r in bajas), centimos_marco(0))
    subidas = sum((centimos_marco(r["variacion_eur"]) for r in altas), centimos_marco(0))
    delta = actual - anterior
    return {"marco_caidas": bajas, "marco_subidas": altas[::-1], "marco_contribuyentes": hijos,
            "marco_cuadre": [{"caidas_eur": float(caidas), "subidas_eur": float(subidas),
                              "resto_eur": float(delta - caidas - subidas),
                              "variacion_eur": float(delta)}]}, ""


def proyeccion_comparativa_marco(filas, medida, comparable):
    """Un único contrato para filas de ranking, desglose y serie."""
    columna = {"ventas_eur": "venta", "ventas_unidades": "unidades", "margen_eur": "mg",
               "mgd_eur": "mgd", "margen_pct": "mg", "mgd_pct": "mgd", "clientes_activos": "clientes",
               "beneficio_eur": "mg", "resumen_financiero": "venta"}[medida]
    es_tasa = medida.endswith("_pct")

    def valor(r, lado):
        x = r[f"{columna}_{lado}"]
        if es_tasa:
            ventas = r[f"venta_{lado}"]
            return 100 * float(x or 0) / float(ventas) if ventas and ventas > 0 else None
        if medida in {"ventas_eur", "margen_eur", "mgd_eur", "beneficio_eur", "resumen_financiero"}:
            return float(centimos_marco(x))
        return float(x or 0)

    for r in filas:
        actual = valor(r, "actual")
        previo = valor(r, "previo") if comparable else None
        delta = (actual - previo) if actual is not None and previo is not None else None
        if delta is not None and not es_tasa:
            delta = float(centimos_marco(delta))
        identidad = {"entidad": r["entidad"]}
        if r.get("tipo") == "sku":
            referencia, sep, nombre = r["entidad"].partition(" · ")
            identidad = {"referencia": referencia, "nombre": nombre if sep else referencia}
        yield {**identidad, "periodo_actual": actual, "periodo_anterior": previo,
               "variacion_pp" if es_tasa else "variacion_absoluta": delta,
               "variacion_pct": delta * 100 / previo if not es_tasa and delta is not None and previo > 0 else None}


def margen_marco(filas, comparable):
    """El efecto aritmético del precio no prueba causalidad. MG−MGD es un proxy."""
    if not comparable:
        return []
    respuesta = []
    for r in filas:
        va, vp = float(r["va"]), float(r["vp"])
        if va <= 0 or vp <= 0:
            continue
        mg_a, mg_p = 100 * float(r["mga"]) / va, 100 * float(r["mgp"]) / vp
        mgd_a, mgd_p = 100 * float(r["mgda"]) / va, 100 * float(r["mgdp"]) / vp
        brecha_a, brecha_p = mg_a - mgd_a, mg_p - mgd_p
        respuesta.append({"entidad": r["entidad"], "margen_pct": mg_a, "mgd_pct": mgd_a,
                          "delta_mg_pp": mg_a - mg_p, "delta_mgd_pp": mgd_a - mgd_p,
                          "brecha_actual_pp": brecha_a, "brecha_previa_pp": brecha_p,
                          "brecha_delta_pp": brecha_a - brecha_p,
                          "efecto_precio_eur": None if r["efecto_precio_eur"] is None else float(centimos_marco(r["efecto_precio_eur"])),
                          "sku_comparables": r["sku_comparables"]})
    return respuesta


def es_pregunta_gerencial(texto: str) -> bool:
    """Identifica preguntas que exigen diagnostico y no un total aislado."""
    if "Ã" in texto or "Â" in texto:
        try:
            texto = texto.encode("latin-1").decode("utf-8")
        except UnicodeError:
            pass
    normalizado = unicodedata.normalize("NFD", texto.lower())
    normalizado = "".join(caracter for caracter in normalizado if unicodedata.category(caracter) != "Mn")
    return bool(re.search(
        r"\b(como va|como vamos|estado de la empresa|resumen ejecutivo|salud del negocio|"
        r"por que (?:cae|caen|bajan|bajamos)|explica (?:la )?caida|que esta pasando)\b",
        normalizado,
    ))


def rango_clasificacion_abc(fecha_referencia: date) -> tuple[date, date]:
    """Devuelve los 90 dias inclusivos que definen el ABC comercial."""
    return fecha_referencia - timedelta(days=DIAS_CLASIFICACION_ABC - 1), fecha_referencia


def crear_cte_abc_ventas() -> str:
    """Genera la CTE portable PostgreSQL/SQLite para clasificar todos los SKU.

    Los articulos sin ventas se clasifican como C. El segundo criterio de orden
    garantiza que el corte sea estable cuando dos articulos facturan lo mismo.
    """
    return f"""
        WITH ventas_abc AS (
            SELECT p.id AS producto_id,
                   COALESCE(SUM(
                       CASE
                           WHEN vh.fecha_venta BETWEEN :fecha_abc_inicio AND :fecha_abc_fin
                           THEN vh.ingreso_total
                           ELSE 0
                       END
                   ), 0) AS ventas_abc_90d
            FROM productos p
            LEFT JOIN ventas_historicas vh ON vh.producto_id = p.id
            WHERE p.empresa_id = :empresa_id
            GROUP BY p.id
        ), acumulado_abc AS (
            SELECT producto_id,
                   ventas_abc_90d,
                   SUM(ventas_abc_90d) OVER (
                       ORDER BY ventas_abc_90d DESC, producto_id ASC
                       ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
                   ) / NULLIF(SUM(ventas_abc_90d) OVER (), 0) AS porcentaje_acumulado,
                   SUM(ventas_abc_90d) OVER () AS ventas_totales_abc
            FROM ventas_abc
        ), clasificacion_abc AS (
            SELECT producto_id,
                   ventas_abc_90d,
                   CASE
                       WHEN ventas_totales_abc <= 0 THEN 'C'
                       WHEN porcentaje_acumulado <= {CORTE_PRINCIPAL} THEN 'A'
                       WHEN porcentaje_acumulado <= {CORTE_SECUNDARIO} THEN 'B'
                       ELSE 'C'
                   END AS abc
            FROM acumulado_abc
        )
    """


def _rango_anterior(periodo: str | None, inicio: date, fin: date) -> tuple[date, date]:
    if periodo == "mes_actual":
        fin_mes_anterior = inicio - timedelta(days=1)
        inicio_anterior = fin_mes_anterior.replace(day=1)
        dias_transcurridos = (fin - inicio).days
        return inicio_anterior, min(inicio_anterior + timedelta(days=dias_transcurridos), fin_mes_anterior)
    if periodo == "anio_fiscal":
        return inicio.replace(year=inicio.year - 1), fin.replace(year=fin.year - 1)
    dias = (fin - inicio).days + 1
    fin_anterior = inicio - timedelta(days=1)
    return fin_anterior - timedelta(days=dias - 1), fin_anterior


def _expresiones_comparativas(expresion: str, prefijo: str) -> str:
    actual = (
        f"COALESCE(SUM(CASE WHEN vh.fecha_venta BETWEEN :fecha_inicio AND :fecha_fin "
        f"THEN {expresion} ELSE 0 END), 0)"
    )
    anterior = (
        f"COALESCE(SUM(CASE WHEN vh.fecha_venta BETWEEN :fecha_inicio_anterior AND :fecha_fin_anterior "
        f"THEN {expresion} ELSE 0 END), 0)"
    )
    variacion = f"({actual}) - ({anterior})"
    variacion_pct = f"CASE WHEN ABS({anterior}) = 0 THEN 0 ELSE ({variacion}) / ABS({anterior}) * 100 END"
    return (
        f"{actual} AS {prefijo}_periodo_actual, "
        f"{anterior} AS {prefijo}_periodo_anterior, "
        f"{variacion} AS {prefijo}_variacion_absoluta, "
        f"{variacion_pct} AS {prefijo}_variacion_pct"
    )


def crear_plan_analitico_ventas(intento: Any) -> PlanAnaliticoVentas | None:
    """Construye el dossier multiconsulta para diagnosticos comerciales.

    Todas las consultas son plantillas internas, parametrizadas y limitadas. El
    modelo recibe sus resultados, no tiene que inventar la explicacion causal.
    """
    if not intento.fecha_inicio or not intento.fecha_fin:
        return None

    inicio, fin = intento.fecha_inicio, intento.fecha_fin
    if intento.fecha_inicio_comparacion and intento.fecha_fin_comparacion:
        inicio_anterior, fin_anterior = intento.fecha_inicio_comparacion, intento.fecha_fin_comparacion
    else:
        inicio_anterior, fin_anterior = _rango_anterior(intento.periodo, inicio, fin)
    inicio_abc, fin_abc = rango_clasificacion_abc(fin)
    parametros = {
        "fecha_inicio": inicio,
        "fecha_fin": fin,
        "fecha_inicio_anterior": inicio_anterior,
        "fecha_fin_anterior": fin_anterior,
        "fecha_abc_inicio": inicio_abc,
        "fecha_abc_fin": fin_abc,
    }
    alcance = "vh.fecha_venta BETWEEN :fecha_inicio_anterior AND :fecha_fin"
    ventas = _expresiones_comparativas("vh.ingreso_total", "ventas")
    unidades = _expresiones_comparativas("vh.cantidad_vendida", "unidades")
    margen = _expresiones_comparativas("vh.margen_bruto_eur", "margen")
    mgd = _expresiones_comparativas("vh.margen_destino_eur", "mgd")
    consultas = [
        ConsultaAnalitica(
            "resumen",
            f"""
                SELECT {ventas}, {unidades}, {margen}, {mgd},
                       COUNT(DISTINCT CASE WHEN vh.fecha_venta BETWEEN :fecha_inicio AND :fecha_fin THEN vh.producto_id END) AS productos_actuales,
                       COUNT(DISTINCT CASE WHEN vh.fecha_venta BETWEEN :fecha_inicio_anterior AND :fecha_fin_anterior THEN vh.producto_id END) AS productos_anteriores,
                       MIN(CASE WHEN vh.fecha_venta BETWEEN :fecha_inicio AND :fecha_fin THEN vh.fecha_venta END) AS fecha_minima_actual,
                       MAX(CASE WHEN vh.fecha_venta BETWEEN :fecha_inicio AND :fecha_fin THEN vh.fecha_venta END) AS fecha_maxima_actual,
                       MIN(CASE WHEN vh.fecha_venta BETWEEN :fecha_inicio_anterior AND :fecha_fin_anterior THEN vh.fecha_venta END) AS fecha_minima_anterior,
                       MAX(CASE WHEN vh.fecha_venta BETWEEN :fecha_inicio_anterior AND :fecha_fin_anterior THEN vh.fecha_venta END) AS fecha_maxima_anterior
                FROM ventas_historicas vh
                JOIN productos p ON p.id = vh.producto_id
                WHERE p.empresa_id = :empresa_id AND {alcance}
            """,
            parametros,
        ),
        ConsultaAnalitica(
            "clientes_activos",
            f"""
                SELECT COUNT(DISTINCT vh.cliente_id) AS clientes_activos
                FROM ventas_historicas vh
                JOIN productos p ON p.id = vh.producto_id
                {join_cliente("vh")}
                WHERE p.empresa_id = :empresa_id
                  AND vh.fecha_venta BETWEEN :fecha_inicio AND :fecha_fin
                  AND vh.ingreso_total > 0 AND c.cliente_pk <> 'SIN-CLIENTE'
            """,
            parametros,
        ),
        ConsultaAnalitica(
            "tendencia_diaria",
            """
                SELECT vh.fecha_venta AS fecha,
                       COALESCE(SUM(vh.ingreso_total), 0) AS ventas_eur,
                       COALESCE(SUM(vh.cantidad_vendida), 0) AS unidades,
                       COALESCE(SUM(vh.margen_bruto_eur), 0) AS margen_eur,
                       COALESCE(SUM(vh.margen_destino_eur), 0) AS mgd_eur
                FROM ventas_historicas vh
                JOIN productos p ON p.id = vh.producto_id
                WHERE p.empresa_id = :empresa_id
                  AND vh.fecha_venta BETWEEN :fecha_inicio AND :fecha_fin
                GROUP BY vh.fecha_venta
                ORDER BY vh.fecha_venta ASC
            """,
            parametros,
        ),
    ]
    for nombre, dimension in DIMENSIONES_VENTAS.items():
        consultas.append(ConsultaAnalitica(
            f"impulsores_{nombre}",
            f"""
                SELECT {dimension} AS agrupacion, {ventas}, {margen},
                       COUNT(DISTINCT CASE WHEN vh.fecha_venta BETWEEN :fecha_inicio AND :fecha_fin THEN vh.producto_id END) AS productos
                FROM ventas_historicas vh
                JOIN productos p ON p.id = vh.producto_id
                WHERE p.empresa_id = :empresa_id AND {alcance}
                GROUP BY {dimension}
                ORDER BY ventas_variacion_absoluta ASC, agrupacion ASC
                LIMIT 10
            """,
            parametros,
        ))
    consultas.extend((
        ConsultaAnalitica(
            "clientes_comparativa",
            f"""
                SELECT COALESCE(c.cliente_pk || ' · ' || c.nombre, c.cliente_pk, c.nombre, 'Sin identificar') AS agrupacion,
                       {ventas}
                FROM ventas_historicas vh
                JOIN productos p ON p.id = vh.producto_id
                {join_cliente("vh", opcional=True)}
                WHERE p.empresa_id = :empresa_id AND {alcance}
                GROUP BY c.cliente_pk, c.nombre
                ORDER BY ventas_periodo_actual DESC, agrupacion ASC
                LIMIT 10
            """,
            parametros,
        ),
        ConsultaAnalitica(
            "top_productos",
            f"""
                SELECT p.sku, COALESCE(p.nombre, 'Sin nombre') AS nombre, {ventas}
                FROM ventas_historicas vh
                JOIN productos p ON p.id = vh.producto_id
                WHERE p.empresa_id = :empresa_id AND {alcance}
                GROUP BY p.sku, p.nombre
                ORDER BY ventas_periodo_actual DESC, p.sku ASC
                LIMIT 10
            """,
            parametros,
        ),
        ConsultaAnalitica(
            "top_caidas_sku",
            f"""{crear_cte_abc_ventas()}
                SELECT p.sku, p.nombre, COALESCE(p.familia, 'Sin familia') AS familia,
                       COALESCE(p.marca, 'Sin marca') AS marca, ca.abc, {ventas}, {margen}
                FROM ventas_historicas vh
                JOIN productos p ON p.id = vh.producto_id
                LEFT JOIN clasificacion_abc ca ON ca.producto_id = p.id
                WHERE p.empresa_id = :empresa_id AND {alcance}
                GROUP BY p.sku, p.nombre, p.familia, p.marca, ca.abc
                ORDER BY ventas_variacion_absoluta ASC, p.sku ASC
                LIMIT 5
            """,
            parametros,
        ),
        ConsultaAnalitica(
            "abc_ventas",
            f"""{crear_cte_abc_ventas()}
                SELECT ca.abc,
                       COUNT(DISTINCT CASE WHEN vh.fecha_venta BETWEEN :fecha_inicio AND :fecha_fin THEN vh.producto_id END) AS productos,
                       {ventas}, {margen}
                FROM ventas_historicas vh
                JOIN productos p ON p.id = vh.producto_id
                JOIN clasificacion_abc ca ON ca.producto_id = p.id
                WHERE p.empresa_id = :empresa_id AND {alcance}
                GROUP BY ca.abc
                ORDER BY ca.abc ASC
            """,
            parametros,
        ),
    ))
    return PlanAnaliticoVentas(
        periodo_actual=(inicio, fin),
        periodo_anterior=(inicio_anterior, fin_anterior),
        consultas=tuple(consultas),
    )


def es_dossier_analitico(datos: Any) -> bool:
    return isinstance(datos, dict) and isinstance(datos.get("resultados"), dict)


def contrato_respuesta_analitica() -> str:
    """Instrucciones que convierten el dossier en una respuesta fundamentada."""
    encabezados = " | ".join(f"## {encabezado}" for encabezado in ENCABEZADOS_RESPUESTA_ANALITICA)
    return f"""
CONTRATO OBLIGATORIO PARA EL DOSSIER ANALÍTICO:
- Usa exactamente estos apartados Markdown y en este orden: {encabezados}.
- Abre el resumen indicando las fechas exactas de ambos periodos y confirma que tienen la misma duración.
- Prioriza decisiones sobre extensión: máximo tres hallazgos en “Qué explica el cambio” y máximo tres acciones. Cada viñeta debe comenzar por una conclusión en negrita y continuar con su evidencia.
- Cada conclusión debe citar al menos un importe, porcentaje, periodo o producto del dossier.
- Explica únicamente impulsores observados en los datos. No presentes una correlación como causa comercial demostrada.
- No inventes cifras, porcentajes, precios, motivos de clientes ni información fuera del dossier.
- Llama “SKU con venta” al recuento de productos; no lo presentes como unidades vendidas.
- Si una venta es negativa, descríbela como devolución, abono o ajuste contable pendiente de validar. No la atribuyas a precio, inventario o demanda sin evidencia documental.
- En “Top 5 movimientos” muestra una tabla Markdown compacta con SKU, producto, familia, ABC, actual, anterior y variación. No repitas la tabla en prosa.
- En “Qué haría ahora” indica prioridad, impacto que la justifica y siguiente desglose verificable. Prohíbe frases genéricas como “potenciar ventas”, “mejorar campañas” u “optimizar la estrategia”.
- “Calidad del análisis” debe ser breve: solo limitaciones que cambian la decisión. No relegues aquí una comparación de distinta duración; esa comparación está prohibida.
- Si no hay caída o no hay datos suficientes, dilo explícitamente en el apartado correspondiente.
"""


def respuesta_analitica_cumple_contrato(respuesta: str) -> bool:
    if not isinstance(respuesta, str) or not re.search(r"\d", respuesta):
        return False
    respuesta_normalizada = respuesta.casefold()
    frases_genericas = ("potenciar ventas", "mejorar campañas", "optimizar la estrategia")
    return (
        all(encabezado.casefold() in respuesta_normalizada for encabezado in ENCABEZADOS_RESPUESTA_ANALITICA)
        and "| sku" in respuesta_normalizada
        and not any(frase in respuesta_normalizada for frase in frases_genericas)
    )


def respuesta_analitica_es_verificable(respuesta: str, dossier: dict[str, Any]) -> bool:
    """Comprueba que los importes y porcentajes narrados existan en el dossier.

    El modelo sigue pudiendo explicar prioridades y límites, pero no puede
    publicar una cifra económica distinta de la que devolvió el SQL. Si el
    control falla se usa el informe determinista, que conserva tablas y hechos.
    """
    if not respuesta_analitica_cumple_contrato(respuesta):
        return False

    def formas_numericas(valor: Any) -> set[str]:
        if isinstance(valor, bool) or valor is None:
            return set()
        if isinstance(valor, (int, float)):
            numero = float(valor)
            return {
                f"{numero:.{decimales}f}".replace(".", ",")
                for decimales in (0, 1, 2)
            } | {
                f"{numero:,.{decimales}f}".replace(",", "_").replace(".", ",").replace("_", ".")
                for decimales in (0, 1, 2)
            }
        if isinstance(valor, dict):
            return set().union(*(formas_numericas(item) for item in valor.values()))
        if isinstance(valor, (list, tuple)):
            return set().union(*(formas_numericas(item) for item in valor))
        return set()

    permitidas = formas_numericas(dossier.get("resultados", {}))
    for coincidencia in PATRON_CIFRAS_ECONOMICAS.findall(respuesta):
        cifra = coincidencia.replace("€", "")
        if cifra.endswith("%"):
            cifra = cifra[:-1]
        if cifra not in permitidas:
            return False
    return True


def _numero(valor: Any) -> float:
    try:
        return float(valor or 0)
    except (TypeError, ValueError):
        return 0.0


def _eur(valor: Any) -> str:
    importe = _numero(valor)
    texto = f"{abs(importe):,.2f}"
    signo = "-" if importe < 0 else ""
    return f"{signo}€{texto.replace(',', 'X').replace('.', ',').replace('X', '.')}"


def _porcentaje(valor: Any) -> str:
    return f"{_numero(valor):.1f}".replace(".", ",") + "%"


def _entero(valor: Any) -> str:
    return f"{int(_numero(valor)):,}".replace(",", ".")


MESES_RESPUESTA = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)


def _fecha_resultado(valor: Any) -> date | None:
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    try:
        return date.fromisoformat(str(valor))
    except (TypeError, ValueError):
        return None


def _etiqueta_fiscal(periodo: str) -> str:
    anio, mes = (int(parte) for parte in periodo.split("-", 1))
    return f"FY{anio if mes >= 5 else anio - 1}"


def renderizar_resumen_mensual(filas: list[dict[str, Any]]) -> str:
    """Presenta la evidencia mensual sin delegar cifras o cobertura al LLM."""
    filas_validas = [fila for fila in filas if isinstance(fila, dict) and fila.get("agrupacion")]
    if not filas_validas:
        return "No hay ventas registradas en el periodo solicitado."

    fechas_minimas = [_fecha_resultado(fila.get("fecha_minima")) for fila in filas_validas]
    fechas_maximas = [_fecha_resultado(fila.get("fecha_maxima")) for fila in filas_validas]
    fechas_minimas = [fecha for fecha in fechas_minimas if fecha]
    fechas_maximas = [fecha for fecha in fechas_maximas if fecha]
    primera_fecha = min(fechas_minimas) if fechas_minimas else None
    ultima_fecha = max(fechas_maximas) if fechas_maximas else None

    lineas = [
        f"**Último día con datos de ventas: {ultima_fecha.strftime('%d-%m-%Y') if ultima_fecha else 'N/D'}**",
        (
            f"Cobertura real: **{primera_fecha.strftime('%d-%m-%Y')} – {ultima_fecha.strftime('%d-%m-%Y')}**."
            if primera_fecha and ultima_fecha else "Cobertura real no disponible."
        ),
    ]
    fiscal_actual = None
    for fila in filas_validas:
        periodo = str(fila["agrupacion"])
        fiscal = _etiqueta_fiscal(periodo)
        if fiscal != fiscal_actual:
            fiscal_actual = fiscal
            lineas.extend((
                f"\n### {fiscal}",
                "| Mes | Ventas netas | Unidades | Margen | MGD | SKU con venta | Cobertura |",
                "| --- | ---: | ---: | ---: | ---: | ---: | --- |",
            ))
        anio, mes = (int(parte) for parte in periodo.split("-", 1))
        fecha_minima = _fecha_resultado(fila.get("fecha_minima"))
        fecha_maxima = _fecha_resultado(fila.get("fecha_maxima"))
        cobertura = (
            f"{fecha_minima.strftime('%d-%m-%Y')} – {fecha_maxima.strftime('%d-%m-%Y')}"
            if fecha_minima and fecha_maxima else "N/D"
        )
        lineas.append(
            f"| {MESES_RESPUESTA[mes - 1].capitalize()} {anio} | {_eur(fila.get('ventas_eur'))} | "
            f"{_entero(fila.get('unidades'))} | {_eur(fila.get('margen_eur'))} | "
            f"{_eur(fila.get('mgd_eur'))} | {_entero(fila.get('productos'))} | {cobertura} |"
        )

    total_ventas = sum(_numero(fila.get("ventas_eur")) for fila in filas_validas)
    total_unidades = sum(_numero(fila.get("unidades")) for fila in filas_validas)
    total_margen = sum(_numero(fila.get("margen_eur")) for fila in filas_validas)
    total_mgd = sum(_numero(fila.get("mgd_eur")) for fila in filas_validas)
    lineas.extend((
        "\n### Comprobación",
        f"- **Suma de ventas mensuales:** {_eur(total_ventas)}.",
        f"- **Unidades:** {_entero(total_unidades)} · **Margen:** {_eur(total_margen)} · **MGD:** {_eur(total_mgd)}.",
        "- Cada mes se obtiene directamente de las ventas diarias; no se han agrupado meses ni reconstruido importes por diferencia.",
    ))
    if primera_fecha and primera_fecha.day != 1:
        lineas.append(f"- El primer mes es parcial: comienza el {primera_fecha.strftime('%d-%m-%Y')}.")
    if ultima_fecha and ultima_fecha != _ultimo_dia_mes_respuesta(ultima_fecha):
        lineas.append(f"- El último mes es parcial: termina en el último dato disponible, {ultima_fecha.strftime('%d-%m-%Y')}.")
    return "\n".join(lineas)


def _iterar_meses(inicio: date, fin: date) -> list[date]:
    cursor = inicio.replace(day=1)
    resultado: list[date] = []
    while cursor <= fin:
        resultado.append(cursor)
        cursor = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
    return resultado


def construir_grafico_comparacion_mensual(
    filas: list[dict[str, Any]],
    inicio_actual: date,
    fin_actual: date,
    inicio_anterior: date,
    medida: str,
    *,
    fin_anterior: date | None = None,
    conservar_ausencias: bool = False,
) -> dict[str, Any]:
    """Crea la serie visual desde la misma consulta que alimenta la tabla.

    No recibe ni calcula cifras narradas por el modelo. Mantener los meses sin
    registros con valor cero evita que una barra ausente se interprete como una
    omisión de cobertura.
    """
    por_mes = {str(fila.get("agrupacion", "")).zfill(2): fila for fila in filas if isinstance(fila, dict)}
    etiqueta = {
        "ventas_eur": "Ventas netas",
        "ventas_unidades": "Unidades vendidas",
        "margen_eur": "Margen bruto",
        "margen_pct": "Margen bruto %",
        "mgd_eur": "MGD",
        "mgd_pct": "MGD %",
    }.get(medida, medida.replace("_", " ").capitalize())
    actual_nombre, anterior_nombre = etiquetas_comparacion_fiscal(
        inicio_actual, fin_actual, inicio_anterior, fin_anterior or (inicio_anterior + (fin_actual - inicio_actual))
    )
    def valor_mes(mes: date, lado: str) -> float | None:
        fila = por_mes.get(f"{mes.month:02d}", {})
        valor = fila.get(f"periodo_{lado}")
        return None if conservar_ausencias and valor is None else _numero(valor)
    return {
        "type": "bar",
        "title": f"{etiqueta} mensual · {actual_nombre} vs {anterior_nombre}",
        "xKey": "mes",
        "format": "unidades" if medida == "ventas_unidades" else "porcentaje" if medida.endswith("_pct") else "eur",
        "series": [
            {"key": "actual", "label": actual_nombre, "color": "#0071e3"},
            {"key": "anterior", "label": anterior_nombre, "color": "#a7c7ed"},
        ],
        "data": [
            {
                "mes": MESES_RESPUESTA[mes.month - 1].capitalize(),
                "actual": valor_mes(mes, "actual"),
                "anterior": valor_mes(mes, "anterior"),
            }
            for mes in _iterar_meses(inicio_actual, fin_actual)
        ],
    }


def _etiqueta_medida(medida: str) -> str:
    return {
        "ventas_eur": "Ventas netas",
        "ventas_unidades": "Unidades vendidas",
        "margen_eur": "Margen bruto",
        "margen_pct": "Margen bruto %",
        "mgd_eur": "MGD",
        "mgd_pct": "MGD %",
    }.get(medida, medida.replace("_", " ").capitalize())


def construir_grafico_ranking_sku(
    filas: list[dict[str, Any]],
    medida: str,
    comparacion: bool,
    nombres_periodos: tuple[str, str] = ("Período actual", "Período comparable"),
) -> dict[str, Any]:
    """Serie compacta de ranking basada en las filas ya ordenadas por SQL."""
    etiqueta = _etiqueta_medida(medida)
    formato = "unidades" if medida == "ventas_unidades" else "porcentaje" if medida.endswith("_pct") else "eur"
    datos = []
    for fila in filas:
        if not isinstance(fila, dict):
            continue
        datos.append({
            "referencia": str(fila.get("referencia") or "Sin referencia"),
            "actual": _numero(fila.get("periodo_actual" if comparacion else medida if medida in fila else "ventas_eur")),
            **({"anterior": _numero(fila.get("periodo_anterior"))} if comparacion else {}),
        })
    return {
        "type": "bar",
        "title": f"Ranking de productos · {etiqueta}",
        "xKey": "referencia",
        "format": formato,
        "series": (
            [
                {"key": "actual", "label": nombres_periodos[0], "color": "#0071e3"},
                {"key": "anterior", "label": nombres_periodos[1], "color": "#a7c7ed"},
            ]
            if comparacion else [{"key": "actual", "label": etiqueta, "color": "#0071e3"}]
        ),
        "data": datos,
    }


def renderizar_ranking_sku(
    filas: list[dict[str, Any]],
    medida: str,
    inicio: date,
    fin: date,
    comparacion: bool = False,
    inicio_anterior: date | None = None,
    fin_anterior: date | None = None,
) -> str:
    """Presenta un ranking de referencias sin delegar los importes al LLM."""
    etiqueta = _etiqueta_medida(medida)
    if not filas:
        return (
            f"**Ranking de productos · {etiqueta}**\n\n"
            f"No hay productos con datos para **{etiqueta_ventana_fiscal(inicio, fin)}**."
        )
    lineas = [
        f"**Ranking de productos · {etiqueta}**",
        f"Período: **{etiqueta_ventana_fiscal(inicio, fin)}**" + (
            f" frente a **{etiqueta_ventana_fiscal(inicio_anterior, fin_anterior)}**." if comparacion and inicio_anterior and fin_anterior else "."
        ),
    ]
    if comparacion:
        actual_nombre, anterior_nombre = etiquetas_comparacion_fiscal(inicio, fin, inicio_anterior, fin_anterior) if inicio_anterior and fin_anterior else ("Actual", "Comparable")
        lineas.extend((
            f"| Código de producto | Producto | Familia | {actual_nombre} | {anterior_nombre} | Variación | Variación % |",
            "| --- | --- | --- | ---: | ---: | ---: | ---: |",
        ))
        for fila in filas:
            actual = _numero(fila.get("periodo_actual"))
            anterior = _numero(fila.get("periodo_anterior"))
            variacion = _numero(fila.get("variacion_absoluta"))
            porcentaje = _numero(fila.get("variacion_pct"))
            formato = _entero if medida == "ventas_unidades" else _eur
            lineas.append(
                f"| {fila.get('referencia') or 'Sin referencia'} | {fila.get('producto') or 'Sin nombre'} | "
                f"{fila.get('familia') or 'Sin familia'} | {formato(actual)} | {formato(anterior)} | "
                f"{formato(variacion)} | {_porcentaje(porcentaje)} |"
            )
    else:
        if medida == "ventas_unidades":
            lineas.extend(("| Código de producto | Producto | Familia | Unidades | Ventas | MG | MGD |", "| --- | --- | --- | ---: | ---: | ---: | ---: |"))
        else:
            lineas.extend(("| Código de producto | Producto | Familia | Ventas | MG | MGD | MG % |", "| --- | --- | --- | ---: | ---: | ---: | ---: |"))
        for fila in filas:
            if medida == "ventas_unidades":
                lineas.append(f"| {fila.get('referencia') or 'Sin referencia'} | {fila.get('producto') or 'Sin nombre'} | {fila.get('familia') or 'Sin familia'} | {_entero(fila.get('ventas_unidades'))} | {_eur(fila.get('ventas_eur'))} | {_eur(fila.get('margen_eur'))} | {_eur(fila.get('mgd_eur'))} |")
            else:
                lineas.append(f"| {fila.get('referencia') or 'Sin referencia'} | {fila.get('producto') or 'Sin nombre'} | {fila.get('familia') or 'Sin familia'} | {_eur(fila.get('ventas_eur'))} | {_eur(fila.get('margen_eur'))} | {_eur(fila.get('mgd_eur'))} | {_porcentaje(fila.get('margen_pct'))} |")
    lineas.append(f"\n- **Productos mostrados:** {len(filas)} · ordenados por **{etiqueta.lower()}**.")
    return "\n".join(lineas)


def _etiqueta_agrupacion(agrupacion: str | None) -> str:
    return {
        "familia": "Familia",
        "marca": "Marca",
        "familia_marca": "Familia / marca",
        "seccion": "Sección",
        "product_manager": "Product Manager",
        "cliente": "Cliente",
        "tipo_cliente": "Tipo de cliente",
        "comercial_cliente": "Comercial asignado",
        "comercial_factura": "Comercial de factura",
        "kd": "Kit Digital",
        "matriz": "Cuadrante ABCXYZ",
    }.get(agrupacion or "", "Desglose")


def _filas_desglose_visibles(filas: list[dict[str, Any]], comparacion: bool, limite: int = 20) -> list[dict[str, Any]]:
    """Ordena el detalle por impacto económico y acota solo la presentación.

    La consulta original permanece íntegra para el archivo exportable. El límite
    evita que un desglose de miles de clientes convierta el chat en una página
    ilegible.
    """
    filas_validas = [fila for fila in filas if isinstance(fila, dict)]
    campo = "variacion_absoluta" if comparacion else "valor"
    if not comparacion:
        # El servicio inyecta el valor de la métrica solicitada antes de llamar.
        campo = "valor"
    return sorted(filas_validas, key=lambda fila: abs(_numero(fila.get(campo))), reverse=True)[:limite]


def construir_grafico_desglose(
    filas: list[dict[str, Any]],
    medida: str,
    agrupacion: str | None,
    comparacion: bool,
    nombres_periodos: tuple[str, str] = ("Período actual", "Período comparable"),
) -> dict[str, Any]:
    """Serie de los doce segmentos de mayor impacto para una vista legible."""
    etiqueta = _etiqueta_medida(medida)
    dimension = _etiqueta_agrupacion(agrupacion)
    preparadas = []
    for fila in filas:
        if not isinstance(fila, dict):
            continue
        preparadas.append({
            "segmento": str(fila.get("agrupacion") or "Sin clasificar"),
            "actual": _numero(fila.get("periodo_actual" if comparacion else medida)),
            "variacion": _numero(fila.get("variacion_absoluta")),
            **({"anterior": _numero(fila.get("periodo_anterior"))} if comparacion else {}),
        })
    clave_orden = "variacion" if comparacion else "actual"
    datos = sorted(preparadas, key=lambda fila: abs(_numero(fila.get(clave_orden))), reverse=True)[:12]
    return {
        "type": "bar",
        "title": f"{etiqueta} por {dimension.lower()} · principales segmentos",
        "xKey": "segmento",
        "format": "unidades" if medida == "ventas_unidades" else "porcentaje" if medida.endswith("_pct") else "eur",
        "series": (
            [
                {"key": "actual", "label": nombres_periodos[0], "color": "#0071e3"},
                {"key": "anterior", "label": nombres_periodos[1], "color": "#a7c7ed"},
            ]
            if comparacion else [{"key": "actual", "label": etiqueta, "color": "#0071e3"}]
        ),
        "data": datos,
    }


def renderizar_desglose_agrupado(
    filas: list[dict[str, Any]],
    medida: str,
    agrupacion: str | None,
    inicio: date,
    fin: date,
    comparacion: bool = False,
    inicio_anterior: date | None = None,
    fin_anterior: date | None = None,
    limite: int = 20,
    mantener_orden_sql: bool = False,
) -> str:
    """Tabla determinista para dimensiones comerciales de cualquier cardinalidad."""
    etiqueta = _etiqueta_medida(medida)
    dimension = _etiqueta_agrupacion(agrupacion)
    preparadas = []
    for fila in filas:
        if not isinstance(fila, dict):
            continue
        copia = dict(fila)
        copia["valor"] = _numero(copia.get(medida))
        preparadas.append(copia)
    visibles = preparadas[:limite] if mantener_orden_sql else _filas_desglose_visibles(preparadas, comparacion, limite)
    if not visibles:
        return (
            f"**{etiqueta} por {dimension.lower()}**\n\n"
            f"No hay datos entre **{inicio:%d-%m-%Y}** y **{fin:%d-%m-%Y}**."
        )
    lineas = [
        f"**{etiqueta} por {dimension.lower()}**",
        f"Período: **{etiqueta_ventana_fiscal(inicio, fin)}**" + (
            f" frente a **{etiqueta_ventana_fiscal(inicio_anterior, fin_anterior)}**." if comparacion and inicio_anterior and fin_anterior else "."
        ),
    ]
    formato = _entero if medida == "ventas_unidades" else _porcentaje if medida.endswith("_pct") else _eur
    if comparacion:
        actual_nombre, anterior_nombre = etiquetas_comparacion_fiscal(inicio, fin, inicio_anterior, fin_anterior) if inicio_anterior and fin_anterior else ("Actual", "Comparable")
        lineas.extend((
            f"| {dimension} | {actual_nombre} | {anterior_nombre} | {'Variación p.p.' if medida.endswith('_pct') else 'Variación'} | Variación % | Productos |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ))
        for fila in visibles:
            lineas.append(
                f"| {fila.get('agrupacion') or 'Sin clasificar'} | {formato(fila.get('periodo_actual'))} | "
                f"{formato(fila.get('periodo_anterior'))} | {formato(fila.get('variacion_pp') if medida.endswith('_pct') else fila.get('variacion_absoluta'))} | "
                f"{_porcentaje(fila.get('variacion_pct'))} | {_entero(fila.get('productos'))} |"
            )
    else:
        lineas.extend((
            f"| {dimension} | {etiqueta} | Productos | Clientes |",
            "| --- | ---: | ---: | ---: |",
        ))
        for fila in visibles:
            clientes = _entero(fila.get("clientes")) if "clientes" in fila else "—"
            lineas.append(
                f"| {fila.get('agrupacion') or 'Sin clasificar'} | {formato(fila.get(medida))} | "
                f"{_entero(fila.get('productos'))} | {clientes} |"
            )
    if len(filas) > len(visibles):
        lineas.append(f"\n- Se muestran los **{len(visibles)}** segmentos de mayor impacto de **{len(filas)}**; el archivo descargable conserva el resultado completo.")
    else:
        lineas.append(f"\n- **Segmentos mostrados:** {len(visibles)}.")
    return "\n".join(lineas)


def construir_grafico_puente_variacion(
    filas: list[dict[str, Any]], dimension: str | None,
) -> dict[str, Any]:
    """Crea la vista de precio/volumen/mix desde el puente ya calculado.

    El gráfico no intenta simular una cascada con valores dibujados por un LLM:
    representa las tres contribuciones exactas por segmento y permite contrastar
    visualmente cuál está moviendo las ventas.
    """
    etiqueta_dimension = _etiqueta_agrupacion(dimension)
    datos = [
        {
            "segmento": str(fila.get("entidad") or "Sin clasificar"),
            "volumen": _numero(fila.get("efecto_volumen_eur")),
            "mix": _numero(fila.get("efecto_mix_eur")),
            "precio": _numero(fila.get("efecto_precio_eur")),
        }
        for fila in filas
        if isinstance(fila, dict)
    ]
    datos.sort(key=lambda fila: abs(fila["volumen"] + fila["mix"] + fila["precio"]), reverse=True)
    return {
        "type": "bar",
        "title": f"Puente precio-volumen-mix por {etiqueta_dimension.lower()}",
        "xKey": "segmento",
        "format": "eur",
        "series": [
            {"key": "volumen", "label": "Volumen", "color": "#0071e3"},
            {"key": "mix", "label": "Mix", "color": "#ff9f0a"},
            {"key": "precio", "label": "Precio", "color": "#30d158"},
        ],
        "data": datos[:12],
    }


def renderizar_puente_variacion(
    filas: list[dict[str, Any]],
    dimension: str | None,
    inicio_anterior: date,
    fin_anterior: date,
    inicio_actual: date,
    fin_actual: date,
) -> str:
    """Explica un puente comercial con conciliación aritmética visible.

    Precio, volumen y mix se reciben de una herramienta SQL parametrizada. La
    suma de los tres efectos debe coincidir con ventas actuales menos ventas
    comparables; si no coincide, la diferencia se declara en vez de inventar
    una interpretación.
    """
    etiqueta_dimension = _etiqueta_agrupacion(dimension)
    preparadas = [fila for fila in filas if isinstance(fila, dict)]
    if not preparadas:
        return (
            "**Puente precio-volumen-mix**\n\n"
            f"No hay ventas comparables por {etiqueta_dimension.lower()} entre "
            f"**{inicio_anterior:%d-%m-%Y} – {fin_anterior:%d-%m-%Y}** y "
            f"**{inicio_actual:%d-%m-%Y} – {fin_actual:%d-%m-%Y}**."
        )

    for fila in preparadas:
        fila["variacion_observada"] = _numero(fila.get("ventas_periodo_b_eur")) - _numero(fila.get("ventas_periodo_a_eur"))
        fila["efecto_total"] = (
            _numero(fila.get("efecto_volumen_eur"))
            + _numero(fila.get("efecto_mix_eur"))
            + _numero(fila.get("efecto_precio_eur"))
        )
    visibles = sorted(preparadas, key=lambda fila: abs(_numero(fila["variacion_observada"])), reverse=True)[:12]
    ventas_anterior = sum(_numero(fila.get("ventas_periodo_a_eur")) for fila in preparadas)
    ventas_actual = sum(_numero(fila.get("ventas_periodo_b_eur")) for fila in preparadas)
    variacion = ventas_actual - ventas_anterior
    efecto_volumen = sum(_numero(fila.get("efecto_volumen_eur")) for fila in preparadas)
    efecto_mix = sum(_numero(fila.get("efecto_mix_eur")) for fila in preparadas)
    efecto_precio = sum(_numero(fila.get("efecto_precio_eur")) for fila in preparadas)
    conciliado = efecto_volumen + efecto_mix + efecto_precio
    residuo = variacion - conciliado
    estado_conciliacion = "conciliado" if abs(residuo) < 0.01 else "pendiente de revisar"

    lineas = [
        "**Puente precio-volumen-mix**",
        (
            f"Ventana comparable: **{inicio_anterior:%d-%m-%Y} – {fin_anterior:%d-%m-%Y}** · "
            f"ventana actual: **{inicio_actual:%d-%m-%Y} – {fin_actual:%d-%m-%Y}**."
        ),
        "| Concepto | Importe |",
        "| --- | ---: |",
        f"| Ventas comparables | {_eur(ventas_anterior)} |",
        f"| Efecto volumen | {_eur(efecto_volumen)} |",
        f"| Efecto mix | {_eur(efecto_mix)} |",
        f"| Efecto precio | {_eur(efecto_precio)} |",
        f"| Variación explicada | {_eur(conciliado)} |",
        f"| Variación observada | {_eur(variacion)} |",
        f"| Diferencia sin explicar | {_eur(residuo)} · {estado_conciliacion} |",
        "",
        f"### Segmentos con mayor movimiento · {etiqueta_dimension}",
        f"| {etiqueta_dimension} | Comparable | Actual | Volumen | Mix | Precio | Variación |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for fila in visibles:
        lineas.append(
            f"| {fila.get('entidad') or 'Sin clasificar'} | {_eur(fila.get('ventas_periodo_a_eur'))} | "
            f"{_eur(fila.get('ventas_periodo_b_eur'))} | {_eur(fila.get('efecto_volumen_eur'))} | "
            f"{_eur(fila.get('efecto_mix_eur'))} | {_eur(fila.get('efecto_precio_eur'))} | "
            f"{_eur(fila.get('variacion_observada'))} |"
        )
    if len(preparadas) > len(visibles):
        lineas.append(f"\n- Se muestran los {len(visibles)} {etiqueta_dimension.lower()} con mayor variación absoluta de {len(preparadas)}.")
    lineas.append(
        "- Volumen mide el cambio de unidades al precio medio comparable; mix mide el cambio de composición de SKU; "
        "precio mide el cambio de precio medio sobre las unidades actuales. No prueba por sí solo la causa comercial."
    )
    return "\n".join(lineas)


def construir_grafico_serie_temporal(
    filas: list[dict[str, Any]], medida: str,
) -> dict[str, Any]:
    """Convierte una serie diaria autorizada en una visualización estructurada."""
    etiqueta = _etiqueta_medida({"ventas": "ventas_eur", "unidades": "ventas_unidades", "mgd": "mgd_eur"}.get(medida, medida))
    datos = []
    for fila in filas:
        if not isinstance(fila, dict) or not fila.get("fecha"):
            continue
        fecha = _fecha_resultado(fila.get("fecha"))
        datos.append({
            "fecha": f"{fecha.day:02d} {MESES_RESPUESTA[fecha.month - 1][:3]}" if fecha else str(fila.get("fecha")),
            "valor": _numero(fila.get("valor")),
        })
    return {
        "type": "line",
        "title": f"Evolución diaria · {etiqueta}",
        "xKey": "fecha",
        "format": "unidades" if medida == "unidades" else "eur",
        "series": [{"key": "valor", "label": etiqueta, "color": "#0071e3"}],
        "data": datos,
    }


def renderizar_serie_temporal(
    filas: list[dict[str, Any]], medida: str, inicio: date, fin: date,
) -> str:
    """Presenta la serie diaria y su cobertura sin que el modelo agregue datos."""
    etiqueta = _etiqueta_medida({"ventas": "ventas_eur", "unidades": "ventas_unidades", "mgd": "mgd_eur"}.get(medida, medida))
    validas = [fila for fila in filas if isinstance(fila, dict) and fila.get("fecha")]
    formato = _entero if medida == "unidades" else _eur
    if not validas:
        return (
            f"**Evolución diaria · {etiqueta}**\n\n"
            f"No hay registros entre **{inicio:%d-%m-%Y}** y **{fin:%d-%m-%Y}**."
        )
    total = sum(_numero(fila.get("valor")) for fila in validas)
    maximo = max(validas, key=lambda fila: _numero(fila.get("valor")))
    minimo = min(validas, key=lambda fila: _numero(fila.get("valor")))
    fecha_minima = _fecha_resultado(validas[0].get("fecha"))
    fecha_maxima = _fecha_resultado(validas[-1].get("fecha"))
    lineas = [
        f"**Evolución diaria · {etiqueta}**",
        (
            f"Cobertura registrada: **{fecha_minima:%d-%m-%Y}** a **{fecha_maxima:%d-%m-%Y}** "
            f"dentro de la ventana solicitada **{inicio:%d-%m-%Y} – {fin:%d-%m-%Y}**."
        ),
        f"- **Total de la serie:** {formato(total)}.",
        f"- **Máximo diario:** {formato(maximo.get('valor'))} el {(_fecha_resultado(maximo.get('fecha')) or fecha_maxima):%d-%m-%Y}.",
        f"- **Mínimo diario:** {formato(minimo.get('valor'))} el {(_fecha_resultado(minimo.get('fecha')) or fecha_minima):%d-%m-%Y}.",
        "\n| Fecha | Valor |",
        "| --- | ---: |",
    ]
    for fila in validas[-20:]:
        fecha = _fecha_resultado(fila.get("fecha"))
        lineas.append(f"| {fecha:%d-%m-%Y} | {formato(fila.get('valor'))} |")
    if len(validas) > 20:
        lineas.append("\n- La tabla muestra los últimos 20 días con registro; el gráfico conserva toda la serie disponible.")
    return "\n".join(lineas)


def renderizar_comparacion_mensual(
    filas: list[dict[str, Any]],
    inicio_actual: date,
    fin_actual: date,
    inicio_anterior: date,
    fin_anterior: date,
    medida: str,
    ajuste_fecha: str | None = None,
) -> str:
    """Presenta una comparación mes a mes sin pedir cálculos al modelo.

    Incluye los meses sin ventas con valor cero y conserva la cobertura real
    devuelta por la base de datos, para que una ausencia no se presente como un
    mes completo de actividad.
    """
    por_mes = {str(fila.get("agrupacion", "")).zfill(2): fila for fila in filas if isinstance(fila, dict)}
    etiqueta = _etiqueta_medida(medida)
    actual_nombre, anterior_nombre = etiquetas_comparacion_fiscal(inicio_actual, fin_actual, inicio_anterior, fin_anterior)
    meses = _iterar_meses(inicio_actual, fin_actual)
    total_actual = total_anterior = 0.0
    lineas = [
        f"**Comparativa {actual_nombre} vs {anterior_nombre}**",
        f"Ventanas equivalentes: **{inicio_actual:%d-%m-%Y} – {fin_actual:%d-%m-%Y}** frente a **{inicio_anterior:%d-%m-%Y} – {fin_anterior:%d-%m-%Y}**.",
        "| Mes | " + actual_nombre + f" {etiqueta} | " + anterior_nombre + f" {etiqueta} | Variación | Variación % | Cobertura registrada |",
        "| --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for mes in meses:
        fila = por_mes.get(f"{mes.month:02d}", {})
        actual = _numero(fila.get("periodo_actual"))
        anterior = _numero(fila.get("periodo_anterior"))
        variacion = _numero(fila.get("variacion_absoluta"))
        variacion_pct = _numero(fila.get("variacion_pct"))
        total_actual += actual
        total_anterior += anterior
        cobertura_actual = _fecha_resultado(fila.get("fecha_minima_actual"))
        cobertura_fin = _fecha_resultado(fila.get("fecha_maxima_actual"))
        cobertura_anterior = _fecha_resultado(fila.get("fecha_minima_anterior"))
        cobertura_anterior_fin = _fecha_resultado(fila.get("fecha_maxima_anterior"))
        cobertura = (
            f"{cobertura_anterior:%d-%m}–{cobertura_anterior_fin:%d-%m} / {cobertura_actual:%d-%m}–{cobertura_fin:%d-%m}"
            if cobertura_actual and cobertura_fin and cobertura_anterior and cobertura_anterior_fin else "Sin registros en uno de los períodos"
        )
        formato = _entero if medida == "ventas_unidades" else _eur
        porcentaje = f"{variacion_pct:,.2f} %".replace(",", "X").replace(".", ",").replace("X", ".")
        lineas.append(
            f"| {MESES_RESPUESTA[mes.month - 1].capitalize()} | {formato(actual)} | {formato(anterior)} | {formato(variacion)} | {porcentaje} | {cobertura} |"
        )

    diferencia = total_actual - total_anterior
    diferencia_pct = (diferencia / abs(total_anterior) * 100) if total_anterior else 0.0
    formato = _entero if medida == "ventas_unidades" else _eur
    porcentaje_total = f"{diferencia_pct:,.2f} %".replace(",", "X").replace(".", ",").replace("X", ".")
    lineas.extend((
        "\n### Totales conciliados",
        f"- **{actual_nombre}:** {formato(total_actual)} · **{anterior_nombre}:** {formato(total_anterior)}.",
        f"- **Diferencia:** {formato(diferencia)} ({porcentaje_total}).",
        "- La suma de las filas mensuales coincide con los totales mostrados; los meses sin registros se presentan con valor 0.",
    ))
    if ajuste_fecha:
        lineas.append(f"- **Ajuste de fecha:** {ajuste_fecha}")
    return "\n".join(lineas)


def renderizar_resumen_financiero(
    fila: dict[str, Any] | None,
    inicio_actual: date,
    fin_actual: date,
    inicio_anterior: date | None = None,
    fin_anterior: date | None = None,
    ajuste_fecha: str | None = None,
) -> str:
    """Muestra ventas, MG y MGD desde una única consulta exacta."""
    fila = fila or {}
    actual_nombre, anterior_nombre = etiquetas_comparacion_fiscal(inicio_actual, fin_actual, inicio_anterior, fin_anterior) if inicio_anterior and fin_anterior else ("Periodo actual", "Periodo anterior")
    lineas = [
        "**Resumen financiero comparativo**" if inicio_anterior else "**Resumen financiero**",
        f"Periodo actual: **{etiqueta_ventana_fiscal(inicio_actual, fin_actual)}**" + (
            f" frente a **{etiqueta_ventana_fiscal(inicio_anterior, fin_anterior)}**." if inicio_anterior and fin_anterior else "."
        ),
    ]
    if inicio_anterior:
        lineas.extend((
            f"| Métrica | {actual_nombre} | {anterior_nombre} | Diferencia | Diferencia % |",
            "| --- | ---: | ---: | ---: | ---: |",
        ))
        for clave, etiqueta in (("ventas", "Ventas netas"), ("margen", "Margen bruto"), ("mgd", "MGD")):
            actual = _numero(fila.get(f"{clave}_periodo_actual"))
            anterior = _numero(fila.get(f"{clave}_periodo_anterior"))
            diferencia = actual - anterior
            pct = diferencia / abs(anterior) * 100 if anterior else 0.0
            pct_texto = f"{pct:,.2f} %".replace(",", "X").replace(".", ",").replace("X", ".")
            lineas.append(f"| {etiqueta} | {_eur(actual)} | {_eur(anterior)} | {_eur(diferencia)} | {pct_texto} |")
    else:
        lineas.extend((
            "| Métrica | Total |",
            "| --- | ---: |",
            f"| Ventas netas | {_eur(fila.get('ventas_periodo_actual'))} |",
            f"| Margen bruto | {_eur(fila.get('margen_periodo_actual'))} |",
            f"| MGD | {_eur(fila.get('mgd_periodo_actual'))} |",
        ))
    if ajuste_fecha:
        lineas.append(f"\n- **Ajuste de fecha:** {ajuste_fecha}")
    return "\n".join(lineas)


def _ultimo_dia_mes_respuesta(fecha: date) -> date:
    siguiente = (fecha.replace(day=28) + timedelta(days=4)).replace(day=1)
    return siguiente - timedelta(days=1)


def _primera_fila(resultados: dict[str, Any], nombre: str) -> dict[str, Any]:
    filas = resultados.get(nombre, [])
    return filas[0] if isinstance(filas, list) and filas and isinstance(filas[0], dict) else {}


def _principal_impulsor(resultados: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    candidatos: list[tuple[str, dict[str, Any]]] = []
    for dimension in DIMENSIONES_VENTAS:
        for fila in resultados.get(f"impulsores_{dimension}", []):
            if isinstance(fila, dict) and _numero(fila.get("ventas_variacion_absoluta")) < 0:
                candidatos.append((dimension, fila))
    if not candidatos:
        return None
    return min(candidatos, key=lambda candidato: _numero(candidato[1].get("ventas_variacion_absoluta")))


def renderizar_respuesta_analitica(dossier: dict[str, Any]) -> str:
    """Respaldo determinista si el modelo no respeta el contrato analítico."""
    resultados = dossier.get("resultados", {})
    resumen = _primera_fila(resultados, "resumen")
    ventas_actuales = resumen.get("ventas_periodo_actual", 0)
    ventas_anteriores = resumen.get("ventas_periodo_anterior", 0)
    variacion = resumen.get("ventas_variacion_absoluta", 0)
    variacion_pct = resumen.get("ventas_variacion_pct", 0)
    periodo_actual = dossier.get("periodo_actual", {})
    periodo_anterior = dossier.get("periodo_anterior", {})
    sentido = "crecen" if _numero(variacion) >= 0 else "caen"
    lineas = [
        "## Resumen ejecutivo",
        (
            f"**Las ventas {sentido} {_eur(variacion)} ({_porcentaje(variacion_pct)}).** "
            f"El periodo actual va del **{periodo_actual.get('inicio', 'N/D')}** al "
            f"**{periodo_actual.get('fin', 'N/D')}** ({_eur(ventas_actuales)}) y se compara con "
            f"{periodo_anterior.get('inicio', 'N/D')}–{periodo_anterior.get('fin', 'N/D')} "
            f"({_eur(ventas_anteriores)}), usando el mismo número de días."
        ),
        "\n## Qué explica el cambio",
    ]
    impulsor = _principal_impulsor(resultados)
    if impulsor:
        dimension, fila = impulsor
        lineas.append(
            f"- **Principal impacto — {dimension} {fila.get('agrupacion', 'Sin clasificar')}:** "
            f"{_eur(fila.get('ventas_variacion_absoluta'))} ({_porcentaje(fila.get('ventas_variacion_pct'))}) "
            f"respecto al periodo anterior. Explica el movimiento observado, no su causa comercial."
        )
    else:
        lineas.append("- No se pudo identificar un impulsor negativo con la evidencia disponible." if dossier.get("bloques_fallidos") else "- No hay un impulsor negativo identificable con los datos del periodo comparable.")

    lineas.extend(("\n## Top 5 movimientos", "| SKU | Producto | Familia | ABC | Actual | Anterior | Variación |", "| --- | --- | --- | --- | ---: | ---: | ---: |"))
    caidas = [
        fila for fila in resultados.get("top_caidas_sku", [])
        if isinstance(fila, dict) and _numero(fila.get("ventas_variacion_absoluta")) < 0
    ]
    if caidas:
        for fila in caidas[:5]:
            lineas.append(
                f"| {fila.get('sku', 'N/D')} | {fila.get('nombre') or 'Sin nombre'} | "
                f"{fila.get('familia', 'Sin familia')} | {fila.get('abc', 'N/D')} | "
                f"{_eur(fila.get('ventas_periodo_actual'))} | {_eur(fila.get('ventas_periodo_anterior'))} | "
                f"{_eur(fila.get('ventas_variacion_absoluta'))} |"
            )
    else:
        detalle = "No se pudo calcular el ranking de SKU" if "top_caidas_sku" in dossier.get("bloques_fallidos", []) else "No se identifican SKU con caída en el periodo"
        lineas.append(f"| N/D | {detalle} | - | - | - | - | - |")

    lineas.extend(("\n## Lectura ABC", "| Clase | Productos | Ventas actuales | Variación |", "| --- | ---: | ---: | ---: |"))
    abc = resultados.get("abc_ventas", [])
    if abc:
        for fila in abc:
            lineas.append(
                f"| {fila.get('abc', 'N/D')} | {int(_numero(fila.get('productos')))} | "
                f"{_eur(fila.get('ventas_periodo_actual'))} | {_eur(fila.get('ventas_variacion_absoluta'))} |"
            )
    else:
        lineas.append("| N/D | N/D | N/D | N/D |")

    lineas.append("\n## Qué haría ahora")
    if impulsor:
        dimension, fila = impulsor
        lineas.append(
            f"1. **Validar {dimension} {fila.get('agrupacion', 'Sin clasificar')}:** su impacto de "
            f"{_eur(fila.get('ventas_variacion_absoluta'))} justifica revisar documentos, marca y SKU antes de intervenir."
        )
    if caidas:
        primer_sku = caidas[0]
        lineas.append(
            f"2. **Abrir el SKU {primer_sku.get('sku', 'N/D')}:** revisar unidades, precio medio y margen; "
            f"es la mayor caída identificada ({_eur(primer_sku.get('ventas_variacion_absoluta'))})."
        )
    if not impulsor and not caidas:
        lineas.append("- No se propone una intervención hasta disponer de una variación negativa segmentada.")

    lineas.extend((
        "\n## Calidad del análisis",
        "- La comparación usa ventanas equivalentes. Las variaciones están verificadas en ventas; atribuir una causa exige contrastar documentos, unidades, precio, disponibilidad o promociones.",
    ))
    if dossier.get("bloques_fallidos"):
        lineas.append("- No se pudieron calcular todos los bloques; las conclusiones se limitan a la evidencia disponible.")
    return "\n".join(lineas)


def _texto_para_prompt(valor: Any) -> str:
    return re.sub(r"\s+", " ", str(valor or "Sin clasificar")).strip().replace('"', "'")


def crear_acciones_seguimiento(dossier: dict[str, Any]) -> list[dict[str, str]]:
    """Propone siguientes preguntas a partir de hallazgos concretos del dossier."""
    resultados = dossier.get("resultados", {})
    acciones: list[dict[str, str]] = []
    impulsor = _principal_impulsor(resultados)
    if impulsor:
        dimension, fila = impulsor
        segmento = _texto_para_prompt(fila.get("agrupacion"))
        acciones.append({
            "label": f"Explicar caída de {segmento}",
            "prompt": (
                f"Desglosa la variación de ventas de {dimension} '{segmento}' por marca y SKU entre el periodo actual y el anterior. "
                "Indica los 5 artículos que más explican la caída, sus ventas, variación en euros y clase ABC."
            ),
        })

    caidas = [
        fila for fila in resultados.get("top_caidas_sku", [])
        if isinstance(fila, dict) and _numero(fila.get("ventas_variacion_absoluta")) < 0
    ]
    if caidas:
        principal = caidas[0]
        sku = _texto_para_prompt(principal.get("sku"))
        acciones.append({
            "label": f"Analizar SKU {sku}",
            "prompt": (
                f"Para el SKU '{sku}', separa la caída entre unidades vendidas, precio medio, margen y MGD frente al periodo anterior. "
                "Incluye familia, marca y clase ABC para valorar su prioridad comercial."
            ),
        })

    abc_en_caida = next((
        fila for fila in resultados.get("abc_ventas", [])
        if isinstance(fila, dict) and fila.get("abc") == "A" and _numero(fila.get("ventas_variacion_absoluta")) < 0
    ), None)
    if abc_en_caida:
        acciones.append({
            "label": "Revisar caída de clase A",
            "prompt": (
                "Identifica los productos clase A que más han caído frente al periodo anterior y calcula cuánto aportan al descenso total. "
                "Agrúpalos por familia y marca."
            ),
        })

    resumen = _primera_fila(resultados, "resumen")
    if resumen and _numero(resumen.get("margen_variacion_absoluta")) < 0:
        acciones.append({
            "label": "Separar ventas y margen",
            "prompt": (
                "Compara la variación de ventas, margen bruto y MGD por familia. "
                "Señala dónde el margen cae más rápido que las ventas y cuantifica la diferencia."
            ),
        })

    return acciones[:4]
