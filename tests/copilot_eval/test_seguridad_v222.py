"""Regresiones v2.22; sesiones SQLite y proveedores ficticios, sin red."""

import ast
from datetime import date, datetime
import json
import logging
from pathlib import Path
import re
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy.exc import StatementError

from test_planner import entorno, plan_de_fixture, post


ORIGEN = "Dame ventas de noviembre de 2026 desglosadas por familias y clientes"
AJENO = "Cliente ficticio 12"


def _sin_otra_empresa(valor):
    serializado = json.dumps(valor, ensure_ascii=False)
    assert AJENO not in serializado
    assert not re.search(r'\bC12\b', serializado)


def _muestra_cliente_propio(respuesta):
    # La interfaz nueva presenta los nombres en las tablas, no en la narración.
    return "Cliente ficticio 1" in respuesta["reply"] or "Cliente ficticio 1" in json.dumps(
        respuesta["resultado"]["bloques"], ensure_ascii=False)


def test_referencia_de_cliente_cruzada_en_copilot_y_control_ia(monkeypatch):
    from app.agent_investigations import collect_evidence
    from app.agent_metrics import build_company_data_readiness

    monkeypatch.setenv("COPILOT_SUGGESTION_LUNA", "false")
    with entorno() as (c, factory, m, _, proveedor):
        with factory.begin() as s:
            s.add(m.VentaHistorica(producto_id=1, cliente_id=12, fecha_venta=date(2026, 11, 11),
                                  cantidad_vendida=3, precio_unitario=10000, ingreso_total=30000,
                                  margen_bruto_eur=45, margen_destino_eur=30))
            for id_, empresa, familia in [(71, 7, "Portátiles"), (81, 8, AJENO)]:
                s.add(m.AgentSignal(id=id_, empresa_id=empresa, agente="ventas", detector="caida",
                                    entidad_tipo="familia", entidad_id=familia, impacto_eur=30000,
                                    fingerprint=f"seguridad-{id_}", evidencia='{"ventas_anterior": 100.0}',
                                    primera_deteccion=datetime.utcnow(), estado="nueva"))

        nativo = post(c, "Ventas por cliente en noviembre de 2026", structured=True)
        multi = post(c, ORIGEN, structured=True)
        assert _muestra_cliente_propio(nativo)
        assert any(b["clave"] == "cliente" and b["estado"] == "calculado"
                   for b in multi["resultado"]["bloques"])
        assert not proveedor.llamadas
        _sin_otra_empresa(nativo)
        _sin_otra_empresa(multi)

        pregunta = "Sácame el montante por cuenta en ese tramo, colega"
        proveedor.propuestas[pregunta] = plan_de_fixture({
            "medida": "ventas_eur", "agrupaciones": [{"dimension": "cliente", "limite": 20, "orden": "desc"}],
            "fechas": ["2026-11-01", "2026-11-30"], "comparable": None, "filtros": {},
            "tipo": "desglose", "direccion": None,
        })
        plan = post(c, pregunta, structured=True)
        assert len(proveedor.llamadas) == 1
        assert _muestra_cliente_propio(plan)
        _sin_otra_empresa(plan)

        interaccion = multi["resultado"]["interaccion"]
        fila = next(f for f in interaccion["filas"]["familia"].values() if f["nombre"] == "Portátiles")
        detalle = next(o["id"] for o in fila["opciones"] if o["etiqueta"] == "Ver detalle por cliente")
        accion = post(c, "Explorar", multi["chat_id"], structured=True,
                      accion_message_id=multi["message_id"], accion_id=detalle)
        assert accion["resultado"] and _muestra_cliente_propio(accion)
        _sin_otra_empresa(accion)

        f = c.post("/api/v1/copilot/vistas", json={"message_id": multi["message_id"]})
        assert f.status_code == 200
        fija = f.json()
        vuelta = post(c, "Actualizar", structured=True, vista_fijada_id=fija["id"],
                      refresh_message_id=fija["refresh_message_id"])
        assert any(b["clave"] == "cliente" and b["estado"] == "calculado"
                   for b in vuelta["resultado"]["bloques"])
        _sin_otra_empresa(vuelta)

        briefing = c.post("/api/v1/copilot/briefing/visita").json()
        assert [x["id"] for x in briefing["senales"]] == [71]
        _sin_otra_empresa(briefing)
        analisis = post(c, "Analizar", senal_id=71, structured=True)
        assert "Portátiles" in analisis["reply"]
        _sin_otra_empresa(analisis)

        with factory() as s:
            bundle = {"senales": [{"detector": "caida", "entidad": {"tipo": "familia", "id": "Portátiles"},
                                   "periodo": ["2026-11-01", "2026-11-30"]}]}
            control = collect_evidence(s, 7, ["family_top_customers"], bundle)
            assert any(row["cliente"] == "Cliente ficticio 1" for row in control["e1"]["data"])
            assert build_company_data_readiness(s, 7)["clientes_con_ventas"] == 11
            _sin_otra_empresa(control)


def test_exporta_evidencia_o_plantilla_y_regenera_sin_sql_del_mensaje(monkeypatch):
    from app.copilot_orchestrator import analizar_intencion, crear_consulta_semantica
    from app.copilot_query_registry import ConsultaRegistrada, referencia_legacy
    from app.shared_sales import marco_ventas_activo

    with entorno(habilitado=False) as (c, factory, m, servicio, _):
        analitica = post(c, "Ventas por cliente en noviembre de 2026", structured=True)
        with monkeypatch.context() as hg:
            def no_consultar(*_, **__):
                raise AssertionError("La exportación de evidencia no requiere consultas analíticas")
            hg.setattr(servicio, "execute_sql", no_consultar)
            vista = c.get(f"/api/v1/copilot/chat/message/{analitica['message_id']}/export?format=csv")
            assert vista.status_code == 200 and "Cliente ficticio 1" in vista.text

        pregunta = "Ventas de noviembre de 2026"
        intento, _ = analizar_intencion([{"role": "user", "content": pregunta}])
        sql, params = crear_consulta_semantica(intento)
        plantilla, version, digest = referencia_legacy(sql)
        assert (plantilla, version) == ("ventas.total_periodo", 1)
        parametros = {**{k: v.isoformat() for k, v in params.items()}, "empresa_id": 8}
        with factory.begin() as s:
            ch = m.CopilotChat(usuario_id=1, empresa_id=7, titulo="Histórico")
            s.add(ch)
            s.flush()
            id_chat = ch.id
            antigua, registrada, ilegible = [
                guardar(s, m, id_chat, pregunta, contenido)
                for contenido in (
                    servicio.build_sql_export_marker(sql, True, {k: v for k, v in parametros.items() if k != "empresa_id"}),
                    servicio.encode_report_artifact({"type": "informe_ejecutivo", "consulta_exportacion": {
                        "id": plantilla, "version": version, "sha256": digest, "parametros": parametros}}),
                    servicio.build_sql_export_marker(
                        "SELECT p.nombre FROM productos p WHERE p.empresa_id = :empresa_id", True),
                )
            ]
        ejecutar = servicio.execute_sql
        historial = []
        plantillas = []

        def observar(db, query, empresa_id, params, **kwargs):
            assert isinstance(query, ConsultaRegistrada)
            historial.append((query.digest, empresa_id, params))
            plantillas.append(query.plantilla)
            return ejecutar(db, query, empresa_id, params, **kwargs)

        monkeypatch.setattr(servicio, "execute_sql", observar)
        for id_ in (antigua, registrada):
            r = c.get(f"/api/v1/copilot/chat/message/{id_}/export?format=csv")
            assert r.status_code == 200 and "ventas_eur" in r.text, r.text
            # La empresa ajena tiene una única referencia de importe mucho mayor.
            columna_ventas = float(r.text.splitlines()[1].split(",")[0])
            assert 0 < columna_ventas < 987654
        assert historial == [(digest, 7, params)] * 2
        rechazo = c.get(f"/api/v1/copilot/chat/message/{ilegible}/export?format=csv")
        assert rechazo.status_code == 409
        detalle = rechazo.json()["detail"]
        assert detalle["accion"] == "Regenerar con datos actuales" and detalle["refresh_message_id"] == ilegible
        assert len(historial) == 2
        nuevo = post(c, "Regenerar con datos actuales", id_chat, structured=True, refresh_message_id=ilegible)
        assert nuevo["message_id"] != ilegible and nuevo["pregunta"] == pregunta and nuevo["resultado"]
        if marco_ventas_activo():
            assert sorted(plantillas[2:]) == ["copilot.marco.arbol", "copilot.marco.extras",
                                              "copilot.marco.resumen", "copilot.marco.stock"]
            assert all(empresa == 7 for _, empresa, _ in historial[2:])
        else:
            assert len(historial) == 3  # Se ejecutó el plan recién generado, no el del historial.


def guardar(s, m, chat_id, pregunta, artefacto):
    s.add(m.CopilotMessage(chat_id=chat_id, rol="user", contenido=pregunta))
    s.flush()
    respuesta = m.CopilotMessage(chat_id=chat_id, rol="assistant", contenido="Histórico\n\n" + artefacto)
    s.add(respuesta)
    s.flush()
    return respuesta.id


def test_error_sql_y_proveedor_no_registran_datos(caplog, monkeypatch):
    from app.copilot_query_registry import referencia_legacy, resolver_exportacion
    from app.safe_diagnostics import correlacion_turno

    cliente = "CLIENTE FICTICIO PARA PROBAR LOGS"
    importe = 12345.67
    sql = "SELECT p.sku FROM productos p WHERE p.empresa_id = :empresa_id"
    consulta, _ = resolver_exportacion(referencia_legacy(sql), {})
    correlacion = str(uuid4())

    class FalloBD(Exception):
        sqlstate = "22000"

    def fallar(*_, **__):
        raise StatementError("SQL_SENTENCIA_FICTICIA", sql, {"importe": importe, "cliente": cliente}, FalloBD(cliente))

    def fallar_proveedor(*_, **__):
        raise RuntimeError(f"PROMPT_FICTICIO EVIDENCIA_FICTICIA RESPUESTA_FICTICIA {importe} {cliente}")

    with entorno(habilitado=False) as (_, _, _, servicio, _), caplog.at_level(logging.INFO):
        with correlacion_turno(correlacion):
            db = SimpleNamespace(execute=fallar)
            assert servicio.execute_sql(db, consulta, 7, {"importe": importe, "cliente": cliente})[1]
            assert servicio.execute_sql(db, sql, 7, trusted_query=True)[1]
            monkeypatch.setattr(servicio, "get_openai_client", object)
            monkeypatch.setattr(servicio, "create_copilot_completion", fallar_proveedor)
            assert servicio.handle_conversational("Hola")

    for reservado in (sql, "SQL_SENTENCIA_FICTICIA", str(importe), cliente,
                       "PROMPT_FICTICIO", "EVIDENCIA_FICTICIA", "RESPUESTA_FICTICIA"):
        assert reservado not in caplog.text
    sql_error = next(r for r in caplog.records if "copilot.sql.ejecucion" in r.getMessage())
    assert not sql_error.exc_info
    assert f"correlacion={correlacion}" in sql_error.getMessage()
    assert f"plantilla_sha256={consulta.digest}" in sql_error.getMessage()
    assert "tipo=StatementError sqlstate=22000" in sql_error.getMessage()
    assert any("copilot.conversacion.proveedor tipo=RuntimeError" in r.getMessage() for r in caplog.records)


def test_estatico_plantillas_y_unica_entrada_de_ejecucion():
    from app.sql_scope import join_cliente

    app = Path(__file__).resolve().parents[2] / "app"
    # Reconoce esquemas, identificadores entre comillas y el helper como único emisor.
    literal = re.compile(r'\bJOIN\s+(?:(?:"?public"?)\s*\.\s*)?["`\[]?clientes\b', re.I)
    orm = re.compile(r'\.(?:join|outerjoin)\s*\(\s*(?:\w+\.)?Cliente\b')
    entrada = []
    for p in app.rglob("*.py"):
        fuente = p.read_text(encoding="utf-8-sig")
        assert not literal.search(fuente) and not orm.search(fuente), p
        arbol = ast.parse(fuente)
        assert not any(isinstance(n, ast.FunctionDef) and n.name == "generate_sql" for n in ast.walk(arbol))
        for n in ast.walk(arbol):
            if not isinstance(n, ast.Call) or not isinstance(n.func, (ast.Name, ast.Attribute)):
                continue
            nombre = n.func.id if isinstance(n.func, ast.Name) else n.func.attr
            if nombre == "execute_sql":
                entrada.append(str(p.relative_to(app).as_posix()))
            if nombre == "_sql_etapa":
                assert p.name == "copilot_service.py"
                assert isinstance(n.args[2], ast.Call) and n.args[2].func.id == "consulta_interna"
    assert sorted(entrada) == ["copilot_service.py", "routers/copilot.py"]
    for alias in ("v", "vh", "s"):
        for opcional in (True, False):
            sql = join_cliente(alias, opcional=opcional)
            assert f"c.id = {alias}.cliente_id AND c.empresa_id = :empresa_id" in sql
