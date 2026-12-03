-- Solo antes de reabrir el tráfico, después de revertir 02 y antes de revertir 01.
BEGIN;
SET LOCAL search_path = pg_catalog, public;
SET LOCAL lock_timeout = '5s';
LOCK TABLE public.copilot_chats, public.copilot_messages, public.copilot_turns,
           public.copilot_turn_metrics, public.copilot_preguntas_no_reconocidas
           IN SHARE ROW EXCLUSIVE MODE;
DO $$
BEGIN
    IF current_setting('fivemin.v225_rollback_autorizado', true) IS DISTINCT FROM 'on' THEN
        RAISE EXCEPTION 'Reversión no autorizada para esta sesión';
    END IF;
    IF (SELECT count(*) FROM fivemin_v225_reversion.chats_archivados) <> 5 THEN
        RAISE EXCEPTION 'Archivo de reversión incompleto';
    END IF;
END $$;
INSERT INTO public.copilot_chats SELECT x.*
    FROM fivemin_v225_reversion.chats_archivados a, LATERAL jsonb_populate_recordset(NULL::public.copilot_chats, a.filas) x WHERE a.tipo='chats';
INSERT INTO public.copilot_messages SELECT x.*
    FROM fivemin_v225_reversion.chats_archivados a, LATERAL jsonb_populate_recordset(NULL::public.copilot_messages, a.filas) x WHERE a.tipo='mensajes';
INSERT INTO public.copilot_turns SELECT x.*
    FROM fivemin_v225_reversion.chats_archivados a, LATERAL jsonb_populate_recordset(NULL::public.copilot_turns, a.filas) x WHERE a.tipo='turnos';
INSERT INTO public.copilot_turn_metrics SELECT x.*
    FROM fivemin_v225_reversion.chats_archivados a, LATERAL jsonb_populate_recordset(NULL::public.copilot_turn_metrics, a.filas) x WHERE a.tipo='metricas';
INSERT INTO public.copilot_preguntas_no_reconocidas SELECT x.*
    FROM fivemin_v225_reversion.chats_archivados a, LATERAL jsonb_populate_recordset(NULL::public.copilot_preguntas_no_reconocidas, a.filas) x WHERE a.tipo='catalogo';
DROP TABLE fivemin_v225_reversion.chats_archivados;
COMMIT;
