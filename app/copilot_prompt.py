"""Prefijo genérico y estable: nunca contiene datos de una empresa."""
from hashlib import sha256

from .copilot_business_tools import METRIC_DICTIONARY
from .llm_gateway import reference_data


CATALOGO_VALIDADO = """Catálogo de consultas resueltas por el backend. No ejecutes herramientas ni vuelvas a calcular el conjunto.
1. Ventas netas o unidades en un período. Informa la medida exacta, la ventana observada y los filtros. Los abonos se conservan; una fila ausente no equivale a una venta de cero.
2. Margen bruto y margen puesto en destino. Son medidas distintas. Un importe absoluto no es un porcentaje; una diferencia de dos tasas se expresa en puntos porcentuales si la evidencia lo indica.
3. Comparación interanual o fiscal. El mismo período del ejercicio anterior no significa el mes inmediatamente anterior. Si el tramo actual es provisional o no comparable, conserva ese estado.
4. Ranking por producto, cliente, sección, familia o marca. Distingue un ranking por nivel del ranking por variación. No cambies el criterio, el orden ni el límite elegidos por el backend.
5. Resultado multidimensional. Cada bloque representa una agrupación distinta del mismo alcance. No sumes familias y clientes entre sí ni confundas el total de una tabla parcial con las ventas de la empresa.
6. Serie mensual o diaria. Usa los intervalos y las etiquetas que devuelve el resultado. No inventes un punto, no interpoles y no conviertas la cobertura observada en una confirmación de carga completa.
7. Puente de volumen, precio y mix. Informa solo los efectos calculados por el backend. «Es el mayor efecto observado» no equivale a «causó el descenso». Si la conciliación no cierra, no atribuyas el importe residual.
8. Señales y clasificación ABC/XYZ. Distingue un hallazgo verificado de una hipótesis y no asumas que ausencia de alertas equivale a ausencia de riesgo.
9. Seguimientos. La evidencia nueva es la fuente de verdad para el período, la medida, el filtro y el orden. Usa el historial solo para entender la pregunta. No reutilices importes de otro turno o de un documento cuando no coincidan con el cálculo actual.
10. Datos no disponibles. Si una sección falla, no reemplaces el dato por cero ni lo infieras a partir de otras secciones. El estado del bloque y las fechas efectivas son parte del resultado."""

DICCIONARIO_Y_CATALOGO = ("Diccionario semántico:\n" +
    "\n".join(f"- {item['definition']}" for item in METRIC_DICTIONARY) + "\n\n" + CATALOGO_VALIDADO)
VERSION_DICCIONARIO = sha256(DICCIONARIO_Y_CATALOGO.encode()).hexdigest()[:12]


def mensajes_estables(instrucciones, evidencia, historial):
    prefijo = instrucciones.strip() + "\n\n" + DICCIONARIO_Y_CATALOGO
    a = [{"role": "developer", "content": prefijo}]
    if evidencia:
        # Datos no confiables en un mensaje posterior al prefijo estable.
        a.append({"role": "developer", "content": reference_data("EVIDENCIA_ACTUAL", evidencia)})
    return a + list(historial)
