import os
from datetime import datetime, timedelta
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
    from app.copilot_telemetria import limpiar_catalogo_y_metricas, marcar_ruta, medir_modelo, medicion


class CopilotTelemetriaTests(TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        self.addCleanup(self.engine.dispose)
        models.Base.metadata.create_all(self.engine)
        self.factory = sessionmaker(bind=self.engine)
        with self.factory.begin() as s:
            s.add(models.Empresa(id=7, nombre="Eval"))
            s.add_all([models.Usuario(id=i, empresa_id=7, email=f"eval{i}@example.invalid", supabase_uid=f"eval{i}", nombre="Eval", rol="admin")
                       for i in (1, 2)])
        self.actor = 1
        app = FastAPI()
        app.state.limiter = copilot.limiter
        app.include_router(copilot.router)
        def db_prueba():
            with self.factory() as db:
                yield db
        app.dependency_overrides[database.get_db] = db_prueba
        app.dependency_overrides[copilot.get_current_user] = lambda: SimpleNamespace(id=self.actor, empresa_id=7, rol="admin")
        for par in (patch.object(copilot.limiter, "enabled", False),
                    patch.object(database, "SessionLocalRO", self.factory),
                    patch.dict(os.environ, {"COPILOT_CATALOG_KEY": "clave-de-prueba-sin-valor-real-para-este-test"})):
            par.start()
            self.addCleanup(par.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def enviar(self, pregunta, chat=None, solicitud=None):
        return self.client.post("/copilot/chat", json={"chat_id": chat, "request_id": solicitud or str(uuid4()),
                                "history": [{"role": "user", "content": pregunta}], "structured": True})

    def test_consumo_reintento_opinion_medicion_y_propietario(self):
        pedido = str(uuid4())
        def respuesta(**kw):
            marcar_ruta("dossier")
            medir_modelo(SimpleNamespace(model="mock-version", usage=SimpleNamespace(prompt_tokens=23,
                prompt_tokens_details=SimpleNamespace(cached_tokens=4), completion_tokens=7)), "mock", "low")
            return "Resultado ficticio"
        with patch.object(copilot, "process_copilot_chat", side_effect=respuesta) as procesar:
            r = self.enviar("Ventas de este mes", solicitud=pedido)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(self.enviar("Ventas de este mes", solicitud=pedido).json()["message_id"], r.json()["message_id"])
            procesar.assert_called_once()
        base = f"/copilot/chat/message/{r.json()['message_id']}"
        self.assertEqual(self.client.put(f"{base}/opinion", json={"valor": "mal", "motivo": "cifra"}).status_code, 200)
        self.assertEqual(self.client.put(f"{base}/primera-tarjeta", json={"milisegundos": 123}).status_code, 204)
        self.assertEqual(self.client.put(f"{base}/primera-tarjeta", json={"milisegundos": 999}).status_code, 204)
        with self.factory() as s:
            m = s.query(models.CopilotTurnMetrics).one()
            self.assertEqual((m.ruta, m.modelo_efectivo, m.esfuerzo), ("dossier", "mock-version", "low"))
            self.assertEqual((m.tokens_entrada, m.tokens_cacheados, m.tokens_salida, m.primera_tarjeta_ms), (23, 4, 7, 123))
        historial = self.client.get(f"/copilot/chats/{r.json()['chat_id']}?structured=true").json()
        self.assertEqual(historial[-1]["opinion"], {"valor": "mal", "motivo": "cifra"})
        self.actor = 2
        self.assertEqual(self.client.put(f"{base}/opinion", json={"valor": "bien"}).status_code, 404)
        self.assertEqual(self.client.put(f"{base}/primera-tarjeta", json={"milisegundos": 1}).status_code, 404)

    def test_catalogo_cifrado_reformulacion_y_retencion(self):
        def respuesta(**kw):
            marcar_ruta("orientacion", no_reconocida=True)
            return "Orientación ficticia"
        original = "¿Puedo calcular la lluvia?"
        with patch.object(copilot, "process_copilot_chat", side_effect=respuesta):
            primera = self.enviar(original).json()
            segunda = self.enviar("No, quise decir lluvia acumulada", chat=primera["chat_id"])
            self.assertEqual(segunda.status_code, 200, segunda.text)
        with self.factory.begin() as s:
            consultas = s.query(models.CopilotPreguntaNoReconocida).order_by(models.CopilotPreguntaNoReconocida.pregunta_id).all()
            self.assertEqual(len(consultas), 2)
            self.assertNotIn(original, consultas[0].texto_cifrado)
            self.assertEqual(consultas[0].usuario_hash, consultas[1].usuario_hash)
            anterior = s.get(models.CopilotTurnMetrics, primera["user_message_id"])
            self.assertTrue(anterior.reformulo_60s)
            anterior.creado_en = consultas[0].creado_en = datetime.utcnow() - timedelta(days=31)
        limpiar_catalogo_y_metricas(self.factory)
        with self.factory() as s:
            self.assertEqual(s.query(models.CopilotTurnMetrics).count(), 1)
            self.assertEqual(s.query(models.CopilotPreguntaNoReconocida).count(), 1)

    def test_historial_remoto_solo_del_mismo_chat_y_sin_exponer_identificador(self):
        anteriores = []
        def responder(**kw):
            turno = medicion.get()
            anteriores.append(turno.anterior_remoto)
            turno.remoto = {"id": "resp_solo_servidor", "firma": "ficticia", "profundidad": 1}
            return "Narración ficticia"
        with patch.dict(os.environ, {"COPILOT_MODEL_GEN": "6", "COPILOT_PERSIST_REASONING": "true"}), \
             patch.object(copilot, "process_copilot_chat", side_effect=responder):
            primera = self.enviar("Ventas de este mes")
            chat = primera.json()["chat_id"]
            segunda = self.enviar("Lo mismo", chat=chat)
            otra = self.enviar("La misma pregunta en otro chat")
            self.assertEqual((primera.status_code, segunda.status_code, otra.status_code), (200, 200, 200))
            self.assertEqual(anteriores, [None, {"id": "resp_solo_servidor", "firma": "ficticia",
                                               "profundidad": 1, "empresa_id": 7}, None])
            self.assertNotIn("resp_solo_servidor", primera.text + segunda.text)
            self.assertNotIn("resp_solo_servidor", self.client.get(f"/copilot/chats/{chat}?structured=true").text)
