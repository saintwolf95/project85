-- Aplicar solo con API detenida y antes de reabrir escrituras; nueva aprobación.
BEGIN;
SET LOCAL search_path = public, pg_catalog;
SET LOCAL lock_timeout = '5s';

LOCK TABLE public.copilot_chats, public.copilot_turn_metrics, public.copilot_vistas_fijadas IN SHARE ROW EXCLUSIVE MODE;

DO $$
DECLARE c record;
BEGIN
    IF current_setting('fivemin.v225_rollback_autorizado', true) IS DISTINCT FROM 'on' THEN
        RAISE EXCEPTION 'Reversión no autorizada para esta sesión';
    END IF;
    IF EXISTS (
        SELECT 1 FROM fivemin_v225_reversion.empresa_nulos r
        LEFT JOIN public.copilot_chats ch ON r.tabla = 'copilot_chats' AND ch.id = r.id
        LEFT JOIN public.copilot_vistas_fijadas v ON r.tabla = 'copilot_vistas_fijadas' AND v.id = r.id
        LEFT JOIN public.copilot_turn_metrics m ON r.tabla = 'copilot_turn_metrics' AND m.pregunta_id = r.id
        WHERE COALESCE(ch.empresa_id, v.empresa_id, m.empresa_turno_id) IS DISTINCT FROM r.asignada
    ) THEN RAISE EXCEPTION 'Los valores auditados cambiaron; reconciliar antes de revertir'; END IF;

    DROP TRIGGER copilot_chats_empresa_origen_v225 ON public.copilot_chats;
    DROP TRIGGER copilot_vistas_empresa_origen_v225 ON public.copilot_vistas_fijadas;
    DROP FUNCTION public.copilot_empresa_origen_inmutable_v225() RESTRICT;

    FOR c IN SELECT sentencia FROM fivemin_v225_reversion.empresa_cambios
             WHERE antes_de_nulos ORDER BY orden DESC LOOP EXECUTE c.sentencia; END LOOP;
    UPDATE public.copilot_chats ch SET empresa_id = NULL FROM fivemin_v225_reversion.empresa_nulos r
    WHERE r.tabla = 'copilot_chats' AND r.id = ch.id;
    UPDATE public.copilot_vistas_fijadas v SET empresa_id = NULL FROM fivemin_v225_reversion.empresa_nulos r
    WHERE r.tabla = 'copilot_vistas_fijadas' AND r.id = v.id;
    UPDATE public.copilot_turn_metrics m SET empresa_turno_id = NULL FROM fivemin_v225_reversion.empresa_nulos r
    WHERE r.tabla = 'copilot_turn_metrics' AND r.id = m.pregunta_id;
    FOR c IN SELECT sentencia FROM fivemin_v225_reversion.empresa_cambios
             WHERE NOT antes_de_nulos ORDER BY orden DESC LOOP EXECUTE c.sentencia; END LOOP;
END $$;

DROP TABLE fivemin_v225_reversion.empresa_nulos, fivemin_v225_reversion.empresa_cambios;
COMMIT;
