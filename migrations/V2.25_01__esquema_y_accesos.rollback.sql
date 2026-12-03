-- Solo antes de reabrir escrituras; revierte ACL/RLS a su estado previo.
-- Exige revisión separada: restaurar grants antiguos puede reabrir acceso.
BEGIN;
SET LOCAL search_path = public, pg_catalog;
SET LOCAL lock_timeout = '5s';

DO $$
DECLARE
    cambio record;
    ocupada boolean;
BEGIN
    IF current_setting('fivemin.v225_rollback_autorizado', true) IS DISTINCT FROM 'on' THEN
        RAISE EXCEPTION 'Reversión no autorizada para esta sesión';
    END IF;
    FOR cambio IN SELECT tabla_nueva FROM fivemin_v225_reversion.esquema WHERE tabla_nueva IS NOT NULL LOOP
        EXECUTE format('SELECT EXISTS (SELECT 1 FROM public.%I)', cambio.tabla_nueva) INTO ocupada;
        IF ocupada THEN RAISE EXCEPTION 'Una tabla añadida ya contiene filas; preservar y reconciliar antes de revertir'; END IF;
    END LOOP;
    FOR cambio IN SELECT sentencia FROM fivemin_v225_reversion.esquema ORDER BY orden DESC LOOP
        EXECUTE cambio.sentencia;
    END LOOP;
END $$;

DROP TABLE fivemin_v225_reversion.esquema;
DROP SCHEMA fivemin_v225_reversion RESTRICT;
COMMIT;
