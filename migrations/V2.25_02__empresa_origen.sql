-- V2.25_02. PENDIENTE DE APROBACIÓN. Ejecutar con el backend web sin escrituras.
-- Si no se acredita todo el historial de un propietario, no añadir su ID.
-- Opcional, misma sesión del DBA: SET fivemin.v225_propietarios_verificados = '["12","34"]';
-- Los IDs del ejemplo son ficticios; no copiar. La lista acredita ausencia de
-- reasignación para TODO el historial no verificable de esos propietarios.
BEGIN;
SET LOCAL search_path = public, pg_catalog;
SET LOCAL lock_timeout = '5s';

LOCK TABLE public.usuarios, public.copilot_chats, public.copilot_messages, public.copilot_turns,
           public.copilot_turn_metrics, public.copilot_vistas_fijadas IN SHARE ROW EXCLUSIVE MODE;

CREATE TABLE fivemin_v225_reversion.empresa_cambios (
    orden bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    antes_de_nulos boolean NOT NULL DEFAULT false,
    sentencia text NOT NULL
);
CREATE TABLE fivemin_v225_reversion.empresa_nulos (
    tabla name NOT NULL, id integer NOT NULL, asignada integer NOT NULL,
    PRIMARY KEY (tabla, id)
);
REVOKE ALL ON fivemin_v225_reversion.empresa_cambios, fivemin_v225_reversion.empresa_nulos FROM PUBLIC;

DO $$
DECLARE
    objetivo record;
    tabla regclass;
    verificadas jsonb := COALESCE(NULLIF(current_setting('fivemin.v225_propietarios_verificados', true), ''), '[]')::jsonb;
BEGIN
    IF jsonb_typeof(verificadas) <> 'array' THEN RAISE EXCEPTION 'Inventario de propietarios inválido'; END IF;
    FOR objetivo IN SELECT * FROM (VALUES
        ('copilot_chats', 'empresa_id'),
        ('copilot_turn_metrics', 'empresa_turno_id'),
        ('copilot_vistas_fijadas', 'empresa_id')
    ) v(nombre,columna)
    LOOP
        tabla := to_regclass(format('public.%I', objetivo.nombre));
        IF NOT EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = tabla AND attname = objetivo.columna AND NOT attisdropped) THEN
            EXECUTE format('ALTER TABLE public.%I ADD COLUMN %I integer', objetivo.nombre, objetivo.columna);
            INSERT INTO fivemin_v225_reversion.empresa_cambios(sentencia)
            VALUES (format('ALTER TABLE public.%I DROP COLUMN %I RESTRICT', objetivo.nombre, objetivo.columna));
        END IF;
    END LOOP;

    IF EXISTS (
        SELECT 1 FROM public.copilot_turn_metrics t
        JOIN public.copilot_messages q ON q.id = t.pregunta_id
        JOIN public.copilot_chats c ON c.id = q.chat_id
        JOIN public.usuarios u ON u.id = c.usuario_id
        LEFT JOIN public.copilot_messages r ON r.id = t.respuesta_id
        WHERE (t.empresa_turno_id IS NOT NULL AND t.empresa_turno_id <> COALESCE(c.empresa_id, u.empresa_id))
           OR (t.respuesta_id IS NOT NULL AND r.chat_id IS DISTINCT FROM q.chat_id)
    ) THEN
        RAISE EXCEPTION 'Origen de telemetría o de respuesta contradictorio; revisar fuera del despliegue';
    END IF;

    IF EXISTS (
        SELECT 1 FROM public.copilot_turns t
        JOIN public.copilot_chats c ON c.id = t.chat_id
        JOIN public.copilot_messages q ON q.id = t.pregunta_id
        LEFT JOIN public.copilot_messages r ON r.id = t.respuesta_id
        WHERE t.usuario_id <> c.usuario_id OR q.chat_id <> c.id
           OR (t.respuesta_id IS NOT NULL AND r.chat_id IS DISTINCT FROM c.id)
    ) THEN RAISE EXCEPTION 'El histórico contiene enlaces sin procedencia común'; END IF;

    IF EXISTS (
        SELECT 1 FROM public.copilot_chats c JOIN public.usuarios u ON u.id = c.usuario_id
        JOIN public.copilot_messages m ON m.chat_id = c.id
        WHERE c.empresa_id IS NULL AND NOT (verificadas ? u.id::text)
          AND NOT EXISTS (
            SELECT 1 FROM public.copilot_turn_metrics t JOIN public.copilot_messages q ON q.id = t.pregunta_id
            WHERE (t.pregunta_id = m.id OR t.respuesta_id = m.id) AND q.chat_id = c.id
              AND t.empresa_turno_id = u.empresa_id
          )
    ) THEN RAISE EXCEPTION 'Historial sin origen acreditado; revisar reasignaciones y aprobar inventario'; END IF;

    INSERT INTO fivemin_v225_reversion.empresa_nulos
    SELECT 'copilot_chats', c.id, u.empresa_id
    FROM public.copilot_chats c JOIN public.usuarios u ON u.id = c.usuario_id
    WHERE c.empresa_id IS NULL;
    UPDATE public.copilot_chats c SET empresa_id = r.asignada
    FROM fivemin_v225_reversion.empresa_nulos r WHERE r.tabla = 'copilot_chats' AND r.id = c.id;

    INSERT INTO fivemin_v225_reversion.empresa_nulos
    SELECT 'copilot_turn_metrics', t.pregunta_id, c.empresa_id
    FROM public.copilot_turn_metrics t
    JOIN public.copilot_messages q ON q.id = t.pregunta_id
    JOIN public.copilot_chats c ON c.id = q.chat_id
    WHERE t.empresa_turno_id IS NULL;
    UPDATE public.copilot_turn_metrics t SET empresa_turno_id = r.asignada
    FROM fivemin_v225_reversion.empresa_nulos r WHERE r.tabla = 'copilot_turn_metrics' AND r.id = t.pregunta_id;

    IF EXISTS (
        SELECT 1 FROM public.copilot_vistas_fijadas v
        JOIN public.copilot_messages m ON m.id = v.origen_id
        JOIN public.copilot_chats c ON c.id = m.chat_id
        WHERE c.usuario_id <> v.usuario_id OR (v.empresa_id IS NOT NULL AND v.empresa_id <> c.empresa_id)
    ) THEN RAISE EXCEPTION 'Vista fijada con origen contradictorio; requiere revisión'; END IF;
    IF EXISTS (
        SELECT 1 FROM public.copilot_vistas_fijadas v
        WHERE v.empresa_id IS NULL AND NOT (verificadas ? v.usuario_id::text)
          AND NOT EXISTS (SELECT 1 FROM public.copilot_messages m WHERE m.id = v.origen_id)
    ) THEN RAISE EXCEPTION 'Vista antigua sin origen verificable; requiere revisión'; END IF;

    INSERT INTO fivemin_v225_reversion.empresa_nulos
    SELECT 'copilot_vistas_fijadas', v.id, COALESCE(c.empresa_id, u.empresa_id)
    FROM public.copilot_vistas_fijadas v JOIN public.usuarios u ON u.id = v.usuario_id
    LEFT JOIN public.copilot_messages m ON m.id = v.origen_id
    LEFT JOIN public.copilot_chats c ON c.id = m.chat_id WHERE v.empresa_id IS NULL;
    UPDATE public.copilot_vistas_fijadas v SET empresa_id = r.asignada
    FROM fivemin_v225_reversion.empresa_nulos r WHERE r.tabla = 'copilot_vistas_fijadas' AND r.id = v.id;

    FOR objetivo IN SELECT * FROM (VALUES
        ('copilot_chats', 'empresa_id', 'fk_copilot_chats_empresa_origen'),
        ('copilot_turn_metrics', 'empresa_turno_id', 'fk_copilot_metricas_empresa_origen'),
        ('copilot_vistas_fijadas', 'empresa_id', 'fk_copilot_vistas_empresa_origen')
    ) v(nombre,columna,restriccion)
    LOOP
        tabla := to_regclass(format('public.%I', objetivo.nombre));
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint k JOIN pg_attribute a ON a.attrelid = tabla AND a.attname = objetivo.columna
            JOIN pg_attribute e ON e.attrelid = 'public.empresas'::regclass AND e.attname = 'id'
            WHERE k.conrelid = tabla AND k.confrelid = 'public.empresas'::regclass AND k.contype = 'f'
              AND k.convalidated AND k.conkey = ARRAY[a.attnum] AND k.confkey = ARRAY[e.attnum]
        ) THEN
            EXECUTE format('ALTER TABLE public.%I ADD CONSTRAINT %I FOREIGN KEY (%I) REFERENCES public.empresas(id)',
                           objetivo.nombre,objetivo.restriccion,objetivo.columna);
            INSERT INTO fivemin_v225_reversion.empresa_cambios(sentencia)
            VALUES (format('ALTER TABLE public.%I DROP CONSTRAINT %I RESTRICT', objetivo.nombre,objetivo.restriccion));
        END IF;
        IF NOT EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = tabla AND attname = objetivo.columna AND attnotnull) THEN
            EXECUTE format('ALTER TABLE public.%I ALTER COLUMN %I SET NOT NULL', objetivo.nombre,objetivo.columna);
            INSERT INTO fivemin_v225_reversion.empresa_cambios(antes_de_nulos,sentencia)
            VALUES (true,format('ALTER TABLE public.%I ALTER COLUMN %I DROP NOT NULL',objetivo.nombre,objetivo.columna));
        END IF;
    END LOOP;

    FOR objetivo IN SELECT * FROM (VALUES
        ('ix_copilot_chats_empresa_usuario','copilot_chats','empresa_id, usuario_id'),
        ('ix_copilot_vistas_empresa_usuario','copilot_vistas_fijadas','empresa_id, usuario_id'),
        ('ix_copilot_metricas_empresa_fecha','copilot_turn_metrics','empresa_turno_id, creado_en')
    ) v(indice,nombre,columnas)
    LOOP
        IF to_regclass(format('public.%I', objetivo.indice)) IS NULL THEN
            EXECUTE format('CREATE INDEX %I ON public.%I (%s)', objetivo.indice,objetivo.nombre,objetivo.columnas);
            INSERT INTO fivemin_v225_reversion.empresa_cambios(sentencia)
            VALUES (format('DROP INDEX public.%I RESTRICT',objetivo.indice));
        END IF;
    END LOOP;
END $$;

-- Inmutabilidad en la base para la raíz de todo resultado persistido.
CREATE FUNCTION public.copilot_empresa_origen_inmutable_v225() RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog AS $$
BEGIN
    IF OLD.empresa_id IS DISTINCT FROM NEW.empresa_id THEN
        RAISE EXCEPTION 'No se permite cambiar la empresa de origen';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER copilot_chats_empresa_origen_v225 BEFORE UPDATE OF empresa_id ON public.copilot_chats
FOR EACH ROW EXECUTE FUNCTION public.copilot_empresa_origen_inmutable_v225();
CREATE TRIGGER copilot_vistas_empresa_origen_v225 BEFORE UPDATE OF empresa_id ON public.copilot_vistas_fijadas
FOR EACH ROW EXECUTE FUNCTION public.copilot_empresa_origen_inmutable_v225();

COMMIT;
