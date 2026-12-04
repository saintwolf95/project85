"""Mide interpretación, SQL real, persistencia y SSE con datos exclusivamente ficticios."""
import json
import os
import re
from contextlib import ExitStack, contextmanager
from datetime import date
from itertools import chain
from pathlib import Path
from statistics import median, quantiles
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.pool import StaticPool

from test_golden import BASE, HOY, cargar_app, conciliar, preparar_datos

CASOS = json.loads((BASE / "golden-planner.yaml").read_text(encoding="utf-8"))["casos"]


def plan_de_fixture(e):
    p = {
        "modo": "nuevo", "metricas": [e["medida"]],
        "agrupaciones": [{**g, "criterio": None} for g in e["agrupaciones"]],
        "periodo": {"tipo": "fechas", "desde": e["fechas"][0], "hasta": e["fechas"][1],
                    "anio": None, "mes": None, "dias": None, "corte": None},
        "comparacion": {"tipo": "explicita" if e["comparable"] else "ninguna", "ejercicio": None,
                        "desde": (e["comparable"] or [None, None])[0], "hasta": (e["comparable"] or [None, None])[1]},
        "filtros": [{"dimension": k, "operador": "in", "valores": [v]} for k, v in e["filtros"].items()],
        "tipo_respuesta": e["tipo"], "direccion": e["direccion"], "ambiguedades": [], "fuera_de_alcance": None,
    }
    return p


class ProveedorFicticio:
    def __init__(self):
        self.llamadas = []
        self.propuestas = {}
        self.responses = self

    def with_options(self, **kw):
        return self

    @contextmanager
    def stream(self, **kw):
        respuesta = self.create(**kw)

        class FlujoFicticio:
            def __iter__(self):
                return iter(())

            def get_final_response(self):
                return respuesta

        yield FlujoFicticio()

    def create(self, **kw):
        datos = json.loads(kw["input"][-1]["content"])
        self.llamadas.append((kw, datos))
        p = self.propuestas[datos["pregunta"]]
        if isinstance(p, list):
            p = p.pop(0)
        return SimpleNamespace(model=kw["model"], output=[SimpleNamespace(
            type="function_call", name=kw["tools"][0]["name"], arguments=json.dumps(p))])


@contextmanager
def entorno(habilitado=True, live=False, narrador=False):
    database, models, servicio, interprete, _, api, _ = cargar_app()
    from app import copilot_planner
    app = FastAPI()
    app.state.limiter = api.limiter
    app.include_router(api.router, prefix="/api/v1")
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    factory = preparar_datos(engine, models)
    with factory.begin() as s:
        s.get(models.Producto, 12).familia = "Portátiles PRIVADA EMPRESA 8"
        s.get(models.Empresa, 7).contexto_negocio = "INFORMACIÓN EMPRESARIAL CONFIDENCIAL"
    def db_sesion():
        with factory() as sesion:
            yield sesion
    app.dependency_overrides[database.get_db] = db_sesion
    app.dependency_overrides[api.get_current_user] = lambda: SimpleNamespace(id=1, empresa_id=7, rol="admin")
    proveedor = ProveedorFicticio()
    try:
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {"COPILOT_SEMANTIC_PLANNER": str(habilitado),
                                                       "OPENAI_BASE_URL": "https://api.openai.com/v1"}))
            stack.enter_context(patch.object(api.limiter, "enabled", False))
            stack.enter_context(patch.object(database, "SessionLocalRO", factory))
            stack.enter_context(patch.object(interprete, "_fecha_hoy", return_value=HOY))
            stack.enter_context(patch.object(copilot_planner, "_fecha_hoy", return_value=HOY))
            # Sólo se evalúa el planificador remoto, no el narrador.
            if not narrador:
                stack.enter_context(patch.object(servicio, "get_openai_client", return_value=None))
            if not live:
                stack.enter_context(patch.object(copilot_planner, "get_openai_client", return_value=proveedor))
            yield stack.enter_context(TestClient(app)), factory, models, servicio, proveedor
    finally:
        engine.dispose()


def post(cliente, pregunta, chat=None, endpoint="/chat", **extra):
    datos = {"chat_id": chat, "request_id": str(uuid4()), "model_preference": "luna",
             "history": [{"role": "user", "content": pregunta}], **extra}
    r = cliente.post("/api/v1/copilot" + endpoint, json=datos)
    assert r.status_code == 200, r.text[:600]
    return r.text if endpoint.endswith("/stream") else r.json()


def diff_contrato(estado, esperado):
    grupos = esperado["agrupaciones"]
    tipo = esperado["tipo"]
    orden_libre = tipo not in {"puente", "gerencial", "subidas_caidas"}
    orden_por_defecto = lambda dimension: "asc" if dimension == "mes" else "desc"
    previsto = {
        "métrica": esperado.get("metricas", [esperado["medida"]]),
        "fechas": esperado["fechas"], "comparación": esperado["comparable"],
        "agrupaciones": [g["dimension"] for g in grupos],
        "filtros": {("cliente_pk" if k == "cliente" else k): v for k, v in esperado["filtros"].items()},
        "límite": {g["dimension"]: g["limite"] for g in grupos if g["limite"] is not None},
        "orden": {g["dimension"]: g["orden"] or orden_por_defecto(g["dimension"])
                  for g in grupos if orden_libre or g["orden"]},
        "tipo_respuesta": tipo, "dirección": esperado["direccion"],
    }
    observado = {}
    if estado:
        dims = estado.get("dimensiones") or ([estado["agrupacion"]] if estado.get("agrupacion") else [])
        ordenes = dict(estado.get("ordenes_dimensiones") or {})
        limites = dict(estado.get("limites_dimensiones") or {})
        if estado.get("agrupacion") and estado.get("limite") is not None:
            limites[estado["agrupacion"]] = estado["limite"]
        if estado.get("plan_respuesta") not in {"puente", "gerencial", "subidas_caidas"}:
            for d in dims:
                ordenes.setdefault(d, (estado.get("orden") if estado.get("agrupacion") == d else None)
                                   or orden_por_defecto(d))
        observado = {
            "métrica": estado.get("metricas_solicitadas") or [estado.get("medida")],
            "fechas": [estado.get("fecha_inicio"), estado.get("fecha_fin")],
            "comparación": [estado.get("fecha_inicio_comparacion"), estado.get("fecha_fin_comparacion")]
                           if estado.get("comparacion") else None,
            "agrupaciones": dims,
            "filtros": {k: v for k, v in estado.get("parametros", {}).items() if not k.startswith("fecha_")},
            "límite": limites, "orden": ordenes,
            "tipo_respuesta": estado.get("plan_respuesta"), "dirección": estado.get("plan_direccion"),
        }
    return {campo: {"esperado": valor, "observado": observado.get(campo)}
            for campo, valor in previsto.items() if not estado or observado.get(campo) != valor}


def comparar(estado, esperado):
    return not diff_contrato(estado, esperado)


def esperado_del_marco(esperado):
    """Oráculo del corte de la fixture y del interanual por defecto, sin usar el compilador."""
    from app.shared_sales import marco_ventas_activo

    if not marco_ventas_activo():
        return esperado
    inicio, fin = map(date.fromisoformat, esperado["fechas"])
    # La fixture llega hasta HOY. Un FY que aún no ha concluido no se trata como cerrado.
    fin = min(fin, HOY)

    def un_anio_antes(fecha):
        if fecha.month == 2 and fecha.day == 29:
            return date(fecha.year - 1, 2, 28).isoformat()
        return fecha.replace(year=fecha.year - 1).isoformat()

    return {**esperado, "fechas": [inicio.isoformat(), fin.isoformat()],
            "comparable": esperado["comparable"] or [un_anio_antes(inicio), un_anio_antes(fin)]}


def clasificar(ejecuto, diff):
    if not ejecuto:
        return "aclaración/no implementado"
    return "contrato discrepante ejecutado" if diff else "exacto"


def medir_banco(habilitado, live, antes_del_turno=None, al_completar=None):
    datos = []
    with entorno(habilitado, live) as (cliente, factory, models, servicio, proveedor):
        for caso in CASOS:
            chat = None
            for numero, turno in enumerate(caso["turnos"], start=1):
                pregunta, esperado = turno["pregunta"], turno["esperado"]
                proveedor.propuestas[pregunta] = plan_de_fixture(esperado)
                if antes_del_turno:
                    antes_del_turno(caso["id"], pregunta)
                respuesta = post(cliente, pregunta, chat)
                chat = respuesta["chat_id"]
                with factory() as s:
                    c = s.get(models.CopilotChat, chat)
                    contrato = json.loads(c.contexto_analitico or "{}")
                    t = s.query(models.CopilotTurn).filter_by(respuesta_id=respuesta["message_id"]).one()
                    opciones = json.loads(t.opciones)
                    latencia = opciones.get("planificador_ms")
                    ruta = s.query(models.CopilotTurnMetrics).filter_by(respuesta_id=respuesta["message_id"]).one().ruta
                artefacto = servicio.extract_signed_report_artifact(respuesta["reply"]) or {}
                resultados = artefacto.get("resultados") or {}
                texto = re.sub(r"-\s*€\s*(?=\d)", "€ -", respuesta["reply"])
                conciliadas, cifras = conciliar(texto, evidencia_de_presentacion(resultados))
                contrato_firmado = (artefacto.get("repetir") or {}).get("plan_compilado")
                ejecuto = bool(artefacto and ruta not in {"error", "orientacion"})
                diferencias = diff_contrato(
                    (contrato_firmado or contrato) if ejecuto else None, esperado_del_marco(esperado))
                datos.append({"id": caso["id"], "turno": numero, "ruta": ruta, "resuelto": ejecuto,
                              "exacto": ejecuto and not diferencias, "diff": diferencias,
                              "estado": clasificar(ejecuto, diferencias) if ruta != "error" else None,
                              "latencia": latencia, "cifras": cifras, "conciliadas": conciliadas,
                              "tramos": opciones.get("planificador_tramos", []),
                              "modelo": opciones.get("modelo_planificador"),
                              "motivo": respuesta["reply"].splitlines()[0][:160] if not ejecuto else ""})
                if al_completar:
                    al_completar(datos[-1])
    return datos


def evidencia_de_presentacion(resultados):
    """Reconstruye sumas rotuladas a partir de filas firmadas, no de la prosa."""
    puente = resultados.get("puente") or []
    if puente:
        vol, mix, precio = (sum(float(r[k]) for r in puente) for k in (
            "efecto_volumen_eur", "efecto_mix_eur", "efecto_precio_eur"))
        anteriores = sum(float(r["ventas_periodo_a_eur"]) for r in puente)
        actuales = sum(float(r["ventas_periodo_b_eur"]) for r in puente)
        observado = actuales - anteriores
        explicado = vol + mix + precio
        return {**resultados, "sumas_puente": [vol, mix, precio, anteriores, explicado, observado, observado - explicado]}
    return resultados


def informe(datos_base, datos, live):
    n = len(datos)
    p = [d["latencia"] for d in datos if d["latencia"] is not None]
    n_base = sum(d["estado"] == "exacto" for d in datos_base)
    exactos = sum(d["estado"] == "exacto" for d in datos)
    aceptables = sum(d["estado"] == "aclaración/no implementado" for d in datos)
    graves = sum(d["estado"] == "contrato discrepante ejecutado" for d in datos)
    errores = sum(d["estado"] is None for d in datos)
    cifras = sum(d["cifras"] for d in datos)
    conciliadas = sum(d["conciliadas"] for d in datos)
    resumen = [
        "# Evaluación del planificador semántico",
        "",
        f"Proveedor: {'GPT-6 Luna, evaluación real' if live else 'simulado; mide compilación, no calidad ni velocidad del modelo real'}.",
        "El endpoint, la compilación, la persistencia, la evidencia y las consultas usan el código real sobre SQLite con datos ficticios.",
        "Esta muestra sólo tiene casos que no resolvía el parser. No equivale al banco completo ni al tráfico de producción.",
        "",
        f"- Línea base sin planificador: {n_base}/{n} contratos exactos.",
        f"- Exactos: {exactos}/{n}. Aclaración/no implementado (sin ejecutar): {aceptables}/{n}. "
        f"Contratos discrepantes ejecutados: {graves}/{n}.",
        f"- Incidencias técnicas fuera de la clasificación semántica: {errores}.",
        f"- Conciliación de menciones numéricas con evidencia: {conciliadas}/{cifras}. Métrica de coincidencia, no validación narrativa completa.",
        f"- Latencia de planificación p50/p95: {median(p):.0f}/{quantiles(p, n=100, method='inclusive')[94]:.0f} ms ({len(p)} turnos)." if len(p) > 1
        else "- Latencia de planificación: muestra insuficiente.",
        "",
        "| Caso | Turno | Ruta | Estado | Planificación ms | Cifras conciliadas |",
        "| --- | ---: | --- | --- | ---: | ---: |",
    ]
    for d in datos:
        resumen.append(f"| {d['id']} | {d['turno']} | {d['ruta']} | {d['estado'] or 'incidencia técnica'} | "
                       f"{d['latencia'] if d['latencia'] is not None else '—'} | {d['conciliadas']}/{d['cifras']} |")
    resumen += ["", "## Diff de contrato por turno", ""]
    for d in datos:
        etiqueta = f"{d['id']}/{d['turno']}"
        if not d["diff"]:
            resumen.append(f"- **{etiqueta}**: sin diferencias en los campos auditados.")
            continue
        resumen.append(f"- **{etiqueta}**:")
        for campo, valores in d["diff"].items():
            previsto = json.dumps(valores["esperado"], ensure_ascii=False)
            recibido = json.dumps(valores["observado"], ensure_ascii=False)
            resumen.append(f"  - {campo}: esperado `{previsto}`; observado `{recibido}`.")
    resumen += ["", *(f"- {d['id']}: {d['motivo']}" for d in datos if d["motivo"])]
    return "\n".join(resumen) + "\n"


def test_golden_del_planificador(request):
    live = request.config.getoption("--live")
    if live:
        assert os.getenv("OPENAI_API_KEY"), "El modo live necesita OPENAI_API_KEY"
    datos_base = medir_banco(False, False)
    datos = medir_banco(True, live)
    ruta = request.config.getoption("--informe-planificador")
    if ruta:
        Path(ruta).write_text(informe(datos_base, datos, live), encoding="utf-8")
    assert len(datos) >= 40
    assert not any(d["resuelto"] for d in datos_base)
    if not live:
        assert all(d["resuelto"] and d["exacto"] for d in datos), [
            d for d in datos if not d["resuelto"] or not d["exacto"]]
        assert sum(d["cifras"] for d in datos) >= 150
        assert all(d["conciliadas"] == d["cifras"] for d in datos), [
            d for d in datos if d["conciliadas"] != d["cifras"]]


def test_esquema_estricto_y_catalogo_aislado():
    from app.copilot_compiler import esquema_semantico
    with entorno() as (_, factory, _, _, _):
        with factory() as s:
            schema = esquema_semantico(s, 7)
    assert schema["x-catalogos-privados"]["familia"]["enum"] == ["Portátiles", "Switches"]
    for obj in chain([schema], schema["$defs"].values()):
        assert obj["additionalProperties"] is False
        assert set(obj["required"]) == set(obj["properties"])


def test_ruta_rapida_reintento_y_actualizacion_sin_llamar_al_modelo():
    with entorno() as (cliente, factory, models, servicio, proveedor):
        post(cliente, "Ventas en euros de noviembre de 2026")
        assert not proveedor.llamadas
        pregunta = CASOS[0]["turnos"][0]["pregunta"]
        esperado = CASOS[0]["turnos"][0]["esperado"]
        propuesta = plan_de_fixture(esperado)
        proveedor.propuestas[pregunta] = [{**propuesta, "sql": "CAMPO_POLIZON"}, propuesta]
        r = post(cliente, pregunta)
        assert len(proveedor.llamadas) == 2
        kw, datos = proveedor.llamadas[-1]
        assert kw["model"] == "gpt-6-luna"
        assert kw["store"] is False and kw["tools"][0]["strict"] and not kw["parallel_tool_calls"]
        assert "CAMPO_POLIZON" not in str(datos) and "INFORMACIÓN EMPRESARIAL" not in str(datos)
        assert "x-catalogos-privados" not in kw["tools"][0]["parameters"]
        assert datos["error_validacion"] == ["contrato:extra_forbidden"]
        bruto = servicio.extract_signed_report_artifact(r["reply"])
        assert comparar(bruto["repetir"]["plan_compilado"], esperado_del_marco(esperado))
        post(cliente, "Actualizar", r["chat_id"], refresh_message_id=r["message_id"])
        assert len(proveedor.llamadas) == 2


def test_confirmar_catalogo_evento_sse_con_dedupe():
    with entorno() as (cliente, factory, models, servicio, proveedor):
        pregunta = "Necesito los euros fakturados en nobiembre de 2026 del fabricante Atls."
        esperado = CASOS[31]["turnos"][0]["esperado"]
        proveedor.propuestas[pregunta] = plan_de_fixture({**esperado, "filtros": {"marca": "Atls"}})
        request_id = str(uuid4())
        texto = post(cliente, pregunta, endpoint="/chat/stream", request_id=request_id)
        assert "event: clarification" in texto and "event: block_started" not in texto
        r = post(cliente, pregunta, request_id=request_id)
        assert len(proveedor.llamadas) == 1
        opcion = next(o for o in r["aclaracion"]["opciones"] if o["etiqueta"] == "Atlas")
        for chat, contenido in ((r["chat_id"] + 1, opcion["pregunta"]), (r["chat_id"], "contenido alterado")):
            bloqueado = cliente.post("/api/v1/copilot/chat", json={"chat_id": chat, "request_id": str(uuid4()),
                "aclaracion_message_id": r["message_id"], "aclaracion_indice": opcion["indice"],
                "history": [{"role": "user", "content": contenido}]})
            assert bloqueado.status_code == 404
        rc = post(cliente, opcion["pregunta"], r["chat_id"], aclaracion_message_id=r["message_id"], aclaracion_indice=opcion["indice"])
        assert len(proveedor.llamadas) == 1
        with factory() as s:
            e = esperado_del_marco(esperado)
            assert comparar(json.loads(s.get(models.CopilotChat, rc["chat_id"]).contexto_analitico), e)
            bloques = servicio.extract_signed_report_artifact(rc["reply"])["resultados"]
            filas = bloques["resumen"] if "resumen" in bloques else bloques["datos"]
            fuente = s.scalar(select(func.sum(models.VentaHistorica.ingreso_total))
                              .join(models.Producto, models.VentaHistorica.producto_id == models.Producto.id)
                              .where(models.Producto.empresa_id == 7, models.Producto.marca == "Atlas",
                                     models.VentaHistorica.fecha_venta.between(HOY.replace(day=1), HOY)))
            assert filas[0]["ventas_eur"] == fuente and fuente > 0


def test_seguimiento_planificado_emite_diff_y_conserva_filtros():
    with entorno() as (cliente, factory, models, _, proveedor):
        primero = CASOS[31]["turnos"][0]
        proveedor.propuestas[primero["pregunta"]] = plan_de_fixture(primero["esperado"])
        r = post(cliente, primero["pregunta"])
        pregunta = "Y lo mismo mal escrito, pero octubre entero de 2026."
        esperado = {**primero["esperado"], "fechas": ["2026-10-01", "2026-10-31"]}
        p = plan_de_fixture(esperado)
        p.update(modo="seguimiento", agrupaciones=None, metricas=None, filtros=None, comparacion=None, tipo_respuesta=None)
        proveedor.propuestas[pregunta] = p
        texto = post(cliente, pregunta, r["chat_id"], endpoint="/chat/stream")
        assert "event: intent_diff" in texto
        cambios = re.search(r'"cambiados": (\[[^\]]*\])', texto)
        assert cambios
        comparacion_implicita = esperado_del_marco(esperado)["comparable"] != esperado["comparable"]
        assert set(json.loads(cambios[1])) == ({"periodo", "comparacion"} if comparacion_implicita else {"periodo"})
        metadatos = proveedor.llamadas[-1][1]["contrato_previo"]
        assert "Atlas" not in str(metadatos) and metadatos["filtros_presentes"] == ["marca"]
        with factory() as s:
            assert comparar(json.loads(s.get(models.CopilotChat, r["chat_id"]).contexto_analitico), esperado_del_marco(esperado))


def test_no_implementado_y_proveedor_invalido_no_ejecutan_sql():
    with entorno() as (cliente, factory, models, servicio, proveedor):
        pregunta = "Dime los euros fakturados de nobiembre, sin el fabricante Atlas."
        e = CASOS[31]["turnos"][0]["esperado"]
        p = plan_de_fixture(e)
        p["filtros"][0]["operador"] = "not_in"
        proveedor.propuestas[pregunta] = p
        r = post(cliente, pregunta)
        assert r["reply"].startswith("No implementado:") and not servicio.extract_signed_report_artifact(r["reply"])
        proveedor.propuestas[pregunta] = [{}, {"metricas": ["SELECT"]}]
        r = post(cliente, pregunta)
        assert r["reply"].startswith("No he podido identificar") and not servicio.extract_signed_report_artifact(r["reply"])
        assert len(proveedor.llamadas) == 3


def test_pl37_ancla_tipo_dimension_y_periodos_ante_planes_validos_pero_erroneos():
    pl37 = next(c["turnos"][0] for c in CASOS if c["id"] == "PL37")
    pregunta, esperado = pl37["pregunta"], pl37["esperado"]
    correcto = plan_de_fixture(esperado)
    familia = plan_de_fixture({**esperado, "agrupaciones": [{"dimension": "familia", "limite": None, "orden": None}]})
    desglose = plan_de_fixture({**esperado, "tipo": "desglose"})
    otro_mes = plan_de_fixture({**esperado, "fechas": ["2026-10-01", "2026-10-31"]})
    with entorno() as (c, _, _, servicio, proveedor):
        for incorrecto, campo in ((familia, "agrupacion"), (desglose, "tipo"), (otro_mes, "periodos")):
            proveedor.propuestas[pregunta] = [incorrecto, correcto]
            r = post(c, pregunta)
            assert campo in proveedor.llamadas[-1][1]["error_validacion"][0]
            artefacto = servicio.extract_signed_report_artifact(r["reply"])
            assert comparar(artefacto["repetir"]["plan_compilado"], esperado)
            assert "marca" in r["ejecucion"]["interpretacion"].lower()
        reformulada = "Desglosa los efectos de precio, unidades y mezcla por marca de noviembre de 2025 a noviembre de 2026."
        proveedor.propuestas[reformulada] = [familia, familia]
        flujo = post(c, reformulada, endpoint="/chat/stream")
        assert "event: clarification" in flujo and "event: block_started" not in flujo

        # Un ancla de mes completo no puede ampliar un intervalo con día explícito.
        tramo = dict(esperado, comparable=["2025-11-10", "2025-11-30"])
        parcial = ("Separa en efectos de precio, volumen y composición lo facturado "
                   "del 10 de noviembre de 2025 a noviembre de 2026, por marca.")
        proveedor.propuestas[parcial] = plan_de_fixture(tramo)
        r = post(c, parcial)
        artefacto = servicio.extract_signed_report_artifact(r["reply"])
        assert comparar(artefacto["repetir"]["plan_compilado"], tramo)


def test_diff_identifica_campos_y_no_confunde_evidencia_con_contrato():
    pl37 = next(c["turnos"][0]["esperado"] for c in CASOS if c["id"] == "PL37")
    equivocado = {
        "medida": "ventas_eur", "fecha_inicio": "2026-11-01", "fecha_fin": "2026-11-30",
        "fecha_inicio_comparacion": "2025-11-01", "fecha_fin_comparacion": "2025-11-30",
        "comparacion": True, "agrupacion": "familia", "plan_respuesta": "puente",
    }
    diferencias = diff_contrato(equivocado, pl37)
    assert diferencias == {"agrupaciones": {"esperado": ["marca"], "observado": ["familia"]}}
    assert clasificar(True, diferencias) == "contrato discrepante ejecutado"
    assert clasificar(False, diferencias) == "aclaración/no implementado"
    assert clasificar(True, {}) == "exacto"


def test_s5_catalogo_nativo_exacto_errata_y_valor_no_relacionado():
    with entorno(habilitado=False) as (c, _, _, servicio, proveedor):
        plantilla = 'Ventas de noviembre de 2026 de la familia "{}"'
        exacto = post(c, plantilla.format("Portátiles"))
        assert servicio.extract_signed_report_artifact(exacto["reply"]) and not exacto["aclaracion"]
        errata = post(c, plantilla.format("Portatles"))
        assert not servicio.extract_signed_report_artifact(errata["reply"])
        opcion, = errata["aclaracion"]["opciones"]
        assert opcion["etiqueta"] == "Portátiles"
        elegido = post(c, opcion["pregunta"], errata["chat_id"], structured=True,
                       aclaracion_message_id=errata["message_id"], aclaracion_indice=opcion["indice"])
        assert elegido["resultado"]["filtros"] == [{"nombre": "Familia", "valor": "Portátiles"}]
        ausente = post(c, plantilla.format("Zapatillas Lunares"))
        assert "No encuentro ese valor" in ausente["reply"]
        assert ausente["aclaracion"]["opciones"] == [] and not servicio.extract_signed_report_artifact(ausente["reply"])
        periodo_sin_datos = post(c, 'Ventas de noviembre de 2024 de la familia "Portátiles"')
        assert not periodo_sin_datos["aclaracion"]
        assert "No encontré registros" in periodo_sin_datos["reply"]
        assert not proveedor.llamadas


def test_s1_resumen_de_kpi_sin_narrador_o_tras_timeout(monkeypatch):
    from app.shared_sales import marco_ventas_activo

    with entorno(habilitado=False) as (c, factory, modelos, servicio, proveedor):
        pregunta = "Ventas de noviembre de 2026"
        for motivo in ("no_disponible", "fallo_proveedor"):
            if motivo == "fallo_proveedor":
                def timeout(*_args, **_kwargs):
                    raise TimeoutError("Detalle confidencial que no debe llegar al usuario")
                monkeypatch.setattr(servicio, "get_openai_client", object)
                monkeypatch.setattr(servicio, "create_copilot_completion", timeout)
            r = post(c, pregunta)
            assert "26.616,00 €" in r["reply"]
            assert r["ejecucion"]["resumen_determinista"] is True
            assert "OpenAI" not in r["reply"] and "Detalle confidencial" not in r["reply"]
            with factory() as s:
                turno = s.query(modelos.CopilotTurn).filter_by(respuesta_id=r["message_id"]).one()
                assert json.loads(turno.opciones)["respaldo_narracion"] == (
                    "marco_determinista" if marco_ventas_activo() else motivo)
        assert not proveedor.llamadas


def test_no_era_esto_marca_un_turno_planificado_propio_y_es_idempotente():
    from app.routers import copilot as api

    with entorno() as (c, factory, modelos, _, proveedor):
        caso = CASOS[31]["turnos"][0]
        proveedor.propuestas[caso["pregunta"]] = plan_de_fixture(caso["esperado"])
        r = post(c, caso["pregunta"], structured=True)
        i = r["ejecucion"]["interpretacion"]
        assert "Atlas" in i and "30/11/2026" in i
        ruta = f"/api/v1/copilot/chat/message/{r['message_id']}/contrato-erroneo"
        assert c.put(ruta).status_code == c.put(ruta).status_code == 204
        with factory() as s:
            turno = s.query(modelos.CopilotTurn).filter_by(respuesta_id=r["message_id"]).one()
            assert json.loads(turno.opciones)["contrato_erroneo"] is True
        history = c.get(f"/api/v1/copilot/chats/{r['chat_id']}?structured=true").json()
        assert history[-1]["ejecucion"]["interpretacion"] == i
        nativo = post(c, "Ventas de noviembre de 2026")
        assert c.put(f"/api/v1/copilot/chat/message/{nativo['message_id']}/contrato-erroneo").status_code == 404
        c.app.dependency_overrides[api.get_current_user] = lambda: SimpleNamespace(id=1, empresa_id=8, rol="admin")
        assert c.put(ruta).status_code == 404
