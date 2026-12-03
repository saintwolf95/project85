-- PENDIENTE DE APROBACIÓN. No se ejecuta al arrancar ni debe correr en producción
-- sin revisar las reasignaciones y coordinar la versión que escribe empresa_id.
BEGIN;

ALTER TABLE public.copilot_chats
    ADD COLUMN IF NOT EXISTS empresa_id integer REFERENCES public.empresas(id);
-- En esquemas v2.21 las vistas ya tienen esta columna; no se pisa su empresa.
ALTER TABLE public.copilot_vistas_fijadas
    ADD COLUMN IF NOT EXISTS empresa_id integer REFERENCES public.empresas(id);

-- Una contradicción conocida no se puede atribuir a la empresa actual del dueño.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM public.copilot_chats ch
        JOIN public.usuarios u ON u.id = ch.usuario_id
        JOIN public.copilot_messages m ON m.chat_id = ch.id
        JOIN public.copilot_turn_metrics t ON t.pregunta_id = m.id
        WHERE t.empresa_turno_id IS NOT NULL
          AND t.empresa_turno_id <> COALESCE(ch.empresa_id, u.empresa_id)
    ) THEN
        RAISE EXCEPTION 'Asignación histórica de Copilot contradictoria; revisar antes de migrar';
    END IF;
END;
$$;

UPDATE public.copilot_chats ch
SET empresa_id = u.empresa_id
FROM public.usuarios u
WHERE u.id = ch.usuario_id AND ch.empresa_id IS NULL;

UPDATE public.copilot_vistas_fijadas vf
SET empresa_id = u.empresa_id
FROM public.usuarios u
WHERE u.id = vf.usuario_id AND vf.empresa_id IS NULL;

CREATE INDEX IF NOT EXISTS ix_copilot_chats_empresa_usuario
    ON public.copilot_chats (empresa_id, usuario_id);
CREATE INDEX IF NOT EXISTS ix_copilot_vistas_empresa_usuario
    ON public.copilot_vistas_fijadas (empresa_id, usuario_id);
-- El NOT NULL en chats requiere primero publicar las escrituras con empresa_id.
COMMIT;
