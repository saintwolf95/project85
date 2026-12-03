"""Criterios independientes para las decisiones de activación de v2.24."""
from collections import Counter
import json
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch

from test_decisions import casos_ruta, resultado_ficticio
from test_golden import GOLDEN
from test_planner import CASOS, entorno, post


def usar_banco_principal():
    from app.models import CopilotTurnMetrics

    filas = {}
    with entorno(habilitado=False) as (c, sesion, _, servicio, _):
        for caso in GOLDEN["casos"]:
            chat = None
            for i, turno in enumerate(caso["turnos"], 1):
                r = post(c, turno["pregunta"], chat, model_preference="auto")
                chat = r["chat_id"]
                with sesion() as db:
                    metricas = db.get(CopilotTurnMetrics, r["user_message_id"])
                    decision = json.loads(metricas.decision_router)
                    filas[f"{caso['id']}.{i}"] = (
                        bool(servicio.extract_signed_report_artifact(r["reply"])),
                        metricas.ruta, decision["ruta_final"], r["reply"], decision.get("perfil_contrato"),
                    )
    return filas


def medir_router_principal():
    """Compara sobre las 177 etiquetas; las 40 no resueltas no reciben oráculos."""
    from app import copilot_router

    with patch.dict("os.environ", {"COPILOT_PLANNER_MODE": "off", "COPILOT_DECISIONS_ROUTER": "off",
                                   "COPILOT_AUTO_PROFILE_MODE": "terra", "COPILOT_SUGGESTION_LUNA": "false"}):
        actuales = usar_banco_principal()
    salidas = []
    referencias = {
        f"{caso['id']}.{i}": turno["esperado"] for caso in GOLDEN["casos"]
        for i, turno in enumerate(caso["turnos"], 1)
    } | {caso["id"]: caso["turnos"][0]["esperado"] for caso in CASOS}
    for id_, _, _, ruta_esperada, _ in casos_ruta():
        fila = actuales.get(id_)
        observada = fila[2] if fila and fila[2] in copilot_router.RUTAS else None
        esperado = referencias[id_]
        grupos = esperado.get("agrupaciones") or esperado.get("dimensiones") or (
            [esperado["agrupacion"]] if esperado.get("agrupacion") else [])
        if ruta_esperada in {"gerencial", "puente"} or len(grupos) >= 2:
            perfil_referencia = "sol"
        elif ruta_esperada in {"ranking", "serie", "desglose"} or grupos or esperado.get("comparable"):
            perfil_referencia = "terra"
        elif ruta_esperada == "kpi_simple" or (ruta_esperada == "seguimiento" and esperado.get("medida")):
            perfil_referencia = "luna"
        else:
            perfil_referencia = None
        salidas.append({"id": id_, "esperada": ruta_esperada, "observada": observada,
                        "perfil_referencia": perfil_referencia, "perfil_contrato": fila[4] if fila else None})
    n = len(salidas)
    aciertos = sum(f["observada"] == f["esperada"] for f in salidas)
    validas = sum(f["observada"] is not None for f in salidas)
    por_ruta = {
        r: dict(Counter("exacta" if f["observada"] == r else "abstención" if f["observada"] is None else "discrepante"
                        for f in salidas if f["esperada"] == r))
        for r in copilot_router.RUTAS
    }
    return {"total": n, "aciertos": aciertos, "validas": validas,
            "abstenciones": n - validas, "por_ruta": por_ruta,
            "perfil_regla": {
                "etiquetables": sum(f["perfil_referencia"] is not None for f in salidas),
                "comparables": sum(bool(f["perfil_referencia"] and f["perfil_contrato"]) for f in salidas),
                "exactos": sum(bool(f["perfil_referencia"] and f["perfil_contrato"] == f["perfil_referencia"]) for f in salidas),
            }, "filas": salidas}


def comprobar_fallback():
    from app import copilot_planner

    flags = {"COPILOT_DECISIONS_ROUTER": "off", "COPILOT_AUTO_PROFILE_MODE": "terra",
             "COPILOT_SUGGESTION_LUNA": "false"}
    with patch.dict("os.environ", {**flags, "COPILOT_PLANNER_MODE": "off"}):
        base = usar_banco_principal()
    assert len(GOLDEN["casos"]) == 127 and len(base) == 137
    # Cada turno se comprueba por separado, incluso aquellas preguntas con texto repetido.
    llamadas = []

    def sin_propuesta(*_args, **_kwargs):
        llamadas.append(True)
        return None, None

    with patch.dict("os.environ", {**flags, "COPILOT_PLANNER_MODE": "fallback"}), patch.object(
        copilot_planner, "planificar", side_effect=sin_propuesta,
    ), entorno(
        habilitado=True,
    ) as (c, factory, modelos, servicio, _):
        resueltos = 0
        for caso in GOLDEN["casos"]:
            chat = None
            for i, turno in enumerate(caso["turnos"], 1):
                id_ = f"{caso['id']}.{i}"
                previas = len(llamadas)
                r = post(c, turno["pregunta"], chat, model_preference="auto")
                chat = r["chat_id"]
                artefacto, ruta, _, reply, _ = base[id_]
                if artefacto and ruta in {"determinista", "dossier"}:
                    resueltos += 1
                    assert len(llamadas) == previas, id_
                    # Los marcadores de un informe contienen ids firmados: comparar texto y la evidencia.
                    assert servicio.PRESENTATION_MARKER_PATTERN.sub("", r["reply"]) == servicio.PRESENTATION_MARKER_PATTERN.sub("", reply), id_
                    informe, anterior = (servicio.extract_signed_report_artifact(texto) for texto in (r["reply"], reply))
                    assert informe["resultados"] == anterior["resultados"], id_
                with factory() as db:
                    assert db.get(modelos.CopilotTurnMetrics, r["user_message_id"]).ruta == ruta, id_
    assert resueltos > 0 and llamadas
    print(f"Banco principal: 127 casos, 137 turnos, {resueltos} resultados nativos conservados; "
          f"{len(llamadas)} llamadas únicamente fuera de esa ruta")
    return {"parser_resueltos": resueltos, "llamadas_sin_resultado_nativo": len(llamadas)}


def generar_informe_router(destino, comprobacion=None):
    seguridad = comprobacion if comprobacion is not None else comprobar_fallback()
    Path(destino).write_text(json.dumps({**medir_router_principal(), **seguridad},
                                       ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def test_fallback_no_invoca_modelo_en_rutas_que_resuelve_el_parser(request):
    seguridad = comprobar_fallback()
    if destino := request.config.getoption("--informe-v224-router"):
        generar_informe_router(destino, seguridad)


def test_modos_planner_y_auto_por_contrato(monkeypatch):
    from app import copilot_planner, copilot_router

    monkeypatch.delenv("COPILOT_PLANNER_MODE", raising=False)
    monkeypatch.delenv("COPILOT_SEMANTIC_PLANNER", raising=False)
    assert copilot_planner.modo_planificador() == "fallback"
    monkeypatch.setenv("COPILOT_SEMANTIC_PLANNER", "false")
    assert copilot_planner.modo_planificador() == "off"
    monkeypatch.setenv("COPILOT_SEMANTIC_PLANNER", "true")
    assert copilot_planner.modo_planificador() == "fallback"
    monkeypatch.setenv("COPILOT_PLANNER_MODE", "inválido")
    assert copilot_planner.modo_planificador() == "off"
    monkeypatch.setenv("COPILOT_PLANNER_MODE", "always")
    monkeypatch.setenv("COPILOT_AUTO_PROFILE_MODE", "contract")
    monkeypatch.setenv("COPILOT_DECISIONS_ROUTER", "off")
    with entorno(habilitado=False) as (c, _, _, _, _), patch.object(copilot_planner, "planificar", return_value=(None, None)) as spy:
        assert post(c, "Ventas de noviembre de 2026", model_preference="auto")["ejecucion"]["perfil"] == "luna"
        assert spy.call_count == 1
        assert post(c, "Ventas por familia en noviembre de 2026", model_preference="auto")["ejecucion"]["perfil"] == "terra"
        r = post(c, "Ventas de noviembre de 2026 por familia, cliente y marca", model_preference="auto")
        assert r["ejecucion"]["perfil"] == "sol"
    assert copilot_router.perfil_por_contrato({"medida": "ventas_eur", "comparacion": True}) == "terra"
    assert copilot_router.perfil_por_contrato({"plan_respuesta": "puente"}) == "sol"
    assert copilot_router.perfil_por_contrato({"plan_respuesta": "gerencial"}) == "sol"


def test_decisions_sombra_no_espera_ni_aplica_y_guarda_latencia_y_conexion(monkeypatch):
    from app import copilot_router as router

    listo, salir = Event(), Event()
    def proveedor(cuerpo, _key, **_):
        listo.set()
        assert salir.wait(3)
        return {**resultado_ficticio(perfil="sol"), "_conexion_reutilizada": True}

    monkeypatch.setenv("OPENAI_API_KEY", "solo-fixture")
    monkeypatch.setenv("COPILOT_DECISIONS_ROUTER", "shadow")
    monkeypatch.setenv("COPILOT_AUTO_PROFILE_MODE", "contract")
    monkeypatch.setattr(router, "_pedir", proveedor)
    try:
        with entorno(habilitado=False) as (c, factory, modelos, _, _):
            r = post(c, "Ventas en euros de noviembre de 2026", model_preference="auto")
            assert listo.wait(1) and not salir.is_set()
            assert r["ejecucion"]["perfil"] == "luna"
            with factory() as db:
                estado = json.loads(db.get(modelos.CopilotTurnMetrics, r["user_message_id"]).decision_router)
                assert estado["estado"] == "pendiente" and estado["modo"] == "shadow"
            salir.set()
            plazo = monotonic() + 2
            while monotonic() < plazo:
                with factory() as db:
                    estado = json.loads(db.get(modelos.CopilotTurnMetrics, r["user_message_id"]).decision_router)
                if estado["estado"] == "ok":
                    break
                sleep(.02)
            assert estado["perfil"] == "sol" and estado["perfil_aplicado"] == "luna"
            assert estado["conexion_reutilizada"] is True and estado["ms"] > 0
    finally:
        salir.set()


def test_formato_decisions_una_y_varias():
    from app import copilot_router as router

    respuesta = resultado_ficticio()
    assert len(router.cuerpo_decision("Fixture", {}, formato="una")["questions"]) == 1
    assert len(router.cuerpo_decision("Fixture", {}, formato="varias")["questions"]) == 4
    unica = router.leer_decision({**respuesta, "answers": respuesta["answers"][:1]}, 20, False, formato="una")
    assert unica.estado == "ok" and unica.ruta == "kpi_simple" and unica.perfil is None
