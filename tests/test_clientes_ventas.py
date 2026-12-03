import csv
import hashlib
import io
import unittest
import zipfile
from datetime import date

from fastapi import HTTPException
from openpyxl import Workbook

from app.routers.data_import import DATASET_CONFIG, MAX_IMPORT_ROWS, _canonicalize_headers, _margin_percentage, _parse_number, _parse_percentage, _read_csv, _read_xlsx, _resolve_sales_mode, _validate_rows, _validate_xlsx_archive, _validation_response


class ClientesVentasTests(unittest.TestCase):
    def test_lote_fiscal_admite_hasta_doscientas_mil_filas(self):
        self.assertEqual(MAX_IMPORT_ROWS, 200_000)

    def test_sustitucion_de_ventas_se_limita_al_periodo_del_archivo(self):
        self.assertEqual(_resolve_sales_mode("upsert_keys", True), "replace_period")
        self.assertEqual(_resolve_sales_mode("upsert_keys", False), "upsert_keys")

    def test_fivemin_ventas_exige_dimensiones_de_cliente(self):
        required = DATASET_CONFIG["sales"]["required"]

        self.assertTrue({
            "cliente_pk",
            "nombre_cliente",
            "kd",
            "tipo_cliente",
            "comercial_cliente",
            "comercial_factura",
        }.issubset(required))

        normalized = _canonicalize_headers(DATASET_CONFIG["sales"]["headers"], "sales")
        self.assertIn("cliente_pk", normalized)
        self.assertIn("comercial_cliente", normalized)
        self.assertIn("comercial_factura", normalized)

    def test_valida_y_normaliza_una_venta_con_cliente(self):
        rows = [{
            "fecha_venta": "01/08/2026",
            "ingreso_total": "100,50",
            "cantidad_vendida": "2",
            "margen_bruto_pct": "20%",
            "margen_bruto_eur": "20,10",
            "margen_destino_pct": "15%",
            "margen_destino_eur": "15,08",
            "nombre": "Producto",
            "sku": "SKU-1",
            "marca": "Marca",
            "familia_marca": "Familia/Marca",
            "familia": "Familia",
            "seccion": "Seccion",
            "ean": "1234567890123",
            "product_manager": "PM",
            "cliente_pk": "CLI-1",
            "nombre_cliente": "Cliente Uno",
            "kd": "si",
            "tipo_cliente": "Distribuidor",
            "comercial_cliente": "Ana",
            "comercial_factura": "Luis",
        }]

        valid, errors, warnings = _validate_rows("sales", rows)

        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])
        self.assertEqual(valid[0]["cliente_pk"], "CLI-1")
        self.assertEqual(valid[0]["nombre_cliente"], "Cliente Uno")
        self.assertEqual(valid[0]["kd"], "SI")
        self.assertEqual(valid[0]["comercial_cliente"], "Ana")
        self.assertEqual(valid[0]["comercial_factura"], "Luis")

    def test_asigna_cliente_tecnico_si_identificador_y_nombre_estan_vacios(self):
        headers = _canonicalize_headers(DATASET_CONFIG["sales"]["headers"], "sales")
        row = dict(zip(headers, DATASET_CONFIG["sales"]["sample"]))
        row["cliente_pk"] = ""
        row["nombre_cliente"] = ""

        valid, errors, warnings = _validate_rows("sales", [row])

        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])
        self.assertEqual(valid[0]["cliente_pk"], "SIN-CLIENTE")
        self.assertEqual(valid[0]["nombre_cliente"], "Sin nombre cliente")

    def test_asigna_sku_tecnico_a_ventas_sin_articulo_pk(self):
        headers = _canonicalize_headers(DATASET_CONFIG["sales"]["headers"], "sales")
        row = dict(zip(headers, DATASET_CONFIG["sales"]["sample"]))
        row["sku"] = ""

        valid, errors, warnings = _validate_rows("sales", [row])

        self.assertEqual(errors, [])
        self.assertEqual(valid[0]["sku"], "SIN_SKU")
        self.assertEqual(len(warnings), 1)
        self.assertIn("ArticuloPK vacío", warnings[0]["message"])

    def test_asigna_nombre_tecnico_a_ventas_sin_nombre_de_articulo(self):
        headers = _canonicalize_headers(DATASET_CONFIG["sales"]["headers"], "sales")
        row = dict(zip(headers, DATASET_CONFIG["sales"]["sample"]))
        row["nombre"] = ""

        valid, errors, warnings = _validate_rows("sales", [row])

        self.assertEqual(errors, [])
        self.assertEqual(valid[0]["nombre"], "SIN_NOMBRE_ARTICULO")
        self.assertEqual(len(warnings), 1)
        self.assertIn("Nombre Articulo vacío", warnings[0]["message"])

    def test_conserva_cliente_pk_si_solo_falta_el_nombre(self):
        headers = _canonicalize_headers(DATASET_CONFIG["sales"]["headers"], "sales")
        row = dict(zip(headers, DATASET_CONFIG["sales"]["sample"]))
        row["cliente_pk"] = "CLI-SIN-NOMBRE"
        row["nombre_cliente"] = ""

        valid, errors, warnings = _validate_rows("sales", [row])

        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])
        self.assertEqual(valid[0]["cliente_pk"], "CLI-SIN-NOMBRE")
        self.assertEqual(valid[0]["nombre_cliente"], "Sin nombre cliente")

    def test_advierte_si_mgd_supera_mg_sin_bloquear_la_fila(self):
        headers = _canonicalize_headers(DATASET_CONFIG["sales"]["headers"], "sales")
        row = dict(zip(headers, DATASET_CONFIG["sales"]["sample"]))
        row["margen_bruto_eur"] = "10"
        row["margen_destino_eur"] = "10,02"

        valid, errors, warnings = _validate_rows("sales", [row])

        self.assertEqual(errors, [])
        self.assertEqual(len(valid), 1)
        self.assertEqual(len(warnings), 1)
        self.assertIn("MGD es superior al MG", warnings[0]["message"])

    def test_serializa_las_fechas_del_nombre_de_archivo_en_respuesta_de_validacion(self):
        response = _validation_response(
            "sales",
            [],
            [],
            [{"line": 2, "message": "Fecha inválida"}],
            [],
            {
                "filename_date_min": date(2026, 5, 1),
                "filename_date_max": date(2026, 5, 31),
            },
        )

        self.assertEqual(response["filename_date_min"], "2026-05-01")
        self.assertEqual(response["filename_date_max"], "2026-05-31")

    def test_conserva_decimales_de_una_celda_numerica_xlsx(self):
        self.assertEqual(_parse_number(792.785, "MGD"), 792.785)
        self.assertEqual(_parse_number("792,785", "MGD"), 792.785)
        self.assertEqual(_parse_number("792.785", "MGD"), 792785.0)

    def test_lector_xlsx_preserva_un_decimal_numerico_hasta_validacion(self):
        workbook = Workbook()
        sheet = workbook.active
        headers = DATASET_CONFIG["sales"]["headers"]
        row = list(DATASET_CONFIG["sales"]["sample"])
        row[headers.index("Margen")] = 792.785
        row[headers.index("MGD")] = 700.25
        sheet.append(headers)
        sheet.append(row)
        output = io.BytesIO()
        workbook.save(output)

        source_rows, _metadata = _read_xlsx(output.getvalue(), "sales")
        valid, errors, _warnings = _validate_rows("sales", source_rows)

        self.assertIsInstance(source_rows[0]["margen_bruto_eur"], float)
        self.assertEqual(errors, [])
        self.assertEqual(valid[0]["margen_bruto_eur"], 792.785)
        self.assertEqual(valid[0]["margen_destino_eur"], 700.25)

    def test_ignora_total_y_filtros_de_power_bi_al_final(self):
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(DATASET_CONFIG["sales"]["headers"])
        writer.writerow(DATASET_CONFIG["sales"]["sample"])
        writer.writerow(["Total", "22.949.634 €", "398.862", "4,8%", "1.107.955 €", "3,8%", "880.562 €"])
        writer.writerow(["Filtros aplicados: Periodo es Current FY; Kit Digital es No"])
        writer.writerow(["Nombre Familia no es Marketing o Gestión"])

        rows, metadata = _read_csv(output.getvalue().encode("utf-8"), "sales")

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["fecha_venta"], "01/05/2026")
        self.assertEqual(metadata["ignored_powerbi_rows"], 3)

    def test_csv_preserva_comas_y_pulgadas_en_nombre_de_articulo(self):
        output = io.StringIO()
        writer = csv.writer(output)
        headers = DATASET_CONFIG["sales"]["headers"]
        row = list(DATASET_CONFIG["sales"]["sample"])
        row[headers.index("Nombre Articulo")] = 'MONITOR 27" IPS, HDMI'
        writer.writerow(headers)
        writer.writerow(row)

        rows, _metadata = _read_csv(output.getvalue().encode("utf-8"), "sales")

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["nombre"], 'MONITOR 27" IPS, HDMI')
        self.assertEqual(rows[0]["sku"], "SKU-001")

    def test_importacion_no_recorta_perdidas_y_preserva_la_definicion_de_mgd(self):
        self.assertEqual(_margin_percentage(-12.0, 0.0), 0.0)
        self.assertEqual(_margin_percentage(-300.0, 100.0), -300.0)
        self.assertEqual(_margin_percentage(-12.0, 100.0), -12.0)
        self.assertEqual(_margin_percentage(-12.0, -100.0, absolute_sales=True), -12.0)
        self.assertEqual(_parse_percentage("-123018,6%", "% MGD"), -123018.6)

    def test_xlsx_normal_no_se_rechaza_por_su_contenido_descomprimido(self):
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            varied_content = b"".join(hashlib.sha256(str(index).encode()).digest() for index in range(500))
            archive.writestr("xl/worksheets/sheet1.xml", varied_content)

        _validate_xlsx_archive(output.getvalue())

    def test_xlsx_con_ratio_de_compresion_anomalo_se_bloquea(self):
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("xl/worksheets/sheet1.xml", b"0" * 1_000_000)

        with self.assertRaisesRegex(HTTPException, "compresión anómala"):
            _validate_xlsx_archive(output.getvalue())


if __name__ == "__main__":
    unittest.main()
