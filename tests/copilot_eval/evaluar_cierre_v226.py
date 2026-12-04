"""Audita 15 casos de producto y 80 variantes; escribe una fila JSON por turno."""
import json
from decimal import Decimal
from time import perf_counter
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from test_marco_v226 import escenario

PREGUNTAS = [
    ("C1", "Dame las ventas de este mes", None, "2026-12-01", "2026-12-03", ()),
    ("C2", "Dame un resumen de las ventas de Julio 2026", None, "2026-07-01", "2026-07-31", ()),
    ("C3", "¿Cómo va el PM JBARRANCO?", "JBARRANCO", "2026-11-04", "2026-12-03", ()),
    ("C4", "¿Qué pasa con Portátiles?", "Portátiles", "2026-05-01", "2026-12-03", ("top_productos", "clientes_comparativa", "marco_posicion")),
    ("C5", "¿Cómo va Lenovo este año?", "Lenovo", "2026-05-01", "2026-12-03", ("top_productos", "marco_posicion")),
    ("C6", "¿Qué le pasa a Cliente2? Nos compra menos", "C2", "2026-11-04", "2026-12-03", ()),
    ("C7", "¿Cómo va Pedro Gómez este trimestre?", "Pedro Gómez", "2026-11-01", "2026-12-03", ("marco_clientes_perdidos",)),
    ("C8", "¿Cómo se vende el iPhone 17 Pro Max 256 GB?", "SKU2", "2026-11-04", "2026-12-03", ("tendencia",)),
    ("C9", "¿Cómo vamos en el año?", None, "2026-05-01", "2026-12-03", ()),
    ("C10", "¿Dónde estamos perdiendo margen?", None, "2026-11-04", "2026-12-03", ("marco_margen",)),
    ("C11", "¿Qué stock me preocupa?", None, "2026-12-04", "2026-12-04", ("marco_sobrestock", "marco_rotura")),
    ("C12", "¿Quiénes son mis mejores clientes este año y cómo vienen?", None, "2026-05-01", "2026-12-03", ("cliente", "marco_cartera")),
    ("C13", "¿Y en portátiles qué productos caen?", "Portátiles", "2026-12-01", "2026-12-03", ("caidas_sku",)),
    ("C14", "¿Cómo va García?", None, None, None, ()),
    ("C15", "¿Cuánto tardan los envíos a Cliente1?", None, None, None, ()),
]
VARIANTES = {
    "C1": ("Dame las ventas", "¿Cómo vamos de ventas?", "Dime ventas", "¿Cuánto vendimos?",
           "Vents", "Facturación", "Dame un resumen de ventas", "Ventas, porfa", "¿Qué tal las ventas?", "ingresos"),
    "C3": ("Dime cómo va el PM JBARRANCO", "¿Cómo va PM JBARRANCO?", "ventas del PM JBARRANCO",
           "COMO VA EL PM JBARRANCO", "¿Cómo está el PM JBARRANCO?", "Resumen de ventas del PM JBARRANCO",
           "¿Qué tal JBARRANCO?", "Ventas Product Manager JBARRANCO", "Dime como va el PM JBARRANCO", "¿Cómo va JBARRANCO?"),
    "C4": ("¿Qué pasa con Portátiles?", "¿Cómo va Portátiles?", "ventas de sección Portátiles",
           "Dame las ventas de la sección Portátiles", "¿Como va la seccion Portátiles?", "¿Qué tal Portátiles?",
           "que pasa con Portatiles", "Resumen de ventas de la sección Portátiles", "Ventas sección Portátiles", "¿Cómo va la sección Portátiles?"),
    "C6": ("¿Qué le pasa a Cliente2?", "¿Cómo va Cliente2?", "ventas del cliente 'Cliente2'",
           "Dame las ventas del cliente Cliente2", "Cliente2 nos compra menos", "¿Qué tal Cliente2?",
           "Ventas del ClientePK C2", "como va Cliente2", "Facturación del cliente Cliente2", "Cómo va Cliente 2"),
}


def casos():
    yield from PREGUNTAS
    bases = {r[0]: r for r in PREGUNTAS}
    for grupo, textos in VARIANTES.items():
        _, _, filtro, inicio, fin, extras = bases[grupo]
        for i, frase in enumerate(textos, 1):
            yield (f"{grupo}-V{i:02}", frase, filtro, inicio, fin, extras)
            explicita = frase.rstrip("? .") + (" este mes" if grupo == "C1" else " en julio de 2026")
            yield (f"{grupo}-V{i+10:02}", explicita, filtro,
                   "2026-12-01" if grupo == "C1" else "2026-07-01",
                   "2026-12-03" if grupo == "C1" else "2026-07-31", extras)


def revisar(ident, respuesta, informe, medida, filtro, inicio, fin, extras, db):
    fallos = []
    if ident == "C14":
        return [] if medida.aclaracion_plan and len(medida.aclaracion_plan.get("opciones", [])) >= 2 and not informe else ["ambigüedad"]
    if ident == "C15":
        return [] if "No tenemos datos de plazos" in respuesta and not informe else ["alcance"]
    if not informe:
        return ["sin evidencia de marco"]
    resultado = informe["resultados"]
    if informe["periodo_actual"] != {"inicio": inicio, "fin": fin}:
        fallos.append("período")
    if filtro and filtro not in [f["valor"] for f in informe["vista"]["filtros"]]:
        fallos.append("ámbito")
    if not set(extras) <= set(resultado):
        fallos.append("extras")
    if ident == "C11":
        if informe["periodo_anterior"]["fin"] != "2026-11-04":
            fallos.append("stock −30 días")
        if not {"inventario_eur", "variacion_stock_eur", "dias_cobertura", "sku_rotura", "eur_sobrestock"} <= set(resultado["resumen"][0]):
            fallos.append("tarjetas de stock")
        for campo, fechas in (("inventario_eur", informe["periodo_actual"]), ("inventario_previo_eur", informe["periodo_anterior"])):
            esperado = db.execute(text("""
                SELECT SUM(h.inventario_eur) FROM inventario_historico h JOIN productos p ON p.id=h.producto_id
                WHERE p.empresa_id=:empresa_id AND h.fecha_inventario=:fecha
            """), {"empresa_id": 7, "fecha": fechas["fin"]}).scalar()
            if esperado != resultado["resumen"][0].get(campo):
                fallos.append("stock no conciliado")
        return fallos
    if informe["periodo_anterior"] != {"inicio": "2025" + inicio[4:], "fin": "2025" + fin[4:]}:
        fallos.append("comparable")
    if not {"ventas_eur", "variacion_ventas_eur", "variacion_ventas_pct", "margen_eur", "margen_pct",
            "mgd_eur", "mgd_pct", "inventario_eur", "dias_cobertura"} <= set(resultado.get("resumen", [{}])[0]):
        fallos.append("tarjetas")
    mapa = {"JBARRANCO": "p.product_manager", "Portátiles": "p.seccion", "Lenovo": "p.marca",
            "C2": "c.cliente_pk", "Pedro Gómez": "v.comercial_factura", "SKU2": "p.sku"}
    campo = mapa.get(filtro)
    if filtro is None or campo:
        condicion = f" AND {campo}=:filtro" if campo else ""
        for periodo, clave in (("periodo_actual", "ventas_eur"), ("periodo_anterior", "ventas_periodo_anterior")):
            fechas = informe[periodo]
            esperado = db.execute(text(f"""
                SELECT SUM(v.ingreso_total) FROM ventas_historicas v JOIN productos p ON p.id=v.producto_id
                LEFT JOIN clientes c ON c.id=v.cliente_id AND c.empresa_id=:empresa_id
                WHERE p.empresa_id=:empresa_id AND v.fecha_venta BETWEEN :inicio AND :fin {condicion}
            """), {"empresa_id": 7, "inicio": fechas["inicio"], "fin": fechas["fin"], "filtro": filtro}).scalar()
            observado = resultado.get("resumen", [{}])[0].get(clave)
            if (esperado is None) != (observado is None) or (
                esperado is not None and abs(Decimal(str(esperado)) - Decimal(str(observado))) > Decimal("0.01")):
                fallos.append("importe no conciliado")
    if not {"marco_caidas", "marco_subidas", "marco_cuadre", "marco_contribuyentes"} <= set(resultado):
        fallos.append("árbol incompleto")
    else:
        n1 = resultado["marco_caidas"] + resultado["marco_subidas"]
        if (len(resultado["marco_caidas"]) > 3 or len(resultado["marco_subidas"]) > 3
            or any(r["variacion_eur"] >= 0 for r in resultado["marco_caidas"])
            or any(r["variacion_eur"] <= 0 for r in resultado["marco_subidas"])):
            fallos.append("signo o top")
        if n1 and ident != "C8" and not resultado["marco_contribuyentes"]:
            fallos.append("nivel 2 vacío")
        c = resultado["marco_cuadre"][0]
        cifra = lambda k: Decimal(str(c[k]))
        if cifra("variacion_eur") != (cifra("caidas_eur") + cifra("subidas_eur") + cifra("resto_eur")):
            fallos.append("cuadre")
    return fallos


def ejecutar():
    total = fallidos = 0
    with pytest.MonkeyPatch.context() as mp:
        generador = escenario.__wrapped__(mp, SimpleNamespace(param="sqlite"))
        servicio, db = next(generador)
        # Permite registrar orientación, sin gastar ni llamar a ningún narrador.
        mp.setattr(servicio, "get_openai_client", lambda: None)
        from app.copilot_telemetria import MedicionTurno, medicion
        anterior = None
        try:
            for ident, pregunta, filtro, inicio, fin, extras in casos():
                turno = MedicionTurno(perf_counter())
                token = medicion.set(turno)
                try:
                    contexto = anterior if ident == "C13" else None
                    texto = servicio.process_copilot_chat(db, [{"role": "user", "content": pregunta}], 7, contexto_intencion=contexto)
                finally:
                    medicion.reset(token)
                if ident == "C1":
                    anterior = turno.contrato_plan
                evidencia = servicio.extract_signed_report_artifact(texto)
                fallos = revisar(ident, texto, evidencia, turno, filtro, inicio, fin, extras, db)
                total += 1
                fallidos += bool(fallos)
                print(json.dumps({"caso": ident, "pregunta": pregunta, "fallos": fallos}, ensure_ascii=False))
        finally:
            generador.close()
    print(f"{total - fallidos}/{total} casos aprobados.")
    return 0 if total == 95 and not fallidos else 1


if __name__ == "__main__":
    raise SystemExit(ejecutar())
