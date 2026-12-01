"""Recovery exercises the real chat endpoint with local, synthetic data."""
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from openpyxl import load_workbook

with patch.dict(os.environ, {"DATABASE_URL": "", "DATABASE_RO_URL": "", "SUPABASE_PROJECT_URL": "", "SUPABASE_ISSUER": ""}), patch("dotenv.load_dotenv"):
    from app import database, models
    from app.api.deps import get_current_user
    from app.core.rate_limit import limiter
    from app.copilot_service import build_sql_export_marker, encode_report_artifact
    from app.routers.copilot import router, _reserve_copilot_question


class CopilotTurnTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        engine = create_engine(f"sqlite:///{Path(tmp, 'test.db').as_posix()}", connect_args={"check_same_thread": False})
        self.addCleanup(engine.dispose)
        models.Base.metadata.create_all(engine)
        self.factory = sessionmaker(bind=engine)
        with self.factory() as db:
            db.add(models.Empresa(id=1, nombre="Empresa de prueba"))
            db.add_all([
                models.Usuario(id=1, empresa_id=1, email="uno@example.invalid", supabase_uid="uno", nombre="Uno"),
                models.Usuario(id=2, empresa_id=1, email="dos@example.invalid", supabase_uid="dos", nombre="Dos"),
            ])
            db.commit()

        def get_db():
            with self.factory() as db:
                yield db

        self.user = SimpleNamespace(id=1, empresa_id=1, rol="admin")
        app = FastAPI()
        app.state.limiter = limiter
        app.include_router(router)
        app.dependency_overrides[database.get_db] = get_db
        app.dependency_overrides[get_current_user] = lambda: self.user
        self.enterContext(patch.object(database, "SessionLocalRO", self.factory))
        self.enterContext(patch.object(limiter, "enabled", False))
        self.client = self.enterContext(TestClient(app))
        self.question = {"request_id": str(uuid4()), "history": [{"role": "user", "content": "Ventas del mes"}], "model_preference": "sol", "libreria_doc_ids": []}

    def test_historial_administrativo_etiqueta_a_gerencia_y_es_solo_lectura(self):
        recent = datetime.utcnow()
        report = encode_report_artifact({
            "type": "informe_ejecutivo", "vista": {"version": 1, "bloques": []},
            "repetir": {"pregunta_id": 21},
        })
        with self.factory() as db:
            db.get(models.Usuario, 1).rol = "admin"
            db.get(models.Usuario, 2).nombre = "Gerencia"
            db.add(models.Empresa(id=2, nombre="Otra empresa"))
            db.add_all([
                models.Usuario(id=3, empresa_id=2, email="otra@example.invalid", supabase_uid="otra", nombre="Otra"),
                models.Usuario(id=4, empresa_id=1, email="admin2@example.invalid", supabase_uid="admin2", nombre="Otro admin", rol="admin"),
            ])
            for chat_id, owner, when in ((10, 1, recent), (20, 2, recent), (30, 3, recent),
                                         (40, 4, recent), (50, 2, recent - timedelta(days=31))):
                db.add(models.CopilotChat(id=chat_id, usuario_id=owner, titulo=f"Chat {chat_id}", actualizado_en=when))
            db.add_all([
                models.CopilotMessage(id=21, chat_id=20, rol="user", contenido="¿Cuánto vendimos?"),
                models.CopilotMessage(id=22, chat_id=20, rol="assistant", contenido="Tu respuesta.\n\n" + report),
                models.CopilotTurn(usuario_id=2, request_id=str(uuid4()), chat_id=20, pregunta_id=21,
                                   opciones='{"model_preference":"sol","libreria_doc_ids":[13]}'),
            ])
            db.commit()
        chats = self.client.get("/copilot/chats").json()
        self.assertEqual([chat["id"] for chat in chats], [20, 10])
        self.assertEqual(chats[0]["nombre_usuario"], "Gerencia")
        self.assertNotIn("nombre_usuario", chats[1])
        history = self.client.get("/copilot/chats/20").json()
        self.assertEqual([msg["content"] for msg in history], ["¿Cuánto vendimos?", "Tu respuesta."])
        self.assertFalse(history[1]["resultado"]["actualizable"])
        self.assertNotIn("pending_turn", history[0])
        self.assertNotIn("request_id", history[0])
        for chat in (30, 40, 50):
            self.assertEqual(self.client.get(f"/copilot/chats/{chat}").status_code, 404)
        self.assertEqual(self.client.put("/copilot/chats/20", json={"titulo": "No permitido"}).status_code, 404)
        # La API conserva el borrado idempotente; un chat ajeno no se modifica.
        self.assertEqual(self.client.delete("/copilot/chats/20").status_code, 200)
        self.assertEqual(self.client.get("/copilot/chats/20/export").status_code, 404)
        self.assertEqual(self.client.get("/copilot/chat/message/22/export").status_code, 404)
        self.assertEqual(self.client.post("/copilot/chat", json={**self.question, "chat_id": 20}).status_code, 404)
        self.assertEqual(self.client.post("/copilot/chat", json={
            **self.question, "chat_id": 20, "refresh_message_id": 22,
        }).status_code, 404)
        with self.factory() as db:
            self.assertEqual(db.get(models.CopilotChat, 20).titulo, "Chat 20")
            self.assertIsNotNone(db.get(models.CopilotChat, 50))  # No purga el historial ajeno.
            self.assertEqual(db.query(models.CopilotMessage).count(), 2)

        with self.factory.begin() as db:
            db.add(models.UsuarioPermisos(usuario_id=2, secciones=["copilot"]))
        self.user = SimpleNamespace(id=2, empresa_id=1, rol="cliente")
        own_list = self.client.get("/copilot/chats").json()
        self.assertEqual([chat["id"] for chat in own_list], [20])
        self.assertNotIn("nombre_usuario", own_list[0])
        self.assertIn("pending_turn", self.client.get("/copilot/chats/20").json()[0])
        for chat in (10, 30, 40):
            self.assertEqual(self.client.get(f"/copilot/chats/{chat}").status_code, 404)

    def test_reintento_tras_respuesta_guardada_no_duplica_chat_ni_mensajes(self):
        with patch("app.routers.copilot.process_copilot_chat", return_value="Respuesta comprobada") as process:
            first = self.client.post("/copilot/chat", json=self.question)
            retry = self.client.post("/copilot/chat", json={**self.question, "chat_id": first.json()["chat_id"]})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(retry.json(), first.json())
        process.assert_called_once()
        with self.factory() as db:
            self.assertEqual(db.query(models.CopilotChat).count(), 1)
            self.assertEqual(db.query(models.CopilotMessage).count(), 2)

    def test_fallo_conserva_pregunta_y_permite_recuperarla_desde_historial(self):
        with patch("app.routers.copilot.process_copilot_chat", side_effect=[RuntimeError("fallo simulado"), "Recuperada"]):
            failure = self.client.post("/copilot/chat", json=self.question)
            self.assertEqual(failure.status_code, 500)
            chat_id = self.client.get("/copilot/chats").json()[0]["id"]
            history = self.client.get(f"/copilot/chats/{chat_id}").json()
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0]["pending_turn"], {k: self.question[k] for k in ("request_id", "model_preference", "libreria_doc_ids")})
            response = self.client.post("/copilot/chat", json={**self.question, "chat_id": chat_id})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["user_message_id"], history[0]["id"])
        updated = self.client.get(f"/copilot/chats/{chat_id}").json()
        self.assertEqual(len(updated), 2)
        self.assertNotIn("pending_turn", updated[0])
        self.assertEqual(updated[1]["content"], "Recuperada")

    def test_clave_no_se_reutiliza_con_cambios_ni_devuelve_otro_chat(self):
        with patch("app.routers.copilot.process_copilot_chat", side_effect=["Uno", "Dos"]):
            first = self.client.post("/copilot/chat", json=self.question)
            chat_id = first.json()["chat_id"]
            for changed in ({"model_preference": "terra"}, {"history": [{"role": "user", "content": "Otra pregunta"}]}, {"chat_id": chat_id + 1}):
                conflict = self.client.post("/copilot/chat", json={**self.question, **changed})
                self.assertEqual(conflict.status_code, 409, conflict.text)
            self.user.id = 2
            self.assertEqual(self.client.post("/copilot/chat", json={**self.question, "chat_id": chat_id}).status_code, 404)
            second = self.client.post("/copilot/chat", json=self.question)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["reply"], "Dos")
        self.assertNotEqual(second.json()["chat_id"], chat_id)

    def test_dos_envios_solapados_comparten_una_ejecucion(self):
        entered, retry_started, release = Event(), Event(), Event()

        def analyze(**_):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("No se liberó la prueba")
            return "Respuesta única"

        def reserve(*args):
            if entered.is_set():
                retry_started.set()
            return _reserve_copilot_question(*args)

        with (
            patch("app.routers.copilot.process_copilot_chat", side_effect=analyze) as process,
            patch("app.routers.copilot._reserve_copilot_question", side_effect=reserve),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            first = pool.submit(self.client.post, "/copilot/chat", json=self.question)
            try:
                self.assertTrue(entered.wait(3))
                second = pool.submit(self.client.post, "/copilot/chat", json=self.question)
                self.assertTrue(retry_started.wait(3))
            finally:
                release.set()
            first_result, second_result = first.result(6), second.result(6)
        self.assertEqual(first_result.status_code, 200, first_result.text)
        self.assertEqual(second_result.json(), first_result.json())
        process.assert_called_once()

    def test_reintento_de_turno_antiguo_recupera_su_contexto_sin_reemplazar_el_nuevo(self):
        def for_chat(chat_id, question, request_id=None):
            return {**self.question, "chat_id": chat_id, "request_id": request_id or str(uuid4()),
                    "history": [{"role": "user", "content": question}]}

        with patch("app.routers.copilot.process_copilot_chat", side_effect=["Ventas", RuntimeError("Fallo de prueba"), "Margen", "Reintento"]) as analyze:
            first = self.client.post("/copilot/chat", json=for_chat(None, "Dame las ventas de este mes"))
            self.assertEqual(first.status_code, 200, first.text)
            chat_id = first.json()["chat_id"]
            delayed = for_chat(chat_id, "¿Y por familia?")
            self.assertEqual(self.client.post("/copilot/chat", json=delayed).status_code, 500)
            pending = self.client.get(f"/copilot/chats/{chat_id}").json()[-1]["pending_turn"]
            self.assertNotIn("contexto_base", pending)
            latest = self.client.post("/copilot/chat", json=for_chat(chat_id, "Dame el margen bruto de este mes"))
            self.assertEqual(latest.status_code, 200, latest.text)
            self.assertEqual(self.client.post("/copilot/chat", json=delayed).status_code, 200)
        self.assertEqual(analyze.call_args_list[1].kwargs["contexto_intencion"], analyze.call_args_list[3].kwargs["contexto_intencion"])
        self.assertEqual(analyze.call_args_list[3].kwargs["contexto_intencion"]["medida"], "ventas_eur")
        with self.factory() as db:
            contexto = db.get(models.CopilotChat, chat_id).contexto_analitico
            self.assertIn('"medida": "margen_eur"', contexto)

    def test_descargas_conservan_el_resultado_y_actualizar_crea_otro(self):
        with self.factory() as db:
            db.add_all([
                models.Cliente(id=1, empresa_id=1, cliente_pk="C1", nombre="Cliente prueba"),
                models.Producto(id=1, empresa_id=1, sku="S1", nombre="Producto prueba", costo_unitario=1,
                                precio_venta=2, familia="Portátiles", seccion="Informática"),
                models.VentaHistorica(id=1, producto_id=1, cliente_id=1, fecha_venta=date(2026, 5, 10),
                                      cantidad_vendida=2, precio_unitario=20, ingreso_total=40, margen_bruto_eur=8, margen_destino_eur=6),
            ])
            db.commit()
        prompt = "Dame un resumen de ventas desde 01/05/2026 hasta 31/05/2026 con clientes, secciones y top 10 productos"
        initial_payload = {**self.question, "structured": True, "history": [{"role": "user", "content": prompt}]}
        with patch("app.copilot_context.construir_resumen_operativo", return_value=""):
            first = self.client.post("/copilot/chat", json=initial_payload)
        self.assertEqual(first.status_code, 200, first.text)
        first_result = first.json()
        old_view = first_result["resultado"]
        old_id = first_result["message_id"]
        self.assertNotIn("<!-- copilot_report", first_result["reply"])
        self.assertTrue(old_view["actualizable"])
        self.assertEqual(old_view["ultimo_dato"], "2026-05-10")
        self.assertEqual(old_view["indicadores"]["data"]["ventas_eur"], 40)
        self.assertIn({"clave": "variacion_ventas_pct", "etiqueta": "Variación de ventas", "unidad": "porcentaje", "valor": None}, old_view["tarjetas"])
        self.assertIn("FY2026", old_view["periodo_actual"]["etiqueta"])
        self.assertTrue({"cliente", "seccion", "sku"}.issubset({block["clave"] for block in old_view["bloques"]}))

        with self.factory() as db:
            db.get(models.VentaHistorica, 1).ingreso_total = 90
            db.commit()
        with patch("app.copilot_service.execute_sql", side_effect=AssertionError("La descarga no debe consultar ventas")):
            xlsx = self.client.get(f"/copilot/chat/message/{old_id}/export?format=xlsx")
            pdf = self.client.get(f"/copilot/chat/message/{old_id}/export?format=pdf")
            csv = self.client.get(f"/copilot/chat/message/{old_id}/export?format=csv")
        self.assertEqual(xlsx.status_code, 200)
        book = load_workbook(BytesIO(xlsx.content), read_only=True)
        try:
            self.assertIn(40, next(book["Indicadores del resumen"].iter_rows(min_row=2, values_only=True)))
            self.assertIn("Variación de ventas (%)", next(book["Indicadores del resumen"].values))
            self.assertEqual(book["Productos"]["A2"].value, "S1")
        finally:
            book.close()
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        self.assertEqual(csv.status_code, 200)
        self.assertIn("40 €", csv.content.decode("utf-8-sig"))

        refresh = {**self.question, "request_id": str(uuid4()), "structured": True,
                   "chat_id": first_result["chat_id"], "refresh_message_id": old_id,
                   "history": [{"role": "user", "content": "Actualizar"}], "model_preference": "luna"}
        with patch("app.copilot_context.construir_resumen_operativo", return_value=""):
            updated = self.client.post("/copilot/chat", json=refresh)
            replay = self.client.post("/copilot/chat", json=refresh)
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json(), replay.json())
        self.assertEqual(updated.json()["pregunta"], prompt)
        self.assertNotEqual(updated.json()["message_id"], old_id)
        self.assertEqual(updated.json()["resultado"]["indicadores"]["data"]["ventas_eur"], 90)
        history = self.client.get(f"/copilot/chats/{first_result['chat_id']}?structured=true").json()
        self.assertEqual(next(message for message in history if message["id"] == old_id)["resultado"], old_view)
        self.user.id = 2
        self.assertEqual(self.client.post("/copilot/chat", json=refresh).status_code, 404)
        self.assertEqual(self.client.get(f"/copilot/chat/message/{old_id}/export?format=xlsx").status_code, 404)

    def test_historial_y_descargas_anteriores_siguen_funcionando(self):
        with self.factory() as db:
            chat = models.CopilotChat(usuario_id=1, titulo="Anterior")
            db.add(chat)
            db.flush()
            report = models.CopilotMessage(chat_id=chat.id, rol="assistant", contenido="Informe antiguo\n\n" + encode_report_artifact({
                "type": "informe_ejecutivo", "periodo_actual": {}, "periodo_anterior": {},
                "resultados": {"resumen": [{"ventas_periodo_actual": 28}]},
            }))
            sql = models.CopilotMessage(chat_id=chat.id, rol="assistant", contenido="Consulta antigua\n\n" + build_sql_export_marker("SELECT p.sku FROM productos p WHERE p.empresa_id = :empresa_id", trusted_query=True))
            db.add_all([report, sql])
            db.flush()
            chat_id, report_id, sql_id = chat.id, report.id, sql.id
            db.commit()
        history = self.client.get(f"/copilot/chats/{chat_id}?structured=true").json()
        self.assertNotIn("resultado", history[0])
        self.assertIn("<!-- copilot_report", history[0]["content"])
        self.assertIn("<!-- sql_export", history[1]["content"])
        self.assertEqual(self.client.get(f"/copilot/chat/message/{report_id}/export?format=pdf").status_code, 200)
        with patch("app.copilot_service.execute_sql", return_value=([{"sku": "S-actual"}], None)) as query:
            csv = self.client.get(f"/copilot/chat/message/{sql_id}/export?format=csv")
        self.assertEqual(csv.status_code, 200)
        self.assertIn("S-actual", csv.text)
        query.assert_called_once()
