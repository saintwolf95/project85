"""Stable public projection of a saved Copilot analytical result (no SQL or model calls)."""
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
import math
from typing import Any

from .analitica_ventas import etiqueta_ventana_fiscal


METRICAS = {
    "ventas_eur": ("Ventas", "eur"), "ventas_unidades": ("Unidades vendidas", "unidades"),
    "margen_eur": ("Margen bruto", "eur"), "margen_pct": ("Margen bruto", "porcentaje"),
    "mgd_eur": ("Margen en destino", "eur"), "mgd_pct": ("Margen en destino", "porcentaje"),
    "resumen_financiero": ("Ventas, margen bruto y MGD", "varias"),
    "inventario_eur": ("Valor de inventario", "eur"), "inventario_unidades": ("Stock", "unidades"),
    "matriz_productos": ("Matriz ABCXYZ", "varias"), "productos_alerta": ("Alertas de stock", "varias"),
    "clientes_activos": ("Clientes activos", "unidades"), "beneficio_eur": ("Beneficio", "eur"),
    "productos_sobrestock": ("Exceso de stock", "varias"), "senales": ("Señales verificadas", "varias"),
}
DIMENSIONES = {
    "sku": "Productos", "cliente": "Clientes", "tipo_cliente": "Tipos de cliente", "seccion": "Secciones",
    "familia": "Familias", "marca": "Marcas", "familia_marca": "Familias y marcas", "mes": "Meses",
    "comercial_cliente": "Comerciales del cliente", "comercial_factura": "Comerciales de factura", "kd": "KD",
    "product_manager": "Product Managers", "resumen": "Indicadores", "total": "Total", "datos": "Resultado", "matriz": "Matriz ABCXYZ", "comparacion": "Comparación",
    "tendencia": "Evolución", "puente": "Precio, volumen y mix", "senales": "Señales verificadas",
    "clientes_activos": "Clientes activos", "clientes_comparativa": "Clientes", "top_productos": "Productos destacados",
    "top_caidas_sku": "Productos con mayor caída", "estado_bloques": "Estado de los bloques",
    "fiscal_clientes": "Top 10 clientes", "fiscal_secciones": "Top 10 secciones",
    "fiscal_abc": "Distribución ABC fiscal", "fiscal_alertas": "Mayores caídas por cliente",
    "marco_caidas": "Dónde caemos", "marco_subidas": "Dónde mejoramos",
    "marco_contribuyentes": "Quién lo explica", "marco_cuadre": "Cuadre de la variación",
    "marco_stock": "Último stock fechado",
    "marco_clientes_perdidos": "Clientes sin ventas positivas en el tramo actual",
    "marco_posicion": "Posición en el ranking",
    "marco_sobrestock": "SKU con sobrestock", "marco_rotura": "SKU en riesgo de rotura",
    "marco_margen": "Precio y brecha MG−MGD",
    "marco_cartera": "Peso y MGD de los clientes del ranking actual",
}
FILTROS = {
    "sku": "Código de producto", "nombre_producto": "Producto", "familia": "Familia", "marca": "Marca",
    "seccion": "Sección", "cliente_pk": "Código de cliente", "nombre_cliente": "Cliente", "tipo_cliente": "Tipo de cliente",
    "familia_marca": "Familia y marca",
    "comercial_cliente": "Comercial del cliente", "comercial_factura": "Comercial de factura", "kd": "KD",
    "abc": "Clase ABC", "xyz": "Clase XYZ", "matriz_abc": "Cuadrante ABCXYZ", "product_manager": "Product Manager",
    "dias_cobertura": "Días de cobertura", "cobertura_max": "Cobertura máxima", "cobertura_min": "Cobertura mínima",
    "cuadrante": "Cuadrante", "tipo_accion": "Tipo de acción", "stock_min": "Stock mínimo", "stock_max": "Stock máximo",
}
TEXTOS = {
    "referencia": "Código de producto", "sku": "Código de producto", "codigo": "Código", "producto": "Producto",
    "nombre": "Nombre", "agrupacion": "Descripción", "entidad": "Entidad", "familia": "Familia", "marca": "Marca",
    "seccion": "Sección", "cliente": "Cliente", "cuadrante": "Cuadrante", "abc": "ABC", "xyz": "XYZ",
    "matriz_abc": "ABCXYZ", "tipo_accion": "Acción", "fecha": "Fecha", "periodo_inicio": "Desde", "periodo_fin": "Hasta",
    "detector": "Detector", "agente": "Agente", "estado": "Estado", "Bloque": "Bloque", "Estado": "Estado",
    "nodo_padre": "Segmento explicado", "fecha_stock": "Fecha de stock",
}
NUMEROS = {
    **{key: pair for key, pair in METRICAS.items() if pair[1] != "varias"},
    "ventas_periodo_actual": ("Ventas actuales", "eur"), "ventas_periodo_anterior": ("Ventas comparadas", "eur"),
    "ventas_variacion_absoluta": ("Variación de ventas", "eur"), "ventas_variacion_pct": ("Variación de ventas", "porcentaje"),
    "variacion_ventas_eur": ("Variación de ventas", "eur"), "variacion_ventas_pct": ("Variación de ventas", "porcentaje"),
    "margen_periodo_actual": ("Margen bruto actual", "eur"), "margen_periodo_anterior": ("Margen bruto comparado", "eur"),
    "mgd_periodo_actual": ("MGD actual", "eur"), "mgd_periodo_anterior": ("MGD comparado", "eur"),
    "unidades_periodo_actual": ("Unidades actuales", "unidades"), "unidades_periodo_anterior": ("Unidades comparadas", "unidades"),
    "productos": ("Productos", "unidades"), "clientes": ("Clientes", "unidades"), "clientes_activos": ("Clientes activos", "unidades"),
    "sku_con_venta": ("Productos vendidos", "unidades"), "unidades": ("Unidades", "unidades"),
    "variacion_pct": ("Variación relativa", "porcentaje"), "variacion_pp": ("Diferencia en puntos porcentuales", "pp"),
    "diferencia_observada_pct": ("Diferencia provisional relativa", "porcentaje"),
    "stock_unidades": ("Stock", "unidades"), "stock_disponible": ("Stock disponible", "unidades"),
    "dias_cobertura": ("Cobertura", "dias"), "cobertura_dias": ("Cobertura", "dias"),
    "ventas_90d": ("Ventas en 90 días", "eur"), "beneficio_90d": ("Margen bruto en 90 días", "eur"),
    "margen_stock_eur": ("Margen potencial de stock", "eur"), "beneficio_eur": ("Beneficio", "eur"),
    "impacto_eur": ("Impacto", "eur"), "confianza_pct": ("Confianza", "porcentaje"),
    "ventas_periodo_a_eur": ("Ventas comparadas", "eur"), "ventas_periodo_b_eur": ("Ventas actuales", "eur"),
    "efecto_volumen_eur": ("Efecto volumen", "eur"), "efecto_mix_eur": ("Efecto mix", "eur"),
    "efecto_precio_eur": ("Efecto precio", "eur"), "precio_medio_a_eur": ("Precio medio comparado", "eur"),
    "precio_medio_b_eur": ("Precio medio actual", "eur"), "variacion_observada": ("Variación observada", "eur"),
    "variacion_eur": ("Variación", "eur"),
    "aporte_pct": ("% que explica del padre", "porcentaje"),
    "dias_actuales": ("Días con ventas actuales", "dias"), "dias_anteriores": ("Días con ventas comparados", "dias"),
    "caidas_eur": ("Caídas destacadas", "eur"), "subidas_eur": ("Subidas destacadas", "eur"),
    "resto_eur": ("Resto", "eur"),
    "puesto": ("Posición", "unidades"), "segmentos": ("Segmentos del ranking", "unidades"),
    "variacion_stock_eur": ("Variación de stock", "eur"), "eur_sobrestock": ("Valor en sobrestock", "eur"),
    "inventario_previo_eur": ("Stock a la fecha comparable", "eur"), "sku_rotura": ("SKU en riesgo", "unidades"),
    "sku_actual": ("SKU en la carga actual", "unidades"), "sku_previo": ("SKU en la carga anterior", "unidades"),
    "delta_mg_pp": ("Variación % MG", "pp"), "delta_mgd_pp": ("Variación % MGD", "pp"),
    "brecha_actual_pp": ("Brecha MG−MGD actual", "pp"), "brecha_previa_pp": ("Brecha MG−MGD comparable", "pp"),
    "brecha_delta_pp": ("Variación de la brecha", "pp"), "sku_comparables": ("SKU con precio comparable", "unidades"),
    "peso_actual_pct": ("Peso actual", "porcentaje"), "peso_previo_pct": ("Peso anterior de esos clientes", "porcentaje"),
    "abc_a": ("Clase A", "unidades"), "abc_b": ("Clase B", "unidades"), "abc_c": ("Clase C", "unidades"),
}
UNIDADES = {"eur": "€", "porcentaje": "%", "pp": "p. p.", "dias": "días", "unidades": ""}
ESTADOS = {"calculado": "Calculado", "sin_datos": "Sin datos", "error": "No se pudo calcular", "no_disponible": "No disponible"}
MAX_FILAS_BLOQUE = 1000


def _date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except (ValueError, TypeError):
        return None


def _ventana(value: Any) -> dict[str, str] | None:
    if not isinstance(value, dict):
        return None
    inicio, fin = _date(value.get("inicio")), _date(value.get("fin"))
    return {"inicio": inicio.isoformat(), "fin": fin.isoformat(), "etiqueta": etiqueta_ventana_fiscal(inicio, fin)} if inicio and fin else None


def _scalar(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        value = float(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value if value is None or isinstance(value, (str, int, float, bool)) else None


def _block_label(key: str) -> str:
    if key in DIMENSIONES:
        return DIMENSIONES[key]
    for prefix, label in (("caidas_", "Caídas"), ("subidas_", "Subidas"), ("impulsores_", "Impacto")):
        if key.startswith(prefix):
            return f"{label} · {DIMENSIONES.get(key.removeprefix(prefix), key.removeprefix(prefix))}"
    for metrica, (label, _) in METRICAS.items():
        if key.startswith(metrica + "_"):
            return f"{label} · {_block_label(key.removeprefix(metrica + '_'))}"
    return key.replace("_", " ").capitalize()


def _column(key: str, block: str, unit: str, actual: dict | None, anterior: dict | None) -> dict | None:
    if block == "fiscal_abc" and key == "agrupacion":
        return {"clave": key, "etiqueta": "Dimensión", "unidad": "texto"}
    if block == "fiscal_alertas" and key in {"variacion_eur", "variacion_pct", "seccion", "impacto_eur"}:
        label, units = {
            "variacion_eur": ("Caída del cliente en euros", "eur"), "variacion_pct": ("Caída relativa del cliente", "porcentaje"),
            "seccion": ("Sección con mayor caída", "texto"), "impacto_eur": ("Caída en esa sección", "eur"),
        }[key]
        return {"clave": key, "etiqueta": label, "unidad": units}
    if key in TEXTOS:
        text = DIMENSIONES.get(block, "Descripción") if key == "agrupacion" else TEXTOS[key]
        return {"clave": key, "etiqueta": text, "unidad": "texto"}
    if key in {"periodo_actual", "actual", "periodo_anterior", "previo"}:
        current = key in {"periodo_actual", "actual"}
        period = actual if current else anterior
        label = period["etiqueta"] if period else "Actual" if current else "Comparable"
        return {"clave": key, "etiqueta": label, "unidad": unit}
    generic = {"valor": "Valor", "variacion_absoluta": "Variación", "diferencia_observada": "Diferencia provisional"}
    if key in generic:
        return {"clave": key, "etiqueta": generic[key], "unidad": "pp" if unit == "porcentaje" and key != "valor" else unit}
    if key in NUMEROS:
        label, units = NUMEROS[key]
        return {"clave": key, "etiqueta": label, "unidad": units}
    return None


def _status(text: str, rows: list) -> str:
    text = text.lower()
    if "error" in text or "no se pudo" in text:
        return "error"
    if "no disponible" in text or "no verificable" in text:
        return "no_disponible"
    if "sin " in text or not rows and not text:
        return "sin_datos"
    return "calculado"


def crear_vista_informe(dossier: dict[str, Any]) -> dict[str, Any]:
    """Project authorized analytical columns to one bounded, exportable result."""
    measure = dossier.get("medida", "ventas_eur")
    metric, unit = METRICAS.get(measure, ("Análisis de negocio", "varias"))
    actual, anterior = _ventana(dossier.get("periodo_actual")), _ventana(dossier.get("periodo_anterior"))
    parameters = dossier.get("filtros") or {}
    filters = [{"nombre": FILTROS[k], "valor": _scalar(v)} for k, v in parameters.items() if k in FILTROS]
    results = dossier.get("resultados") or {}
    blocks, last_dates = [], []
    details = dossier.get("estados") or {}
    block_windows = dossier.get("ventanas_bloques") or {}
    for key, rows in results.items():
        if key == "estado_bloques" or key.endswith("_estado_bloques"):
            continue
        rows = [row for row in (rows if isinstance(rows, list) else [rows]) if isinstance(row, dict)]
        keys = list(dict.fromkeys(k for row in rows for k in row))
        if (key == "sku" or key.endswith("_sku")) and rows and all(row.get("productos") == 1 for row in rows):
            keys = [key for key in keys if key != "productos"]  # One row is already one product.
        if any(row.get("comparacion_provisional") for row in rows):
            keys = [k for k in keys if k not in {"variacion_absoluta", "variacion_pct"}]
        for row in rows:
            last_dates.extend(value for k in ("fecha_maxima_actual", "fecha_maxima", "fecha_ultima") if (value := _date(row.get(k))))
        block_unit = "eur" if key in {"fiscal_clientes", "fiscal_secciones"} else next((pair[1] for m, pair in METRICAS.items() if key.startswith(m + "_")), unit)
        own_actual, own_anterior = (_ventana(w) for w in block_windows[key]) if key in block_windows else (None, None)
        columns = [column for k in keys if (column := _column(k, key, block_unit, own_actual or actual, own_anterior or anterior))]
        detail = details.get(key, "")
        block_rows = [[_scalar(row.get(c["clave"])) for c in columns] for row in rows[:MAX_FILAS_BLOQUE]] if columns else []
        status = _status(detail, block_rows)
        blocks.append({"clave": key, "titulo": _block_label(key), "estado": status, "detalle": detail or None,
                       "columnas": columns, "filas": block_rows, "limitado": (len(rows) >= MAX_FILAS_BLOQUE),
                       **({"periodo_actual": own_actual, "periodo_anterior": own_anterior} if key in block_windows else {})})
    for key, detail in details.items():
        if key not in results:
            blocks.append({"clave": key, "titulo": _block_label(key), "estado": _status(detail, []), "detalle": detail,
                           "columnas": [], "filas": [], "limitado": False})
    if (last_data := _date(dossier.get("ultimo_dato"))):
        last_dates.append(last_data)
    fiscal = {}
    if dossier.get("perfil") == "ejecutivo_fiscal":
        kpis = [
            {"clave": item["clave"], "etiqueta": {"margen_pct": "%MG", "mgd_pct": "%MGD"}.get(item["clave"], METRICAS[item["clave"]][0]),
             "unidad": METRICAS[item["clave"]][1],
             **{field: _scalar(item.get(field)) for field in ("actual", "anterior", "diferencia", "relativa")}}
            for item in dossier["kpis_fiscales"]
        ]
        fiscal = {"perfil": "ejecutivo_fiscal", "introduccion": dossier["introduccion"],
                  "comparabilidad": dossier.get("comparabilidad"), "kpis_fiscales": kpis}
    return {"version": 1, "metrica": metric, "unidad": unit, "periodo_actual": actual, "periodo_anterior": anterior,
            "ultimo_dato": max(last_dates).isoformat() if last_dates else None, "filtros": filters, "bloques": blocks,
            "aviso": dossier.get("aviso") or None, **fiscal}


def valor_visible(value: Any, unit: str) -> str:
    if value is None:
        return "N/D"
    if isinstance(value, bool):
        return "Sí" if value else "No"
    if isinstance(value, (int, float)) and unit in UNIDADES:
        decimals = 2 if unit in {"porcentaje", "pp", "dias"} else 0
        rounded = Decimal(str(value)).quantize(Decimal(10) ** -decimals, rounding=ROUND_HALF_UP)
        formatted = f"{rounded:,.{decimals}f}".replace(",", "X").replace(".", ",").replace("X", ".")
        return f"{formatted} {UNIDADES[unit]}".rstrip()
    return str(value)


def cabecera_columna(column: dict) -> str:
    unit = UNIDADES.get(column["unidad"])
    return f"{column['etiqueta']} ({unit})" if unit else column["etiqueta"]


def detalle_bloque(block: dict) -> str:
    state = block.get("detalle") or ESTADOS.get(block["estado"], "No disponible")
    if block.get("periodo_actual"):
        state += f" · {block['periodo_actual']['etiqueta']}"
    if block.get("periodo_anterior"):
        state += f" · Frente a {block['periodo_anterior']['etiqueta']}"
    return state + (" · Resultado limitado a las filas guardadas." if block.get("limitado") else "")


def metadatos_vista(vista: dict) -> list[tuple[str, str]]:
    fields = [("Métrica", vista["metrica"]), ("Período analizado", (vista.get("periodo_actual") or {}).get("etiqueta", "No disponible"))]
    if vista.get("periodo_anterior"):
        fields.append(("Período comparado", vista["periodo_anterior"]["etiqueta"]))
    fields.append(("Último dato observado", vista.get("ultimo_dato") or "No disponible"))
    fields.extend((f["nombre"], str(f["valor"])) for f in vista["filtros"])
    if vista.get("aviso"):
        fields.append(("Nota", vista["aviso"]))
    if vista.get("introduccion"):
        fields.insert(0, ("Resumen", vista["introduccion"]))
    if vista.get("comparabilidad"):
        fields.append(("Comparación", vista["comparabilidad"]))
    return fields


def tarjetas_visibles(vista: dict) -> list[dict]:
    indicators = vista.get("indicadores")
    if not isinstance(indicators, dict) or not isinstance(data := indicators.get("data"), dict):
        return []
    unit = indicators.get("formato", vista["unidad"])
    cards = []
    for key, value in data.items():
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            if value is not None or indicators.get("tipo") not in {"ejecutivo", "marco"}:
                continue
        column = _column(key, "resumen", unit, vista.get("periodo_actual"), vista.get("periodo_anterior"))
        if column and column["unidad"] != "texto":
            if indicators.get("tipo") == "marco" and key in {"margen_pct", "mgd_pct"}:
                column["etiqueta"] = "% MG" if key == "margen_pct" else "% MGD"
            cards.append({**column, "valor": _scalar(value)})
        if len(cards) == (10 if indicators.get("tipo") == "marco" else 6):
            break
    return cards


def bloques_exportables(vista: dict) -> list[dict]:
    """The visible indicators and graph series also travel with the saved details."""
    blocks = []
    if vista.get("perfil") == "ejecutivo_fiscal":
        for unit, title, delta_unit in (("eur", "Ventas y márgenes", "eur"), ("porcentaje", "Tasas de margen", "pp")):
            columns = [{"clave": key, "etiqueta": label, "unidad": measure} for key, label, measure in (
                ("etiqueta", "Indicador", "texto"),
                ("actual", (vista.get("periodo_actual") or {}).get("etiqueta", "Actual").split(" · ")[0], unit),
                ("anterior", (vista.get("periodo_anterior") or {}).get("etiqueta", "Ejercicio anterior").split(" · ")[0], unit),
                ("diferencia", "Variación", delta_unit),
            )]
            if unit == "eur":
                columns.append({"clave": "relativa", "etiqueta": "Variación relativa (solo ventas)", "unidad": "porcentaje"})
            blocks.append({"titulo": title, "estado": "calculado", "columnas": columns,
                           "filas": [[item[col["clave"]] for col in columns] for item in vista["kpis_fiscales"] if item["unidad"] == unit]})
    if cards := tarjetas_visibles(vista):
        blocks.append({"titulo": "Indicadores del resumen", "estado": "calculado",
                       "columnas": [{k: v for k, v in card.items() if k != "valor"} for card in cards],
                       "filas": [[card["valor"] for card in cards]]})
    blocks.extend(vista["bloques"])
    if isinstance(chart := vista.get("grafico"), dict) and isinstance(chart.get("data"), list):
        dimension = chart.get("xKey")
        series = [s for s in (chart.get("series") or []) if isinstance(s, dict) and s.get("key") and s.get("label")]
        if not series and chart.get("yKey"):
            series = [{"key": chart["yKey"], "label": chart.get("title") or chart["yKey"]}]
        columns = [{"clave": dimension, "etiqueta": "Categoría", "unidad": "texto"}] + [
            {"clave": s["key"], "etiqueta": s["label"], "unidad": chart.get("format") or vista["unidad"]}
            for s in series
        ]
        if dimension and len(columns) > 1 and chart["data"]:
            blocks.append({"titulo": "Serie del gráfico", "estado": "calculado", "columnas": columns,
                           "filas": [[_scalar(row.get(col["clave"])) for col in columns] for row in chart["data"] if isinstance(row, dict)]})
    return blocks
