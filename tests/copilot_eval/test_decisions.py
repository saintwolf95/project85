"""Contrato real del proveedor, presupuesto total, perfiles y evaluación sintética."""
import json
import os
from pathlib import Path
from statistics import median, quantiles
from threading import Event
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4
from types import SimpleNamespace

from test_golden import GOLDEN, registrar_llamada, tarifa
from test_planner import CASOS, entorno, post


def resultado_ficticio(ruta="kpi_simple", perfil="luna", confianza=.93):
    return {"model": "gpt-6-luna", "answers": [
        {"name": "ruta", "type": "choice", "choice": ruta, "confidence": .95},
        {"name": "perfil", "type": "choice", "choice": perfil, "confidence": confianza},
        {"name": "seguimiento", "type": "predicate", "probability": .23},
        {"name": "aclaracion", "type": "predicate", "probability": .08},
    ], "usage": {"input_tokens": 500, "input_tokens_details": {"cached_tokens": 60, "cache_write_tokens": 10}}}


def test_contrato_decisions_fallo_y_presupuesto(monkeypatch):
    from app import copilot_router as router
    recibido = []
    def respuesta(request, key):
        recibido.append(request)
        return resultado_ficticio()
    monkeypatch.setenv("OPENAI_API_KEY", "solo-fixture")
    monkeypatch.setattr(router, "_pedir", respuesta)
    d = router.decidir("Ventas de noviembre de 2026", {"medida": "ventas_eur",
                                                       "parametros": {"cliente_pk": "VALOR PRIVADO"}})
    assert d.estado == "ok" and d.perfil_aplicado == "luna" and d.confianza_seguimiento == .77
    assert abs(d.coste_usd - .00004485) < 1e-12
    assert "VALOR PRIVADO" not in json.dumps(recibido)
    assert [(p["name"], p["type"]) for p in recibido[0]["questions"]] == [
        ("ruta", "choice"), ("perfil", "choice"), ("seguimiento", "predicate"), ("aclaracion", "predicate")]
    invalida = resultado_ficticio()
    invalida["answers"][1]["confidence"] = float("nan")
    monkeypatch.setattr(router, "_pedir", lambda *a: invalida)
    assert router.decidir("test").estado == "invalido"
    monkeypatch.setattr(router, "_pedir", lambda *a: resultado_ficticio(confianza=.62))
    assert router.decidir("test").perfil_aplicado == "terra"
    gate = Event()
    try:
        monkeypatch.setattr(router, "_pedir", lambda *a: gate.wait(2))
        inicio = perf_counter()
        timeout = router.decidir("test")
        assert timeout.estado == "timeout" and timeout.perfil_aplicado == "terra"
        assert perf_counter() - inicio < .55
    finally:
        gate.set()


def test_auto_detecta_perfil_sse_persiste_y_repite_con_sol(monkeypatch):
    from app import copilot_router as router
    monkeypatch.setenv("COPILOT_DECISIONS_ROUTER", "true")
    pregunta = "Ventas en euros de noviembre de 2026"
    def decidir(*args):
        return router.leer_decision(resultado_ficticio(), 125, False)
    with entorno(habilitado=False) as (cliente, factory, models, servicio, _), patch.object(router, "decidir", side_effect=decidir) as m:
        id_ = str(uuid4())
        texto = post(cliente, pregunta, endpoint="/chat/stream", model_preference="auto", request_id=id_)
        assert "event: done" in texto and '"perfil": "luna"' in texto
        r = post(cliente, pregunta, model_preference="auto", request_id=id_)
        assert m.call_count == 1
        assert r["ejecucion"] == {"perfil": "luna", "reintentos": ["sol"], "motivo": None, "resumen_determinista": True}
        s = post(cliente, "Repetir con análisis profundo", r["chat_id"], model_preference="sol",
                 perfil_reintento="sol", refresh_message_id=r["message_id"])
        assert s["ejecucion"]["perfil"] == "sol" and s["message_id"] != r["message_id"] and m.call_count == 1
        with factory() as db:
            registro = db.get(models.CopilotTurnMetrics, r["user_message_id"])
            d = json.loads(registro.decision_router)
            assert d["ruta"] == d["ruta_final"] == "kpi_simple" and d["confianza"] == .95
            assert d["empresa_id"] == 7 and "pregunta" not in d and "ventas" not in registro.decision_router
        h = cliente.get(f"/api/v1/copilot/chats/{r['chat_id']}", params={"structured": "true"})
        assert h.status_code == 200 and any(item.get("ejecucion") == r["ejecucion"] for item in h.json())
        # El contrato se recupera también por request_id, como hace el fallback SSE.
        rec = cliente.get(f"/api/v1/copilot/chat/turns/{id_}").json()
        assert rec["ejecucion"] == r["ejecucion"]
        report = cliente.get("/api/v1/copilot/router/informe-semanal")
        assert report.status_code == 200 and report.json()["comparables"] == 1
        assert report.json()["discrepancias"] == 0


def test_timeout_conserva_parser_y_reintento_luna_fuera_de_alcance(monkeypatch):
    from app import copilot_router as router
    monkeypatch.setenv("COPILOT_DECISIONS_ROUTER", "true")
    with entorno(habilitado=False) as (cliente, factory, models, _, _), patch.object(
            router, "decidir", return_value=router.DecisionCopilot("timeout", 395)):
        r = post(cliente, "Ventas en euros de noviembre de 2026", model_preference="auto")
        assert r["ejecucion"]["perfil"] == "terra"
        with factory() as db:
            d = json.loads(db.get(models.CopilotTurnMetrics, r["user_message_id"]).decision_router)
            assert d["estado"] == "timeout" and d["ruta_final"] == "kpi_simple"
        luna = post(cliente, "¿Va a llover mañana en Zaragoza?", model_preference="luna")
        assert luna["ejecucion"]["reintentos"] == ["terra", "sol"]
        assert luna["ejecucion"]["motivo"] == "alcance"
        terra = post(cliente, "Reintentar", luna["chat_id"], perfil_reintento="terra",
                     model_preference="terra", refresh_message_id=luna["message_id"])
        assert terra["ejecucion"]["perfil"] == "terra"
        assert terra["pregunta"] == luna["pregunta"]
        erronea = cliente.post("/api/v1/copilot/chat", json={"chat_id": r["chat_id"], "request_id": str(uuid4()),
            "perfil_reintento": "sol", "refresh_message_id": luna["message_id"],
            "history": [{"role": "user", "content": "Repetir"}]})
        assert erronea.status_code == 404


def test_fallo_evidencia_ofrece_dos_perfiles():
    from app import copilot_telemetria
    with entorno(habilitado=False) as (cliente, _, _, servicio, _):
        interpret_original = servicio.interpret_results
        def simular_fallo(*args, **kwargs):
            copilot_telemetria.medicion.get().evidencia_fallida = True
            return interpret_original(*args, **kwargs)
        with patch.object(servicio, "interpret_results", side_effect=simular_fallo):
            r = post(cliente, "Ventas en euros de noviembre de 2026", model_preference="luna")
        assert r["ejecucion"] == {"perfil": "luna", "reintentos": ["terra", "sol"], "motivo": "evidencia",
                                 "resumen_determinista": True}


def test_informe_semanal_solo_admin_y_su_empresa(monkeypatch):
    from app import copilot_router as router
    from app.routers import copilot as api
    monkeypatch.setenv("COPILOT_DECISIONS_ROUTER", "true")
    with entorno(habilitado=False) as (cliente, _, _, _, _), patch.object(
            router, "decidir", return_value=router.leer_decision(resultado_ficticio(ruta="ranking"), 125, False)):
        post(cliente, "Ventas en euros de noviembre de 2026", model_preference="auto")
        url = "/api/v1/copilot/router/informe-semanal"
        informe = cliente.get(url).json()
        assert informe["discrepancias"] == 1
        assert informe["rutas"] == [{"estimada": "ranking", "observada": "kpi_simple", "turnos": 1}]
        md = cliente.get(url, params={"formato": "md"})
        assert md.status_code == 200 and "| ranking | kpi_simple | 1 |" in md.text
        cliente.app.dependency_overrides[api.get_current_user] = lambda: SimpleNamespace(id=1, empresa_id=7, rol="usuario")
        assert cliente.get(url).status_code == 403
        cliente.app.dependency_overrides[api.get_current_user] = lambda: SimpleNamespace(id=2, empresa_id=8, rol="admin")
        assert cliente.get(url).json()["comparables"] == 0


def casos_ruta():
    # Etiquetas de referencia fijadas a partir de las expectativas, no de la salida de Decisions.
    especiales = {"coloquiales-9": "ranking", "coloquiales-12": "gerencial", "ambiguas-1": "desglose",
                  "ambiguas-2": "ranking", "ambiguas-3": "desglose", "ambiguas-4": "kpi_simple",
                  "ambiguas-5": "desglose", "ambiguas-6": "kpi_simple", "ambiguas-7": "desglose",
                  "ambiguas-8": "ranking", "seguimientos-8": "desglose"}
    for caso in GOLDEN["casos"]:
        previo = {}
        for i, t in enumerate(caso["turnos"], 1):
            e = t["esperado"]
            grupo = {"rankings": "ranking", "puente": "puente", "mensuales": "serie",
                     "fuera_alcance": "fuera_de_alcance"}.get(caso["grupo"])
            dims = e.get("dimensiones") or e.get("agrupacion")
            ruta = ("seguimiento" if previo else especiales.get(caso["id"]) or grupo or
                    ("desglose" if dims else "kpi_simple"))
            yield f"{caso['id']}.{i}", t["pregunta"], previo, ruta, e.get("conducta") == "aclaracion"
            if e.get("medida"):
                previo = {"tipo": "ventas", "medida": e["medida"], "agrupacion": e.get("agrupacion"),
                          "dimensiones": e.get("dimensiones", []), "comparacion": bool(e.get("comparable"))}
    for caso in CASOS:
        t = caso["turnos"][0]
        tipo = t["esperado"]["tipo"]
        yield caso["id"], t["pregunta"], {}, {"kpi": "kpi_simple", "subidas_caidas": "ranking"}.get(tipo, tipo), False


def test_banco_decisions(request):
    from app import copilot_router as router
    casos = list(casos_ruta())
    assert len(casos) == 177
    if not request.config.getoption("--live"):
        assert set(router.RUTAS) == {c[3] for c in casos}
        return
    assert os.getenv("OPENAI_API_KEY"), "El modo live necesita OPENAI_API_KEY"
    evaluados = [(id_, esperado, aclaracion, router.decidir(pregunta, contexto))
                 for id_, pregunta, contexto, esperado, aclaracion in casos]
    aciertos = sum(ruta == d.ruta for _, ruta, _, d in evaluados)
    disponibles = sum(d.estado == "ok" for _, _, _, d in evaluados)
    aciertos_aclaracion = sum(d.estado == "ok" and d.requiere_aclaracion is a for _, _, a, d in evaluados)
    correctos_follow = sum(d.estado == "ok" and d.seguimiento is (ruta == "seguimiento")
                           for _, ruta, _, d in evaluados)
    latencias = [d.ms for _, _, _, d in evaluados]
    costes = [d.coste_usd for _, _, _, d in evaluados if d.coste_usd is not None]
    destino = request.config.getoption("--informe-decisions")
    if destino:
        rows = ["# Evaluación real de Decisions · golden set de Copilot", "",
                f"- Respuestas cobrables con uso conocido: {len(costes)}/{len(casos)}. Importe conocido: USD {sum(costes):.6f}. "
                "Los timeouts no confirman coste cero.",
                f"- Respuestas válidas: {disponibles}/{len(casos)}.",
                f"- Ruta exacta contando cualquier fallback como abstención: {aciertos}/{len(casos)} ({aciertos/len(casos):.1%}).",
                f"- Ruta exacta entre respuestas válidas: {aciertos}/{disponibles}.",
                f"- Aclaración: {aciertos_aclaracion}/{len(casos)}. Seguimiento: {correctos_follow}/{len(casos)}.",
                f"- Espera del clasificador p50/p95: {median(latencias):.0f}/{quantiles(latencias,n=100,method='inclusive')[94]:.0f} ms.",
                "", "| Caso | Ruta esperada | Ruta devuelta | Perfil aplicado | Estado | ms |",
                "| --- | --- | --- | --- | --- | ---: |"]
        rows.extend(f"| {id_} | {r} | {d.ruta or '—'} | {d.perfil_aplicado} | {d.estado} | {d.ms} |"
                    for id_, r, _, d in evaluados)
        Path(destino).write_text("\n".join(rows) + "\n", encoding="utf-8")


def test_coste_perfiles_live(request, monkeypatch):
    if not request.config.getoption("--live"):
        import pytest

        pytest.skip("Presupuesto externo: solo --live")
    monkeypatch.setenv("COPILOT_MODEL_GEN", "5")
    monkeypatch.setenv("COPILOT_DECISIONS_ROUTER", "true")
    seleccion = {"ventas-1", "comparativas-1", "rankings-13", "multidimension-1",
                 "mensuales-5", "coloquiales-12", "puente-1", "fuera_alcance-1"}
    filas = []
    with entorno(habilitado=False, live=True, narrador=True) as (cliente, factory, modelos, servicio, _):
        usos = []
        invocar = servicio.create_copilot_completion
        def medir(*args, **kwargs):
            try:
                r = invocar(*args, **kwargs)
            except Exception:
                usos.append(None)
                raise
            usos.append(tarifa(registrar_llamada(r)))
            return r
        with patch.object(servicio, "create_copilot_completion", side_effect=medir):
            for caso in (c for c in GOLDEN["casos"] if c["id"] in seleccion):
                for perfil in ("terra", "auto"):
                    usos.clear()
                    t = perf_counter()
                    r = post(cliente, caso["turnos"][0]["pregunta"], model_preference=perfil)
                    ms = round((perf_counter() - t) * 1000)
                    with factory() as s:
                        metricas = s.get(modelos.CopilotTurnMetrics, r["user_message_id"])
                        d = json.loads(metricas.decision_router or "{}")
                    coste = d.get("coste_usd") if d else 0
                    conocido = coste is not None and None not in usos
                    filas.append((caso["id"], perfil, r["ejecucion"]["perfil"], ms, d.get("estado", "—"),
                                  sum(v for v in usos if v is not None) + (coste or 0), conocido))
    destino = request.config.getoption("--informe-decisions")
    if destino:
        rows = ["# Comparación de coste y latencia Auto / Terra", "",
                "GEN=5, 8 pares sintéticos del endpoint real, con fecha fija, SQLite y proveedor real. "
                "Coste estimado a tarifa estándar. No incluye intentos sin uso devuelto; el coste conocido es un mínimo.",
                "", "| Caso | Solicitado | Aplicado | Endpoint ms | Decisions | Coste conocido USD | Completo |",
                "| --- | --- | --- | ---: | --- | ---: | --- |"]
        rows.extend(f"| {id_} | {perfil} | {efectivo} | {ms} | {estado} | {coste:.8f} | {'Sí' if conocido else 'No'} |"
                    for id_, perfil, efectivo, ms, estado, coste, conocido in filas)
        rows.append("")
        for perfil in ("terra", "auto"):
            p = [x for x in filas if x[1] == perfil]
            rows.append(f"- {perfil}: media del coste conocido USD {sum(x[5] for x in p)/len(p):.8f}; "
                        f"coste completo en {sum(x[6] for x in p)}/{len(p)} turnos.")
        latencias = [filas[i+1][3] - filas[i][3] for i in range(0, len(filas), 2)]
        rows.append(f"- Diferencia de latencia por pareja Auto−Terra: p50 {median(latencias):.0f} ms, "
                    f"p95 {quantiles(latencias,n=100,method='inclusive')[94]:.0f} ms. "
                    "Incluye variabilidad de la narración y posibles diferencias de perfil.")
        Path(destino).write_text("\n".join(rows) + "\n", encoding="utf-8")


def test_escalada_esfuerzo_live(request):
    if not request.config.getoption("--live"):
        import pytest

        pytest.skip("Presupuesto externo: solo --live")
    from openai import OpenAI
    cliente = OpenAI(api_key=os.environ["OPENAI_API_KEY"], base_url="https://api.openai.com/v1",
                     timeout=20, max_retries=0)
    modelo = "gpt-6-luna"
    seed = "Dataset ficticio: las ventas de A fueron 12 euros y las de B, 30. Confirma la recepción con OK."
    pregunta = "Suma las ventas de A y B del dataset anterior. Devuelve únicamente el número, sin símbolo."
    def medir(**opciones):
        inicio = perf_counter()
        r = cliente.responses.create(model=modelo, max_output_tokens=500, **opciones)
        return r, round((perf_counter() - inicio) * 1000)
    duraciones = []
    for i in range(3):
        inicial, _ = medir(input=seed, reasoning={"effort": "low"}, store=True)
        try:
            cuentas = {}
            for modo in ("nueva", "encadenada") if i % 2 else ("encadenada", "nueva"):
                entrada = {"input": pregunta, "previous_response_id": inicial.id} if modo == "encadenada" else {
                    "input": [{"role": "user", "content": seed}, {"role": "assistant", "content": "OK"},
                              {"role": "user", "content": pregunta}]}
                r, ms = medir(**entrada, reasoning={"effort": "medium"}, store=False)
                cuentas[modo] = (ms, r.output_text.strip() == "42", r.usage.input_tokens, r.usage.output_tokens)
            duraciones.append(cuentas)
        finally:
            cliente.responses.delete(inicial.id)
    destino = request.config.getoption("--informe-decisions")
    if destino:
        rows = ["# Escalada de esfuerzo con GPT‑6 Luna", "",
                "Tres pares sintéticos: mismo modelo, low→medium con previous_response_id frente a petición nueva a medium. "
                "La respuesta semilla se crea solo para el experimento y se elimina. No se usaron datos de negocio.", "",
                "| Par | Modalidad | ms | Correcta | Tokens entrada | Tokens salida |",
                "| --- | --- | ---: | --- | ---: | ---: |"]
        for i, par in enumerate(duraciones, 1):
            rows.extend(f"| {i} | {nombre} | {ms} | {'Sí' if ok else 'No'} | {tin} | {tout} |"
                        for nombre, (ms, ok, tin, tout) in par.items())
        Path(destino).write_text("\n".join(rows) + "\n", encoding="utf-8")
