"""Muestra live opcional: solo narración sobre ventas ficticias. Consume cuota."""
import argparse
import os
from collections import Counter
from datetime import date
from math import ceil
from pathlib import Path
from statistics import median, mean
from time import perf_counter, sleep
from unittest.mock import patch

from app.llm_gateway import get_openai_client
from tests.test_copilot_stream import CopilotStreamTests, models, parsear


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--muestras", type=int, default=8, help="Turnos por modalidad")
    parser.add_argument("--informe", type=Path, required=True)
    args = parser.parse_args()
    if not os.getenv("OPENAI_API_KEY"):
        parser.error("Se requiere OPENAI_API_KEY en el entorno")
    if not 1 <= args.muestras <= 20:
        parser.error("Usar de 1 a 20 muestras por modalidad")
    eventos_por_tier = {"default": [], "fast": []}
    prueba = CopilotStreamTests()
    prueba.setUp()
    try:
        with patch.dict(os.environ, {"COPILOT_MODEL_GEN": "6", "COPILOT_PERSIST_REASONING": "false",
                                      "OPENAI_BASE_URL": "https://api.openai.com/v1", "COPILOT_TERRA_MODEL": "gpt-6.2-sol",
                                      "COPILOT_TERRA_EFFORT": "medium", "OPENAI_TIMEOUT_SECONDS": "20"}), \
             patch("app.copilot_orchestrator._fecha_hoy", return_value=date(2026, 5, 10)), \
             patch("app.copilot_service.get_openai_client", side_effect=get_openai_client):
            for ronda in range(args.muestras):
                modalidades = ("default", "fast") if ronda % 2 == 0 else ("fast", "default")
                for modalidad in modalidades:
                    tiempos, definitivos = {}, []
                    inicio = perf_counter()
                    def observar(marco, _):
                        for evento, datos in parsear(marco):
                            tiempos.setdefault(evento, (perf_counter() - inicio) * 1000)
                            if evento == "done":
                                definitivos.append(datos)
                    with patch.dict(os.environ, {"COPILOT_NARRATIVE_TIER": modalidad}):
                        prueba._asgi(prueba.solicitud(history=[{"role": "user", "content": "Ventas de este mes"}]), observar, timeout=75)
                    with prueba.factory() as db:
                        metricas = db.get(models.CopilotTurnMetrics, definitivos[0]["user_message_id"]) if definitivos else None
                        eventos_por_tier[modalidad].append((tiempos, metricas.servicio_narracion if metricas else None,
                                                           metricas.coste_narracion_usd if metricas else None))
                    sleep(1)
    finally:
        prueba.doCleanups()

    def latencias(filas, evento):
        serie = sorted(tiempos[evento] for tiempos, _, _ in filas if evento in tiempos)
        return "n/d" if not serie else f"{median(serie):.0f} / {serie[ceil(len(serie)*.95)-1]:.0f} ms (n={len(serie)})"

    doc = ["# Prueba live de Fast en narración · GPT‑6.2 Sol", "",
           "Consulta determinista sobre ventas ficticias. Requests alternos por modalidad; primera tarjeta anterior al modelo.",
           "Latencias de eventos backend (excluyen navegador y proxy). La muestra es exploratoria: no es un SLA.",
           "", "| Solicitud | Modalidad efectiva | Primera tarjeta p50/p95 | Primer texto p50/p95 | Fin p50/p95 | Coste medio USD |",
           "|---|---|---:|---:|---:|---:|"]
    for modalidad, filas in eventos_por_tier.items():
        costes = [c for _, _, c in filas if c is not None]
        efectivo = ", ".join(f"{nombre or 'no informado'}: {n}" for nombre, n in Counter(m for _, m, _ in filas).items())
        coste = f"{mean(costes):.6f} (n={len(costes)})" if costes else "n/d"
        doc.append(f"| {modalidad} | {efectivo} | {latencias(filas, 'cards')} | {latencias(filas, 'narrative_delta')} | {latencias(filas, 'done')} | {coste} |")
    doc += ["", "Costes estimados con las tarifas estándar/Fast publicadas para el nivel efectivo. No incluye llamadas sin uso conocido."]
    args.informe.write_text("\n".join(doc) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
