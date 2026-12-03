import asyncio
import json
import os
from datetime import date
from statistics import median
from threading import Event
from time import perf_counter
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

with patch.dict(os.environ, {"DATABASE_URL": "", "DATABASE_RO_URL": "", "SUPABASE_PROJECT_URL": "", "APP_ENV": "test"}), patch("dotenv.load_dotenv"):
    from app import database, models
    from app.routers import copilot
    from app.copilot_telemetria import estimar_narracion_sol


PREGUNTA = "Dame un resumen de ventas desde 01/05/2026 hasta 31/05/2026 con clientes, secciones y top 10 productos"


def parsear(texto):
    return [(lineas[0].removeprefix("event: "), json.loads(lineas[1].removeprefix("data: ")))
            for bloque in texto.split("\n\n") if bloque.startswith("event:")
            for lineas in [bloque.splitlines()]]


class CopilotStreamTests(TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        self.addCleanup(self.engine.dispose)
        models.Base.metadata.create_all(self.engine)
        self.factory = sessionmaker(bind=self.engine)
        with self.factory.begin() as s:
            s.add_all([models.Empresa(id=7, nombre="Empresa ficticia"),
                       models.Usuario(id=1, empresa_id=7, email="a@example.invalid", supabase_uid="u1", nombre="Uno", rol="admin"),
                       models.Usuario(id=2, empresa_id=7, email="b@example.invalid", supabase_uid="u2", nombre="Dos", rol="admin"),
                       models.Cliente(id=1, empresa_id=7, cliente_pk="C1", nombre="Cliente prueba"),
                       models.Producto(id=1, empresa_id=7, sku="S1", nombre="Producto prueba", costo_unitario=1,
                                       precio_venta=20, familia="Familia", seccion="Sección prueba"),
                       models.VentaHistorica(producto_id=1, cliente_id=1, fecha_venta=date(2026, 5, 10), cantidad_vendida=2,
                                              precio_unitario=20, ingreso_total=40, margen_bruto_eur=8, margen_destino_eur=6)])
        self.actor = 1
        self.app = FastAPI()
        self.app.state.limiter = copilot.limiter
        self.app.include_router(copilot.router)
        def db_prueba():
            with self.factory() as db:
                yield db
        self.app.dependency_overrides[database.get_db] = db_prueba
        self.app.dependency_overrides[copilot.get_current_user] = lambda: SimpleNamespace(id=self.actor, empresa_id=7, rol="admin")
        for cambio in (patch.object(copilot.limiter, "enabled", False),
                       patch.object(database, "SessionLocalRO", self.factory),
                       patch("app.copilot_service.get_openai_client", return_value=None),
                       patch("app.copilot_context.construir_resumen_operativo", return_value="")):
            cambio.start()
            self.addCleanup(cambio.stop)
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    @staticmethod
    def solicitud(**opciones):
        return {"request_id": str(uuid4()), "structured": True,
                "history": [{"role": "user", "content": PREGUNTA}], **opciones}

    def test_sse_eventos_firmados_y_replay_solo_done(self):
        payload = self.solicitud()
        r = self.client.post("/copilot/chat/stream", json=payload)
        self.assertIn("text/event-stream", r.headers["content-type"])
        eventos = parsear(r.text)
        nombres = [nombre for nombre, _ in eventos]
        self.assertEqual(nombres[0], "interpretation", r.text[:2000])
        self.assertEqual(nombres[-1], "done", r.text[-2000:])
        self.assertIn("cards", nombres)
        self.assertIn("table", nombres)
        self.assertLess(nombres.index("cards"), nombres.index("table"))
        iniciados = {datos["id"] for tipo, datos in eventos if tipo == "block_started"}
        terminados = {datos["id"] for tipo, datos in eventos if tipo in ("block_done", "block_failed")}
        self.assertEqual(iniciados, terminados)
        for evento, datos in eventos:
            if evento in ("cards", "table", "chart"):
                self.assertRegex(datos["firma"], r"^[0-9a-f]{64}$")
        definitivo = eventos[-1][1]
        self.assertEqual(self.client.post("/copilot/chat", json=payload).json(), definitivo)
        self.assertEqual(parsear(self.client.post("/copilot/chat/stream", json=payload).text), [("done", definitivo)])
        self.assertEqual(self.client.get(f"/copilot/chat/turns/{payload['request_id']}").json(), definitivo)
        with self.factory() as s:
            self.assertEqual(s.query(models.CopilotMessage).count(), 2)
        self.actor = 2
        self.assertEqual(self.client.get(f"/copilot/chat/turns/{payload['request_id']}").status_code, 404)

    def test_refresh_e_idempotencia(self):
        original = self.client.post("/copilot/chat", json=self.solicitud()).json()
        peticion = self.solicitud(chat_id=original["chat_id"], refresh_message_id=original["message_id"])
        eventos = parsear(self.client.post("/copilot/chat/stream", json=peticion).text)
        tipo, actualizado = eventos[-1]
        self.assertEqual(tipo, "done")
        self.assertNotEqual(actualizado["message_id"], original["message_id"])
        self.assertEqual(self.client.post("/copilot/chat", json=peticion).json(), actualizado)

    def test_narracion_no_validada_se_reemplaza_antes_de_done(self):
        from app.copilot_service import interpret_results
        from app.analitica_ventas import renderizar_respuesta_analitica
        dossier = {"resultados": {"resumen": [{"ventas_periodo_actual": 40}]}}
        borrador = "Narración ficticia sin respaldo: 999.999 €."
        def proveedor(_cliente, _mensajes, _perfil, **opciones):
            opciones["on_delta"](borrador)
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=borrador))]), "ficticio"
        def procesar(**kwargs):
            return interpret_results(kwargs["history"], "Dossier ficticio", dossier)
        with patch.object(copilot, "process_copilot_chat", side_effect=procesar), \
             patch.dict(os.environ, {"COPILOT_MODEL_GEN": "5"}), \
             patch("app.copilot_service.get_openai_client", return_value=object()), \
             patch("app.copilot_service.create_copilot_completion", side_effect=proveedor):
            payload = self.solicitud()
            eventos = parsear(self.client.post("/copilot/chat/stream", json=payload).text)
        fases = [(n, d.get("estado")) for n, d in eventos]
        self.assertIn(("narrative_delta", None), fases)
        self.assertIn(("evidence_check", "iniciado"), fases)
        self.assertIn(("evidence_check", "sustituido"), fases)
        self.assertLess(fases.index(("narrative_delta", None)), fases.index(("evidence_check", "iniciado")))
        definitivo = eventos[-1][1]
        self.assertTrue(definitivo["reply"].startswith(renderizar_respuesta_analitica(dossier)))
        self.assertNotIn(borrador, definitivo["reply"])
        self.assertEqual(self.client.post("/copilot/chat", json=payload).json(), definitivo)

    def _asgi(self, payload, al_enviar, timeout=5):
        async def abrir():
            recv = asyncio.Queue()
            recv.put_nowait({"type": "http.request", "body": json.dumps(payload).encode(), "more_body": False})
            estructura = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
                        "http_version": "1.1", "method": "POST", "scheme": "http",
                        "path": "/copilot/chat/stream", "raw_path": b"/copilot/chat/stream", "query_string": b"",
                        "headers": [(b"content-type", b"application/json")], "client": ("prueba", 10000),
                        "server": ("prueba", 80), "root_path": ""}
            async def enviar(mensaje):
                if mensaje["type"] == "http.response.body":
                    al_enviar(mensaje.get("body", b"").decode(), recv)
            await asyncio.wait_for(self.app(estructura, recv.get, enviar), timeout=timeout)
        asyncio.run(abrir())

    def test_desconexion_real_asgi_seguida_de_recuperacion(self):
        payload = self.solicitud()
        terminado, desconectado = Event(), Event()
        procesar = copilot._procesar_chat
        def con_aviso(*args):
            try:
                return procesar(*args)
            finally:
                terminado.set()
        def cortar(texto, recibir):
            if "event: cards\n" in texto and not desconectado.is_set():
                desconectado.set()
                recibir.put_nowait({"type": "http.disconnect"})
        with patch.object(copilot, "_procesar_chat", side_effect=con_aviso):
            self._asgi(payload, cortar)
            self.assertTrue(desconectado.is_set())
            self.assertTrue(terminado.wait(4))
        json_recuperado = self.client.post("/copilot/chat", json=payload)
        self.assertEqual(json_recuperado.status_code, 200)
        self.assertEqual(self.client.get(f"/copilot/chat/turns/{payload['request_id']}").json(), json_recuperado.json())
        with self.factory() as s:
            self.assertEqual(s.query(models.CopilotMessage).count(), 2)

    def test_latencia_hasta_primera_tarjeta_en_asgi(self):
        muestras = []
        for _ in range(10):
            inicio = perf_counter()
            def medir(texto, _recibir):
                if "event: cards\n" in texto and len(muestras) == numero_muestra:
                    muestras.append(perf_counter() - inicio)
            numero_muestra = len(muestras)
            self._asgi(self.solicitud(), medir)
        self.assertEqual(len(muestras), 10)
        p50 = median(muestras)
        print(f"Primera tarjeta emitida por ASGI: p50={p50 * 1000:.1f} ms (10 turnos, no mide navegador)")
        self.assertLess(p50, 2.5)

    def test_coste_fast_usa_nivel_efectivo_y_tokens(self):
        uso = SimpleNamespace(prompt_tokens=1024, completion_tokens=100,
                              prompt_tokens_details=SimpleNamespace(cached_tokens=200, cache_write_tokens=100))
        tarifas = [estimar_narracion_sol(SimpleNamespace(model="gpt-6.2-sol", service_tier=nivel, usage=uso), "gpt-6.2-sol")[1]
                   for nivel in ("default", "fast")]
        self.assertAlmostEqual(tarifas[1], 2 * tarifas[0])
