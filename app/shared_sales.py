"""Comparativas comerciales deterministas compartidas por los módulos.

La vista usa los agregados publicados solo cuando su revisión está al día;
en otro caso consulta los hechos originales. No certifica la cobertura de carga.
"""
from datetime import date
import os
import re
from typing import Any

from sqlalchemy import text
from .sql_scope import join_cliente
from sqlalchemy.orm import Session


def marco_ventas_activo():
    return os.getenv("COPILOT_MARCO_V226", "false").strip().lower() in {"true", "1"}


DIMENSIONES = {
    "sku": ("CAST(p.id AS TEXT)", "COALESCE(p.sku, 'Sin SKU')", "COALESCE(p.nombre, 'Sin nombre')", ""),
    "cliente": ("CAST(c.id AS TEXT)", "COALESCE(c.cliente_pk, 'Sin identificar')", "COALESCE(c.nombre, 'Sin nombre cliente')", join_cliente("v")),
    "seccion": ("COALESCE(NULLIF(TRIM(p.seccion), ''), 'Sin sección')", "COALESCE(NULLIF(TRIM(p.seccion), ''), 'Sin sección')", "COALESCE(NULLIF(TRIM(p.seccion), ''), 'Sin sección')", ""),
    "familia": ("COALESCE(NULLIF(TRIM(p.familia), ''), 'Sin familia')", "COALESCE(NULLIF(TRIM(p.familia), ''), 'Sin familia')", "COALESCE(NULLIF(TRIM(p.familia), ''), 'Sin familia')", ""),
}
FILTROS = {"familia": "p.familia", "marca": "p.marca", "familia_marca": "p.familia_marca", "seccion": "p.seccion", "product_manager": "p.product_manager", "sku": "p.sku"}

AMBITOS_MARCO = {
    **FILTROS, "cliente_pk": "c.cliente_pk", "nombre_cliente": "c.nombre",
    "comercial_factura": "v.comercial_factura", "comercial_cliente": "c.comercial_cliente",
    "tipo_cliente": "c.tipo_cliente", "kd": "v.kd",
}
DIMENSIONES_MARCO = {
    **{k: f"COALESCE(NULLIF(TRIM({AMBITOS_MARCO[k]}), ''), 'Sin clasificar')" for k in
       ("familia", "marca", "seccion", "familia_marca", "product_manager", "comercial_factura",
        "comercial_cliente", "tipo_cliente", "kd")},
    "sku": "p.sku || ' · ' || p.nombre",
    "cliente": "CASE WHEN c.cliente_pk <> 'SIN-CLIENTE' THEN c.cliente_pk || ' · ' || c.nombre ELSE 'Sin cliente identificado' END",
}
MARCO_RELACIONES = {
    "empresa": ("seccion", "cliente"), "seccion": ("marca", "cliente"),
    "marca": ("seccion", "cliente"), "familia": ("sku", "cliente"),
    "product_manager": ("marca", "cliente"), "comercial_factura": ("cliente", "seccion"),
    "comercial_cliente": ("cliente", "seccion"), "tipo_cliente": ("seccion", "cliente"),
    "familia_marca": ("sku", "cliente"), "kd": ("seccion", "cliente"),
    "cliente_pk": ("seccion", "sku"), "nombre_cliente": ("seccion", "sku"),
    "sku": ("cliente", None),
}


def buscar_ambito_marco(db, empresa_id, nombre):
    """Solo coincidencias exactas y del tenant. No adivina cuando coinciden dos ámbitos."""
    catalogos = (
        ("seccion", "p.seccion", "p.seccion", "productos p", "p.empresa_id", "p.seccion"),
        ("marca", "p.marca", "p.marca", "productos p", "p.empresa_id", "p.marca"),
        ("familia", "p.familia", "p.familia", "productos p", "p.empresa_id", "p.familia"),
        ("product_manager", "p.product_manager", "p.product_manager", "productos p", "p.empresa_id", "p.product_manager"),
        ("sku", "p.sku", "p.nombre", "productos p", "p.empresa_id", "p.nombre"),
        ("cliente_pk", "c.cliente_pk", "c.nombre", "clientes c", "c.empresa_id", "c.nombre"),
        ("comercial_factura", "v.comercial_factura", "v.comercial_factura",
         "ventas_historicas v JOIN productos p ON p.id=v.producto_id", "p.empresa_id", "v.comercial_factura"),
    )
    partes = []
    nombre = nombre.strip()
    palabra = bool(re.fullmatch(r"[^\W\d_]{3,}", nombre))
    compacto = re.sub(r"(?<=[a-zA-Z])\s+(?=\d+$)", "", nombre)
    def normal_sql(campo):
        campo = f"LOWER(TRIM({campo}))"
        for caracter, base in zip("áéíóúÁÉÍÓÚüÜ", "aeiouaeiouuu"):
            campo = f"REPLACE({campo},'{caracter}','{base}')"
        return campo

    nombre_sql = normal_sql(":nombre")
    for campo, valor, etiqueta, origen, empresa, alternativo in catalogos:
        exacta = f"({normal_sql(valor)}={nombre_sql} OR {normal_sql(alternativo)}={nombre_sql}"
        if nombre != compacto and campo in {"cliente_pk", "sku"}:
            exacta += f" OR {normal_sql(alternativo)}={normal_sql(':compacto')}"
        exacta += ")"
        parcial = (f" OR LOWER(TRIM({alternativo})) LIKE LOWER(:prefijo) OR LOWER(TRIM({alternativo})) LIKE LOWER(:sufijo)"
                   if palabra and campo in {"cliente_pk", "comercial_factura"} else "")
        partes.append(f"SELECT DISTINCT '{campo}' campo,{valor} valor,{etiqueta} etiqueta,"
                      f"CASE WHEN {exacta} THEN 0 ELSE 1 END aproximada FROM {origen} "
                      f"WHERE {empresa}=:empresa_id AND ({exacta}{parcial})")
    filas = db.execute(text(" UNION ALL ".join(partes) + " ORDER BY aproximada,campo,valor LIMIT 12"),
                       {"empresa_id": empresa_id, "nombre": nombre, "compacto": compacto,
                        "prefijo": nombre + " %", "sufijo": "% " + nombre}).mappings().all()
    return [r for r in filas if r["aproximada"] == filas[0]["aproximada"]] if filas else []


def filtros_marco(filtros: dict, campos=AMBITOS_MARCO):
    if set(filtros) - set(campos):
        raise ValueError("Filtro fuera del marco de ventas")
    return (
        "".join(f" AND LOWER(TRIM({campos[k]})) = LOWER(TRIM(:f_{k}))" for k in filtros),
        {f"f_{k}": value for k, value in filtros.items()},
    )


def ventas_marco_sql(fuente, filtros, consulta, ambito, *, dimensiones=(), medida="ventas_eur",
                     ordenes=None, direccion=None, mensual=False):
    """Un origen y condiciones comunes; todos los identificadores son internos."""
    if fuente not in {"shared_sales_effective", "ventas_historicas"}:
        raise ValueError("Origen de ventas desconocido")
    condicion, _ = filtros_marco(filtros)
    if fuente == "shared_sales_effective":
        condicion += " AND v.empresa_id = :empresa_id"
    if consulta == "resumen":
        seleccionar = """
            SUM(CASE WHEN actual=1 THEN venta END) AS ventas_eur,
            SUM(CASE WHEN previo=1 THEN venta END) AS ventas_periodo_anterior,
            SUM(CASE WHEN actual=1 THEN unidades END) AS ventas_unidades,
            SUM(CASE WHEN previo=1 THEN unidades END) AS unidades_periodo_anterior,
            SUM(CASE WHEN actual=1 THEN mg END) AS margen_eur,
            SUM(CASE WHEN previo=1 THEN mg END) AS margen_periodo_anterior,
            SUM(CASE WHEN actual=1 THEN mgd END) AS mgd_eur,
            SUM(CASE WHEN previo=1 THEN mgd END) AS mgd_periodo_anterior,
            COUNT(DISTINCT CASE WHEN actual=1 THEN dia END) AS dias_actuales,
            COUNT(DISTINCT CASE WHEN previo=1 THEN dia END) AS dias_anteriores,
            COUNT(DISTINCT CASE WHEN actual=1 AND con_cliente=1 AND venta>0 THEN cliente END) AS clientes_activos,
            COUNT(DISTINCT CASE WHEN previo=1 AND con_cliente=1 AND venta>0 THEN cliente END) AS clientes_previos,
            SUM(CASE WHEN actual=1 AND con_cliente=0 THEN venta END) AS ventas_sin_cliente,
            COUNT(CASE WHEN actual=1 AND con_cliente=0 THEN 1 END) AS sin_cliente,
            MIN(CASE WHEN actual=1 THEN dia END) AS fecha_minima_actual,
            MAX(CASE WHEN actual=1 THEN dia END) AS fecha_maxima_actual,
            MIN(CASE WHEN previo=1 THEN dia END) AS fecha_minima_anterior,
            MAX(CASE WHEN previo=1 THEN dia END) AS fecha_maxima_anterior
        """
        final = f"SELECT {seleccionar} FROM base"
        proyeccion = """v.fecha_venta dia, v.cantidad_vendida unidades, v.margen_bruto_eur mg,
            v.margen_destino_eur mgd, c.id cliente,
            CASE WHEN c.cliente_pk <> 'SIN-CLIENTE' THEN 1 ELSE 0 END con_cliente"""
    elif consulta == "arbol":
        nivel_1, nivel_2 = MARCO_RELACIONES[ambito]
        proyeccion = f"{DIMENSIONES_MARCO[nivel_1]} padre, {DIMENSIONES_MARCO[nivel_2] if nivel_2 else 'NULL'} hijo"
        final = """
        , pares AS (
            SELECT padre,hijo, SUM(CASE WHEN actual=1 THEN venta ELSE 0 END) ahora,
                   SUM(CASE WHEN previo=1 THEN venta ELSE 0 END) antes FROM base GROUP BY padre,hijo
        ), padres AS (
            SELECT padre, SUM(ahora) ahora, SUM(antes) antes,
                   SUM(ahora)-SUM(antes) delta FROM pares GROUP BY padre
        ), elegibles AS (
            SELECT *, ROW_NUMBER() OVER (PARTITION BY CASE WHEN delta<0 THEN 0 ELSE 1 END
                ORDER BY ABS(delta) DESC,padre) puesto FROM padres
            WHERE ABS(delta)>=:umbral AND delta<>0
        ), hijos AS (
            SELECT pares.*, ROW_NUMBER() OVER (PARTITION BY pares.padre
                ORDER BY ABS(pares.ahora-pares.antes) DESC,hijo) puesto
            FROM pares JOIN elegibles e ON e.padre=pares.padre AND e.puesto<=(CASE WHEN e.delta<0 THEN 3 ELSE 2 END)
            WHERE hijo IS NOT NULL AND ((e.delta<0 AND pares.ahora<pares.antes) OR (e.delta>0 AND pares.ahora>pares.antes))
        ), cuadre AS (SELECT SUM(ahora) total_actual, SUM(antes) total_previo FROM padres)
        SELECT e.padre,e.ahora,e.antes,e.delta,h.hijo,h.ahora hijo_actual,h.antes hijo_previo,
               cuadre.total_actual,cuadre.total_previo
        FROM cuadre LEFT JOIN elegibles e ON e.puesto<=3
        LEFT JOIN hijos h ON h.padre=e.padre AND h.puesto<=3
        ORDER BY e.delta,e.padre,h.puesto
        """
    elif consulta in {"desglose", "serie"}:
        if consulta == "serie":
            # ISO-date substring es idéntico en SQLite y PostgreSQL.
            grano = "SUBSTR(CAST(v.fecha_venta AS TEXT),1,7)" if mensual else "CAST(v.fecha_venta AS TEXT)"
            proyeccion = f"{grano} entidad"
            categorias = ""
            campo = "'mes'" if mensual else "'dia'"
            particion = "actual,previo,entidad"
            limite = "ORDER BY entidad,actual DESC LIMIT 1000"
        else:
            if not dimensiones or set(dimensiones) - set(DIMENSIONES_MARCO):
                raise ValueError("Dimensión del desglose no soportada")
            proyeccion = ", ".join(f"{DIMENSIONES_MARCO[d]} AS {d}" for d in dimensiones)
            categorias = ", categorias AS (SELECT column1 AS tipo FROM (VALUES " + ", ".join(f"('{d}')" for d in dimensiones) + ") AS clases)"
            campo = "tipo"
            particion = "tipo, entidad"
            limite = "ORDER BY tipo,puesto"
        proyeccion += """, v.cantidad_vendida unidades, v.margen_bruto_eur mg,
            v.margen_destino_eur mgd, CASE WHEN c.cliente_pk <> 'SIN-CLIENTE' THEN c.id END cliente_valido"""
        agregados = ", ".join(
            f"{operacion}({'DISTINCT ' if clave == 'clientes' else ''}CASE WHEN {lado}=1"
            f"{' AND venta>0' if clave == 'clientes' else ''} THEN {valor} END) {clave}_{lado}"
            for lado in ("actual", "previo")
            for clave, operacion, valor in (
                ("venta", "SUM", "venta"), ("unidades", "SUM", "unidades"),
                ("mg", "SUM", "mg"), ("mgd", "SUM", "mgd"),
                ("clientes", "COUNT", "cliente_valido"),
            )
        )
        if consulta == "serie":
            final = f"SELECT {campo} tipo, entidad, actual, previo, {agregados} FROM base GROUP BY {particion} {limite}"
        else:
            selector = "CASE tipo " + " ".join(f"WHEN '{d}' THEN {d}" for d in dimensiones) + " END"
            metricas = {"ventas_eur": "venta", "resumen_financiero": "venta", "ventas_unidades": "unidades",
                        "margen_eur": "mg", "beneficio_eur": "mg", "mgd_eur": "mgd", "clientes_activos": "clientes"}
            alias = metricas.get(medida, "mgd" if medida == "mgd_pct" else "mg")
            metrica_sql = (f"CASE WHEN venta_actual>0 THEN 100.0*{alias}_actual/venta_actual END"
                           if medida.endswith("_pct") else f"COALESCE({alias}_actual,0)")
            delta = "COALESCE(venta_actual,0)-COALESCE(venta_previo,0)"
            signos = {"caidas": f"WHERE ({delta})<0", "subidas": f"WHERE ({delta})>0", "ambas": f"WHERE ({delta})<>0"}
            asc = [d for d in dimensiones if (ordenes or {}).get(d) == "asc"]
            puntaje = (f"-ABS({delta})" if direccion == "ambas" else delta if direccion == "caidas"
                        else f"-({delta})" if direccion == "subidas" else
                        "CASE tipo " + " ".join(f"WHEN '{d}' THEN ({metrica_sql})" for d in asc) + f" ELSE -({metrica_sql}) END"
                        if asc else f"-({metrica_sql})")
            tope = "CASE tipo " + " ".join(f"WHEN '{d}' THEN :lim_{d}" for d in dimensiones) + " END"
            orden = f"CASE WHEN ({puntaje}) IS NULL THEN 1 ELSE 0 END, {puntaje}, entidad"
            particionar = f"tipo, CASE WHEN ({delta})<0 THEN 0 ELSE 1 END" if direccion == "ambas" else "tipo"
            final = f"""
                {categorias}, agregado AS (
                    SELECT tipo, {selector} entidad, {agregados} FROM base CROSS JOIN categorias
                    WHERE tipo<>'cliente' OR ({selector})<>'Sin cliente identificado'
                    GROUP BY tipo, {selector}
                ), ranking AS (
                    SELECT *, ROW_NUMBER() OVER (PARTITION BY {particionar} ORDER BY {orden}) puesto
                    FROM agregado {signos.get(direccion, "")}
                )
                SELECT * FROM ranking WHERE puesto<=({tope}) {limite}
            """
    elif consulta == "margen":
        proyeccion = f"""{DIMENSIONES_MARCO[MARCO_RELACIONES[ambito][0]]} entidad,
            p.id producto, v.cantidad_vendida unidades, v.margen_bruto_eur mg, v.margen_destino_eur mgd"""
        final = """
            , sku_margen AS (
                SELECT entidad,producto,
                    SUM(CASE WHEN actual=1 THEN venta ELSE 0 END) va,
                    SUM(CASE WHEN previo=1 THEN venta ELSE 0 END) vp,
                    SUM(CASE WHEN actual=1 THEN unidades ELSE 0 END) ua,
                    SUM(CASE WHEN previo=1 THEN unidades ELSE 0 END) up,
                    SUM(CASE WHEN actual=1 THEN mg ELSE 0 END) mga,
                    SUM(CASE WHEN previo=1 THEN mg ELSE 0 END) mgp,
                    SUM(CASE WHEN actual=1 THEN mgd ELSE 0 END) mgda,
                    SUM(CASE WHEN previo=1 THEN mgd ELSE 0 END) mgdp
                FROM base GROUP BY entidad,producto
            )
            SELECT entidad,SUM(va) va,SUM(vp) vp,SUM(mga) mga,SUM(mgp) mgp,
                   SUM(mgda) mgda,SUM(mgdp) mgdp,
                   SUM(CASE WHEN ua>0 AND up>0 AND va>0 AND vp>0 THEN va - (1.0*vp/up)*ua END) efecto_precio_eur,
                   COUNT(CASE WHEN ua>0 AND up>0 AND va>0 AND vp>0 THEN 1 END) sku_comparables
            FROM sku_margen GROUP BY entidad ORDER BY SUM(mgda)-SUM(mgdp),entidad LIMIT 50
        """
    elif consulta == "extras":
        if ambito in {"seccion", "marca", "empresa"}:
            agregar_clientes = ambito != "marca"
            proyeccion = f"{DIMENSIONES_MARCO['sku']} sku, {DIMENSIONES_MARCO['cliente']} cliente"
            final = f"""
                , categorias AS (SELECT column1 AS tipo FROM (VALUES ('sku'){", ('cliente')" if agregar_clientes else ""}) AS clases)
                , totales AS (
                    SELECT tipo, CASE WHEN tipo='sku' THEN sku ELSE cliente END entidad,
                           SUM(CASE WHEN actual=1 THEN venta ELSE 0 END) ahora,
                           SUM(CASE WHEN previo=1 THEN venta ELSE 0 END) antes
                    FROM base CROSS JOIN categorias
                    WHERE tipo='sku' OR cliente<>'Sin cliente identificado'
                    GROUP BY tipo, CASE WHEN tipo='sku' THEN sku ELSE cliente END
                ), ranking AS (
                    SELECT *, ROW_NUMBER() OVER (PARTITION BY tipo ORDER BY ahora DESC,entidad) puesto
                    FROM totales WHERE ahora>0
                )
                SELECT * FROM ranking WHERE puesto<=5 ORDER BY tipo,puesto
            """
        elif ambito == "comercial_factura":
            proyeccion = f"{DIMENSIONES_MARCO['cliente']} entidad"
            final = """
                SELECT entidad, SUM(CASE WHEN previo=1 THEN venta ELSE 0 END) antes
                FROM base WHERE entidad<>'Sin cliente identificado'
                GROUP BY entidad
                HAVING COUNT(CASE WHEN previo=1 AND venta>0 THEN 1 END)>0
                   AND COUNT(CASE WHEN actual=1 AND venta>0 THEN 1 END)=0
                ORDER BY antes DESC,entidad LIMIT 50
            """
        elif ambito == "sku":
            proyeccion = "v.fecha_venta dia, v.cantidad_vendida unidades"
            final = "SELECT dia, actual, previo, SUM(venta) ventas_eur, SUM(unidades) ventas_unidades FROM base GROUP BY dia,actual,previo ORDER BY dia LIMIT 1000"
        else:
            raise ValueError("Sin extras para este ámbito")
    elif consulta == "posicion" and ambito in {"seccion", "marca"}:
        # Quitar solo el filtro de la dimensión que se compara, sin perder los demás.
        condicion, _ = filtros_marco({k: v for k, v in filtros.items() if k != ambito})
        if fuente == "shared_sales_effective":
            condicion += " AND v.empresa_id = :empresa_id"
        proyeccion = f"{DIMENSIONES_MARCO[ambito]} entidad"
        final = f"""
            , totales AS (SELECT entidad,SUM(venta) ahora FROM base WHERE actual=1 GROUP BY entidad)
            , ranking AS (
                SELECT entidad, ROW_NUMBER() OVER (ORDER BY ahora DESC,entidad) AS puesto,
                       COUNT(*) OVER () AS segmentos FROM totales
            )
            SELECT entidad,puesto,segmentos FROM ranking WHERE LOWER(entidad)=LOWER(:f_{ambito})
        """
    else:
        raise ValueError("Bloque de ventas desconocido")
    return f"""
        WITH base AS (
            SELECT v.ingreso_total venta, {proyeccion},
                   CASE WHEN v.fecha_venta BETWEEN :cs AND :ce THEN 1 ELSE 0 END actual,
                   CASE WHEN v.fecha_venta BETWEEN :ps AND :pe THEN 1 ELSE 0 END previo
            FROM {fuente} v JOIN productos p ON p.id=v.producto_id {join_cliente("v", opcional=True)}
            WHERE p.empresa_id=:empresa_id {condicion}
              AND ((v.fecha_venta BETWEEN :cs AND :ce) OR (v.fecha_venta BETWEEN :ps AND :pe))
        )
        {final}
    """


def stock_marco_sql(filtros):
    condicion, _ = filtros_marco(filtros, FILTROS)
    return f"""
        WITH corte AS (
            SELECT MAX(h.fecha_inventario) fecha FROM inventario_historico h
            JOIN productos p ON p.id=h.producto_id WHERE p.empresa_id=:empresa_id AND h.fecha_inventario<=:hoy
        )
        SELECT MAX(corte.fecha) fecha_stock, SUM(h.inventario_eur) inventario_eur,
               SUM(h.unidades_inventario) stock_unidades,
               SUM(CASE WHEN m.dias_cobertura>0 AND h.unidades_inventario>0
                        THEN 1.0*h.unidades_inventario/m.dias_cobertura END) tasa_diaria,
               COUNT(CASE WHEN h.unidades_inventario>0 AND (m.dias_cobertura IS NULL OR m.dias_cobertura<=0)
                          THEN 1 END) sin_cobertura
        FROM corte JOIN inventario_historico h ON h.fecha_inventario=corte.fecha
        JOIN productos p ON p.id=h.producto_id
        LEFT JOIN producto_metricas m ON m.producto_id=p.id
        WHERE p.empresa_id=:empresa_id {condicion}
    """


def stock_diagnostico_sql(fuente, filtros, agrupacion=None):
    if fuente not in {"shared_sales_effective", "ventas_historicas"}:
        raise ValueError("Origen de ventas desconocido")
    condicion, _ = filtros_marco(filtros, FILTROS)
    if agrupacion not in (None, *FILTROS):
        raise ValueError("Agrupación de stock no soportada")
    categoria = f"COALESCE(NULLIF(TRIM({FILTROS[agrupacion]}), ''), 'Sin clasificar')" if agrupacion else "NULL"
    tenant_v = "AND v.empresa_id=:empresa_id" if fuente == "shared_sales_effective" else ""
    final = """
        SELECT entidad,SUM(inv_actual) inventario_eur,SUM(inv_previo) inventario_previo_eur,
               COUNT(inv_actual) sku_actual,COUNT(inv_previo) sku_previo,
               SUM(inv_actual)-SUM(inv_previo) variacion_stock_eur
        FROM cartera GROUP BY entidad HAVING COUNT(inv_actual)>0 OR COUNT(inv_previo)>0
        ORDER BY inventario_eur DESC NULLS LAST,entidad LIMIT :limite_stock
    """ if agrupacion else """
        SELECT resumen.*,ranking.* FROM resumen LEFT JOIN ranking ON puesto<=5 ORDER BY tipo,puesto
    """
    return f"""
        WITH surtido AS (
            SELECT p.id,p.sku,p.nombre,p.seccion,p.marca,{categoria} entidad FROM productos p
            WHERE p.empresa_id=:empresa_id {condicion}
        ), ventas AS (
            SELECT v.producto_id,
                   SUM(CASE WHEN v.fecha_venta BETWEEN :cs AND :ce THEN v.ingreso_total END) va,
                   SUM(CASE WHEN v.fecha_venta BETWEEN :ps AND :pe THEN v.ingreso_total END) vp,
                   SUM(CASE WHEN v.fecha_venta BETWEEN :cs AND :ce THEN v.cantidad_vendida END) ua,
                   COUNT(CASE WHEN v.fecha_venta BETWEEN :ps AND :pe THEN 1 END) registros_previos
            FROM {fuente} v JOIN surtido ON surtido.id=v.producto_id
            WHERE (v.fecha_venta BETWEEN :cs AND :ce OR v.fecha_venta BETWEEN :ps AND :pe) {tenant_v}
            GROUP BY v.producto_id
        ), cartera AS (
            SELECT surtido.id,surtido.sku,surtido.nombre,surtido.seccion,surtido.marca,surtido.entidad,
                a.inventario_eur inv_actual, a.unidades_inventario inventario_unidades,
                b.inventario_eur inv_previo, ventas.va,ventas.vp,ventas.ua,ventas.registros_previos,
                CASE WHEN ventas.ua>0 AND a.unidades_inventario>=0
                     THEN 30.0*a.unidades_inventario/ventas.ua END dias_cobertura,
                CASE WHEN a.unidades_inventario=0 AND ventas.ua>0 THEN 1.0*ventas.ua/30 END demanda_sin_stock
            FROM surtido LEFT JOIN inventario_historico a ON a.producto_id=surtido.id AND a.fecha_inventario=:ce
            LEFT JOIN inventario_historico b ON b.producto_id=surtido.id AND b.fecha_inventario=:fecha_previa
            LEFT JOIN ventas ON ventas.producto_id=surtido.id
        ), resumen AS (
            SELECT SUM(inv_actual) total_actual,SUM(inv_previo) total_previo,SUM(inventario_unidades) total_unidades,
                   COUNT(inv_actual) sku_actual,COUNT(inv_previo) sku_previo,
                   SUM(CASE WHEN dias_cobertura>:umbral_sobrestock THEN inv_actual ELSE 0 END) eur_sobrestock,
                   COUNT(CASE WHEN dias_cobertura<:umbral_rotura AND ua>0 THEN 1 END) sku_rotura,
                   SUM(CASE WHEN inv_actual IS NOT NULL AND ua>0 THEN inventario_unidades END) stock_con_demanda,
                   SUM(CASE WHEN inv_actual IS NOT NULL AND ua>0 THEN 1.0*ua/30 END) demanda_diaria,
                   SUM(registros_previos) evidencia_previa FROM cartera
        ), candidatos AS (
            SELECT cartera.*, CASE WHEN dias_cobertura>:umbral_sobrestock THEN 'sobrestock' ELSE 'rotura' END tipo
            FROM cartera WHERE dias_cobertura>:umbral_sobrestock OR (dias_cobertura<:umbral_rotura AND ua>0)
        ), ranking AS (
            SELECT *,ROW_NUMBER() OVER (PARTITION BY tipo ORDER BY
                CASE WHEN tipo='sobrestock' THEN inv_actual ELSE va END DESC,id) puesto FROM candidatos
        )
        {final}
    """


def origen_ventas(db: Session) -> str:
    """La vista decide por transacción entre datos preparados y hechos actuales."""
    try:
        with db.begin_nested():
            db.execute(text("SELECT 1 FROM shared_sales_effective LIMIT 0"))
        return "shared_sales_effective"
    except Exception:
        # Migración o permiso aún no desplegado: continuar con la fuente real.
        return "ventas_historicas"


def revision_ventas(db: Session, empresa_id: int) -> int | None:
    """Versión de origen; None cuando todavía no existe la migración."""
    try:
        with db.begin_nested():
            valor = db.execute(text("SELECT source_revision FROM shared_sales_state WHERE empresa_id=:empresa_id"), {"empresa_id": empresa_id}).scalar()
        return int(valor) if valor is not None else None
    except Exception:
        return None


def ultimo_dia_ventas(db: Session, empresa_id: int, inicio: date, fin: date, filtros: dict[str, Any] | None = None) -> date | None:
    filtros = filtros or {}
    if set(filtros) - set(FILTROS):
        raise ValueError("Filtro no soportado por la comparativa compartida")
    condiciones = ["p.empresa_id = :empresa_id", "v.fecha_venta BETWEEN :inicio AND :fin"]
    parametros: dict[str, Any] = {"empresa_id": empresa_id, "inicio": inicio, "fin": fin}
    for clave, valor in filtros.items():
        if valor is not None:
            condiciones.append(f"LOWER(COALESCE({FILTROS[clave]}, '')) = LOWER(:f_{clave})")
            parametros[f"f_{clave}"] = valor
    fuente = origen_ventas(db)
    value = db.execute(text(f"SELECT MAX(v.fecha_venta) FROM {fuente} v JOIN productos p ON p.id = v.producto_id WHERE {' AND '.join(condiciones)}"), parametros).scalar()
    return date.fromisoformat(str(value)[:10]) if value else None


def comparar_ventas_por_dimension(
    db: Session, empresa_id: int, actual: tuple[date, date], anterior: tuple[date, date],
    dimension: str, filtros: dict[str, Any] | None = None, direccion: str | None = None, limite: int | None = None,
) -> list[dict[str, Any]]:
    """Devuelve ventas y unidades por entidad, con orden estable por impacto.

    Una base previa no positiva produce porcentaje N/D, no cero ni infinito.
    Los nombres y secciones son los del catálogo actual, no históricos.
    """
    if dimension not in DIMENSIONES or direccion not in {None, "subidas", "caidas"}:
        raise ValueError("Dimensión o dirección no soportada")
    if actual[0] > actual[1] or anterior[0] > anterior[1]:
        raise ValueError("Período inválido")
    filtros = filtros or {}
    if set(filtros) - set(FILTROS):
        raise ValueError("Filtro no soportado por la comparativa compartida")
    identificador, codigo, nombre, join = DIMENSIONES[dimension]
    condiciones = ["p.empresa_id = :empresa_id"]
    parametros: dict[str, Any] = {"empresa_id": empresa_id, "cs": actual[0], "ce": actual[1], "ps": anterior[0], "pe": anterior[1]}
    for clave, valor in filtros.items():
        if valor is not None:
            condiciones.append(f"LOWER(COALESCE({FILTROS[clave]}, '')) = LOWER(:f_{clave})")
            parametros[f"f_{clave}"] = valor
    if dimension == "cliente":
        condiciones.append("c.cliente_pk <> 'SIN-CLIENTE'")
    condiciones.append("((v.fecha_venta BETWEEN :cs AND :ce) OR (v.fecha_venta BETWEEN :ps AND :pe))")
    cambio = "(COALESCE(SUM(CASE WHEN v.fecha_venta BETWEEN :cs AND :ce THEN v.ingreso_total ELSE 0 END), 0) - COALESCE(SUM(CASE WHEN v.fecha_venta BETWEEN :ps AND :pe THEN v.ingreso_total ELSE 0 END), 0))"
    having = f"HAVING {cambio} {'< 0' if direccion == 'caidas' else '> 0'}" if direccion else ""
    orden = "ORDER BY cambio ASC, codigo ASC" if direccion == "caidas" else "ORDER BY cambio DESC, codigo ASC" if direccion == "subidas" else ""
    limite_sql = "LIMIT :limite" if limite is not None and direccion else ""
    if limite_sql:
        parametros["limite"] = max(1, min(limite, 50))
    fuente = origen_ventas(db)
    rows = db.execute(text(f"""
        SELECT {identificador} entidad_id, {codigo} codigo, {nombre} entidad,
          COALESCE(SUM(CASE WHEN v.fecha_venta BETWEEN :cs AND :ce THEN v.ingreso_total ELSE 0 END), 0) actual,
          COALESCE(SUM(CASE WHEN v.fecha_venta BETWEEN :ps AND :pe THEN v.ingreso_total ELSE 0 END), 0) previo,
          {cambio} AS cambio,
          COALESCE(SUM(CASE WHEN v.fecha_venta BETWEEN :cs AND :ce THEN v.cantidad_vendida ELSE 0 END), 0) unidades_actuales,
          COALESCE(SUM(CASE WHEN v.fecha_venta BETWEEN :ps AND :pe THEN v.cantidad_vendida ELSE 0 END), 0) unidades_previas
        FROM {fuente} v JOIN productos p ON p.id = v.producto_id {join}
        WHERE {' AND '.join(condiciones)}
        GROUP BY {identificador}, {codigo}, {nombre} {having} {orden} {limite_sql}
    """), parametros).mappings().all()
    result = []
    for row in rows:
        current, previous = float(row["actual"] or 0), float(row["previo"] or 0)
        delta = current - previous
        if direccion == "caidas" and delta >= 0 or direccion == "subidas" and delta <= 0:
            continue
        result.append({"entidad_id": row["entidad_id"], "codigo": row["codigo"], "entidad": row["entidad"],
                       "actual": current, "previo": previous, "variacion_eur": delta,
                       "variacion_pct": delta / previous * 100 if previous > 0 else None,
                       "unidades_actuales": float(row["unidades_actuales"] or 0),
                       "unidades_previas": float(row["unidades_previas"] or 0)})
    result.sort(key=lambda row: (-(abs(row["variacion_eur"])), str(row["codigo"])))
    return result[:max(1, min(limite, 50))] if limite is not None else result


def comprobar_extremos_periodos(db: Session, empresa_id: int, actual: tuple[date, date], anterior: tuple[date, date], filtros: dict[str, Any] | None = None) -> bool:
    """Control conservador: fechas extremas equivalentes no certifican cobertura."""
    filtros = filtros or {}
    if set(filtros) - set(FILTROS):
        raise ValueError("Filtro no soportado por la comparativa compartida")
    condiciones = ["p.empresa_id = :empresa_id"]
    parametros: dict[str, Any] = {"empresa_id": empresa_id, "cs": actual[0], "ce": actual[1], "ps": anterior[0], "pe": anterior[1]}
    for clave, valor in filtros.items():
        if valor is not None:
            condiciones.append(f"LOWER(COALESCE({FILTROS[clave]}, '')) = LOWER(:f_{clave})")
            parametros[f"f_{clave}"] = valor
    fuente = origen_ventas(db)
    row = db.execute(text(f"""
        SELECT MIN(CASE WHEN v.fecha_venta BETWEEN :cs AND :ce THEN v.fecha_venta END) primera_actual,
               MAX(CASE WHEN v.fecha_venta BETWEEN :cs AND :ce THEN v.fecha_venta END) ultima_actual,
               MIN(CASE WHEN v.fecha_venta BETWEEN :ps AND :pe THEN v.fecha_venta END) primera_anterior,
               MAX(CASE WHEN v.fecha_venta BETWEEN :ps AND :pe THEN v.fecha_venta END) ultima_anterior
        FROM {fuente} v JOIN productos p ON p.id = v.producto_id
        WHERE {' AND '.join(condiciones)}
          AND ((v.fecha_venta BETWEEN :cs AND :ce) OR (v.fecha_venta BETWEEN :ps AND :pe))
    """), parametros).mappings().one()
    def to_date(value: Any) -> date | None:
        return date.fromisoformat(str(value)[:10]) if value else None
    ca, cb, pa, pb = (to_date(row[key]) for key in ("primera_actual", "ultima_actual", "primera_anterior", "ultima_anterior"))
    return bool(ca and cb and pa and pb and (actual[1] - actual[0]).days == (anterior[1] - anterior[0]).days
                and (ca - actual[0]).days == (pa - anterior[0]).days and (actual[1] - cb).days == (anterior[1] - pb).days)
