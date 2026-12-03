"""Arranque sin cambios, migraciones y autorización en PostgreSQL desechable local."""
import asyncio
import os
from pathlib import Path
from uuid import uuid4

import pytest
from psycopg import Error as ErrorPostgres
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker


_SQL = Path(__file__).resolve().parents[1] / "migrations"
_MIGRACIONES = ("esquema_y_accesos", "empresa_origen", "reponderacion_senales")


def _aplicar(engine, indice, rollback=False, propietarios=False):
    extension = ".rollback.sql" if rollback else ".sql"
    ruta = _SQL / f"V2.25_{indice:02}__{_MIGRACIONES[indice - 1]}{extension}"
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        try:
            if rollback:
                conn.exec_driver_sql("SET fivemin.v225_rollback_autorizado = 'on'")
            if propietarios:
                conn.exec_driver_sql("""SET fivemin.v225_propietarios_verificados = '["1"]'""")
            conn.connection.driver_connection.execute(ruta.read_text(encoding="utf-8"), prepare=False)
        finally:
            conn.exec_driver_sql("ROLLBACK")
            conn.exec_driver_sql("RESET fivemin.v225_rollback_autorizado")
            conn.exec_driver_sql("RESET fivemin.v225_propietarios_verificados")


def _volcado(engine):
    """Foto lógica del esquema, roles/ACL/RLS y datos ficticios; no requiere pg_dump."""
    catalogos = (
        """SELECT c.relname, c.relkind, c.relacl::text, c.relrowsecurity, c.relforcerowsecurity
           FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
           WHERE n.nspname='public' ORDER BY c.relname""",
        """SELECT table_name, ordinal_position, column_name, data_type, udt_name, is_nullable, column_default
           FROM information_schema.columns WHERE table_schema='public' ORDER BY table_name, ordinal_position""",
        """SELECT k.conrelid::regclass::text, k.conname, pg_get_constraintdef(k.oid)
           FROM pg_constraint k JOIN pg_namespace n ON n.oid=k.connamespace
           WHERE n.nspname='public' ORDER BY 1,2""",
        "SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='public' ORDER BY 1,2",
        """SELECT c.relname, t.tgname, pg_get_triggerdef(t.oid)
           FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
           JOIN pg_namespace n ON n.oid=c.relnamespace
           WHERE n.nspname='public' AND NOT t.tgisinternal ORDER BY 1,2""",
        "SELECT n.nspname,p.proname,pg_get_functiondef(p.oid) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.prokind='f' ORDER BY 2,3",
        "SELECT rolname, rolsuper, rolcanlogin, rolinherit, rolbypassrls FROM pg_roles ORDER BY 1",
        "SELECT * FROM information_schema.role_table_grants WHERE table_schema='public' ORDER BY 1,2,3,4,5,6,7",
        "SELECT * FROM pg_policies WHERE schemaname='public' ORDER BY tablename,policyname",
        "SELECT * FROM pg_sequences WHERE schemaname='public' ORDER BY sequencename",
    )
    with engine.connect() as conn:
        foto = tuple(tuple(conn.exec_driver_sql(sql).all()) for sql in catalogos)
        formato = conn.dialect.identifier_preparer
        datos = tuple((t, *conn.exec_driver_sql(
            f"SELECT count(*), md5(COALESCE(string_agg(to_jsonb(f)::text, '' ORDER BY to_jsonb(f)::text), '')) "
            f"FROM public.{formato.quote_identifier(t)} f"
        ).one()) for t in sorted(inspect(conn).get_table_names(schema="public")))
    return foto, datos


def _sin_cambios(engine, antes):
    despues = _volcado(engine)
    for i, (a, b) in enumerate(zip((*antes[0], antes[1]), (*despues[0], despues[1]))):
        antiguos, nuevos = set(map(repr, a)), set(map(repr, b))
        assert a == b, (f"Bloque de volcado {i}: "
                        f"antes={sorted(antiguos - nuevos)[:8]}; después={sorted(nuevos - antiguos)[:8]}")


def test_arranque_y_migraciones_con_reasignacion_postgres(monkeypatch, caplog):
    valor = os.getenv("COPILOT_V225_TEST_POSTGRES_URL")
    if not valor:
        pytest.skip("requiere PostgreSQL local desechable fivemin_v225_qa")
    url = make_url(valor)
    assert (url.drivername, url.host, url.database) == ("postgresql+psycopg", "127.0.0.1", "fivemin_v225_qa")
    assert not url.query
    from app import database, main, models
    from app.api.deps import get_current_user
    from app.core.rate_limit import limiter
    from app.routers import copilot

    engine = create_engine(url)
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "ALLOW_SCHEMA_INIT", False)
    monkeypatch.setattr(main, "ENABLE_DAILY_AGENT_REPORTS", True)
    monkeypatch.setattr(limiter, "enabled", False)
    factory = sessionmaker(bind=engine, autoflush=False)
    monkeypatch.setattr(database, "SessionLocalRO", factory)
    monkeypatch.setattr(copilot, "process_copilot_chat", lambda **_: "Respuesta de prueba")
    fastapi = main.app.app  # CORS exterior

    def db_qa():
        with factory() as db:
            yield db

    def usuario_qa():
        with factory() as db:
            return db.get(models.Usuario, 1)

    monkeypatch.setitem(fastapi.dependency_overrides, database.get_db, db_qa)
    monkeypatch.setitem(fastapi.dependency_overrides, get_current_user, usuario_qa)

    def comprobar_arranque(disponible):
        anterior = _volcado(engine)
        ejecutadas = []

        def observar(_conn, _cur, sentencia, *_):
            ejecutadas.append(sentencia.lstrip().upper())

        event.listen(engine, "before_cursor_execute", observar)
        try:
            async def iniciar():
                async with main.lifespan(fastapi):
                    await asyncio.sleep(.075)
                    assert fastapi.state.esquema_disponible["copilot"] is disponible
            asyncio.run(iniciar())
        finally:
            event.remove(engine, "before_cursor_execute", observar)
        assert ejecutadas and all(s.startswith(("SELECT", "SHOW", "SET TRANSACTION READ ONLY")) for s in ejecutadas)
        _sin_cambios(engine, anterior)

    prefijo = "/api/v1/copilot"
    try:
        assert not inspect(engine).get_table_names(schema="public"), "Usar una base de pruebas nueva"
        models.Base.metadata.create_all(engine)
        with engine.begin() as conn:
            conn.exec_driver_sql("DROP TABLE copilot_preferencias")
            conn.exec_driver_sql("ALTER TABLE copilot_chats DROP COLUMN empresa_id")
            conn.exec_driver_sql("ALTER TABLE copilot_turn_metrics ALTER COLUMN empresa_turno_id DROP NOT NULL")
            conn.exec_driver_sql("GRANT SELECT ON copilot_chats TO PUBLIC")
            conn.exec_driver_sql("ALTER TABLE usuario_permisos ENABLE ROW LEVEL SECURITY")
            conn.exec_driver_sql("ALTER TABLE usuario_permisos_eventos ENABLE ROW LEVEL SECURITY")
        with factory.begin() as db:
            db.add_all([models.Empresa(id=1, nombre="A"), models.Empresa(id=2, nombre="B")])
            db.flush()
            db.add(models.Usuario(id=1, nombre="QA", email="qa@example.invalid", supabase_uid="qa-local", empresa_id=1, rol="admin"))
            db.flush()
            db.execute(text("INSERT INTO copilot_chats(id,usuario_id,titulo,contexto_analitico,creado_en,actualizado_en) VALUES (700,1,'Origen A','{}',now(),now())"))
            db.add(models.CopilotMessage(id=700, chat_id=700, rol="user", contenido="Historial ficticio"))
            db.add(models.AgentSignal(empresa_id=1, agente="ventas", detector="precio_volumen_familia",
                                      impacto_eur=40, impacto_tipo="en_riesgo", impacto_ponderado_eur=0,
                                      fingerprint="qa-v225"))

        comprobar_arranque(False)
        assert "Función desactivada: copilot" in caplog.text
        with TestClient(main.app) as cliente:
            assert cliente.get(prefijo + "/chats").status_code == 503
            assert cliente.post(prefijo + "/chats").status_code == 503
            assert cliente.get(prefijo + "/chats/700/export").status_code == 503
            assert cliente.get(prefijo + "/capabilities").status_code == 200

        anterior = _volcado(engine)
        _aplicar(engine, 1)
        with pytest.raises(ErrorPostgres, match="Historial sin origen acreditado"):
            _aplicar(engine, 2)
        assert "empresa_id" not in {c["name"] for c in inspect(engine).get_columns("copilot_chats")}
        _aplicar(engine, 2, propietarios=True)
        _aplicar(engine, 3)
        comprobar_arranque(True)
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT impacto_ponderado_eur FROM agent_signals").scalar_one() == 40
        for paso in (3, 2, 1):
            _aplicar(engine, paso, rollback=True)
        _sin_cambios(engine, anterior)

        _aplicar(engine, 1)
        _aplicar(engine, 2, propietarios=True)
        pregunta = {"request_id": str(uuid4()), "history": [{"role": "user", "content": "Historial de prueba"}]}
        with TestClient(main.app) as cliente:
            envio = cliente.post(prefijo + "/chat", json=pregunta)
            assert envio.status_code == 200, envio.text
            chat_id, respuesta_id = (envio.json()[k] for k in ("chat_id", "message_id"))
            assert cliente.get(f"{prefijo}/chats/{chat_id}").status_code == 200
            assert cliente.get(f"{prefijo}/chats/{chat_id}/export?format=csv").status_code == 200
            with factory.begin() as db:
                db.add(models.CopilotVistaFijada(id=800, usuario_id=1, empresa_id=1, origen_id=respuesta_id, contrato="{}"))
                db.get(models.Usuario, 1).empresa_id = 2
            assert cliente.get(prefijo + "/chats").json() == []
            assert cliente.get(prefijo + "/vistas").json() == []
            assert cliente.get(f"{prefijo}/chats/{chat_id}").status_code == 404
            assert cliente.get(f"{prefijo}/chats/{chat_id}/export?format=csv").status_code == 404
            assert cliente.get(f"{prefijo}/chat/message/{respuesta_id}/export").status_code == 404
            assert cliente.get(f"{prefijo}/chat/turns/{pregunta['request_id']}").status_code == 404
            assert cliente.post(prefijo + "/chat", json=pregunta).status_code == 404
            assert cliente.post(prefijo + "/chat", json={**pregunta, "chat_id": chat_id,
                                "request_id": str(uuid4()), "refresh_message_id": respuesta_id}).status_code == 404
            assert cliente.post(prefijo + "/chat", json={**pregunta, "request_id": str(uuid4()),
                                "refresh_message_id": respuesta_id, "vista_fijada_id": 800}).status_code == 404
            assert cliente.post(prefijo + "/chats").status_code == 200
        with factory() as db:
            assert db.get(models.CopilotChat, chat_id).empresa_id == 1
            assert db.query(models.CopilotChat).filter_by(empresa_id=2).count() == 1
    finally:
        engine.dispose()
