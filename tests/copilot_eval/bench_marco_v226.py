"""Prueba separada de capacidad; solo puede crear datos en una base local vacía."""
import json
import os
from datetime import date
from statistics import median, quantiles
from time import perf_counter

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session


def preparar(motor):
    from app.models import Base

    with motor.begin() as conn:
        entorno, tablas = conn.execute(text("""
            SELECT current_database(), (SELECT COUNT(*) FROM pg_tables WHERE schemaname='public')
        """)).one()
        if entorno != "copilot_v226_volumen" or tablas:
            raise RuntimeError("Se exige la base local desechable y vacía copilot_v226_volumen")
        Base.metadata.create_all(conn)
        sentencias = (
            "INSERT INTO empresas (id,nombre) VALUES (7,'Benchmark ficticio')",
            """INSERT INTO productos (id,empresa_id,sku,nombre,costo_unitario,precio_venta,lead_time_dias,familia,marca,product_manager,seccion)
               SELECT n,7,'SKU-'||n,'Producto '||n,5,10,7,'Familia '||n%100,'Marca '||n%120,
                      CASE WHEN n%12=0 THEN 'JBARRANCO' ELSE 'PM '||n%12 END,'Sección '||n%24
               FROM generate_series(1,6000) n""",
            """INSERT INTO clientes (id,empresa_id,cliente_pk,nombre,tipo_cliente)
               SELECT n,7,'C'||n,'Cliente '||n,'Tipo '||n%7 FROM generate_series(1,2000) n""",
            """INSERT INTO ventas_historicas (producto_id,cliente_id,fecha_venta,cantidad_vendida,precio_unitario,
                  ingreso_total,margen_bruto_eur,margen_destino_eur,comercial_factura,stock_disponible)
               SELECT 1+(n*31+d*43)%6000,1+(n*37+d*11)%2000,DATE '2024-12-04'+d,
                  1+n%9,10+n%31,(1+n%9)*(10+n%31)+d%11,
                  0.13*((1+n%9)*(10+n%31)+d%11),0.091*((1+n%9)*(10+n%31)+d%11),
                  'Comercial '||(n*31+d)%18,0
               FROM generate_series(0,729) d CROSS JOIN generate_series(1,2800) n""",
            """INSERT INTO inventario_historico (producto_id,fecha_inventario,inventario_eur,unidades_inventario)
               SELECT p.id,d.fecha,p.id%12000+10,p.id%1400 FROM productos p
               CROSS JOIN (VALUES (DATE '2026-12-03'),(DATE '2026-11-03')) d(fecha) WHERE p.empresa_id=7""",
            """CREATE MATERIALIZED VIEW shared_sales_effective AS
               SELECT p.empresa_id,v.fecha_venta,v.producto_id,v.cliente_id,
                      SUM(v.ingreso_total) ingreso_total,SUM(v.cantidad_vendida) cantidad_vendida,
                      SUM(v.margen_bruto_eur) margen_bruto_eur,SUM(v.margen_destino_eur) margen_destino_eur
               FROM ventas_historicas v JOIN productos p ON p.id=v.producto_id
               GROUP BY p.empresa_id,v.fecha_venta,v.producto_id,v.cliente_id""",
            "CREATE INDEX ON shared_sales_effective (empresa_id,fecha_venta)",
            "CREATE INDEX ON ventas_historicas (fecha_venta,producto_id)",
            "ANALYZE",
        )
        for sql in sentencias:
            conn.execute(text(sql))


def medir(motor):
    from app import copilot_orchestrator as orq
    from app.copilot_service import extract_signed_report_artifact, process_copilot_chat
    from app.copilot_stream import CanalCopilot, canal

    orq._fecha_hoy = lambda: date(2026, 12, 4)
    preguntas = {
        "kpi_julio": "Dame un resumen de las ventas de Julio 2026",
        "empresa_fy": "Ventas del año fiscal actual",
        "pm": "Dime cómo va el PM JBARRANCO",
        "ranking": "Top 10 clientes por ventas de este año fiscal",
        "multidimensional": "Ventas por sección y por cliente este año fiscal",
        "serie": "Ventas por mes este año fiscal",
        "stock": "¿Qué stock me preocupa?",
        "margen": "¿Dónde estamos perdiendo margen este año fiscal?",
    }

    def tiempos(valores):
        return {"p50_ms": round(median(valores), 1),
                "p95_ms": round(quantiles(valores, n=20, method="inclusive")[-1], 1),
                "max_ms": round(max(valores), 1)}

    resultado = {}
    with motor.connect() as conn:
        resultado["volumen"] = dict(conn.execute(text("""
            SELECT (SELECT count(*) FROM ventas_historicas) hechos,
                   (SELECT count(*) FROM shared_sales_effective) agregados,
                   (SELECT count(*) FROM clientes) clientes,
                   (SELECT count(*) FROM productos) productos
        """)).mappings().one())
    for caso, pregunta in preguntas.items():
        totales, parciales = [], []
        for n in range(13):
            eventos = []
            inicio = perf_counter()
            token = canal.set(CanalCopilot(lambda k, v: eventos.append((k, perf_counter()))))
            try:
                with Session(motor) as s:
                    salida = process_copilot_chat(s, [{"role": "user", "content": pregunta}], 7)
            finally:
                canal.reset(token)
            total = (perf_counter() - inicio) * 1000
            firmado = extract_signed_report_artifact(salida)
            primera = next((t for k, t in eventos if k == "cards"), None)
            if not firmado or primera is None:
                raise RuntimeError(f"No se generó evidencia firmada en {caso}: {salida[:200]}")
            if n:
                totales.append(total)
                parciales.append((primera - inicio) * 1000)
        resultado[caso] = {"muestras": len(totales), "tarjetas": tiempos(parciales), "respuesta": tiempos(totales)}
        print(json.dumps({caso: resultado[caso]}, ensure_ascii=False), flush=True)
    return resultado


if __name__ == "__main__":
    os.environ.update(APP_ENV="test", PYTHON_DOTENV_DISABLED="1", DATABASE_URL="", DATABASE_RO_URL="",
                      SUPABASE_JWT_SECRET="dedicado_benchmark_local_v226_no_produccion", COPILOT_MARCO_V226="true",
                      COPILOT_PLANNER_MODE="off")
    url = "postgresql+psycopg://postgres@127.0.0.1:55446/copilot_v226_volumen"
    motor = create_engine(url)
    preparar(motor)
    motor.dispose()
    solo_lectura = create_engine(url, connect_args={"options": "-c default_transaction_read_only=on -c statement_timeout=12000"})
    try:
        print(json.dumps(medir(solo_lectura), indent=2, ensure_ascii=False))
    finally:
        solo_lectura.dispose()
