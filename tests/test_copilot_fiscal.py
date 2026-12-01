from datetime import date
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.copilot_evidence import bloques_exportables, crear_vista_informe
from app.copilot_fiscal import construir_resumen_fiscal, es_resumen_fiscal


INICIO, FIN, CORTE = date(2026, 5, 1), date(2026, 11, 25), date(2026, 10, 24)


class ResumenFiscalTest(unittest.TestCase):
    def setUp(self):
        test_url = os.getenv("COPILOT_TEST_POSTGRES_URL")
        if test_url:
            url = make_url(test_url)
            self.assertEqual((url.drivername, url.host, url.database), ("postgresql+psycopg", "127.0.0.1", "copilot_v215_qa"))
        self.engine = create_engine(test_url or "sqlite://")
        self.addCleanup(self.engine.dispose)
        self.db = Session(self.engine)
        self.addCleanup(self.db.close)
        if test_url:
            schema = "fiscal_qa_" + uuid4().hex
            self.db.execute(text(f"CREATE SCHEMA {schema}"))
            self.db.execute(text(f"SET LOCAL search_path TO {schema}"))
            # The entire isolated fixture is rolled back on close.
        for ddl in (
            "CREATE TABLE productos (id INT PRIMARY KEY, empresa_id INT, seccion TEXT)",
            "CREATE TABLE clientes (id INT PRIMARY KEY, empresa_id INT, cliente_pk TEXT, nombre TEXT)",
            """CREATE TABLE ventas_historicas (
                producto_id INT, cliente_id INT, fecha_venta DATE, ingreso_total DOUBLE PRECISION,
                margen_bruto_eur DOUBLE PRECISION, margen_destino_eur DOUBLE PRECISION
            )""",
        ):
            self.db.execute(text(ddl))
        self.db.execute(text("INSERT INTO productos VALUES (1,1,'Gráficas'),(2,1,'Portátiles'),(3,2,'Otra empresa')"))
        self.db.execute(text("INSERT INTO clientes VALUES (1,1,'QA-A','Cliente A'),(2,1,'QA-B','Cliente B'),(3,1,'SIN-CLIENTE','Sin identificar'),(4,2,'OCULTO','Otra empresa')"))

    def ventas(self, *rows):
        self.db.execute(text("INSERT INTO ventas_historicas VALUES (:p,:c,:f,:v,:mg,:mgd)"),
                        [dict(zip(("p", "c", "f", "v", "mg", "mgd"), (p, c, date.fromisoformat(f), v, mg, mgd)))
                         for p, c, f, v, mg, mgd in rows])

    def muestra(self):
        self.ventas(
            (1, 1, "2026-05-01", 100, 25, 18),
            (2, 1, "2026-10-24", 65, 16, 11),
            (2, 2, "2026-10-24", 230, 46, 34),
            (2, 3, "2026-10-24", 5, 1, -3),
            (1, 1, "2025-05-01", 190, 38, 19),
            (2, 1, "2025-10-24", 10, 2, 1),
            (1, 2, "2025-10-24", 100, 20, 10),
            (2, 1, "2025-10-25", 10_000, 10_000, 10_000),
            (2, 4, "2025-05-01", 20, 0, 0),  # Unknown to this tenant.
            (3, 4, "2026-10-24", 30_000, 0, 0),
        )

    def test_routing_is_scoped(self):
        for question in ("Como vamos en el año fiscal", "¿Cómo va la empresa este ejercicio fiscal?",
                         "Dame un resumen ejecutivo del año fiscal en curso", "Resumen fiscal",
                         "¿Cómo nos va en lo que va del año fiscal?",
                         "¿Cómo vamos en el año fiscal vs. el año fiscal anterior?"):
            self.assertTrue(es_resumen_fiscal(question), question)
        for question in ("Cómo va la empresa este mes", "Cómo vamos en el año fiscal por familia",
                         "Tendencia diaria del año fiscal", "¿Cómo vamos en el año fiscal vs presupuesto?",
                         "Resumen del año fiscal FY2025", "Ventas del año fiscal para AMAZON"):
            self.assertFalse(es_resumen_fiscal(question), question)

    def test_five_kpis_and_commercial_attribution(self):
        self.muestra()
        dossier = construir_resumen_fiscal(self.db, 1, INICIO, FIN)
        self.assertIsNone(dossier["comparabilidad"])
        self.assertEqual(dossier["periodo_actual"]["fin"], CORTE)
        self.assertEqual(dossier["periodo_anterior"]["fin"], date(2025, 10, 24))
        kpis = {k["clave"]: k for k in dossier["kpis_fiscales"]}
        self.assertEqual(kpis["ventas_eur"], {"clave": "ventas_eur", "actual": 400, "anterior": 320, "diferencia": 80, "relativa": 25})
        self.assertEqual([kpis["margen_eur"]["actual"], kpis["mgd_eur"]["actual"]], [88, 60])
        self.assertEqual([kpis["margen_pct"]["actual"], kpis["mgd_pct"]["actual"]], [22, 15])
        self.assertEqual([kpis["margen_pct"]["diferencia"], kpis["mgd_pct"]["diferencia"]], [3.25, 5.63])
        blocks = dossier["resultados"]
        self.assertEqual([x["cliente"] for x in blocks["fiscal_clientes"]], ["Cliente B", "Cliente A"])
        self.assertEqual([x["seccion"] for x in blocks["fiscal_secciones"]], ["Portátiles", "Gráficas"])
        self.assertEqual(blocks["fiscal_alertas"], [{"cliente": "Cliente A", "codigo": "QA-A",
            "variacion_eur": -35, "variacion_pct": -17.5, "seccion": "Gráficas", "impacto_eur": -90}])
        self.assertEqual(blocks["fiscal_abc"], [{"agrupacion": "Productos", "abc_a": 2, "abc_b": 0, "abc_c": 0},
            {"agrupacion": "Clientes", "abc_a": 2, "abc_b": 0, "abc_c": 0}])

    def test_incomplete_or_missing_history_does_not_invent_deltas(self):
        self.ventas((1, 1, "2026-05-01", 10, 3, 2), (1, 1, "2026-10-24", 90, 12, 10),
                    (2, 1, "2025-05-05", 200, 30, 20), (1, 1, "2025-10-23", 30, 6, 5))
        dossier = construir_resumen_fiscal(self.db, 1, INICIO, FIN)
        self.assertIn("05/05/2025 a 23/10/2025", dossier["comparabilidad"])
        self.assertEqual(dossier["kpis_fiscales"][0]["actual"], 100)
        self.assertTrue(all(k["anterior"] is None and k["diferencia"] is None for k in dossier["kpis_fiscales"]))
        self.assertNotIn("previo", dossier["resultados"]["fiscal_clientes"][0])
        self.assertEqual(dossier["resultados"]["fiscal_alertas"], [])
        empty = construir_resumen_fiscal(self.db, 2, INICIO, FIN)
        self.assertIn("no he interpretado la ausencia como ventas cero", empty["comparabilidad"])
        self.assertIsNone(empty["kpis_fiscales"][0]["actual"])
        self.assertIsNone(empty["resultados"]["fiscal_abc"][0]["abc_a"])

    def test_ranking_caps_and_abc_cutoffs(self):
        extra = [(10 + i, 1, f"Sección fiscal {i}") for i in range(12)]
        self.db.execute(text("INSERT INTO productos VALUES (:id,:empresa,:nombre)"),
                        [dict(zip(("id", "empresa", "nombre"), row)) for row in extra])
        self.db.execute(text("INSERT INTO clientes VALUES (:id,1,:codigo,:nombre)"),
                        [{"id": id, "codigo": f"CLI{id}", "nombre": f"Cliente {id}"} for id, _, _ in extra])
        importes = (800, 140, 50, 2, 1, 1, 1, 1, 1, 1, 1, 1)
        self.ventas(*[(id, id, "2026-05-01", amount, 0, 0) for (id, _, _), amount in zip(extra, importes)])
        dossier = construir_resumen_fiscal(self.db, 1, INICIO, FIN)
        bloques = dossier["resultados"]
        self.assertEqual(len(bloques["fiscal_clientes"]), 10)
        self.assertEqual(len(bloques["fiscal_secciones"]), 10)
        self.assertEqual([row["actual"] for row in bloques["fiscal_clientes"][:4]], [800, 140, 50, 2])
        self.assertEqual([(r["abc_a"], r["abc_b"], r["abc_c"]) for r in bloques["fiscal_abc"]], [(1, 2, 9), (1, 2, 9)])

    def test_leap_day_and_zero_denominator(self):
        self.ventas((1, 1, "2023-05-01", 100, 10, 9), (1, 1, "2024-02-29", -100, -11, -9),
                    (1, 1, "2022-05-01", 100, 10, 8), (1, 1, "2023-02-28", -100, 2, 1),
                    (1, 1, "2023-03-01", 10_000, 7, 7))
        dossier = construir_resumen_fiscal(self.db, 1, date(2023, 5, 1), date(2024, 3, 20))
        self.assertEqual(dossier["periodo_anterior"]["fin"], date(2023, 2, 28))
        self.assertIsNone(dossier["comparabilidad"])
        self.assertEqual(dossier["kpis_fiscales"][0]["diferencia"], 0)
        self.assertIsNone(dossier["kpis_fiscales"][0]["relativa"])
        self.assertIsNone(dossier["kpis_fiscales"][3]["actual"])

    def test_shared_source_and_saved_result_exports_without_daily_detail(self):
        from app.copilot_service import extract_signed_report_artifact, process_copilot_chat
        from app.copilot_pdf import generar_pdf_informe
        from app.copilot_downloads import _csv, _xlsx
        from openpyxl import load_workbook

        self.muestra()
        self.db.execute(text("CREATE VIEW shared_sales_effective AS SELECT * FROM ventas_historicas WHERE ingreso_total <> 5"))
        with patch("app.copilot_orchestrator._fecha_hoy", return_value=FIN):
            output = process_copilot_chat(self.db, [{"role": "user", "content": "Como vamos en el año fiscal"}], 1)
        self.assertTrue(output.startswith("Así vamos en FY2026"))
        report = extract_signed_report_artifact(output)
        view = report["vista"]
        self.assertEqual(view["perfil"], "ejecutivo_fiscal")
        self.assertEqual(view["kpis_fiscales"][0]["actual"], 395)
        self.assertEqual(len(view["kpis_fiscales"]), 5)
        self.assertEqual({block["clave"] for block in view["bloques"]},
                         {"fiscal_clientes", "fiscal_secciones", "fiscal_abc", "fiscal_alertas"})
        self.assertEqual(bloques_exportables(view)[0]["filas"][0][:4], ["Ventas", 395, 320, 75])
        book = load_workbook(_xlsx(view, 100), data_only=True)
        self.assertEqual(book["Ventas y márgenes"]["B2"].value, 395)
        self.assertEqual(book["Tasas de margen"]["D2"].number_format, '0.00" p. p."')
        self.assertIn("Distribución ABC fiscal", _csv(view).getvalue())
        self.assertNotIn("Tendencia", _csv(view).getvalue())
        pdf = generar_pdf_informe(report, 100)
        self.assertTrue(pdf.getvalue().startswith(b"%PDF-"))
        if qa_pdf := os.getenv("COPILOT_FISCAL_QA_PDF"):
            Path(qa_pdf).write_bytes(pdf.getvalue())

    def test_existing_reports_do_not_gain_the_fiscal_profile(self):
        self.assertNotIn("perfil", crear_vista_informe({"resultados": {"tendencia": [{"fecha": "2026-05-01", "ventas_eur": 2}]}}))


if __name__ == "__main__":
    unittest.main()
