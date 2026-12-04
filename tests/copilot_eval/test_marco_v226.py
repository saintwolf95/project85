from datetime import date
from decimal import Decimal
import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session


@pytest.fixture(params=("sqlite", "postgresql"))
def escenario(monkeypatch, request):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("SUPABASE_JWT_SECRET", "exclusivo_de_pruebas_copilot_marco_v226")
    monkeypatch.setenv("COPILOT_PLANNER_MODE", "off")
    monkeypatch.setenv("COPILOT_MARCO_V226", "true")
    from app import models
    from app import copilot_orchestrator as orq
    from app import copilot_service as servicio

    monkeypatch.setattr(orq, "_fecha_hoy", lambda: date(2026, 12, 4))
    monkeypatch.setattr(servicio, "get_openai_client", lambda: pytest.fail("El marco no debe llamar al narrador"))
    if request.param == "postgresql":
        if os.getenv("COPILOT_MARCO_POSTGRES_LOCAL") != "1":
            pytest.skip("Solo con la base desechable local de v2.26")
        motor = create_engine("postgresql+psycopg://postgres@127.0.0.1:55446/copilot_v226_qa")
    else:
        motor = create_engine("sqlite://")
    models.Base.metadata.create_all(motor)
    with Session(motor) as s:
        s.add_all([models.Empresa(id=7, nombre="Demo de prueba"), models.Empresa(id=8, nombre="Otra empresa")])
        s.flush()
        s.add_all([models.Cliente(id=1, empresa_id=7, cliente_pk="C1", nombre="Cliente Uno"),
                   models.Cliente(id=2, empresa_id=7, cliente_pk="C2", nombre="Cliente2"),
                   models.Cliente(id=3, empresa_id=7, cliente_pk="C3", nombre="García Informática SL"),
                   models.Cliente(id=9, empresa_id=8, cliente_pk="SECRETO", nombre="No debe salir")])
        s.flush()
        for i, delta in enumerate((-62000, -51000, -43000, 38000, 29000, 11000, 9900), 1):
            s.add(models.Producto(id=i, empresa_id=7, sku=f"SKU{i}", nombre="iPhone 17 Pro Max 256 GB" if i == 2 else f"Producto {i}",
                                  seccion="Portátiles" if i == 2 else f"Sección {i}", marca="Lenovo" if i == 2 else f"Marca {i}", product_manager="JBARRANCO",
                                  costo_unitario=5, precio_venta=10))
            s.flush()
            s.add(models.InventarioHistorico(producto_id=i, fecha_inventario=date(2026, 12, 4),
                                            inventario_eur=1000, unidades_inventario=0 if i == 1 else 30_000 if i == 2 else 50))
            s.add(models.InventarioHistorico(producto_id=i, fecha_inventario=date(2026, 11, 4),
                                            inventario_eur=700, unidades_inventario=50))
            s.add(models.ProductoMetricas(producto_id=i, dias_cobertura=25))
            for mes, dia in ((7, 1), (7, 31), (11, 4), (12, 3)):
                for anio in (2025, 2026):
                    for cliente_id, cuota in ((1, 0.6), (2, 0.3), (9, 0.1)):
                        ventas = (100000 + (delta if anio == 2026 else 0)) * cuota
                        s.add(models.VentaHistorica(producto_id=i, cliente_id=cliente_id,
                                                    fecha_venta=date(anio, mes, dia), ingreso_total=ventas,
                                                    cantidad_vendida=100, precio_unitario=ventas/100,
                                                    margen_bruto_eur=ventas * 0.1, margen_destino_eur=ventas * 0.07,
                                                    comercial_factura="Luis García" if i == 7 else "Pedro Gómez"))
        s.commit()
        if request.param == "postgresql":
            s.execute(text("""
                CREATE VIEW shared_sales_effective AS
                SELECT p.empresa_id,v.fecha_venta,v.producto_id,v.cliente_id,
                       SUM(v.ingreso_total) ingreso_total,SUM(v.cantidad_vendida) cantidad_vendida,
                       SUM(v.margen_bruto_eur) margen_bruto_eur,SUM(v.margen_destino_eur) margen_destino_eur
                FROM ventas_historicas v JOIN productos p ON p.id=v.producto_id
                GROUP BY p.empresa_id,v.fecha_venta,v.producto_id,v.cliente_id
            """))
            s.commit()
        yield servicio, s
    if request.param == "postgresql":
        with motor.begin() as conn:
            conn.execute(text("DROP VIEW shared_sales_effective"))
        models.Base.metadata.drop_all(motor)
    motor.dispose()


@pytest.mark.parametrize(("pregunta", "inicio", "fin", "filtro"), [
    ("Dame un resumen de las ventas de Julio 2026", "2026-07-01", "2026-07-31", None),
    ("Dame las ventas de este mes", "2026-12-01", "2026-12-03", None),
    ("Dime cómo va el PM JBARRANCO", "2026-11-04", "2026-12-03", "JBARRANCO"),
])
def test_preguntas_reales(escenario, pregunta, inicio, fin, filtro):
    from app.copilot_stream import canal, CanalCopilot
    from app.copilot_evidence import bloques_exportables

    servicio, db = escenario
    eventos = []
    token = canal.set(CanalCopilot(lambda k, v: eventos.append((k, v))))
    try:
        respuesta = servicio.process_copilot_chat(db, [{"role": "user", "content": pregunta}], 7)
    finally:
        canal.reset(token)
    informe = servicio.extract_signed_report_artifact(respuesta)
    assert informe["periodo_actual"] == {"inicio": inicio, "fin": fin}
    assert informe["periodo_anterior"] == {"inicio": "2025" + inicio[4:], "fin": "2025" + fin[4:]}
    if filtro:
        assert informe["vista"]["filtros"][0]["valor"] == filtro
    bloques = informe["resultados"]
    assert len(bloques["marco_caidas"]) == len(bloques["marco_subidas"]) == 3
    assert all(r["variacion_eur"] < 0 for r in bloques["marco_caidas"])
    assert all(r["variacion_eur"] > 0 for r in bloques["marco_subidas"])
    assert bloques["marco_contribuyentes"]
    assert all(0 < r["aporte_pct"] <= 100 for r in bloques["marco_contribuyentes"])
    cuadre = bloques["marco_cuadre"][0]
    assert sum(Decimal(str(cuadre[k])) for k in ("caidas_eur", "subidas_eur", "resto_eur")) == Decimal(str(cuadre["variacion_eur"]))
    assert cuadre["resto_eur"] > 0
    assert "SECRETO" not in repr(informe)
    assert "sin cliente identificado" in respuesta
    assert bloques["marco_stock"][0]["dias_cobertura"] == 25
    assert any(k == "cards" and "firma" in evento for k, evento in eventos)
    vista = informe["vista"] | servicio.extract_signed_visuals(respuesta)
    assert any(b["titulo"] == "Cuadre de la variación" for b in bloques_exportables(vista))


@pytest.mark.parametrize(("pregunta", "filtro", "extras"), [
    ("¿Qué pasa con Sección 1?", "Sección 1", {"top_productos", "clientes_comparativa", "marco_posicion"}),
    ("¿Cómo va Marca 1 este año?", "Marca 1", {"top_productos", "marco_posicion"}),
    ("¿Cómo se vende el Producto 1?", "SKU1", {"tendencia"}),
    ("¿Qué le pasa a Cliente Uno?", "C1", set()),
])
def test_ambitos_del_catalogo(escenario, pregunta, filtro, extras):
    servicio, db = escenario
    resultado = servicio.process_copilot_chat(db, [{"role": "user", "content": pregunta}], 7)
    informe = servicio.extract_signed_report_artifact(resultado)
    assert informe, servicio.PRESENTATION_MARKER_PATTERN.sub("", resultado)
    assert informe["vista"]["filtros"][0]["valor"] == filtro
    assert set(informe["resultados"]) >= extras


def test_solo_total_y_comparable_ausente(escenario):
    servicio, db = escenario
    total = servicio.process_copilot_chat(db, [{"role": "user", "content": "Dame solo la cifra de ventas de julio 2026"}], 7)
    assert set(servicio.extract_signed_report_artifact(total)["resultados"]) == {"total"}
    sin_base = servicio.process_copilot_chat(db, [{"role": "user", "content": "Dame las ventas de julio 2025"}], 7)
    assert "sin base observada" in sin_base
    assert "marco_cuadre" not in servicio.extract_signed_report_artifact(sin_base)["resultados"]


def test_endpoint_sse_y_exportaciones(monkeypatch):
    from test_planner import entorno, post
    import json

    monkeypatch.setenv("COPILOT_MARCO_V226", "true")
    monkeypatch.setenv("COPILOT_PLANNER_MODE", "off")
    pregunta = "Dame un resumen de las ventas de Julio 2026"
    with entorno(habilitado=False) as (cliente, _, _, _, _):
        flujo = post(cliente, pregunta, endpoint="/chat/stream", structured=True)
        assert flujo.index("event: cards") < flujo.index("event: table") < flujo.index("event: done")
        ultimo = flujo.split("event: done\n", 1)[1]
        respuesta = json.loads(ultimo.split("data: ", 1)[1].splitlines()[0])
        assert respuesta["message_id"]
        assert respuesta["resultado"]["periodo_anterior"]["inicio"] == "2025-07-01"
        for formato, cabecera in (("xlsx", b"PK"), ("pdf", b"%PDF-")):
            exportado = cliente.get(f"/api/v1/copilot/chat/message/{respuesta['message_id']}/export?format={formato}")
            assert exportado.status_code == 200 and exportado.content.startswith(cabecera)


@pytest.mark.parametrize(("pregunta", "bloque"), [
    ("Dame las ventas por sección de julio de 2026", "seccion"),
    ("Top 3 clientes por ventas de julio de 2026", "cliente"),
    ("Dame la evolución diaria de las ventas de julio 2026", "tendencia"),
    ("Ventas por familia y por marca de julio de 2026", "marca"),
])
def test_comparativa_en_rutas_especializadas(escenario, pregunta, bloque):
    servicio, db = escenario
    respuesta = servicio.process_copilot_chat(db, [{"role": "user", "content": pregunta}], 7)
    firmado = servicio.extract_signed_report_artifact(respuesta)
    assert firmado and "marco_cuadre" in firmado["resultados"], servicio.PRESENTATION_MARKER_PATTERN.sub("", respuesta)
    filas = firmado["resultados"][bloque]
    assert filas and any(f["periodo_anterior"] is not None for f in filas)
    if "diaria" in pregunta:
        grafico = servicio.extract_signed_visuals(respuesta)["grafico"]
        assert grafico["type"] == "line" and len(grafico["series"]) == 2
        assert all(p["previo"] is not None for p in grafico["data"])


def test_diagnosticos_stock_y_margen(escenario):
    servicio, db = escenario
    def consultar(q):
        respuesta = servicio.process_copilot_chat(db, [{"role": "user", "content": q}], 7)
        informe = servicio.extract_signed_report_artifact(respuesta)
        assert informe, servicio.PRESENTATION_MARKER_PATTERN.sub("", respuesta)
        return informe
    stock = consultar("¿Qué stock me preocupa?")
    assert stock["periodo_actual"]["fin"] == "2026-12-04"
    assert stock["periodo_anterior"]["fin"] == "2026-11-04"
    assert stock["resultados"]["resumen"][0]["variacion_stock_eur"] == 2100
    assert stock["resultados"]["marco_sobrestock"][0]["sku"] == "SKU2"
    assert stock["resultados"]["marco_rotura"][0]["sku"] == "SKU1"
    assert stock["resultados"]["marco_rotura"][0]["variacion_eur"] < 0
    margen = consultar("¿Dónde estamos perdiendo margen?")
    assert margen["periodo_anterior"]["fin"] == "2025-12-03"
    assert margen["resultados"]["marco_margen"][0]["efecto_precio_eur"] < 0
    assert abs(margen["resultados"]["marco_margen"][0]["brecha_actual_pp"] - 3) < 0.00001


def test_planificador_entrega_marco_comparable(monkeypatch):
    from test_planner import entorno, post, plan_de_fixture
    monkeypatch.setenv("COPILOT_MARCO_V226", "true")
    monkeypatch.setenv("COPILOT_PLANNER_MODE", "always")
    pregunta = "Necesito los euros fakturados en nobiembre de 2026 del fabricante Atlas."
    plan = plan_de_fixture({"medida": "ventas_eur", "agrupaciones": [{"dimension": "marca", "limite": 5, "orden": "desc"}],
                            "fechas": ["2026-11-01", "2026-11-30"], "comparable": None,
                            "filtros": {"marca": "Atlas"}, "tipo": "ranking", "direccion": None})
    with entorno() as (cliente, _, _, servicio, proveedor):
        proveedor.propuestas[pregunta] = plan
        turno = post(cliente, pregunta)
        informe = servicio.extract_signed_report_artifact(turno["reply"])
        assert len(proveedor.llamadas) == 1
        assert informe["periodo_anterior"]["inicio"] == "2025-11-01"
        assert "marco_cuadre" in informe["resultados"]
        assert informe["resultados"]["marca"][0]["periodo_anterior"] > 0


def test_bloquea_revision_distinta_y_ambiguedad(escenario, monkeypatch):
    from unittest.mock import Mock
    from app import shared_sales
    from app.copilot_stream import canal, CanalCopilot
    servicio, db = escenario
    eventos = []
    token = canal.set(CanalCopilot(lambda k, v: eventos.append((k, v))))
    try:
        consulta = servicio.process_copilot_chat(db, [{"role": "user", "content": "¿Cómo va García?"}], 7)
        assert "varias coincidencias" in consulta
        assert [k for k, _ in eventos] == ["clarification"]
        monkeypatch.setattr(shared_sales, "revision_ventas", Mock(side_effect=[10, 11]))
        consulta = servicio.process_copilot_chat(db, [{"role": "user", "content": "Ventas de julio 2026"}], 7)
        assert "datos de ventas cambiaron" in consulta
        assert not servicio.extract_signed_report_artifact(consulta)
    finally:
        canal.reset(token)


def test_no_atribuye_cobertura_no_equivalente(escenario):
    servicio, db = escenario
    # El escenario es desechable y limpia las tablas al terminar; los lectores
    # del marco usan otras sesiones y necesitan observar la misma revisión.
    db.execute(text("DELETE FROM ventas_historicas WHERE fecha_venta=:fecha"), {"fecha": date(2025, 7, 31)})
    db.commit()
    respuesta = servicio.process_copilot_chat(db, [{"role": "user", "content": "Ventas de julio 2026"}], 7)
    informe = servicio.extract_signed_report_artifact(respuesta)
    assert informe["resultados"]["resumen"][0]["ventas_eur"] > 0
    assert informe["resultados"]["resumen"][0]["variacion_ventas_eur"] is None
    assert "marco_cuadre" not in informe["resultados"]
    assert "cobertura de ventas observada no es equivalente" in respuesta


def test_fallo_del_corte_no_publica_comparacion(escenario, monkeypatch, caplog):
    from sqlalchemy.exc import OperationalError
    from app import analitica_ventas
    from app.copilot_stream import CanalCopilot, canal

    servicio, db = escenario
    privado = "DETALLE_FICTICIO_RESERVADO"

    def fallo(*args):
        raise OperationalError("SELECT privado", {"valor": privado}, RuntimeError(privado))

    monkeypatch.setattr(analitica_ventas, "recortar_marco_ventas", fallo)
    eventos = []
    token = canal.set(CanalCopilot(lambda k, v: eventos.append((k, v))))
    try:
        respuesta = servicio.process_copilot_chat(db, [{"role": "user", "content": "Ventas de este mes"}], 7)
    finally:
        canal.reset(token)
    assert "No pude verificar el último día" in respuesta
    assert not servicio.extract_signed_report_artifact(respuesta)
    assert "copilot.marco.corte tipo=OperationalError" in caplog.text
    assert privado not in respuesta + caplog.text
    assert [k for k, _ in eventos] == ["interpretation", "block_started", "block_failed"]
    assert db.execute(text("SELECT 1")).scalar() == 1
