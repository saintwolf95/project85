"""Protecciones para datos externos al exportar CSV/XLSX."""
from typing import Any


FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def spreadsheet_cell(value: Any) -> Any:
    """Neutraliza fórmulas de Excel sin alterar números legítimos."""
    if isinstance(value, str) and value.startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


def spreadsheet_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {str(spreadsheet_cell(str(key))): spreadsheet_cell(value) for key, value in record.items()}
        for record in records
    ]
