import unittest
import base64
import json
from datetime import date

from sqlalchemy import create_engine, text

from app.analitica_ventas import (
    crear_plan_analitico_ventas,
    crear_acciones_seguimiento,
    construir_grafico_comparacion_mensual,
    construir_grafico_puente_variacion,
    construir_grafico_serie_temporal,
    rango_clasificacion_abc,
    renderizar_respuesta_analitica,
    renderizar_puente_variacion,
    renderizar_ranking_sku,
    renderizar_serie_temporal,
    renderizar_resumen_mensual,
    respuesta_analitica_cumple_contrato,
    respuesta_analitica_es_verificable,
)
from app.copilot_orchestrator import IntentoSemantico, analizar_intencion, crear_consulta_semantica, resolver_periodo_anterior
from app.copilot_service import (
    build_chart_marker,
    build_followups_marker,
    build_metrics_marker,
    build_report_artifact_marker,
    build_sql_export_marker,
    extract_signed_report_artifact,
    extract_signed_sql_export,
    extract_signed_visuals,
)
from app.copilot_evidence import bloques_exportables, tarjetas_visibles


class AnaliticaVentasTests(unittest.TestCase):
    def test_tarjetas_y_archivo_conservan_mismas_unidades_y_nulos(self):
        vista = {"unidad": "eur", "bloques": [], "indicadores": {"formato": "eur", "tipo": "ejecutivo", "data": {
            "registros_actuales": 31, "ventas_eur": 0, "variacion_ventas_pct": -26.32, "clientes_activos": 9,
            "margen_eur": None, "variacion_pp": 2.25,
        }}}
        cards = tarjetas_visibles(vista)
        self.assertEqual([(c["valor"], c["unidad"]) for c in cards], [(0, "eur"), (-26.32, "porcentaje"), (9, "unidades"), (None, "eur"), (2.25, "pp")])
        detail = bloques_exportables(vista)[0]
        self.assertEqual(detail["filas"][0], [card["valor"] for card in cards])
        self.assertEqual([column["unidad"] for column in detail["columnas"]], [card["unidad"] for card in cards])

    def test_la_vista_no_incorpora_indicadores_o_graficos_sin_firma(self):
        canonical = build_chart_marker({"type": "bar", "data": [{"valor": 10}]})
        unsigned = canonical.splitlines()[0]
        self.assertEqual(extract_signed_visuals(unsigned), {})
        self.assertEqual(extract_signed_visuals(canonical[:-5] + "999 -->"), {})
        self.assertEqual(extract_signed_visuals(canonical)["grafico"]["data"], [{"valor": 10}])

    def test_serie_de_grafico_simple_se_exporta_y_respeta_ausencias(self):
        vista = {"unidad": "eur", "bloques": [], "grafico": {"title": "Ventas", "xKey": "mes", "yKey": "valor",
                 "data": [{"mes": "Mayo", "valor": 0}, {"mes": "Junio", "valor": None}]}}
        bloque = bloques_exportables(vista)[0]
        self.assertEqual(bloque["filas"], [["Mayo", 0], ["Junio", None]])
        self.assertEqual(bloque["columnas"][1]["unidad"], "eur")

    def test_comparacion_dentro_del_mismo_fy_identifica_cada_ventana(self):
        inicio, fin = date(2027, 4, 1), date(2027, 4, 24)
        anterior_inicio, anterior_fin = date(2027, 3, 1), date(2027, 3, 24)
        fila = {"referencia": "A", "producto": "Producto A", "periodo_actual": 200, "periodo_anterior": 150}
        tabla = renderizar_ranking_sku([fila], "ventas_eur", inicio, fin, True, anterior_inicio, anterior_fin)
        grafico = construir_grafico_comparacion_mensual([], inicio, fin, anterior_inicio, "ventas_eur", fin_anterior=anterior_fin)
        labels = ["FY2026 · 01/04–24/04", "FY2026 · 01/03–24/03"]
        self.assertIn(" | ".join(labels), tabla)
        self.assertEqual([serie["label"] for serie in grafico["series"]], labels)

    def test_serie_temporal_tiene_grafico_y_cobertura_deterministas(self):
        filas = [
            {"fecha": "2026-08-01", "valor": 100},
            {"fecha": "2026-08-02", "valor": 240},
        ]
        respuesta = renderizar_serie_temporal(filas, "ventas", date(2026, 8, 1), date(2026, 8, 2))
        grafico = construir_grafico_serie_temporal(filas, "ventas")

        self.assertIn("€340,00", respuesta)
        self.assertIn("Máximo diario", respuesta)
        self.assertEqual(grafico["type"], "line")
        self.assertEqual(grafico["data"][1], {"fecha": "02 ago", "valor": 240.0})

    def test_artifact_informe_firmado_recupera_solo_evidencia_original(self):
        dossier = {
            "periodo_actual": {"inicio": "2026-05-01", "fin": "2026-08-31"},
            "periodo_anterior": {"inicio": "2025-05-01", "fin": "2025-08-31"},
            "resultados": {"resumen": [{"ventas_periodo_actual": 1000}]},
        }
        marker = build_report_artifact_marker(dossier)
        self.assertEqual(extract_signed_report_artifact(marker)["resultados"]["resumen"][0]["ventas_periodo_actual"], 1000)
        marker_alterado = f"{marker[:-5]}0 -->"
        self.assertIsNone(extract_signed_report_artifact(marker_alterado))

    def test_puente_precio_volumen_mix_concilia_y_expone_tabla(self):
        filas = [
            {
                "entidad": "Portátiles", "ventas_periodo_a_eur": 1_000,
                "ventas_periodo_b_eur": 1_070, "efecto_volumen_eur": 40,
                "efecto_mix_eur": 10, "efecto_precio_eur": 20,
            },
            {
                "entidad": "Monitores", "ventas_periodo_a_eur": 500,
                "ventas_periodo_b_eur": 470, "efecto_volumen_eur": -20,
                "efecto_mix_eur": 0, "efecto_precio_eur": -10,
            },
        ]
        respuesta = renderizar_puente_variacion(
            filas, "familia", date(2025, 5, 1), date(2025, 7, 31), date(2026, 5, 1), date(2026, 7, 31),
        )
        grafico = construir_grafico_puente_variacion(filas, "familia")

        self.assertIn("Efecto volumen", respuesta)
        self.assertIn("€0,00 · conciliado", respuesta)
        self.assertIn("Portátiles", respuesta)
        self.assertEqual(grafico["series"][0]["label"], "Volumen")
        self.assertEqual(grafico["data"][0]["segmento"], "Portátiles")

    def test_anio_fiscal_compara_con_el_mismo_tramo_del_ejercicio_anterior(self):
        inicio, fin = resolver_periodo_anterior("anio_fiscal", date(2026, 5, 1), date(2026, 7, 24))

        self.assertEqual(inicio, date(2025, 5, 1))
        self.assertEqual(fin, date(2025, 7, 24))

    def test_mes_actual_compara_los_mismos_dias_del_mes_anterior(self):
        inicio, fin = resolver_periodo_anterior("mes_actual", date(2026, 8, 1), date(2026, 8, 14))

        self.assertEqual(inicio, date(2026, 7, 1))
        self.assertEqual(fin, date(2026, 7, 14))

    def test_accion_de_desglose_explica_el_anio_fiscal(self):
        marker = build_followups_marker(IntentoSemantico(
            tipo="ventas",
            medida="ventas_eur",
            periodo="anio_fiscal",
            fecha_inicio=date(2026, 5, 1),
            fecha_fin=date(2026, 7, 24),
        ))

        payload = marker.removeprefix("<!-- copilot_followups: ").removesuffix(" -->")
        acciones = json.loads(base64.b64decode(payload))['actions']
        self.assertIn("año fiscal actual", acciones[0]['prompt'])

    def test_exportacion_preserva_parametros_firmados(self):
        marker = build_sql_export_marker(
            "SELECT * FROM ventas_historicas WHERE fecha_venta BETWEEN :fecha_inicio AND :fecha_fin",
            trusted_query=True,
            query_params={"fecha_inicio": date(2026, 5, 1), "fecha_fin": date(2026, 7, 24)},
        )

        exportacion = extract_signed_sql_export(marker)

        self.assertIsNotNone(exportacion)
        sql_query, trusted_query, parametros = exportacion
        self.assertIn(":fecha_inicio", sql_query)
        self.assertTrue(trusted_query)
        self.assertEqual(parametros, {"fecha_fin": "2026-07-24", "fecha_inicio": "2026-05-01"})

    def test_exportacion_rechaza_parametros_manipulados(self):
        marker = build_sql_export_marker("SELECT 1", query_params={"familia": "Portátiles"})
        marker_manipulado = marker.replace("UG9ydMOhdGlsZXM", "TGVub3Zv")

        self.assertIsNone(extract_signed_sql_export(marker_manipulado))

    def test_rango_abc_contiene_noventa_dias(self):
        inicio, fin = rango_clasificacion_abc(date(2026, 7, 24))

        self.assertEqual(inicio, date(2026, 4, 26))
        self.assertEqual(fin, date(2026, 7, 24))

    def test_intencion_comercial_abc_prepara_parametros_dinamicos(self):
        intento, aclaracion = analizar_intencion([
            {"role": "user", "content": "Dame las ventas de los productos clase A en los últimos 30 días"},
        ])

        self.assertIsNone(aclaracion)
        self.assertIsNotNone(intento)
        self.assertEqual(intento.parametros["abc"], "A")
        self.assertIn("fecha_abc_inicio", intento.parametros)
        self.assertIn("fecha_abc_fin", intento.parametros)

    def test_pregunta_gerencial_activa_comparativa_mensual(self):
        intento, aclaracion = analizar_intencion([
            {"role": "user", "content": "¿Cómo va la empresa?"},
        ])

        self.assertIsNone(aclaracion)
        self.assertIsNotNone(intento)
        self.assertEqual(intento.tipo, "ventas")
        self.assertEqual(intento.periodo, "mes_actual")
        self.assertTrue(intento.comparacion)

    def test_desglose_mensual_incluye_todas_las_metricas_y_cobertura(self):
        motor = create_engine("sqlite://")
        with motor.begin() as conexion:
            conexion.execute(text("""
                CREATE TABLE productos (id INTEGER PRIMARY KEY, empresa_id INTEGER NOT NULL)
            """))
            conexion.execute(text("""
                CREATE TABLE ventas_historicas (
                    producto_id INTEGER NOT NULL, fecha_venta DATE NOT NULL,
                    ingreso_total FLOAT NOT NULL, cantidad_vendida INTEGER NOT NULL,
                    margen_bruto_eur FLOAT NOT NULL, margen_destino_eur FLOAT NOT NULL
                )
            """))
            conexion.execute(text("INSERT INTO productos (id, empresa_id) VALUES (1, 7), (2, 7)"))
            conexion.execute(text("""
                INSERT INTO ventas_historicas
                    (producto_id, fecha_venta, ingreso_total, cantidad_vendida, margen_bruto_eur, margen_destino_eur)
                VALUES
                    (1, '2025-05-05', 100, 2, 20, 15),
                    (2, '2025-05-31', 50, 1, 8, 6),
                    (1, '2025-06-30', 200, 4, 40, 30)
            """))
            intento = IntentoSemantico(
                tipo="rentabilidad",
                medida="mgd_eur",
                periodo="rango_personalizado",
                fecha_inicio=date(2025, 5, 5),
                fecha_fin=date(2025, 6, 30),
                agrupacion="mes",
                parametros={"fecha_inicio": date(2025, 5, 5), "fecha_fin": date(2025, 6, 30)},
            )
            consulta, parametros = crear_consulta_semantica(intento)
            filas = [dict(fila) for fila in conexion.execute(
                text(consulta), {"empresa_id": 7, **parametros}
            ).mappings().all()]

        self.assertEqual(len(filas), 2)
        self.assertEqual(filas[0]["ventas_eur"], 150)
        self.assertEqual(filas[0]["unidades"], 3)
        self.assertEqual(filas[0]["margen_eur"], 28)
        self.assertEqual(filas[0]["mgd_eur"], 21)
        self.assertEqual(str(filas[0]["fecha_minima"]), "2025-05-05")
        respuesta = renderizar_resumen_mensual(filas)
        self.assertIn("Último día con datos de ventas: 30-06-2025", respuesta)
        self.assertIn("| Mayo 2025 | €150,00 | 3 | €28,00 | €21,00 | 2 |", respuesta)
        self.assertIn("Suma de ventas mensuales:** €350,00", respuesta)

    def test_respaldo_analitico_cumple_contrato_y_cita_evidencias(self):
        dossier = {
            "periodo_actual": {"inicio": "2026-07-01", "fin": "2026-07-24"},
            "periodo_anterior": {"inicio": "2026-06-07", "fin": "2026-06-30"},
            "resultados": {
                "resumen": [{
                    "ventas_periodo_actual": 947600,
                    "ventas_periodo_anterior": 1000000,
                    "ventas_variacion_absoluta": -52400,
                    "ventas_variacion_pct": -5.24,
                    "comparacion_verificada": True,
                    "margen_variacion_absoluta": -8200,
                }],
                "impulsores_familia": [{
                    "agrupacion": "Portátiles",
                    "ventas_variacion_absoluta": -38900,
                    "ventas_variacion_pct": -40,
                }],
                "top_caidas_sku": [{
                    "sku": "POR-100",
                    "nombre": "Portátil Pro",
                    "familia": "Portátiles",
                    "abc": "A",
                    "ventas_periodo_actual": 12000,
                    "ventas_periodo_anterior": 25000,
                    "ventas_variacion_absoluta": -13000,
                }],
                "abc_ventas": [{
                    "abc": "A",
                    "productos": 12,
                    "ventas_periodo_actual": 700000,
                    "ventas_variacion_absoluta": -42000,
                }],
            },
        }

        respuesta = renderizar_respuesta_analitica(dossier)

        self.assertTrue(respuesta_analitica_cumple_contrato(respuesta))
        self.assertIn("-€52.400,00", respuesta)
        self.assertIn("Portátiles", respuesta)
        self.assertIn("POR-100", respuesta)
        self.assertNotIn("potenciar ventas", respuesta.casefold())
        self.assertTrue(respuesta_analitica_es_verificable(respuesta, dossier))

        marker = build_metrics_marker(dossier)
        metricas = extract_signed_visuals(marker)["indicadores"]["data"]
        self.assertEqual(metricas["ventas_eur"], 947600)
        self.assertEqual(metricas["variacion_ventas_pct"], -5.24)

        acciones = crear_acciones_seguimiento(dossier)
        self.assertEqual(len(acciones), 4)
        self.assertIn("Portátiles", acciones[0]["label"])
        self.assertIn("POR-100", acciones[1]["prompt"])
        self.assertIn("clase A", acciones[2]["prompt"])

    def test_contrato_de_evidencia_rechaza_importe_inventado_en_narracion(self):
        dossier = {
            "resultados": {
                "resumen": [{
                    "ventas_periodo_actual": 1000,
                    "ventas_periodo_anterior": 900,
                    "ventas_variacion_absoluta": 100,
                    "ventas_variacion_pct": 11.11,
                }],
                "top_caidas_sku": [{
                    "sku": "SKU-1", "nombre": "Producto", "familia": "Familia", "abc": "A",
                    "ventas_periodo_actual": 1000, "ventas_periodo_anterior": 900,
                    "ventas_variacion_absoluta": 100,
                }],
                "abc_ventas": [],
            },
        }
        respuesta = """## Resumen ejecutivo
Las ventas ascienden a €9.999,00.
## Qué explica el cambio
- **Cambio observado:** €100,00.
## Top 5 movimientos
| SKU | Producto | Familia | ABC | Actual | Anterior | Variación |
| --- | --- | --- | --- | ---: | ---: | ---: |
| SKU-1 | Producto | Familia | A | €1.000,00 | €900,00 | €100,00 |
## Lectura ABC
Sin detalle.
## Qué haría ahora
1. **Revisar SKU:** medir €100,00.
## Calidad del análisis
- Ventana comparable."""

        self.assertFalse(respuesta_analitica_es_verificable(respuesta, dossier))

    def test_filtro_abc_usa_ventas_reales_sin_producto_metricas(self):
        motor = create_engine("sqlite://")
        with motor.begin() as conexion:
            conexion.execute(text("""
                CREATE TABLE productos (
                    id INTEGER PRIMARY KEY,
                    empresa_id INTEGER NOT NULL,
                    nombre TEXT,
                    familia TEXT,
                    marca TEXT,
                    familia_marca TEXT,
                    seccion TEXT,
                    product_manager TEXT,
                    sku TEXT
                )
            """))
            conexion.execute(text("""
                CREATE TABLE clientes (
                    id INTEGER PRIMARY KEY,
                    empresa_id INTEGER NOT NULL,
                    cliente_pk TEXT,
                    nombre TEXT,
                    tipo_cliente TEXT,
                    comercial_cliente TEXT
                )
            """))
            conexion.execute(text("""
                CREATE TABLE ventas_historicas (
                    producto_id INTEGER NOT NULL,
                    cliente_id INTEGER,
                    fecha_venta DATE NOT NULL,
                    ingreso_total FLOAT NOT NULL,
                    cantidad_vendida INTEGER NOT NULL,
                    margen_bruto_eur FLOAT NOT NULL,
                    margen_destino_eur FLOAT NOT NULL,
                    kd TEXT,
                    comercial_factura TEXT
                )
            """))
            conexion.execute(text("""
                INSERT INTO productos (id, empresa_id, sku) VALUES
                    (1, 7, 'A-100'), (2, 7, 'B-100'), (3, 7, 'C-100'), (4, 8, 'OTRA')
            """))
            conexion.execute(text("""
                INSERT INTO ventas_historicas
                    (producto_id, fecha_venta, ingreso_total, cantidad_vendida, margen_bruto_eur, margen_destino_eur)
                VALUES
                    (1, '2026-07-24', 800, 1, 80, 70),
                    (2, '2026-07-24', 150, 1, 15, 12),
                    (3, '2026-07-24', 50, 1, 5, 4),
                    (4, '2026-07-24', 9000, 1, 900, 800)
            """))

            intento = IntentoSemantico(
                tipo="ventas",
                medida="ventas_eur",
                periodo="ultimos_30_dias",
                fecha_inicio=date(2026, 7, 1),
                fecha_fin=date(2026, 7, 24),
                parametros={
                    "fecha_inicio": date(2026, 7, 1),
                    "fecha_fin": date(2026, 7, 24),
                    "fecha_abc_inicio": date(2026, 4, 26),
                    "fecha_abc_fin": date(2026, 7, 24),
                    "abc": "A",
                },
            )
            consulta, parametros = crear_consulta_semantica(intento)
            filas = conexion.execute(text(consulta), {"empresa_id": 7, **parametros}).mappings().all()

        self.assertEqual(len(filas), 1)
        self.assertEqual(filas[0]["ventas_eur"], 800)

        plan = crear_plan_analitico_ventas(intento)
        self.assertIsNotNone(plan)
        self.assertEqual(len(plan.consultas), 12)
        consultas = {consulta_analitica.nombre: consulta_analitica.sql for consulta_analitica in plan.consultas}
        self.assertNotIn("JOIN clientes", consultas["resumen"])
        self.assertIn("JOIN clientes", consultas["clientes_activos"])
        with motor.begin() as conexion:
            resultados = {
                consulta_analitica.nombre: conexion.execute(
                    text(consulta_analitica.sql),
                    {"empresa_id": 7, **consulta_analitica.parametros},
                ).mappings().all()
                for consulta_analitica in plan.consultas
            }
        self.assertIn("ventas_periodo_actual", resultados["resumen"][0])
        self.assertEqual(resultados["resumen"][0]["ventas_periodo_actual"], 1000)
        self.assertEqual(len(resultados["top_caidas_sku"]), 3)


if __name__ == "__main__":
    unittest.main()
