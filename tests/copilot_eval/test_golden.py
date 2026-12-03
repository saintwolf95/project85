"""Mide el endpoint real, también contra una revisión histórica extraída con git archive."""
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import date, timedelta
from pathlib import Path
from statistics import median
from time import perf_counter, sleep
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BASE = Path(__file__).resolve().parent
GOLDEN = json.loads((BASE / "golden.yaml").read_text(encoding="utf-8"))
HOY = date.fromisoformat(GOLDEN["fecha_referencia"])
IMPORTE = re.compile(r"(?<![\w/])(?:(€)\s*)?(-?\d+(?:\.\d{3})*(?:,\d+)?)(?:\s*([€%]))?")
# Tarifa estándar USD por millón: entrada, cacheados, salida, escritura 30 min.
# Fuente: https://developers.openai.com/api/docs/pricing (verificada 03/12/2026).
PRECIOS = {
    "gpt-5.6-luna": (.20, .02, 1.20, .25),
    "gpt-5.6-terra": (2, .20, 12, 2.50),
    "gpt-5.6-sol": (5, .50, 30, 6.25),
    "gpt-6-luna": (.10, .01, .50, .125),
    "gpt-6.2-sol": (2, .10, 10, 2.50),
    "gpt-6.2-astra": (8, .40, 40, 10),
}


def registrar_llamada(resultado):
    respuesta, nombre = resultado
    uso = getattr(respuesta, "usage", None)
    detalle = getattr(uso, "prompt_tokens_details", None)
    return {
        "modelo": getattr(respuesta, "model", None) or nombre,
        "entrada": getattr(uso, "prompt_tokens", 0) or 0,
        "salida": getattr(uso, "completion_tokens", 0) or 0,
        "cacheados": getattr(detalle, "cached_tokens", 0) or 0,
        "escritos": getattr(detalle, "cache_write_tokens", 0) or 0,
        "uso_disponible": uso is not None,
        "continuacion": getattr(respuesta, "siguio_respuesta", False),
    }


def tarifa(llamada):
    modelo = llamada["modelo"]
    precio = next((p for id_, p in PRECIOS.items() if modelo == id_ or modelo.startswith(id_ + "-")), None)
    if not precio or not llamada["uso_disponible"]:
        return None
    entrada, cacheados, salida, escritos = (llamada[k] for k in ("entrada", "cacheados", "salida", "escritos"))
    normal = max(0, entrada - cacheados - escritos)
    return (normal * precio[0] + cacheados * precio[1] + salida * precio[2] + escritos * precio[3]) / 1e6


def cargar_app():
    codigo = Path(os.environ.get("COPILOT_EVAL_SOURCE", BASE.parents[1])).resolve()
    sys.path.insert(0, str(codigo))
    with (patch.dict(os.environ, {"DATABASE_URL": "", "DATABASE_RO_URL": "", "SUPABASE_PROJECT_URL": "",
                                "SUPABASE_ISSUER": "", "APP_ENV": "test",
                                "SUPABASE_JWT_SECRET": "exclusivo_banco_ficticio_no_usar_en_produccion"}),
          patch("dotenv.load_dotenv")):
        from app import database, models, copilot_service, copilot_orchestrator, copilot_context
        from app.routers import copilot
    revision = os.getenv("COPILOT_EVAL_REVISION")
    if not revision:
        try:
            revision = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=codigo, text=True).strip()
        except (OSError, subprocess.CalledProcessError):
            revision = "copia local sin revisión verificada"
    return database, models, copilot_service, copilot_orchestrator, copilot_context, copilot, revision


def preparar_datos(engine, models):
    models.Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory.begin() as s:
        s.add_all([models.Empresa(id=7, nombre="Empresa ficticia"), models.Empresa(id=8, nombre="Fuera de alcance"),
                   models.Usuario(id=1, empresa_id=7, email="eval@example.invalid", supabase_uid="eval", nombre="Eval", rol="admin")])
        s.flush()
        for i in range(1, 13):
            empresa = 7 if i <= 11 else 8
            s.add(models.Cliente(id=i, empresa_id=empresa, cliente_pk=f"C{i}", nombre=f"Cliente ficticio {i}"))
            s.add(models.Producto(id=i, empresa_id=empresa, sku=f"S{i}", nombre=f"Referencia {i}",
                                 familia="Portátiles" if i % 2 else "Switches", marca="Atlas" if i % 2 else "Delta",
                                 seccion="Informática" if i % 2 else "Redes", product_manager="Ana",
                                 costo_unitario=5, precio_venta=10))
        s.flush()
        ventas = []
        dias = (0, 9, 15, 23)
        for anio in (2025, 2026):
            for mes in range(5, 12):
                inicio = date(anio, mes, 1)
                fin = (inicio.replace(month=mes + 1) - timedelta(days=1)).day
                for d in (*dias, fin - 2, fin - 1):
                    for i in range(1, 13):
                        unidades = i + mes + ((i % 3) - 1 if anio == 2026 else 0)
                        precio = 15 + i + (2 if anio == 2026 else 0)
                        total = unidades * precio if i != 12 else 987654
                        ventas.append(models.VentaHistorica(producto_id=i, cliente_id=i, fecha_venta=inicio + timedelta(days=d),
                            cantidad_vendida=unidades, precio_unitario=precio, ingreso_total=total,
                            margen_bruto_eur=total * 0.19, margen_destino_eur=total * 0.12))
        s.add_all(ventas)
    return factory


def contrato(estado):
    p = estado.get("parametros") or {}
    return dict(medida=estado.get("medida"), fechas=[estado.get("fecha_inicio"), estado.get("fecha_fin")],
                comparable=[estado.get("fecha_inicio_comparacion"), estado.get("fecha_fin_comparacion")] if estado.get("comparacion") else None,
                agrupacion=estado.get("agrupacion") if not estado.get("dimensiones") else None,
                dimensiones=sorted(estado.get("dimensiones") or []),
                filtros={k: v for k, v in p.items() if not k.startswith("fecha") and k not in {"empresa_id", "limite"}},
                limite=estado.get("limite") if not estado.get("dimensiones") else None,
                orden=estado.get("orden", "desc"), limites_dimensiones=estado.get("limites_dimensiones", {}),
                ordenes_dimensiones=estado.get("ordenes_dimensiones", {}))


def conciliar(texto, resultados):
    # Contrasta las menciones monetarias y porcentajes del texto visible
    # con la evidencia, aceptando el redondeo de presentación al mismo nivel.
    def numeros(obj):
        if isinstance(obj, dict):
            for v in obj.values():
                yield from numeros(v)
        elif isinstance(obj, (tuple, list)):
            for v in obj:
                yield from numeros(v)
        elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
            yield obj
    valores = list(numeros(resultados))
    menciones = [numero for prefijo, numero, sufijo in IMPORTE.findall(texto) if prefijo or sufijo]
    aciertos = 0
    for numero in menciones:
        decimales = len(numero.partition(",")[2])
        magnitud = float(numero.replace(".", "").replace(",", "."))
        aciertos += any(abs(v - magnitud) <= 0.5 * (10 ** -decimales) + 1e-8 for v in valores)
    return aciertos, len(menciones)


def ejecutar(live=False, pausa=0.0):
    database, models, servicio, interprete, contexto, api, revision = cargar_app()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    factory = preparar_datos(engine, models)
    app = FastAPI()
    app.state.limiter = api.limiter
    app.include_router(api.router, prefix="/api/v1")
    def db_sesion():
        with factory() as sesion:
            yield sesion
    app.dependency_overrides[database.get_db] = db_sesion
    app.dependency_overrides[api.get_current_user] = lambda: SimpleNamespace(id=1, empresa_id=7, rol="admin")
    marcas, evidencias, parseos, usos = defaultdict(float), [], [], []
    ultima_llamada = 0.0

    def medir(nombre, fn, al_terminar=lambda _: None):
        def registrada(*args, **kwargs):
            inicio = perf_counter()
            try:
                r = fn(*args, **kwargs)
                al_terminar(r)
                return r
            finally:
                marcas[nombre] += (perf_counter() - inicio) * 1000
        return registrada

    @event.listens_for(engine, "before_cursor_execute")
    def sql_inicio(conn, cursor, statement, params, ctx, many):
        ctx.inicio_eval = perf_counter()

    @event.listens_for(engine, "after_cursor_execute")
    def sql_fin(conn, cursor, statement, params, ctx, many):
        marcas["SQLite (incluye persistencia)"] += (perf_counter() - ctx.inicio_eval) * 1000

    filas = []
    with ExitStack() as stack:
        if live:
            stack.enter_context(patch.dict(os.environ, {"OPENAI_BASE_URL": "https://api.openai.com/v1"}))
        stack.enter_context(patch.object(api.limiter, "enabled", False))
        stack.enter_context(patch.object(database, "SessionLocalRO", factory))
        stack.enter_context(patch.object(interprete, "_fecha_hoy", return_value=HOY))
        stack.enter_context(patch.object(contexto, "construir_resumen_operativo", medir("Contexto", contexto.construir_resumen_operativo)))
        stack.enter_context(patch.object(interprete, "analizar_intencion", medir("Interpretación", interprete.analizar_intencion, parseos.append)))
        stack.enter_context(patch.object(servicio, "execute_sql", medir("Consultas y evidencia", servicio.execute_sql,
                                                                          lambda r: evidencias.append(r[0]) if not r[1] else None)))
        stack.enter_context(patch.object(servicio, "interpret_results", medir("Presentación/narración", servicio.interpret_results)))
        if hasattr(servicio, "create_copilot_completion"):
            llamar = medir("Modelo remoto", servicio.create_copilot_completion,
                           lambda r: usos.append(registrar_llamada(r)))
            def con_control(*args, **kwargs):
                nonlocal ultima_llamada
                espera = pausa - (perf_counter() - ultima_llamada)
                if live and espera > 0:
                    anterior = perf_counter()
                    sleep(espera)
                    marcas["Pausa de prueba"] += (perf_counter() - anterior) * 1000
                ultima_llamada = perf_counter()
                try:
                    return llamar(*args, **kwargs)
                except Exception as error:
                    status = getattr(error, "status_code", None)
                    codigo = getattr(error, "code", None)
                    usos.append({"fallo": f"{type(error).__name__}/{status or '-'}:{codigo if isinstance(codigo, str) and re.fullmatch(r'[a-z0-9_]{1,60}', codigo) else '-'}"})
                    raise
            stack.enter_context(patch.object(servicio, "create_copilot_completion", con_control))
        if not live:
            stack.enter_context(patch.object(servicio, "get_openai_client", return_value=None))
        cliente = stack.enter_context(TestClient(app))
        for caso in GOLDEN["casos"]:
            chat_id = None
            for i, turno in enumerate(caso["turnos"], 1):
                marcas.clear()
                evidencias.clear()
                parseos.clear()
                usos.clear()
                inicio = perf_counter()
                resp = cliente.post("/api/v1/copilot/chat", json={"chat_id": chat_id, "request_id": str(uuid4()),
                                    "history": [{"role": "user", "content": turno["pregunta"]}]})
                pausa_ms = marcas.pop("Pausa de prueba", 0)
                marcas["Endpoint total"] = (perf_counter() - inicio) * 1000 - pausa_ms
                if "Presentación/narración" in marcas:
                    marcas["Presentación/narración"] -= pausa_ms
                body = resp.json() if resp.status_code == 200 else {}
                chat_id = body.get("chat_id", chat_id)
                bruto = body.get("reply", "")
                texto = re.sub(r"<!--.*?-->", "", bruto, flags=re.S)
                intento, aclaracion = parseos[0] if parseos else (None, None)
                artefacto = servicio.extract_signed_report_artifact(bruto) or {}
                estado = ("error" if resp.status_code != 200 or any(
                          fragmento in texto.casefold() for fragmento in ("no pudo ejecutarse", "error de comunicación")) else
                          "orientacion" if "no he podido identificar" in texto.casefold() else
                          "aclaracion" if aclaracion else
                          "resuelto" if artefacto or evidencias else "sin evidencia")
                esperado = turno["esperado"]
                actual = contrato(interprete.serializar_intento(intento) or {})
                if "conducta" in esperado:
                    fallos = [] if estado == esperado["conducta"] else ["conducta"]
                else:
                    spec = {"comparable": None, "agrupacion": None, "filtros": {}, "dimensiones": [], "limite": None,
                            "orden": "desc", "limites_dimensiones": {}, "ordenes_dimensiones": {}, **esperado}
                    spec["dimensiones"] = sorted(spec["dimensiones"])
                    fallos = [k for k in spec if actual[k] != spec[k]]
                evidencia = artefacto.get("resultados") or evidencias
                validas, menciones = conciliar(texto, evidencia) if evidencia else (0, 0)
                filas.append((caso["id"], i, caso["grupo"], estado, fallos, validas, menciones, dict(marcas), list(usos)))
    engine.dispose()
    return revision, filas


def informe(revision, filas, live):
    estados = Counter(f[3] for f in filas)
    n = len(filas)
    exactas = sum(not f[4] for f in filas)
    cifras = sum(f[5] for f in filas)
    menciones = sum(f[6] for f in filas)
    linea = ["# Línea base de AI Copilot", "", f"- Revisión: `{revision}` · fecha de referencia fija: {HOY}.",
             f"- Modo: {'live con datos ficticios' if live else 'sin red: proveedor simulado como no disponible, respaldo determinista'}.",
             f"- {len(GOLDEN['casos'])} casos; {n} turnos de endpoint real sobre SQLite en memoria.",
             f"- Resueltos con evidencia: **{estados['resuelto']}/{n} ({estados['resuelto']/n:.1%})**. Aclaraciones y orientación no cuentan como resolución.",
             f"- Contrato o conducta exactos: **{exactas}/{n} ({exactas/n:.1%})**.",
             f"- Importes y porcentajes visibles conciliados: **{cifras}/{menciones}**.",
             "- Conciliación por valor y redondeo; no valida atribución a una fila, unidades, causas ni calidad narrativa.",
             "- Las latencias son locales; las etapas pueden solaparse y no deben sumarse. Sin juez LLM.", "",
             "| Grupo | Turnos | Resueltos | Exactos | Cifras conciliadas |",
             "|---|---:|---:|---:|---:|"]
    for grupo in dict.fromkeys(f[2] for f in filas):
        g = [f for f in filas if f[2] == grupo]
        linea.append(f"| {grupo} | {len(g)} | {sum(f[3]=='resuelto' for f in g)} | {sum(not f[4] for f in g)} | {sum(f[5] for f in g)}/{sum(f[6] for f in g)} |")
    linea += ["", "| Etapa | Turnos medidos | p50 ms | p95 ms |", "|---|---:|---:|---:|"]
    for etapa in sorted({k for f in filas for k in f[7]}):
        valores = sorted(f[7][etapa] for f in filas if etapa in f[7])
        linea.append(f"| {etapa} | {len(valores)} | {median(valores):.2f} | {valores[int((len(valores)-1)*.95)]:.2f} |")
    if live:
        llamadas = [llamada for f in filas for llamada in f[8] if "modelo" in llamada]
        fallos_proveedor = Counter(l["fallo"] for f in filas for l in f[8] if "fallo" in l)
        coste = [tarifa(l) for l in llamadas]
        total_entrada = sum(l["entrada"] for l in llamadas)
        total_cache = sum(l["cacheados"] for l in llamadas)
        intentos = [f for f in filas if "Modelo remoto" in f[7]]
        exitosos = sum(any("modelo" in l for l in f[8]) for f in intentos)
        linea += ["", "## Proveedor y coste",
                  f"- Modelos efectivos observados: {dict(Counter(l['modelo'] for l in llamadas))}.",
                  f"- Turnos con llamada remota completada: {exitosos}/{len(intentos)}; {len(filas)-len(intentos)} turnos no invocaron al proveedor.",
                  f"- Fallos de invocación por tipo/estado/código: {dict(fallos_proveedor)}.",
                  f"- Llamadas que reutilizaron una respuesta previa del mismo chat: {sum(l['continuacion'] for l in llamadas)}.",
                  f"- Acierto de caché por llamada: {sum(l['cacheados'] > 0 for l in llamadas)}/{len(llamadas)}; tokens cacheados: {total_cache}/{total_entrada}.",
                  f"- Coste medio estimado por turno del banco: USD {sum(c or 0 for c in coste)/n:.6f}.",
                  f"- Coste estimado de las llamadas con tarifa y uso conocidos: USD {sum(c or 0 for c in coste):.6f}. Sin estimación: {sum(c is None for c in coste)}.",
                  "- Tarifas estándar del 03/12/2026; no es una factura. No imputa posibles tokens de peticiones fallidas sin uso devuelto."]
    linea += ["", "## Diferencias y casos sin resolver", "", "| Caso/turno | Resultado | Campos distintos | Cifras |", "|---|---|---|---|"]
    for caso, i, _, estado, fallos, validas, total, _, _ in filas:
        if estado != "resuelto" or fallos or validas != total:
            linea.append(f"| {caso}/{i} | {estado} | {', '.join(fallos) or '—'} | {validas}/{total} |")
    return "\n".join(linea) + "\n"


def test_golden(request):
    live = request.config.getoption("--live")
    if live and not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("--live exige OPENAI_API_KEY en el entorno; no se lee ningún .env")
    casos = GOLDEN["casos"]
    assert len({c["id"] for c in casos}) == len(casos) >= 120
    pausa = request.config.getoption("--pausa-live")
    revision, filas = ejecutar(live, pausa)
    ruta = request.config.getoption("--informe-copilot")
    if ruta:
        destino = Path(ruta)
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(informe(revision, filas, live), encoding="utf-8")
    assert len(filas) == sum(len(c["turnos"]) for c in casos)
    assert sum(f[3] == "resuelto" for f in filas) > 0, "El runner no ejercitó una ruta analítica"
    assert sum(f[6] for f in filas) > 0, "El runner no comprobó ninguna cifra"
    if not live and not os.getenv("COPILOT_EVAL_SOURCE"):
        assert sum(f[3] == "resuelto" for f in filas) >= 89, "Por debajo de la línea base v2.20"
        assert sum(not f[4] for f in filas) >= 74, "Menor exactitud que en la línea base v2.20"
        aciertos, total = sum(f[5] for f in filas), sum(f[6] for f in filas)
        assert aciertos * 1024 >= total * 973, "Peor conciliación monetaria que en v2.20"
    if live:
        assert any("modelo" in l for f in filas for l in f[8]), "El proveedor no completó ninguna llamada: no se puede comparar la generación"


def test_conciliacion_positiva_y_negativa():
    assert conciliar("MG de 123,46 € y margen de 12,0%.", {"a": 123.456, "b": 12}) == (2, 2)
    assert conciliar("MG de 999,00 €.", {"a": 123.456}) == (0, 1)
