-- Antes de reabrir el proceso de señales; requiere nueva aprobación.
BEGIN;
SET LOCAL search_path = public, pg_catalog;
SET LOCAL lock_timeout = '5s';
LOCK TABLE public.agent_signals IN SHARE ROW EXCLUSIVE MODE;
DO $$
BEGIN
    IF current_setting('fivemin.v225_rollback_autorizado', true) IS DISTINCT FROM 'on' THEN
        RAISE EXCEPTION 'Reversión no autorizada para esta sesión';
    END IF;
    IF EXISTS (
        SELECT 1 FROM fivemin_v225_reversion.senales r
        LEFT JOIN public.agent_signals s ON s.id = r.id
        WHERE s.impacto_tipo IS DISTINCT FROM r.tipo_nuevo OR s.impacto_ponderado_eur IS DISTINCT FROM r.ponderado_nuevo
    ) THEN RAISE EXCEPTION 'Algunas señales cambiaron después de la migración'; END IF;
END $$;
UPDATE public.agent_signals s SET impacto_tipo = r.tipo_anterior, impacto_ponderado_eur = r.ponderado_anterior
FROM fivemin_v225_reversion.senales r WHERE s.id = r.id;
DROP TABLE fivemin_v225_reversion.senales;
COMMIT;
