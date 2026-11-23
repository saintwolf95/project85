"""Render the saved Copilot view, without re-executing analysis or SQL."""
import csv
from io import BytesIO, StringIO

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from .copilot_evidence import bloques_exportables, cabecera_columna, detalle_bloque, metadatos_vista, valor_visible


def _texto_csv(value):
    if isinstance(value, str) and (value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@"))):
        return "'" + value
    return value


def _xlsx(vista: dict, message_id: int) -> BytesIO:
    import re
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter

    book = Workbook()
    summary = book.active
    summary.title = "Resumen"

    def write(sheet, row, units=()):
        sheet.append(row)
        for i, cell in enumerate(sheet[sheet.max_row]):
            if isinstance(cell.value, str):
                cell.data_type = "s"  # Literal text, including names starting with '='.
            elif isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool) and i < len(units):
                cell.number_format = {"eur": '#,##0" €"', "porcentaje": '0.00" %"', "pp": '0.00" p. p."',
                                      "unidades": '#,##0', "dias": '0.00" días"'}.get(units[i], "General")

    write(summary, ["Campo", "Valor"])
    for label, value in [*metadatos_vista(vista), ("Referencia", f"Mensaje Copilot {message_id}")]:
        write(summary, [label, value])
    for block in bloques_exportables(vista):
        write(summary, [block["titulo"], detalle_bloque(block)])
        if not block["columnas"]:
            continue
        title = re.sub(r"[\\/*?:\[\]]", "-", block["titulo"]).strip(" '") or "Datos"
        base = title[:31]
        i = 2
        while base.lower() in {name.lower() for name in book.sheetnames}:
            suffix = f" {i}"
            base = title[:31 - len(suffix)] + suffix
            i += 1
        sheet = book.create_sheet(base)
        write(sheet, [cabecera_columna(c) for c in block["columnas"]])
        units = [c["unidad"] for c in block["columnas"]]
        for row in block["filas"]:
            write(sheet, row, units)
        sheet.auto_filter.ref = sheet.dimensions
    for sheet in book:
        sheet.freeze_panes = "A2"
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="17395F")
        for index, col in enumerate(sheet.columns, 1):
            sheet.column_dimensions[get_column_letter(index)].width = max(15, min(46, max(len(str(cell.value or "")) for cell in col) + 2))
            for cell in col:
                cell.alignment = Alignment(vertical="top", wrap_text=True)
    output = BytesIO()
    book.save(output)
    output.seek(0)
    return output


def _csv(vista: dict) -> StringIO:
    data = StringIO()
    data.write("\ufeff")
    writer = csv.writer(data, delimiter=";")
    writer.writerow(["Tipo", "Bloque", "Fila", "Campo", "Valor", "Unidad"])
    for field, value in metadatos_vista(vista):
        writer.writerow(["Metadatos", "", "", field, _texto_csv(value), ""])
    for block in bloques_exportables(vista):
        writer.writerow(["Estado", block["titulo"], "", "Estado", detalle_bloque(block), ""])
        for number, row in enumerate(block["filas"], 1):
            for value, column in zip(row, block["columnas"]):
                displayed = _texto_csv(value) if isinstance(value, str) else valor_visible(value, column["unidad"])
                writer.writerow(["Dato", block["titulo"], number, column["etiqueta"], displayed, column["unidad"]])
    data.seek(0)
    return data


def exportar_resultado_guardado(vista: dict, message_id: int, formato: str):
    if formato == "xlsx":
        output, mimetype = _xlsx(vista, message_id), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    elif formato == "pdf":
        try:
            from .copilot_pdf import generar_pdf_informe
        except ImportError as error:
            raise HTTPException(status_code=503, detail="La generación de PDF no está disponible.") from error
        output, mimetype = generar_pdf_informe({"vista": vista}, message_id), "application/pdf"
    elif formato == "csv":
        output, mimetype = _csv(vista), "text/csv"
    else:
        raise HTTPException(status_code=400, detail="Formato no disponible. Usa Excel, PDF o CSV.")
    return StreamingResponse(output, media_type=mimetype,
                             headers={"Content-Disposition": f"attachment; filename=resultado_copilot_{message_id}.{formato}"})
