-- Opcional: ejecutar entre 01 y 02, solo con el backend antiguo sin escrituras.
-- En la misma sesión, establecer fivemin.v225_chats_archivar con un array JSON
-- de los dos ID numéricos verificados contra la copia. Sin esos ID, aborta.
BEGIN;
SET LOCAL search_path = pg_catalog, public;
SET LOCAL lock_timeout = '5s';
LOCK TABLE public.copilot_chats, public.copilot_messages, public.copilot_turns,
           public.copilot_turn_metrics, public.copilot_preguntas_no_reconocidas,
           public.copilot_vistas_fijadas IN SHARE ROW EXCLUSIVE MODE;

CREATE TABLE fivemin_v225_reversion.chats_archivados (
    tipo text PRIMARY KEY, filas jsonb NOT NULL,
    archivado_en timestamptz NOT NULL DEFAULT current_timestamp,
    CHECK (jsonb_typeof(filas) = 'array')
);
REVOKE ALL ON fivemin_v225_reversion.chats_archivados FROM PUBLIC;
DO $$
DECLARE
    elegidos jsonb := COALESCE(NULLIF(current_setting('fivemin.v225_chats_archivar', true), ''), '[]')::jsonb;
    ids integer[];
    mensajes integer[];
    rol name;
BEGIN
    IF jsonb_typeof(elegidos) <> 'array' THEN RAISE EXCEPTION 'Se requieren los dos ID verificados'; END IF;
    IF jsonb_array_length(elegidos) <> 2
       OR EXISTS (SELECT 1 FROM jsonb_array_elements(elegidos) x WHERE jsonb_typeof(x) <> 'number') THEN
        RAISE EXCEPTION 'Se requieren exactamente dos ID numéricos';
    END IF;
    SELECT array_agg(DISTINCT value::integer) INTO ids FROM jsonb_array_elements_text(elegidos);
    IF cardinality(ids) <> 2 OR EXISTS (SELECT 1 FROM unnest(ids) i WHERE i <= 0) OR
       (SELECT count(*) FROM public.copilot_chats WHERE id = ANY(ids)) <> 2 OR
       (SELECT count(DISTINCT usuario_id) FROM public.copilot_chats WHERE id = ANY(ids)) <> 1 THEN
        RAISE EXCEPTION 'Los chats seleccionados no coinciden con la revisión de la copia';
    END IF;
    SELECT array_agg(id) INTO mensajes FROM public.copilot_messages WHERE chat_id = ANY(ids);
    IF cardinality(mensajes) IS DISTINCT FROM 6 OR
       (SELECT count(DISTINCT chat_id) FROM public.copilot_messages WHERE id = ANY(mensajes)) <> 2 THEN
        RAISE EXCEPTION 'El historial cambió desde la revisión; no se archiva nada';
    END IF;
    IF EXISTS (SELECT 1 FROM public.copilot_vistas_fijadas WHERE origen_id = ANY(mensajes))
       OR EXISTS (
           SELECT 1 FROM public.copilot_turns t WHERE
               (t.chat_id = ANY(ids) AND
                 (NOT (t.pregunta_id = ANY(mensajes)) OR (t.respuesta_id IS NOT NULL AND NOT (t.respuesta_id = ANY(mensajes)))))
               OR (NOT (t.chat_id = ANY(ids)) AND (t.pregunta_id = ANY(mensajes) OR t.respuesta_id = ANY(mensajes)))
       )
       OR EXISTS (
           SELECT 1 FROM public.copilot_turn_metrics t WHERE t.respuesta_id IS NOT NULL
             AND (t.pregunta_id = ANY(mensajes)) <> (t.respuesta_id = ANY(mensajes))
       ) THEN
        RAISE EXCEPTION 'El lote tiene referencias cruzadas o vistas; revisar antes de archivar';
    END IF;
    FOR rol IN
        SELECT DISTINCT r.rolname FROM pg_class c CROSS JOIN LATERAL aclexplode(c.relacl) a
        JOIN pg_roles r ON r.oid = a.grantee
        WHERE c.oid = 'fivemin_v225_reversion.chats_archivados'::regclass AND a.grantee <> c.relowner
    LOOP
        EXECUTE format('REVOKE ALL ON fivemin_v225_reversion.chats_archivados FROM %I', rol);
    END LOOP;

    INSERT INTO fivemin_v225_reversion.chats_archivados(tipo, filas)
        SELECT 'chats', jsonb_agg(to_jsonb(c) ORDER BY c.id) FROM public.copilot_chats c WHERE c.id = ANY(ids)
        UNION ALL SELECT 'mensajes', jsonb_agg(to_jsonb(m) ORDER BY m.id) FROM public.copilot_messages m WHERE m.id = ANY(mensajes)
        UNION ALL SELECT 'turnos', COALESCE(jsonb_agg(to_jsonb(t)), '[]') FROM public.copilot_turns t WHERE t.chat_id = ANY(ids)
        UNION ALL SELECT 'metricas', COALESCE(jsonb_agg(to_jsonb(t)), '[]') FROM public.copilot_turn_metrics t WHERE t.pregunta_id = ANY(mensajes)
        UNION ALL SELECT 'catalogo', COALESCE(jsonb_agg(to_jsonb(q)), '[]') FROM public.copilot_preguntas_no_reconocidas q WHERE q.pregunta_id = ANY(mensajes);

    DELETE FROM public.copilot_turns WHERE chat_id = ANY(ids);
    DELETE FROM public.copilot_turn_metrics WHERE pregunta_id = ANY(mensajes);
    DELETE FROM public.copilot_preguntas_no_reconocidas WHERE pregunta_id = ANY(mensajes);
    DELETE FROM public.copilot_messages WHERE id = ANY(mensajes);
    DELETE FROM public.copilot_chats WHERE id = ANY(ids);
END $$;
COMMIT;
