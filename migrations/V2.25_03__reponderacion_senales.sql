-- Opcional y con aprobación independiente. No es requisito para arrancar.
-- Conserva valores anteriores de las filas que cambian; nunca se registra en logs.
BEGIN;
SET LOCAL search_path = public, pg_catalog;
SET LOCAL lock_timeout = '5s';
LOCK TABLE public.agent_signals IN SHARE ROW EXCLUSIVE MODE;
CREATE TABLE fivemin_v225_reversion.senales (
    id integer PRIMARY KEY, tipo_anterior text, ponderado_anterior double precision,
    tipo_nuevo text NOT NULL, ponderado_nuevo double precision NOT NULL
);
REVOKE ALL ON fivemin_v225_reversion.senales FROM PUBLIC;

WITH propuesta AS (
    SELECT id, impacto_eur, impacto_tipo, impacto_ponderado_eur,
      CASE
        WHEN detector IN ('caida_facturacion_familia','precio_volumen_familia','erosion_mgd_familia') THEN 'realizado'
        WHEN detector IN ('exceso_cobertura','stock_muerto_90d','stock_muerto_180d') THEN 'capital'
        ELSE 'en_riesgo'
      END AS tipo
    FROM public.agent_signals
), valores AS (
    SELECT *, impacto_eur * CASE tipo WHEN 'realizado' THEN 1.00 WHEN 'capital' THEN 0.30 ELSE 0.60 END AS ponderado
    FROM propuesta
)
INSERT INTO fivemin_v225_reversion.senales
SELECT id, impacto_tipo, impacto_ponderado_eur, tipo, ponderado FROM valores
WHERE impacto_tipo IS DISTINCT FROM tipo OR impacto_ponderado_eur IS DISTINCT FROM ponderado;

UPDATE public.agent_signals s SET impacto_tipo = r.tipo_nuevo, impacto_ponderado_eur = r.ponderado_nuevo
FROM fivemin_v225_reversion.senales r WHERE s.id = r.id;
COMMIT;
