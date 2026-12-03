"""Experimento optativo: fixtures públicas sintéticas y límite fijo de 320 turnos."""
import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from pathlib import Path
from statistics import median, quantiles
import subprocess
import sys
from unittest.mock import patch

from dotenv import dotenv_values
from openai import OpenAI, OpenAIError

from test_planner import CASOS, medir_banco

LIMITE = 320
VARIANTES = {
    "a": ("gpt-6-luna", "none"),
    "b": ("gpt-6-luna", "low"),
    "c": ("gpt-5.6-luna", "none"),
}
HOST = "https://api.openai.com/v1"
REPO = Path(__file__).resolve().parents[2]


def estadistica(valores):
    observados = [v for v in valores if v is not None]
    return {"n": len(observados), "p50": median(observados),
            "p95": quantiles(observados, n=100, method="inclusive")[94] if len(observados) > 1 else observados[0]} if observados else {
                "n": 0, "p50": None, "p95": None}


def resumir(filas):
    intentos = [tramo for f in filas for tramo in f["tramos"]]
    return {
        "turnos": len(filas), "exactos": sum(f["estado"] == "exacto" for f in filas),
        "aclaraciones": sum(f["estado"] == "aclaración/no implementado" for f in filas),
        "discrepantes": sum(f["estado"] == "contrato discrepante ejecutado" for f in filas),
        "incidencias": sum(f["estado"] is None or any(t["estado"] == "error_proveedor" for t in f["tramos"]) for f in filas),
        "latencia": estadistica([f["latencia"] for f in filas]), "peticiones": len(intentos),
        "reintentos": sum(t["intento"] == 2 for t in intentos),
        "reintento_ms": estadistica([(t["proveedor_ms"] or 0) + (t["validacion_ms"] or 0)
                                      for t in intentos if t["intento"] == 2]),
        **{campo: estadistica([t[campo] for t in intentos]) for campo in (
            "primer_delta_ms", "generacion_ms", "proveedor_ms", "validacion_ms")},
        "tokens": {k: {"total_observado": sum(t[k] for t in intentos if t[k] is not None),
                       "peticiones_con_uso": sum(t[k] is not None for t in intentos)}
                   for k in ("entrada", "salida", "total", "cacheados")},
    }


def elegible(rondas, banco_principal):
    return bool(banco_principal and len(rondas) == 2 and
                all(r["turnos"] == 40 and r["discrepantes"] == 0 and not r["incidencias"] and
                    r["latencia"]["n"] == 40 and r["latencia"]["p95"] <= 3500 for r in rondas) and
                sum(r["exactos"] for r in rondas) >= 74)


def ejecutar_variante(nombre, modelo, esfuerzo, reducido, cupo):
    from app import copilot_planner

    filas = []
    admitidos = 0
    detenido = None
    prueba_decisions = None
    decisiones = []

    def admitir(id_, pregunta):
        nonlocal admitidos
        if admitidos >= cupo:
            raise RuntimeError("Presupuesto agotado: no se admite otro turno")
        admitidos += 1
        if prueba_decisions and admitidos <= 6:
            # Mismo turno sintético, dos peticiones paralelas de Decisions que
            # ni intervienen en el plan ni entran en su latencia medida.
            from app import copilot_router
            decisiones.append((id_, [
                (formato, prueba_decisions.submit(copilot_router.decidir, pregunta, {}, plazo=8, formato=formato))
                for formato in (("una", "varias") if admitidos % 2 else ("varias", "una"))
            ]))
        if admitidos % 10 == 0:
            print(f"{nombre}: {admitidos}/{cupo} turnos admitidos", flush=True, file=sys.stderr)

    def completar(fila):
        filas.append({k: fila[k] for k in ("id", "estado", "latencia", "diff", "tramos")})
        if any(t.get("status_http") in {401, 403, 404, 429} for t in fila["tramos"]):
            raise RuntimeError("El proveedor rechazó acceso, modelo o cuota; se detiene esta variante")

    variante = copilot_planner.VariantePlanificador(modelo, esfuerzo, reducido)
    with OpenAI(api_key=os.environ["OPENAI_API_KEY"], base_url=HOST, max_retries=0) as cliente:
        # Solo el planificador usa el proveedor; no hay narración ni datos externos.
        with patch.object(copilot_planner, "get_openai_client", return_value=cliente), patch.object(
            copilot_planner, "variante_experimental", ContextVar("experimento_v224", default=variante),
        ):
            try:
                # La variante D se reserva también para el A/B de Decisions.
                if nombre == "d":
                    prueba_decisions = ThreadPoolExecutor(max_workers=2)
                for _ in range(2):
                    medir_banco(True, True, admitir, completar)
            except RuntimeError as error:
                detenido = str(error) if str(error).startswith(("Presupuesto agotado", "El proveedor rechazó")) else type(error).__name__
            finally:
                if prueba_decisions:
                    prueba_decisions.shutdown()
    decisiones = [{"id": id_, **{f: dict(vars(consulta.result())) for f, consulta in experimentos}}
                 for id_, experimentos in decisiones]
    return {"variante": nombre, "modelo": modelo, "esfuerzo": esfuerzo, "reducido": reducido,
            "admitidos": admitidos, "detenido": detenido, "filas": filas,
            "rondas": [resumir(filas[i:i + 40]) for i in range(0, len(filas), 40)], "decisions": decisiones}


def principal():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--salida", type=Path)
    parser.add_argument("--credencial-local", type=Path, help="Lee solo OPENAI_API_KEY, nunca carga el resto del entorno")
    parser.add_argument("--worker", nargs=3, metavar=("VARIANTE", "MODELO", "ESFUERZO"))
    args = parser.parse_args()
    sys.path.insert(0, str(REPO))
    os.environ.update(PYTHON_DOTENV_DISABLED="1", DATABASE_URL="", DATABASE_RO_URL="",
                      COPILOT_PLANNER_MODE="fallback", COPILOT_AUTO_PROFILE_MODE="terra",
                      COPILOT_DECISIONS_ROUTER="off", COPILOT_SUGGESTION_LUNA="false",
                      COPILOT_EVAL_SOURCE=str(REPO), COPILOT_EVAL_REVISION="v2.24")
    assert len(CASOS) == 40 and all(len(c["turnos"]) == 1 for c in CASOS)
    credencial = os.getenv("OPENAI_API_KEY")
    if not credencial and args.credencial_local:
        credencial = dotenv_values(args.credencial_local, interpolate=False).get("OPENAI_API_KEY")
    if not credencial:
        parser.error("No hay credencial de OpenAI para el experimento")
    os.environ["OPENAI_API_KEY"] = credencial
    if args.worker:
        nombre, modelo, esfuerzo = args.worker
        if nombre not in {*VARIANTES, "d"} or (modelo, esfuerzo) not in VARIANTES.values():
            parser.error("Variante no admitida")
        print(json.dumps(ejecutar_variante(nombre, modelo, esfuerzo, nombre == "d", LIMITE // 4),
                         ensure_ascii=True))
        return
    if not args.salida:
        parser.error("Indica --salida para conservar el informe sin texto de negocio")

    def ejecutar(nombre, modelo, esfuerzo):
        proceso = subprocess.run(
            [sys.executable, "-B", __file__, "--worker", nombre, modelo, esfuerzo],
            stdout=subprocess.PIPE, text=True, check=True,
        )
        return json.loads(proceso.stdout.splitlines()[-1])

    try:
        with OpenAI(api_key=credencial, base_url=HOST, max_retries=0, timeout=10) as api:
            for modelo in dict.fromkeys(m for m, _ in VARIANTES.values()):
                api.models.retrieve(modelo)
    except OpenAIError as error:
        bloqueado = {"admitidos": 0, "motivo": type(error).__name__, "status_http": getattr(error, "status_code", None)}
        args.salida.write_text(json.dumps(bloqueado, indent=2) + "\n", encoding="utf-8")
        print(f"Preflight no disponible: {bloqueado['motivo']} (HTTP {bloqueado['status_http']}); 0 turnos.")
        return

    # Como máximo tres variantes en paralelo; secuencial dentro de cada ronda.
    with ThreadPoolExecutor(max_workers=3) as pool:
        tareas = [pool.submit(ejecutar, n, *v) for n, v in VARIANTES.items()]
        resultados = [t.result() for t in tareas]
    admitidos = sum(v["admitidos"] for v in resultados)
    args.salida.write_text(json.dumps({"admitidos": admitidos, "variantes": resultados}, indent=2) + "\n", encoding="utf-8")
    completos = [v for v in resultados if v["admitidos"] == 80 and not v["detenido"] and
                 len(v["rondas"]) == 2 and all(r["latencia"]["n"] == 40 and not r["incidencias"] for r in v["rondas"])]
    if completos and admitidos + 80 <= LIMITE:
        mejor = max(completos, key=lambda v: (
            -sum(r["discrepantes"] for r in v["rondas"]), sum(r["exactos"] for r in v["rondas"]),
            -max(r["latencia"]["p95"] for r in v["rondas"]),
        ))
        resultados.append(ejecutar("d", mejor["modelo"], mejor["esfuerzo"]))
        admitidos = sum(v["admitidos"] for v in resultados)
    assert admitidos <= LIMITE
    args.salida.write_text(json.dumps({"admitidos": admitidos, "variantes": resultados}, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    principal()
