"""Executive fiscal evidence from the same sales source used by the other modules."""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from .shared_sales import origen_ventas
from .semantic_metrics import CORTE_PRINCIPAL, CORTE_SECUNDARIO


def es_resumen_fiscal(pregunta: str) -> bool:
    """Keep specific requests (filters, series, named FYs, drilldowns) on their own path."""
    from .copilot_orchestrator import normalizar_texto

    q = re.sub(r"[^a-z0-9 ]+", " ", normalizar_texto(pregunta))
    q = " ".join(q.split())
    return bool(re.fullmatch(
        r"(?:(?:dame|muestrame|quiero|hazme) (?:un |el )?)?"
        r"(?:(?:como (?:vamos|nos va|va(?: la empresa| el negocio)?)|"
        r"resumen(?: ejecutivo| general)?(?: de la empresa| del negocio| de ventas)?|estado de la empresa|"
        r"balance(?: general)?|acumulado) )?"
        r"(?:(?:en lo que va del|en|de|del|durante) )?(?:(?:este|el) )?"
        r"(?:ano fiscal|ejercicio fiscal|acumulado fiscal|resumen fiscal)(?: actual| en curso)?"
        r"(?: (?:frente a|contra|vs) (?:el )?(?:ano|ejercicio)(?: fiscal)? anterior)?(?: por favor)?",
        q,
    ))


def _fecha(value: Any) -> date | None:
    return date.fromisoformat(str(value)[:10]) if value is not None else None


def _corte_previo(fecha: date) -> date:
    return fecha.replace(year=fecha.year - 1, day=28 if (fecha.month, fecha.day) == (2, 29) else fecha.day)


def _cantidad(value: Any) -> float | None:
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if value is not None else None


def construir_resumen_fiscal(db: Session, empresa_id: int, inicio: date, fin: date) -> dict[str, Any]:
    # Fixed SQL, scoped to the tenant and two FY ranges; every block sees the same
    # PostgreSQL statement snapshot, even during an import or a revision change.
    fuente = origen_ventas(db)
    if db.get_bind().dialect.name == "sqlite":
        anterior_sql = """CASE WHEN SUBSTR({col}, 6, 5) = '02-29'
            THEN DATE({col}, '-1 year', '-1 day') ELSE DATE({col}, '-1 year') END"""
    else:
        anterior_sql = "CAST({col} - INTERVAL '1 year' AS DATE)"
    rows = db.execute(text(f"""
        WITH dos_ejercicios AS (
            SELECT v.fecha_venta AS fecha, v.producto_id, v.cliente_id,
                   COALESCE(NULLIF(TRIM(p.seccion), ''), 'Sin sección') AS seccion,
                   v.ingreso_total AS venta, v.margen_bruto_eur AS mg, v.margen_destino_eur AS mgd,
                   CASE WHEN v.fecha_venta >= :inicio THEN 1 ELSE 0 END AS vigente
            FROM {fuente} v JOIN productos p ON p.id = v.producto_id
            WHERE p.empresa_id = :empresa AND (
                v.fecha_venta BETWEEN :inicio AND :fin OR
                v.fecha_venta BETWEEN :inicio_previo AND :fin_previo
            )
        ), corte AS (
            SELECT MAX(fecha) AS fecha FROM dos_ejercicios WHERE vigente = 1
        ), ventas AS (
            SELECT d.* FROM dos_ejercicios d CROSS JOIN corte
            WHERE d.vigente = 1 OR d.fecha <= ({anterior_sql.format(col='corte.fecha')})
        ), totales AS (
            SELECT vigente, MIN(fecha) AS desde, MAX(fecha) AS hasta,
                   COUNT(DISTINCT fecha) AS dias, SUM(venta) AS venta, SUM(mg) AS mg, SUM(mgd) AS mgd
            FROM ventas GROUP BY vigente
        ), comparacion AS (
            SELECT 1 AS disponible
            FROM totales a JOIN totales b ON a.vigente = 1 AND b.vigente = 0
            WHERE a.desde = :inicio AND b.desde = :inicio_previo AND b.hasta = ({anterior_sql.format(col='a.hasta')})
        ), secciones_cliente AS (
            SELECT cliente_id, seccion,
                   COALESCE(SUM(CASE WHEN vigente = 1 THEN venta END), 0) AS actual,
                   COALESCE(SUM(CASE WHEN vigente = 0 THEN venta END), 0) AS previo
            FROM ventas GROUP BY cliente_id, seccion
        ), ventas_cliente AS (
            SELECT c.id, COALESCE(c.nombre, 'Sin nombre') AS nombre, c.cliente_pk AS codigo,
                   SUM(s.actual) AS actual, SUM(s.previo) AS previo
            FROM secciones_cliente s JOIN clientes c ON c.id = s.cliente_id
            WHERE c.empresa_id = :empresa AND c.cliente_pk <> 'SIN-CLIENTE'
            GROUP BY c.id, c.nombre, c.cliente_pk
        ), top_clientes AS (
            SELECT * FROM ventas_cliente WHERE actual > 0 ORDER BY actual DESC, id LIMIT 10
        ), top_secciones AS (
            SELECT seccion, SUM(actual) AS actual, SUM(previo) AS previo
            FROM secciones_cliente GROUP BY seccion HAVING SUM(actual) > 0
            ORDER BY SUM(actual) DESC, seccion LIMIT 10
        ), contribuciones AS (
            SELECT 'Productos' AS tipo, producto_id AS id, SUM(venta) AS importe
            FROM ventas WHERE vigente = 1 GROUP BY producto_id HAVING SUM(venta) > 0
            UNION ALL
            SELECT 'Clientes', id, actual FROM ventas_cliente WHERE actual > 0
        ), acumulados AS (
            SELECT tipo, COALESCE(SUM(importe) OVER (
                PARTITION BY tipo ORDER BY importe DESC, id
                ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
            ), 0) AS acumulado, SUM(importe) OVER (PARTITION BY tipo) AS total
            FROM contribuciones
        ), clases AS (
            SELECT tipo,
                   SUM(CASE WHEN acumulado < total * :corte_a THEN 1 ELSE 0 END) AS a,
                   SUM(CASE WHEN acumulado >= total * :corte_a AND acumulado < total * :corte_b THEN 1 ELSE 0 END) AS b,
                   SUM(CASE WHEN acumulado >= total * :corte_b THEN 1 ELSE 0 END) AS c
            FROM acumulados GROUP BY tipo
        ), top_caidas AS (
            SELECT c.* FROM ventas_cliente c CROSS JOIN comparacion
            WHERE c.actual - c.previo < -0.005
            ORDER BY c.actual - c.previo, c.id LIMIT 3
        ), impactos AS (
            SELECT c.id, c.nombre, c.codigo, c.actual, c.previo, s.seccion,
                   s.actual - s.previo AS impacto,
                   ROW_NUMBER() OVER (PARTITION BY c.id ORDER BY s.actual - s.previo, s.seccion) AS orden
            FROM top_caidas c JOIN secciones_cliente s ON s.cliente_id = c.id
        )
        SELECT 'total' AS tipo, vigente AS orden, CAST(desde AS TEXT) AS texto1,
               CAST(hasta AS TEXT) AS texto2, NULL AS texto3, venta AS valor1, mg AS valor2,
               mgd AS valor3, dias AS valor4 FROM totales
        UNION ALL
        SELECT 'cliente', ROW_NUMBER() OVER (ORDER BY actual DESC, id), nombre, codigo, NULL, actual, previo, NULL, NULL
        FROM top_clientes
        UNION ALL
        SELECT 'seccion', ROW_NUMBER() OVER (ORDER BY actual DESC, seccion), seccion, NULL, NULL, actual, previo, NULL, NULL
        FROM top_secciones
        UNION ALL
        SELECT 'abc', NULL, tipo, NULL, NULL, a, b, c, NULL FROM clases
        UNION ALL
        SELECT 'alerta', ROW_NUMBER() OVER (ORDER BY actual - previo, id), nombre, codigo, seccion, actual, previo, impacto, NULL
        FROM impactos WHERE orden = 1
        ORDER BY tipo, orden
    """), {
        "empresa": empresa_id, "inicio": inicio, "fin": fin,
        "inicio_previo": _corte_previo(inicio), "fin_previo": _corte_previo(fin),
        "corte_a": CORTE_PRINCIPAL, "corte_b": CORTE_SECUNDARIO,
    }).mappings().all()
    total = {int(row["orden"]): row for row in rows if row["tipo"] == "total"}
    actual, previo = total.get(1, {}), total.get(0, {})
    ultima = _fecha(actual.get("texto2"))
    fin_actual = ultima or fin
    inicio_previo, fin_previo = _corte_previo(inicio), _corte_previo(fin_actual)
    aviso = _nota_cobertura(actual, previo, inicio, inicio_previo, fin_previo)
    comparable = aviso is None

    def tasa(fila: dict, clave: str) -> float | None:
        ventas, margen = fila.get("valor1"), fila.get(clave)
        return float(margen) / float(ventas) * 100 if margen is not None and ventas is not None and ventas > 0 else None

    kpis = []
    for metrica, clave, unidad in (
        ("ventas_eur", "valor1", "eur"), ("margen_eur", "valor2", "eur"), ("mgd_eur", "valor3", "eur"),
        ("margen_pct", "valor2", "porcentaje"), ("mgd_pct", "valor3", "porcentaje"),
    ):
        valor = actual.get(clave) if unidad == "eur" else tasa(actual, clave)
        base = (previo.get(clave) if unidad == "eur" else tasa(previo, clave)) if comparable else None
        cambio = float(valor) - float(base) if valor is not None and base is not None else None
        kpis.append({"clave": metrica, "actual": _cantidad(valor), "anterior": _cantidad(base),
                     "diferencia": _cantidad(cambio),
                     "relativa": _cantidad(cambio / float(base) * 100) if metrica == "ventas_eur" and cambio is not None and base > 0 else None})

    def ventas_rank(tipo: str) -> list:
        return [
            {tipo: fila["texto1"], **({"codigo": fila["texto2"]} if tipo == "cliente" else {}),
             "actual": _cantidad(fila["valor1"]),
             **({"previo": _cantidad(fila["valor2"]), "variacion_eur": _cantidad(fila["valor1"] - fila["valor2"])} if comparable else {})}
            for fila in rows if fila["tipo"] == tipo
        ]

    abc = {fila["texto1"]: fila for fila in rows if fila["tipo"] == "abc"}
    alertas = []
    if comparable:
        for fila in rows:
            if fila["tipo"] != "alerta":
                continue
            cambio = fila["valor1"] - fila["valor2"]
            alertas.append({"cliente": fila["texto1"], "codigo": fila["texto2"],
                            "variacion_eur": _cantidad(cambio), "variacion_pct": _cantidad(cambio / fila["valor2"] * 100) if fila["valor2"] > 0 else None,
                            "seccion": fila["texto3"], "impacto_eur": _cantidad(fila["valor3"])})
    estados = {
        "fiscal_abc": "Clasificación del período analizado, no del ABC de 90 días. Solo entidades con ventas netas positivas; se conserva en su clase la entidad que cruza cada corte (80 % / 95 %).",
        "fiscal_alertas": (
            "La sección indicada es la que más aporta a la caída neta de cada cliente. Otras secciones pueden compensarla; el desglose no identifica la causa comercial. Usa la sección del catálogo actual."
            if alertas else "Sin caídas netas de clientes identificados en el período comparable."
            if comparable else "No disponible: no se ha verificado un tramo equivalente del ejercicio anterior."
        ),
    }
    return {
        "perfil": "ejecutivo_fiscal", "medida": "resumen_financiero", "ultimo_dato": ultima,
        "periodo_actual": {"inicio": inicio, "fin": fin_actual},
        "periodo_anterior": {"inicio": inicio_previo, "fin": fin_previo},
        "kpis_fiscales": kpis, "comparabilidad": aviso,
        "introduccion": _introduccion(kpis[0], inicio, ultima, alertas),
        "aviso": "Las fechas con registros no certifican que todas las cargas estén completas. Los rankings de clientes excluyen ventas sin cliente identificado.",
        "resultados": {"fiscal_clientes": ventas_rank("cliente"), "fiscal_secciones": ventas_rank("seccion"),
                       "fiscal_abc": [{"agrupacion": nombre, **{clase: int(abc.get(nombre, {}).get(columna, 0)) if ultima else None
                                        for clase, columna in zip(("abc_a", "abc_b", "abc_c"), ("valor1", "valor2", "valor3"))}}
                                      for nombre in ("Productos", "Clientes")],
                       "fiscal_alertas": alertas},
        "estados": estados,
    }


def _introduccion(ventas: dict, inicio: date, ultima: date | None, alertas: list) -> str:
    from .copilot_evidence import valor_visible

    if not ultima:
        return f"Todavía no encuentro ventas registradas para FY{inicio.year}."
    intro = (f"Así vamos en FY{inicio.year} al {ultima:%d/%m/%Y}: "
             f"llevamos {valor_visible(ventas['actual'], 'eur')} en ventas.")
    cambio = ventas["diferencia"]
    if cambio is not None:
        direction = "más" if cambio > 0 else "menos"
        if cambio == 0:
            intro += f" Igual que en el mismo tramo de FY{inicio.year - 1}."
        else:
            intro += f" Son {valor_visible(abs(cambio), 'eur')} {direction} que en el mismo tramo de FY{inicio.year - 1}."
    if alertas:
        alerta = alertas[0]
        intro += (f" La mayor caída entre los clientes identificados es la de {alerta['cliente']}: "
                  f"{valor_visible(alerta['variacion_eur'], 'eur')}; la sección que más resta es {alerta['seccion']} "
                  f"({valor_visible(alerta['impacto_eur'], 'eur')}).")
    return intro


def _nota_cobertura(actual: dict, previo: dict, inicio: date, inicio_previo: date, fin_previo: date) -> str | None:
    if not actual:
        return "No encontré registros de ventas en el ejercicio solicitado; no he interpretado la ausencia como ventas cero."
    if not previo:
        return "No encontré registros de ventas en el tramo equivalente del ejercicio anterior; no lo he interpretado como ventas cero."

    def fmt(fecha: date) -> str:
        return fecha.strftime("%d/%m/%Y")

    def observado(fila: dict) -> str:
        return f"{fmt(_fecha(fila['texto1']))} a {fmt(_fecha(fila['texto2']))} ({fila['valor4']} días con registros)"

    if _fecha(actual["texto1"]) != inicio or _fecha(previo["texto1"]) != inicio_previo or _fecha(previo["texto2"]) != fin_previo:
        return (f"No puedo verificar la comparativa: hay registros en el ejercicio actual del {observado(actual)} "
                f"y en el anterior del {observado(previo)}. El tramo anterior esperado es "
                f"{fmt(inicio_previo)} a {fmt(fin_previo)}; ambos tramos deben empezar en su primer día fiscal "
                "y llegar al mismo corte. Esto no demuestra que falte una carga: puede haber días sin movimientos.")
    return None
