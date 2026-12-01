"""Optional PostgreSQL test for the real row lock and additive startup DDL.

Use only a local disposable database named copilot_v215_qa. The normal suite
does not require a PostgreSQL server or use DATABASE_URL for this test.
"""
from concurrent.futures import ThreadPoolExecutor
import os
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

TEST_URL = os.getenv("COPILOT_TEST_POSTGRES_URL", "")


@unittest.skipUnless(TEST_URL, "requires an isolated local PostgreSQL Copilot test database")
class CopilotPostgresTest(unittest.TestCase):
    def test_startup_schema_and_concurrent_request_replay(self):
        url = make_url(TEST_URL)
        self.assertEqual(url.drivername, "postgresql+psycopg")
        self.assertEqual(url.host, "127.0.0.1")
        self.assertEqual(url.database, "copilot_v215_qa")
        self.assertFalse(url.query)
        with patch.dict(os.environ, {"APP_ENV": "development", "DATABASE_URL": "", "DATABASE_RO_URL": "", "OPENAI_API_KEY": ""}), patch("dotenv.load_dotenv"):
            from app import database, models
            from app import main as backend
            from app.api.deps import get_current_user
            from app.core.rate_limit import limiter
            from app.routers.copilot import router

        schema = "copilot_qa_" + uuid4().hex
        admin = create_engine(url)
        self.addCleanup(admin.dispose)
        with admin.begin() as conn:
            conn.execute(text(f"CREATE SCHEMA {schema}"))
        engine = create_engine(url, connect_args={"options": f"-c search_path={schema}", "prepare_threshold": None})
        self.addCleanup(engine.dispose)
        for table in (models.Empresa, models.Usuario, models.CopilotChat, models.CopilotMessage):
            table.__table__.create(engine)
        with engine.begin() as conn:
            conn.execute(text("GRANT SELECT ON copilot_chats, copilot_messages TO PUBLIC"))
        Session = sessionmaker(bind=engine, autoflush=False)
        with Session.begin() as db:
            db.add(models.Empresa(id=1, nombre="QA local"))
            db.flush()
            db.add(models.Usuario(id=1, empresa_id=1, email="qa@example.invalid", supabase_uid="qa", nombre="QA"))
            db.flush()
            db.add(models.CopilotChat(id=3000, usuario_id=1, titulo="Historial anterior"))
            db.flush()
            db.add(models.CopilotMessage(chat_id=3000, rol="assistant", contenido="Historial intacto"))

        with patch.object(backend, "engine", engine), ThreadPoolExecutor(max_workers=2) as pool:
            startups = [pool.submit(backend.ensure_copilot_schema) for _ in range(2)]
            for startup in startups:
                startup.result(10)
        self.assertTrue(inspect(engine).has_table("copilot_turns"))
        with engine.connect() as conn:
            for table in ("copilot_chats", "copilot_messages", "copilot_turns"):
                rls, grants = conn.execute(text("""
                    SELECT c.relrowsecurity,
                           EXISTS (SELECT 1 FROM aclexplode(c.relacl) AS acl WHERE acl.grantee = 0)
                    FROM pg_class c WHERE c.oid = to_regclass(:nombre)
                """), {"nombre": table}).one()
                self.assertTrue(rls)
                self.assertFalse(grants)

        def get_db():
            with Session() as session:
                yield session

        app = FastAPI()
        app.state.limiter = limiter
        app.include_router(router)
        app.dependency_overrides[database.get_db] = get_db
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1, empresa_id=1, rol="admin")
        entered, release = Event(), Event()

        def analyze(**_):
            entered.set()
            if not release.wait(12):
                raise RuntimeError("No se liberó el primer envío")
            return "Resultado único"

        data = {"request_id": str(uuid4()), "history": [{"role": "user", "content": "Ventas de este mes"}]}
        with (
            TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as pool,
            patch.object(limiter, "enabled", False), patch.object(database, "SessionLocalRO", Session),
            patch("app.routers.copilot.process_copilot_chat", side_effect=analyze) as process,
        ):
            first = pool.submit(client.post, "/copilot/chat", json=data)
            try:
                self.assertTrue(entered.wait(6))
                concurrent = pool.submit(client.post, "/copilot/chat", json=data).result(6)
                self.assertEqual(concurrent.status_code, 409, concurrent.text)
                self.assertIn("se está procesando", concurrent.json()["detail"])
            finally:
                release.set()
            finished = first.result(8)
            self.assertEqual(finished.status_code, 200, finished.text)
            replay = client.post("/copilot/chat", json=data)
            self.assertEqual(replay.json(), finished.json())
            process.assert_called_once()
        with Session() as db:
            self.assertEqual(db.query(models.CopilotChat).count(), 2)
            self.assertEqual(db.query(models.CopilotMessage).count(), 3)
            self.assertEqual(db.query(models.CopilotTurn).count(), 1)
            self.assertEqual(db.query(models.CopilotMessage).filter_by(chat_id=3000).one().contenido, "Historial intacto")
