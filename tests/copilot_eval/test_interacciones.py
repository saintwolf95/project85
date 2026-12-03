"""Acciones y vistas contra el backend real en SQLite, con dos empresas sintéticas."""
from datetime import datetime, timedelta
import json
from types import SimpleNamespace
from uuid import uuid4

from test_planner import entorno, post


ORIGEN = "Dame ventas de noviembre de 2026 desglosadas por familias y clientes"


def _interaccion(c, r, accion, **kwargs):
    return post(c, "Texto que nunca debe interpretarse", r["chat_id"], structured=True,
                accion_message_id=r["message_id"], accion_id=accion, **kwargs)


def test_filtrar_fila_cambiar_dimension_quitar_y_telemetria(monkeypatch):
    monkeypatch.setenv("COPILOT_SUGGESTION_LUNA", "false")
    with entorno(habilitado=False) as (c, factory, modelos, servicio, proveedor):
        fuente = post(c, ORIGEN, structured=True)
        ui = fuente["resultado"]["interaccion"]
        objetivo = next(f for f in ui["filas"]["familia"].values() if f["nombre"] == "Portátiles")
        detalle = next(o["id"] for o in objetivo["opciones"] if o["etiqueta"] == "Ver detalle por SKU")
        assert any(o["etiqueta"].startswith("Comparar con FY") for o in objetivo["opciones"])
        id_ = str(uuid4())
        r = _interaccion(c, fuente, detalle, request_id=id_)
        assert r["pregunta"] == "Detalle por SKU de familia Portátiles"
        assert next(b for b in r["resultado"]["bloques"] if b["clave"] == "sku")["estado"] == "calculado"
        filtro = r["resultado"]["interaccion"]["filtros"][0]
        assert (filtro["nombre"], filtro["valor"]) == ("Familia", "Portátiles")
        assert _interaccion(c, fuente, detalle, request_id=id_)["message_id"] == r["message_id"]
        sin_filtro = _interaccion(c, r, filtro["accion"]["id"])
        assert not sin_filtro["resultado"]["interaccion"]["filtros"]
        assert not proveedor.llamadas
        with factory() as s:
            ids = [
                (fuente["user_message_id"], "texto"),
                (r["user_message_id"], "explorar"),
                (sin_filtro["user_message_id"], "explorar"),
            ]
            assert all(s.get(modelos.CopilotTurnMetrics, i).origen_turno == origen for i, origen in ids)
        m = c.get("/api/v1/copilot/router/informe-semanal").json()["interacciones"]
        assert m["turnos_clic"] == 2 and m["turnos_con_origen"] == 3 and m["pct_clic"] == 66.67


def test_no_admite_ids_inventados_otro_chat_o_empresa():
    with entorno(habilitado=False) as (c, _, _, _, _):
        from app.routers import copilot as api
        fuente = post(c, ORIGEN, structured=True)
        otro = post(c, ORIGEN, structured=True)
        accion = next(iter(fuente["resultado"]["interaccion"]["filas"]["familia"].values()))["opciones"][0]
        def enviar(chat, id_):
            return c.post("/api/v1/copilot/chat", json={"chat_id": chat, "request_id": str(uuid4()),
                "accion_message_id": fuente["message_id"], "accion_id": id_,
                "history": [{"role": "user", "content": "Detalle"}]})
        assert enviar(fuente["chat_id"], "fila.0.900.detalle.sku").status_code == 404
        assert enviar(otro["chat_id"], accion["id"]).status_code == 404
        c.app.dependency_overrides[api.get_current_user] = lambda: SimpleNamespace(id=1, empresa_id=8, rol="admin")
        assert enviar(fuente["chat_id"], accion["id"]).status_code == 404
        assert c.post("/api/v1/copilot/vistas", json={"message_id": fuente["message_id"]}).status_code == 404


def test_comparacion_mensual_y_vista_fijada_sin_origen():
    with entorno(habilitado=False) as (c, factory, modelos, _, proveedor):
        fuente = post(c, ORIGEN, structured=True)
        fila = next(f for f in fuente["resultado"]["interaccion"]["filas"]["familia"].values() if f["nombre"] == "Portátiles")
        cmp = next(o["id"] for o in fila["opciones"] if o["id"] and o["id"].endswith(".fy"))
        mensual = next(o["id"] for o in fila["opciones"] if o["id"] and o["id"].endswith(".mes"))
        comparado = _interaccion(c, fuente, cmp)["resultado"]
        assert comparado["periodo_anterior"]["inicio"] == "2025-11-01"
        assert comparado["periodo_anterior"]["fin"] == "2025-11-30"
        id_ = str(uuid4())
        flujo = post(c, "No interpretar", fuente["chat_id"], endpoint="/chat/stream", structured=True,
                     accion_message_id=fuente["message_id"], accion_id=mensual, request_id=id_)
        assert "event: done" in flujo
        recuperado = c.get(f"/api/v1/copilot/chat/turns/{id_}").json()
        assert any(b["clave"] == "mes" for b in recuperado["resultado"]["bloques"])
        f = c.post("/api/v1/copilot/vistas", json={"message_id": fuente["message_id"]})
        assert f.status_code == 200
        fija = f.json()
        assert c.post("/api/v1/copilot/vistas", json={"message_id": fuente["message_id"]}).json()["id"] == fija["id"]
        with factory.begin() as s:
            plano = s.get(modelos.CopilotVistaFijada, fija["id"]).contrato
            assert "resultados" not in plano and "filas" not in plano and "sql" not in plano
            s.query(modelos.CopilotMessage).filter_by(id=fuente["message_id"]).delete(synchronize_session=False)
        assert c.get("/api/v1/copilot/vistas").json()[0]["id"] == fija["id"]
        vuelta = post(c, "Actualizar", structured=True, vista_fijada_id=fija["id"],
                      refresh_message_id=fija["refresh_message_id"])
        assert vuelta["resultado"]["periodo_actual"]["inicio"] == "2026-11-01"
        assert not proveedor.llamadas


def test_briefing_tres_senales_verificadas_preferencia_y_permisos():
    with entorno(habilitado=False) as (c, factory, m, _, _):
        from app.routers import copilot as api
        hoy = datetime.utcnow()
        with factory.begin() as s:
            for i, impacto in enumerate((12000, 4300, 9800, 500, 14000, 110000, 900000), 1):
                s.add(m.AgentSignal(id=i, empresa_id=8 if i == 7 else 7, agente="ventas", detector="caida",
                                    entidad_tipo="familia", entidad_id=f"Familia {i}", impacto_eur=impacto,
                                    fingerprint=f"fixture-{i}", evidencia='{"ventas_anterior": 100.0}' if i != 6 else "{}",
                                    primera_deteccion=hoy - timedelta(hours=2), estado="nueva"))
        b = c.post("/api/v1/copilot/briefing/visita").json()
        assert [x["id"] for x in b["senales"]] == [5, 1, 3] and b["primera_visita"]
        assert all("[e1]" in s["cita"] for s in b["senales"])
        assert not c.post("/api/v1/copilot/briefing/visita").json()["senales"]
        r = post(c, "Analizar", senal_id=5, structured=True)
        assert "Familia 5" in r["reply"] and "[e1]" in r["reply"]
        assert c.put("/api/v1/copilot/briefing/preferencia", json={"activo": False}).status_code == 200
        assert c.post("/api/v1/copilot/briefing/visita").json()["activo"] is False
        c.app.dependency_overrides[api.get_current_user] = lambda: SimpleNamespace(id=1, empresa_id=7, rol="usuario")
        assert c.post("/api/v1/copilot/briefing/visita").status_code == 403


def test_candidatos_deterministas_modelo_no_puede_inventar(monkeypatch):
    from app import copilot_interactions as i
    from app import llm_gateway
    candidatos = [{"id": "fila.0.1.movimiento", "tipo": "caida", "nombre": "Cuenta privada"},
                  {"id": "reintentar.3", "tipo": "reintento", "nombre": "Bloque privado"}]
    llamadas = []
    def create(**kwargs):
        llamadas.append(kwargs)
        return SimpleNamespace(output_text='{"acciones":[{"id":"inventada","variante":1}]}')
    class Cliente:
        responses = SimpleNamespace(create=create)
        def with_options(self, **kw):
            return self
    monkeypatch.setenv("COPILOT_SUGGESTION_LUNA", "true")
    monkeypatch.setattr(llm_gateway, "get_openai_client", Cliente)
    sugerencias = i.sugerir(candidatos)
    assert [s["id"] for s in sugerencias] == [c["id"] for c in candidatos]
    assert llamadas[0]["store"] is False and llamadas[0]["model"] == "gpt-6-luna"
    assert "Cuenta privada" not in str(llamadas[0]["input"])


def test_caida_subida_concentracion_y_reintento_con_evidencia():
    from app import copilot_interactions as i
    from app.copilot_evidence import crear_vista_informe
    from app.copilot_compiler import PlanSemantico
    resultados = {
        "total": [{"periodo_actual": 100, "periodo_anterior": 100, "comparacion_verificada": True}],
        "familia": [{"agrupacion": "Portátiles", "periodo_actual": 40, "variacion_absoluta": -15},
                    {"agrupacion": "Switches", "periodo_actual": 30, "variacion_absoluta": 10},
                    {"agrupacion": "Otros", "periodo_actual": 20, "variacion_absoluta": 5}],
    }
    informe = {"medida": "ventas_eur", "periodo_actual": {"inicio": "2026-11-01", "fin": "2026-11-30"},
               "periodo_anterior": {"inicio": "2025-11-01", "fin": "2025-11-30"}, "resultados": resultados,
               "estados": {"sku": "Error de cálculo", "estado_desconocido": "Error de cálculo"}}
    informe["vista"] = crear_vista_informe(informe)
    informe["contrato_interactivo"] = i.base_analitica(informe, {"medida": "ventas_eur", "tipo": "ventas",
                                                               "dimensiones": ["familia", "sku"]}, "desglose")
    acciones, ui = i.acciones(informe)
    tipos = {c["tipo"]: c for c in ui["candidatos"]}
    assert set(tipos) == {"caida", "subida", "concentracion", "reintento"}
    assert tipos["caida"]["nombre"] == "Portátiles" and tipos["subida"]["nombre"] == "Switches"
    assert {g["dimension"] for g in acciones[tipos["reintento"]["id"]][1]["agrupaciones"]} == {"sku"}
    assert acciones[tipos["concentracion"]["id"]][1]["agrupaciones"][0]["limite"] == 3
    assert all(PlanSemantico.model_validate_json(json.dumps(plan)) for _, plan in acciones.values())
    resultados["total"][0]["comparacion_verificada"] = False
    assert all(c["tipo"] not in {"caida", "subida"} for c in i.acciones(informe)[1]["candidatos"])
