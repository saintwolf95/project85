"""Comando de ejecución individual; nunca se llama desde el arranque web."""
import argparse
from datetime import datetime, timedelta

from . import models
from .arranque_esquema import comprobar_esquema
from .copilot_telemetria import limpiar_catalogo_y_metricas
from .database import SessionLocal, engine


def _retencion() -> None:
    limpiar_catalogo_y_metricas(SessionLocal)
    limite = datetime.utcnow() - timedelta(days=30)
    # La retención explícita abarca también el historial de cuentas trasladadas.
    # Cada lote se confirma por separado; no se inspecciona el contenido.
    while True:
        with SessionLocal.begin() as db:
            filas = db.query(models.CopilotChat).filter(models.CopilotChat.actualizado_en < limite).order_by(
                models.CopilotChat.id,
            ).with_for_update(skip_locked=True).limit(100).all()
            for fila in filas:
                db.delete(fila)
            if len(filas) < 100:
                break


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tarea", choices=("retencion", "ventas", "agentes"))
    args = parser.parse_args()
    estado = comprobar_esquema(engine)
    requisito = {"retencion": "copilot", "ventas": "margen", "agentes": "agentes"}[args.tarea]
    if not estado[requisito]:
        parser.exit(1, "Tarea no ejecutada: esquema o permisos no verificados.\n")
    if args.tarea == "retencion":
        _retencion()
    elif args.tarea == "ventas":
        from .shared_sales_materialized import procesar_pendientes
        procesar_pendientes(SessionLocal)
    else:
        from .daily_agents import run_daily_reports_once
        run_daily_reports_once()


if __name__ == "__main__":
    main()
