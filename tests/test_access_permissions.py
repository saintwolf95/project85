import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from jose import jwt
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

with patch.dict(os.environ, {"DATABASE_URL": "", "DATABASE_RO_URL": "", "SUPABASE_PROJECT_URL": "", "SUPABASE_ISSUER": ""}), patch("dotenv.load_dotenv"):
    from app import models
    from app.api.deps import get_current_user
    from app.api import deps
    from app.core.rate_limit import limiter
    from app.database import get_db
    from app.routers import access, agents, analytics, copilot, data_import, libreria, margin, settings


class AccessPermissionsTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.addCleanup(self.engine.dispose)
        models.Base.metadata.create_all(self.engine)
        with Session(self.engine) as db:
            db.add_all([models.Empresa(id=1, nombre="Empresa de prueba"), models.Empresa(id=2, nombre="Otra empresa")])
            db.add_all([
                models.Usuario(id=1, empresa_id=1, nombre="Administrador", email="admin@example.invalid", supabase_uid="admin", rol="admin"),
                models.Usuario(id=2, empresa_id=1, nombre="Sin permisos", email="usuario@example.invalid", supabase_uid="usuario", rol="cliente"),
                models.Usuario(id=3, empresa_id=2, nombre="Otro usuario", email="otro@example.invalid", supabase_uid="otro", rol="cliente"),
            ])
            db.commit()
        self.actor_id = 1
        app = FastAPI()
        app.state.limiter = limiter
        for module in (access, agents, analytics, copilot, data_import, margin, settings):
            app.include_router(module.router)
        app.include_router(copilot.context_router)
        app.include_router(libreria.router, prefix="/libreria")

        def current_user(db=Depends(get_db)):
            return db.get(models.Usuario, self.actor_id)

        def test_db():
            with Session(self.engine) as db:
                yield db

        app.dependency_overrides[get_db] = test_db
        app.dependency_overrides[get_current_user] = current_user
        self.app = app
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_admin_only_and_empresa_scope(self):
        perfil = self.client.get("/access/me").json()
        self.assertEqual((perfil["empresa"], perfil["empresa_id"]), ("Empresa de prueba", 1))
        self.assertTrue(perfil["es_admin"])
        self.assertEqual({user["id"] for user in self.client.get("/access/users").json()["usuarios"]}, {1, 2})
        self.assertEqual(self.client.put("/access/users/3", json={"secciones": ["sales"]}).status_code, 404)
        self.assertEqual(self.client.put("/access/users/1", json={"secciones": []}).status_code, 409)
        self.assertEqual(self.client.put("/access/users/2", json={"secciones": ["admin"]}).status_code, 422)
        self.actor_id = 2
        self.assertEqual(self.client.get("/access/users").status_code, 403)
        self.assertEqual(self.client.post("/access/users", json={}).status_code, 403)
        self.assertEqual(self.client.put("/access/users/2", json={"secciones": ["integrations"]}).status_code, 403)
        self.actor_id = 3
        self.assertEqual(self.client.get("/access/me").json()["empresa_id"], 2)

    def test_bind_verified_uid_with_default_sections_and_audit(self):
        body = {"uid": str(uuid4()), "email": "cliente@example.invalid", "nombre": "Cliente"}
        with patch.object(access, "_correo_supabase", return_value="alguien@example.invalid"):
            self.assertEqual(self.client.post("/access/users", json=body).status_code, 422)
        with patch.object(access, "_correo_supabase", return_value=body["email"]):
            reply = self.client.post("/access/users", json=body)
            self.assertEqual(reply.status_code, 201, reply.text)
            self.assertEqual(self.client.post("/access/users", json=body).status_code, 409)
        user = reply.json()
        self.assertFalse(user["es_admin"])
        self.assertIn("inventory", user["secciones"])
        for key in ("integrations", "forecast", "import-guide"):
            self.assertNotIn(key, user["secciones"])
        with Session(self.engine) as db:
            event = db.query(models.UsuarioPermisosEvento).one()
            self.assertEqual((event.empresa_id, event.actor_id, event.usuario_id), (1, 1, user["id"]))
            self.assertEqual(event.anterior, [])
            self.assertEqual(event.nuevo, user["secciones"])

    def test_import_routes_blocked_and_revocation_applied_per_request(self):
        path = "/data-import/template/sales"
        self.assertEqual(self.client.get(path).status_code, 200)
        self.actor_id = 2
        self.assertEqual(self.client.get("/access/me").json()["secciones"], [])
        for method, endpoint in (("get", path), ("get", "/data-import/status"), ("post", "/data-import/load"),
                                 ("post", "/data-import/validate"), ("post", "/data-import/refresh-metrics")):
            self.assertEqual(self.client.request(method, endpoint).status_code, 403, endpoint)
        self.actor_id = 1
        self.assertEqual(self.client.put("/access/users/2", json={"secciones": ["integrations", "inventory"]}).status_code, 200)
        self.actor_id = 2
        self.assertEqual(self.client.get(path).status_code, 200)
        with patch.object(analytics.services, "calculate_inventory_metrics", return_value=[]):
            self.assertEqual(self.client.get("/analytics/inventory-abc").status_code, 200)
        self.actor_id = 1
        self.assertEqual(self.client.put("/access/users/2", json={"secciones": ["inventory"]}).status_code, 200)
        self.actor_id = 2
        self.assertEqual(self.client.get(path).status_code, 403)
        with patch.object(analytics.services, "calculate_inventory_metrics", return_value=[]):
            self.assertEqual(self.client.get("/analytics/inventory-abc").status_code, 200)

    def test_block_modules_and_cross_module_library_usage(self):
        self.actor_id = 2
        for path in ("/copilot/chats", "/copilot/chats/42/export", "/agents/decisions",
                     "/agent-settings", "/libreria/documents", "/margin/overview"):
            self.assertEqual(self.client.get(path).status_code, 403, path)
        self.actor_id = 1
        self.assertEqual(self.client.put("/access/users/2", json={"secciones": ["copilot"]}).status_code, 200)
        self.actor_id = 2
        reply = self.client.post("/copilot/chat", json={"history": [{"role": "user", "content": "Ventas"}], "libreria_doc_ids": [1]})
        self.assertEqual(reply.status_code, 403, reply.text)
        self.assertEqual(self.client.get("/copilot/chats").status_code, 200)

    def test_control_ia_allows_updating_company_rule_but_not_deleting_it(self):
        self.assertEqual(self.client.put("/access/users/2", json={"secciones": ["ai-control"]}).status_code, 200)
        self.actor_id = 2
        rule = {"clave": "lead_time_dias", "ambito_tipo": "familia", "ambito_id": "Portátiles",
                "vigente_desde": "2026-05-01", "valor_num": 10}
        reply = self.client.post("/agents/business-rules", json=rule)
        self.assertEqual(reply.status_code, 200, reply.text)
        url = f"/agents/business-rules/{reply.json()['id']}"
        self.assertEqual(self.client.patch(url, json={**rule, "valor_num": 12}).json()["valor_num"], 12)
        self.assertEqual(self.client.delete(url).status_code, 403)

    def test_role_comes_from_database_not_jwt_metadata(self):
        self.app.dependency_overrides.pop(get_current_user)
        secret = "local-test-key-with-at-least-thirty-two-characters"
        issuer = "https://qa.example.invalid/auth/v1"
        token = jwt.encode({"iss": issuer, "sub": "usuario", "aud": "authenticated",
                            "user_metadata": {"rol": "admin"}}, secret, algorithm="HS256")
        with patch.object(deps, "SUPABASE_JWT_SECRET", secret), patch.object(deps, "SUPABASE_ISSUER", issuer):
            headers = {"Authorization": f"Bearer {token}"}
            profile = self.client.get("/access/me", headers=headers)
            self.assertEqual(profile.status_code, 200, profile.text)
            self.assertFalse(profile.json()["es_admin"])
            self.assertEqual(self.client.get("/access/users", headers=headers).status_code, 403)


@unittest.skipUnless(os.getenv("ACCESS_TEST_POSTGRES_URL"), "requires an isolated local PostgreSQL test database")
class AccessPostgresTests(unittest.TestCase):
    def test_bootstrap_and_supabase_uid_with_direct_grants_check(self):
        url = make_url(os.environ["ACCESS_TEST_POSTGRES_URL"])
        self.assertEqual((url.drivername, url.host, url.database), ("postgresql+psycopg", "127.0.0.1", "fivemin_access_qa"))
        self.assertFalse(url.query)
        from pathlib import Path
        from fastapi import HTTPException

        engine = create_engine(url)
        self.addCleanup(engine.dispose)
        uid = uuid4()
        with engine.begin() as conn:
            for table in (models.Empresa, models.Usuario, models.Producto, models.Cliente,
                          models.VentaHistorica, models.AgentInsights,
                          models.InventarioHistorico, models.ProductoMetricas):
                table.__table__.create(conn)
            conn.execute(text("CREATE SCHEMA auth"))
            conn.execute(text("CREATE TABLE auth.users (id uuid PRIMARY KEY, email text, deleted_at timestamptz)"))
            conn.execute(text("INSERT INTO auth.users (id, email) VALUES (:id, 'cliente@example.invalid')"), {"id": uid})
            conn.execute(text("""DO $$ BEGIN
                IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                    CREATE ROLE authenticated NOLOGIN;
                END IF;
            END $$"""))
            conn.execute(text("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO authenticated"))
        ruta = Path(__file__).resolve().parents[1] / "migrations" / "V2.25_01__esquema_y_accesos.sql"
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.connection.driver_connection.execute(ruta.read_text(encoding="utf-8"), prepare=False)
        with Session(engine) as db:
            self.assertFalse(db.execute(text("SELECT has_table_privilege('authenticated', 'usuario_permisos', 'UPDATE')")).scalar_one())
            self.assertTrue(db.execute(text("SELECT relrowsecurity FROM pg_class WHERE oid = 'usuario_permisos'::regclass")).scalar_one())
            self.assertEqual(access._correo_supabase(db, uid), "cliente@example.invalid")
            db.execute(text("GRANT UPDATE (rol) ON usuarios TO authenticated"))
            with self.assertRaises(HTTPException) as error:
                access._correo_supabase(db, uid)
            self.assertEqual(error.exception.status_code, 503)
