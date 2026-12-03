# AI Copilot v2.24 — verificación previa a despliegue

**Decisión: NO DESPLEGAR.** Pruebas de Copilot satisfactorias en el entorno local compatible, pero T2 y T5 no cumplen el criterio de aprobación. Tampoco está comprobada la instalación reproducible del backend en el runtime de producción. Fecha: 03/12/2026 (Europe/Madrid). Alcance: `copilot-v215`, HEAD `1ddec37` más cambios locales que forman v2.24. No se desplegó, no se cambió configuración, no se conectó ninguna prueba a producción y no se ejecutó la migración propuesta en ningún entorno.

## 1. Suite limpia y PostgreSQL

Windows, Python 3.12.8, Node 22.22.1, npm 10.9.4 y PostgreSQL 17.6 (loopback, bases nuevas `copilot_v215_qa` y `fivemin_access_qa`). Se desactivó la carga de `.env` y no se suministró acceso a OpenAI. Sin el inventario de versiones de Render/Vercel no se puede certificar equivalencia: **el frontend tiene lockfile; el backend no tiene un lock que reproduzca producción**.

| Comprobación | Resultado |
| --- | --- |
| Python: venv nuevo, `pip install -r requirements.txt -r tests/copilot_eval/requirements.txt` | Instaló los manifiestos, incluido **reportlab 5.1.3**; `pip check` pasó. La resolución sin restricciones adicionales eligió pandas 3.1.2, SQLAlchemy 2.1.9, FastAPI 0.165.1, OpenAI 3.63.0 y pytest 9.2.0. |
| Pytest con la resolución inicial | Windows bloqueó DLL nativas de SQLAlchemy/pandas (11 errores de colección; en repetición, 2 de pandas). No se desactivó la protección ni se continuó tras errores de colección. No demuestra un fallo de aplicación en Linux. |
| Pytest en el venv compatible, con pandas 2.2.3 | **226 pasan, 53 subpruebas pasan, 2 omisiones, 0 errores de colección, 0 fallos; salida 0 en 28,35 s**. `pip check` pasó. El ajuste aplica solo al venv de auditoría, no al repo ni a producción. La salida registra 11.549 advertencias no convertidas en errores; no se certifica ausencia de deprecaciones. |
| PostgreSQL — arranque, concurrencia, replay | **Pasa**: `tests/test_copilot_postgres.py:25`. Arranques superpuestos, columnas nuevas, historial preservado, RLS/grants, dos envíos solapados (409 mientras hay trabajo) y replay idéntico con un solo cálculo y una sola pregunta. |
| PostgreSQL — permisos directos | **Pasa**: `tests/test_access_permissions.py:149–151`. Comprueba RLS, revocación y rechazo seguro cuando un permiso de escritura reaparece. |
| PostgreSQL — aislamiento de datos analíticos | **Pasa**, además de la suite: repetición de `tests/copilot_eval/test_seguridad_v222.py:27` sustituyendo solo el motor por PostgreSQL en un esquema nuevo. Datos ficticios de dos empresas, recorrido nativo, multidimensional, planificador simulado, acciones, vistas, briefing y Control IA. No comprueba aislamiento histórico tras reasignaciones. |
| Frontend — `npm ci`, `node --test`, `tsc -b`, `npm run lint`, `npm run build` | **Pasa** en copia limpia (571 paquetes instalados desde el lockfile, 31 pruebas). El propio build ejecuta `tsc -b`, que incluye app y Node. También pasaron los dos `tsc --noEmit` explícitos en el worktree. Vite avisó del tamaño del paquete principal; no bloqueó. |

Backend: `python -B -m pytest -q -p no:cacheprovider --disable-warnings --tb=short -r s`; sin `--continue-on-collection-errors`, con las dos URL locales de pruebas. **Omisiones exactas:** `test_coste_perfiles_live` y `test_escalada_esfuerzo_live` (`tests/copilot_eval/test_decisions.py:202,258`), requieren proveedor y presupuesto real. **Cero omisiones de PostgreSQL** en la corrida que pasó. Sigue pendiente repetir la instalación limpia y la suite con el Python/SO y la resolución aprobados para Render; para que el resultado sea repetible, congelar las versiones verificadas para ese runtime. No publicar una instalación que vuelva a resolver dependencias sin control.

## 2. Reauditoría de controles críticos

Formato de la [auditoría original](auditoria-v2.14-v2.22.md). Cualquier control en estado distinto de **CUMPLE** bloquea la versión.

| Control | Requisito | Estado | Evidencia verificable | Riesgo |
| --- | --- | --- | --- | --- |
| T1 | Solo SQL parametrizado desde plantillas conocidas | **CUMPLE** | `app/copilot_service.py:501–565`, `app/copilot_query_registry.py:65–105`, `app/routers/copilot.py:1318 y ss.` Evidencia guardada primero; después ID/versión y huella de plantilla, incluido reconocimiento restringido de consultas antiguas. SQL firmado desconocido se rechaza; prueba `test_seguridad_v222.py:96,204`. La autorización del historial es T2, no queda cubierta por la firma del SQL. | Alto |
| T2 | Aislamiento por empresa, incluido historial | **PARCIAL — BLOQUEA** | JOIN acotados en `app/sql_scope.py:4–8`, `app/copilot_orchestrator.py:1093,1164` y `app/agent_investigations.py:99–106`; regresión multiempresa pasó en SQLite y PostgreSQL. `app/models.py:158–172` no fija empresa de origen; `app/routers/copilot.py:319–350` usa propietario y empresa actual del usuario para el historial administrativo. Migración más cambios de autorización y escritura pendientes; no se observó ninguna fuga real. | Alto |
| T4 | Logs sin negocio en claro y retención | **CUMPLE** | `app/safe_diagnostics.py:15–36`, `app/copilot_service.py:562–565`, `app/database.py:37,49`; `test_seguridad_v222.py:165` no encuentra valores sensibles de SQL ni prompt/evidencia/respuesta del proveedor. Catálogo cifrado y con HMAC, sin escritura si falta clave válida; purga/política de 30 días en `app/copilot_telemetria.py:122–134,186–203`. Esto no limpia logs previos ni vuelve inocuo el texto libre. | Alto |
| T5 | Ningún cambio no aprobado en producción; arranque aditivo | **PARCIAL — BLOQUEA** | Esta auditoría no alteró producción. `app/main.py:255–329` crea objetos y cambia ACL/RLS antes de la condición de producción. `app/main.py:130–152,334–342` además recalcula **todas** las filas de señales aun con `ALLOW_SCHEMA_INIT=false`. Falta comparar con el inventario real y aprobar el cambio; el flag no garantiza arranque sin escrituras. | Alto |
| T6 | Lint y accesibilidad | **CUMPLE** | Lint limpio; `frontend/src/components/copilot/CopilotAcciones.tsx:24` usa botón, Escape y foco; `AiCopilot.tsx:559–561,1215,1225,1377` progreso accesible y movimiento reducido. Pruebas `frontend/tests/copilot-acciones.test.mjs`. | Medio |
| T7 | Idempotencia y refresco en JSON/SSE | **CUMPLE** | `app/routers/copilot.py:552–728`; regresiones de replay, concurrencia y desconexión en `tests/test_copilot_turns.py:117,158`, `tests/test_copilot_stream.py:72,98,148` y `tests/test_copilot_postgres.py:25`. JSON concurrente probado en PostgreSQL, reconexión SSE probada en ASGI. | Medio |
| 17.3 | Catálogo: confirma candidatos; no inventa filtros | **CUMPLE** | `app/copilot_compiler.py:160` y ruta rápida en `app/copilot_service.py`; pruebas `test_planner.py:313,418`: coincidencia exacta, errata, candidato confirmado y valor no relacionado sin consulta. | Medio |
| 17.7 | Banco de contratos, calidad y latencia | **CUMPLE con el criterio v2.24** | [Resultados v2.24](v2.24.md) y [filas live](v2.24-live.json): B (Luna/low, diccionario completo), 39/40 y 40/40 exactos, una aclaración, 0 discrepantes ejecutados, peor p95 1.785 ms; PL37 exacto en ambas. El banco offline y la regresión PL37 pasaron (`test_planner.py:261,374,404`). No se alcanzó la meta histórica p50 < 1.200 ms: B dio 1.296 y 1.353 ms. No hubo otra corrida live en esta auditoría. | Alto |
| 17.8 | Parser antes del planificador, con apagado disponible | **CUMPLE** | `app/copilot_planner.py:69–80`, `app/copilot_service.py:946 y ss.`, `test_planner.py:291` y `test_v224.py:129,135`. Mantiene la ruta rápida, preserva el contrato persistido y admite `off`. En v2.24 el valor por defecto de código es `fallback`, no `off`. | Bajo |
| 22.1 | Modo fallback sin regresión del parser | **CUMPLE** | `tests/copilot_eval/test_v224.py:129`: 127 casos / 137 turnos, 89 resultados nativos conservados y cero llamadas al planificador en esos 89. Prueba de precedencia entre flags en línea 135. | Medio |
| S1 | Texto útil con evidencia sin narrador | **CUMPLE** | `test_planner.py:439`: sin API/tras timeout, informe determinista, razón privada y cero llamadas al planificador. | Medio |
| S5 | Filtro no relacionado sin candidatos absurdos | **CUMPLE** | `test_planner.py:418`: «Zapatillas Lunares» sin candidato ni cifra; «Portatles» propone «Portátiles», no lo ejecuta al sugerirlo. | Medio |

## 3. Producción — revisión de solo lectura

**No confirmé el inventario efectivo de Supabase, el artefacto/runtime de Render/Vercel ni sus variables efectivas.** No encontré conexión de solo lectura identificada ni sesión de gestión conectada al navegador de Codex. No extrapolo `.env.example` a producción. Para cerrar la revisión, registrar en los paneles solo versión/fecha, versiones de runtime, flags no secretos y metadatos de esquema/grants. No compartir cadenas de conexión, tokens, claves ni filas de negocio. La habilidad de navegador ayudó a comprobar las sesiones disponibles; no se usó para modificar configuración.

### 3.1 Alcance de arranque

- `app/main.py:255–310`: los siete objetos Copilot, los dos de permisos, las columnas condicionales y sus ACL/RLS. En objetos ya existentes el ORM comprueba **la tabla**, no actualiza automáticamente todos sus índices, restricciones ni defaults.
- `app/main.py:314–329`: siete tablas operativas de agentes/uso LLM, antes de consultar `ALLOW_SCHEMA_INIT`.
- `app/main.py:334–342`: con producción y flag en falso, además ejecuta los auxiliares de inventario, Dashboard, Control IA, reglas y onboarding; incluyen los dos `UPDATE` de `agent_signals`. También hay tareas de materialización/retención y, si está activada, la de agentes; no son todos cambios de esquema (`app/shared_sales_materialized.py:90–121`, `app/copilot_telemetria.py:186–203`).
- **Mantener `ALLOW_SCHEMA_INIT=false`.** Si se activa, sigue presente lo anterior y se entra en una rama que puede crear el esquema ORM completo, sembrar datos de demo o tocar el UID administrativo y hacer alteraciones adicionales; no forma parte del plan (`app/main.py:352–399`).
- El [anexo DDL](#anexo-ddl-exacto-de-arranque) reproduce el DDL posible de la rama prevista, **no** dice que todas esas tablas sean nuevas en Supabase ni que deba ejecutarse en bloque. `copilot_chats.empresa_id` **no** se añade al arrancar con v2.24.

### 3.2 Cada cambio de acceso que se aplicaría

| Tabla | RLS | Privilegios directos de tabla revocados |
| --- | --- | --- |
| `copilot_chats` | ENABLE | PUBLIC, anon*, authenticated* |
| `copilot_messages` | ENABLE | PUBLIC, anon*, authenticated* |
| `copilot_turns` | ENABLE | PUBLIC, anon*, authenticated* |
| `copilot_turn_metrics` | ENABLE | PUBLIC, anon*, authenticated* |
| `copilot_preguntas_no_reconocidas` | ENABLE | PUBLIC, anon*, authenticated* |
| `copilot_preferencias` | ENABLE | PUBLIC, anon*, authenticated* |
| `copilot_vistas_fijadas` | ENABLE | PUBLIC, anon*, authenticated* |
| `usuario_permisos` | ENABLE | PUBLIC, anon*, authenticated* |
| `usuario_permisos_eventos` | ENABLE | PUBLIC, anon*, authenticated* |

`*` si existe el rol. No crea políticas, no hace `FORCE ROW LEVEL SECURITY`, no otorga permisos ni cambia el dueño. Tampoco revoca grants de columna, de secuencias u otros roles expresamente; revisar permisos efectivos, roles heredados, propietarios y roles con BYPASSRLS. No restaurar grants a la Data API como reacción a un problema del backend sin revisar el diseño. Source: `app/main.py:285–310`.

### 3.3 Migración v2.22 — pendiente, SQL completo abajo

Añade la empresa de origen, nullable en chats, rellena desde el propietario **solo donde el valor era nulo** y crea dos índices. Si las métricas guardan un origen contradictorio aborta la transacción. No puede detectar traslados sin rastro y `IF NOT EXISTS` no repara el tipo, la FK ni la nulabilidad de una columna preexistente. Las vistas fijadas ya guardan empresa obligatoria en el ORM; no cambiar su origen. Aprobar solo cuando haya revisión de reasignaciones, tratamiento explícito de historial sin origen fiable, y backend que fije y compruebe la empresa de origen en historial, replay, refresh, exportación, acciones y escritura. **El SQL solo no cierra T2.**

**Impacto:** cifras de producción no medidas. Si `copilot_chats.empresa_id` no existe, el máximo de filas a rellenar en chats es el total de chats (menos los que no tengan propietario con empresa); si existe, el máximo son solo las filas con NULL. Aplicar el mismo criterio a vistas; si la columna actual es NOT NULL, el relleno de vistas es **0**. Los índices, si faltan, se construyen sobre las tablas completas. El DDL puede mantener bloqueos exclusivos hasta COMMIT; el backfill escribe filas y el índice no es concurrente. La FK también interactúa con la tabla referenciada. Dimensionar con una restauración privada, medir espera, ejecución y crecimiento de WAL, y acordar ventana, límites de espera y criterio de abortar; no predecir segundos sin tamaños reales. [Bloqueos de ALTER TABLE en PostgreSQL](https://www.postgresql.org/docs/17/sql-altertable.html).

**Preflight autorizado en solo lectura:** comprobar existencia/firma de las tablas e índices, tamaños/estimados y RLS/ACL; solo tras verificar columnas, contar nulos, propietarios sin empresa y contradicciones conocidas sin devolver identificadores. Si falta `copilot_turn_metrics.empresa_turno_id` o `copilot_vistas_fijadas`, la migración original no es aplicable todavía: someter a aprobación un paso de DDL previo independiente o una migración revisada; no arrancar el backend contra producción como atajo.

```sql
BEGIN READ ONLY;
SET LOCAL statement_timeout = '5s';
SELECT c.relname, c.reltuples::bigint AS filas_estimadas,
       pg_total_relation_size(c.oid) AS bytes,
       c.relrowsecurity AS rls, c.relforcerowsecurity AS rls_forzado
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
  AND (c.relname LIKE 'copilot_%'
       OR c.relname IN ('usuario_permisos', 'usuario_permisos_eventos', 'agent_signals'));
SELECT table_name, column_name, data_type, is_nullable, column_default
FROM information_schema.columns WHERE table_schema = 'public'
  AND (table_name LIKE 'copilot_%' OR table_name IN ('usuario_permisos', 'usuario_permisos_eventos'));
SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'
  AND tablename IN ('copilot_chats', 'copilot_vistas_fijadas');
SELECT table_name, grantee, privilege_type
FROM information_schema.table_privileges
WHERE table_schema = 'public'
  AND (table_name LIKE 'copilot_%' OR table_name IN ('usuario_permisos', 'usuario_permisos_eventos'))
ORDER BY table_name, grantee, privilege_type;
SELECT tablename, policyname, roles, cmd
FROM pg_policies WHERE schemaname = 'public'
  AND (tablename LIKE 'copilot_%' OR tablename IN ('usuario_permisos', 'usuario_permisos_eventos'));
ROLLBACK;
```

Para medir el relleno sin leer contenido: `SELECT count(*) FROM public.copilot_chats;` si no existe la columna, o añadir `WHERE empresa_id IS NULL` si existe. En vistas, contar solo los NULL si existe la columna. Contrastar estos máximos con los propietarios válidos mediante el mismo JOIN del backfill y medir contradicciones con el mismo predicado del guion, sustituyendo `EXISTS` por un recuento agregado. Usar permisos de auditoría que permitan ver el inventario; un conteo bajo RLS que omita filas no sirve para estimar la ventana.

[Archivo original de la migración](../../../migrations/V2.22__copilot_empresa_pendiente.sql), reproducido sin modificaciones:

```sql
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
```

**Vuelta atrás de la migración (plan, no ejecutado).** Antes del COMMIT, abortar con `ROLLBACK;`. Después: apagar escrituras del nuevo backend sin revertir los controles de seguridad, archivar los nuevos valores en el respaldo privado y comparar con la foto de columnas, FKs, índices y filas previa. Este SQL es **solo para la forma esperada**: la columna de chats y ambos índices no existían; la columna NOT NULL de vistas sí existía y no se tocó. Si un índice ya existía, omitir su `DROP`; si una columna existía y se rellenaron NULL, restaurar **solo** las claves del respaldo que originalmente eran NULL, con la tabla de correspondencia aprobada, o recurrir a la restauración verificada. No utilizar este guion si hay dependencias o escrituras posteriores sin reconciliar.

```sql
BEGIN;
SET LOCAL lock_timeout = '5s';
DROP INDEX public.ix_copilot_chats_empresa_usuario;
DROP INDEX public.ix_copilot_vistas_empresa_usuario;
ALTER TABLE public.copilot_chats DROP COLUMN empresa_id RESTRICT;
-- No se elimina empresa_id de copilot_vistas_fijadas.
COMMIT;
```

Variante **solo si también se creó** `copilot_vistas_fijadas.empresa_id` durante la intervención y se comprobó que puede retirarse: incorporar `ALTER TABLE public.copilot_vistas_fijadas DROP COLUMN empresa_id RESTRICT;` antes del COMMIT de la reversión. No quitar estructura base ni usar `CASCADE`. La reversión de permisos/RLS es independiente; un rollback de React o de imagen no deshace los cambios de base.

### 3.4 Variables, versiones y precedencia

Valores recomendados **para el primer despliegue una vez aprobado**, no aplicados ahora.

| Variable | Recomendación | Compatibilidad y riesgos |
| --- | --- | --- |
| `COPILOT_PLANNER_MODE` | `fallback` explícito | Nuevo. `off` corte; `always` experimental. Código por defecto `fallback`. Si está presente, incluso `off`, prevalece sobre la antigua; valor inválido se resuelve en `off`. |
| `COPILOT_SEMANTIC_PLANNER` | Quitar al aprobar el cambio, o documentar que el flag nuevo manda | Legado: se consulta solo si falta el nuevo; `false` mantiene apagado si no se configura el nuevo. No dejar dos políticas operativas contradictorias. |
| `COPILOT_DECISIONS_ROUTER` | `off` | `off/shadow/on`; `shadow` mide sin afectar resultado, `on` no recomendado. No reusar valores booleanos antiguos como si significaran `on`. |
| `COPILOT_AUTO_PROFILE_MODE` | `terra` | `contract` optativo, no pasó el corte de ≥90 %; no cambiar el router ahora. |
| `COPILOT_MODEL_GEN` | `5` | No cambia los perfiles actuales. El planificador fallback elegido usa GPT‑6 Luna/low independientemente de GEN para narración. |
| `COPILOT_MODEL_FALLBACK` | `gpt-6-luna` explícito | **Código y configuración local comprobados: no es GPT‑4o** (`app/copilot_models.py:12,144–158`). Un valor de entorno no vacío de Render puede sustituirlo; queda pendiente confirmar ese valor y descartar también IDs GPT‑4o fechados. Solo ante fallo explícito de modelo/permisos. |
| `COPILOT_{LUNA,TERRA,SOL}_{MODEL,EFFORT}`, `COPILOT_PERSIST_REASONING` | No añadir cambios; persistencia `false` | Ajustes de GEN=6; no introducirlos como si fueran requisito de GEN=5. |
| `COPILOT_NARRATIVE_TIER`, `COPILOT_SUGGESTION_LUNA`, `COPILOT_SUGGESTION_LUNA_TIMEOUT` | Nivel `default`; mantener sugerencias y plazo actual | No activar Fast ni variar sugerencias durante la observación. |
| `COPILOT_CATALOG_KEY` | Clave Fernet válida en el gestor de secretos si se aprueba recopilar texto | No imprimirla. Sin clave válida no se guarda el texto no reconocido. Mantener retención de 30 días y revisar quién puede descifrar; no es la fuente del informe diario. |
| `ALLOW_SCHEMA_INIT`, `ENABLE_DAILY_AGENT_REPORTS` | `false` para el primero; no cambiar el segundo en esta revisión | El primero no impide todas las escrituras. El segundo no habilita este seguimiento de Copilot. |

Comprobación restante en Render → servicio de backend → **Environment** y grupos enlazados, en solo lectura: anotar únicamente nombre/valor de las variables no secretas de la tabla y la revisión que está desplegada. En Vercel, identificar el deployment de producción y la versión de Node. Para Supabase, basta inventario/contadores de arriba y evidencia de backup/restauración aislada, no datos de la empresa.

## 4. Plan para aprobación — no ejecutar todavía

1. **Cerrar el NO GO.** Preparar candidata v2.25 separada: empresa de origen en aplicación y pruebas de autorización; separar las mutaciones de esquema/ACL/backfill del arranque automático o documentar cada operación efectiva y obtener su aprobación; resolución backend reproducible en runtime de producción. Confirmar roles de aplicación y de analítica solo lectura, y medir el tiempo de conmutación.
2. **Backup verificado.** Antes de cualquier DDL, identificar respaldo y hora, claves y alcance bajo custodia, restaurar a un destino privado no productivo, comprobar integridad básica/lectura y medir el tiempo de restauración. Acordar pérdida de datos tolerable, responsables y ventana. [Respaldos de Supabase](https://supabase.com/docs/guides/platform/backups).
3. **Migración aprobada expresamente.** Revisar traslado de cuentas, resolver filas sin origen, aprobar SQL/DDL/ACL y vuelta atrás como artefactos independientes, aplicar en la ventana acordada. Si el preflight detecta dependencias nuevas, aprobar el DDL previo después del backup o usar el guion revisado. Si hay bloqueo prolongado, inconsistencia o verificación negativa: abortar, no avanzar.
4. **Backend primero.** Identificar artefacto exacto, desplegarlo con los tres flags `fallback/off/5` una vez aprobados; comprobar salud, compatibilidad del esquema, permisos efectivos, roles RO, `request_id` repetido, error de reserva y recuperación. Si algún control no cumple, detener. **No promover todavía el frontend** si no se acreditó protección de duplicados.
5. **Frontend después.** Promover el artefacto emparejado, no una rama que resuelva versiones nuevas, y completar la prueba de humo. Solo con todos los resultados en verde, iniciar seguimiento y conservar la referencia del backup de esta ventana.

### 4.1 Vuelta atrás operativa

| Problema | Corte disponible en v2.24 | Cuándo se aplica |
| --- | --- | --- |
| Planificador produce contratos dudosos, va lento o falla | Backend: `COPILOT_PLANNER_MODE=off`. No confiar en `COPILOT_SEMANTIC_PLANNER=false` si hay modo explícito. | Render **Save and deploy** con el build existente; no requiere recompilar, sí reemplazar proceso. En nuevos turnos desde que todas las instancias nuevas estén atendiendo. Sin tiempo fijo; verificar salud y una pregunta de respaldo. |
| Streaming interrumpido | No hay flag global. El navegador cae a JSON con mismo `request_id`; error HTTP/medio no SSE puede activar el fallback, o hasta 30 s sin eventos. | Automático por fallo de transporte. Para un problema de lógica, no asumir que caerá a JSON: se requiere corte probado de la ruta SSE en el enrutado o rollback controlado, o switch de aplicación previo. Queda por medir en infraestructura. |
| Briefing no disponible o inconsistente | Preferencia individual (`app/routers/copilot.py:913–921`), no switch global. | Individual al guardar (lectura siguiente). Un apagado global necesita switch probado o versión controlada; no revocar Control IA completo para ocultarlo. |
| Acción visual errónea | No hay flag global. Acciones se verifican en backend; su desactivación necesita control en ambos lados o rollback coordinado. | No hay plazo garantizado ni apagado sin cambio en v2.24. No revertir a un backend que pierda T1/T2/T4/T7. |
| Decisions | Mantener `COPILOT_DECISIONS_ROUTER=off`. | Si se hubiera encendido, misma sustitución de proceso que el planificador. |

**Sin redespliegue de Render:** no existe para estos cambios de variables de proceso; `Save only` no afecta a procesos actuales. No confundir respaldo automático SSE con un kill switch. Si el requisito es apagado global sin redespliegue, incluir en v2.25 un control operacional auditado de sólo administración que falle a seguro, con TTL y propagación medidos en todas las instancias. Probar apagado de planificador/streaming/briefing/acciones antes de aprobar. [Opciones oficiales de Render](https://render.com/docs/configure-environment-variables#setting-environment-variables).

### 4.2 Prueba de humo pospublicación (no ejecutada)

Con cuenta autorizada y fuente real contrastable, seleccionar un mes cerrado con datos y conservar únicamente PASS/FAIL, período, ruta e ID de correlación en registro interno. Comparar importes con los agregados autorizados de la misma empresa y ventana; sin dataset no declarar PASS ni inventar importes. No desactivar la API globalmente para S1; la condición sin narrador se valida con el test local o con un corte aprobado y aislado.

| Caso | Acción | Aceptación observada que se exigirá |
| --- | --- | --- |
| S1 | «Ventas de noviembre de 2026» o mes cerrado validado. | KPI determinista, fechas correctas y cifra conciliada; cero llamadas al planificador. Si el narrador no está, se conserva el informe útil sin mensajes técnicos. |
| S2 | «Dame un resumen de ventas para noviembre de 2026 con clientes, secciones y top 10 productos». | Resumen, total y bloques de cliente/sección/SKU, límite SKU 10 (pueden existir menos), total verificado de la misma ventana. |
| S4 | «Ventas de la familia 'Portátiles' este mes» → «y ahora por marca». Usar valor real existente. | Solo cambia la agrupación; fechas y filtro se conservan, también visibles en el resultado. |
| S6 | Desde un gráfico real elegir una barra con acción ofrecida y «Ver detalle por SKU». | Nuevo turno, filtro visible y detalle de esa entidad; prueba con teclado. |
| S8 | Repetir dos envíos de prueba **idénticos** con el mismo identificador desde una sesión de prueba permitida. | Una pregunta y una respuesta persistidas; replay mismo mensaje. En concurrencia, pendiente primero y recuperación final, no doble cálculo. |
| Planificador | PL01: «¿Qué cifra facturamos en noviembre de 2026?» si el período está cargado. | Confirmar origen planificador y «Interpreté…»: ventas EUR, noviembre, sin agrupación/filtro; conciliar. Si el parser ya la resuelve en producción, usar otra expresión validada por el banco y verificar el origen, no inferirlo del texto. |

## 5. Seguimiento propuesto — días 1 a 14

**No programado ni aplicado.** Configuración para activar con aprobación tras la prueba de humo. Ejecución diaria 08:15 Europe/Madrid, resumen de día anterior con límites de medianoche en UTC convertidos desde Madrid; registrar el primer día parcial por separado, completar 14 días operativos y terminar. Destino administrativo privado por empresa; deduplicar por empresa y fecha. Misma estructura Markdown/JSON que `/api/v1/copilot/router/informe-semanal`: ventana, totales y cobertura, tabla por ruta/perfil/estado, discrepancias y alertas. No usar texto de las preguntas, filas analíticas, respuestas, cadenas de conexión o datos de usuario en el informe. Para colección técnica usar la **empresa del turno**, no inferirla del dueño actual.

| Métrica diaria | Fuente de v2.24 y lo que falta |
| --- | --- |
| Turnos parser / planificador / orientación / error | `copilot_turn_metrics.ruta` clasifica determinista/dossier/orientación/error; no equivale al origen semántico. `origen_turno` es texto/explorar/vista/señal. Para reporte fiable añadir origen semántico tipado, separar refresh y las acciones, y contar cada solicitud una vez. |
| «No era esto» | `copilot_turns.opciones.contrato_erroneo` por turno; señal idempotente y vinculada al uso de planificador (`app/routers/copilot.py:1268–1286`). Porcentaje = turnos planificados entregados marcados / turnos planificados entregados; sin muestra = N/D. Documentar la llegada de votos tardíos. |
| Reformulación ≤60 s del planificador | Cruzar planificador con `reformulo_60s` (`app/copilot_telemetria.py:136–181`); es una heurística, no confirma error ni usuario descontento. |
| Primera tarjeta y latencia del planificador | p50/p95 y n de `primera_tarjeta_ms` (`app/routers/copilot.py:1307–1316`), sin tratar ausencias como 0. p50/p95 de `opciones.planificador_ms` (`app/routers/copilot.py:1222–1226`), separar reintentos, fallos y sin muestra; declarar cobertura. |
| Coste USD por turno y errores por tipo | Coste de Decisions y parte de narración disponible, no coste íntegro: registrar uso por llamada, fase, modelo efectivo y nivel, tokens normales/cacheados/salida, tarifa versionada y categoría de error segura (transporte/modelo/SQL/contrato/evidencia/etc.). Coste desconocido = N/D y porcentaje de cobertura; separar errores recuperados de fallos de turno. Precios no inferidos. |
| «Repetir con Sol» y valoración negativa | `perfil_reintento` queda en opciones y `valoracion` en la fila de métricas (`app/routers/copilot.py:552–563,1293–1304`); este último campo se sobrescribe y no conserva cada acción. Aprobar eventos inmutables de click/voto con clave idempotente, timestamp, empresa y referencias internas a turno/respuesta, motivo enumerado y perfil anterior, sin texto ni resultados; distinguir repetición profunda de reintento por fallo. Guardar cada evento como **señal humana** de complejidad, no etiqueta automáticamente correcta. Router sin cambios. |

**Alertas:** por empresa, recomendar `COPILOT_PLANNER_MODE=off` si «No era esto» supera **5 %** de turnos planificados del día, indicando numerador y denominador, o si la **p95 >3.500 ms dos días consecutivos** con muestra. Un día sin observaciones no cuenta como umbral superado. No apagar automáticamente. Si no están las métricas de origen/coste/eventos, indicar **no medible**, no fabricar un informe verde. La automatización de 14 días y el registro completo de señales requieren la candidata corregida y aprobación de destino/acceso. No se inició ningún horario.

## Anexo: DDL exacto de arranque

SQL para revisión, **no para ejecutar tal cual**. Tablas del ORM compiladas al dialecto PostgreSQL, solo para el caso de objetos ausentes; los defaults de Python no son defaults SQL. SQL literal extraído de `app/main.py` para la rama prevista.

### Copilot y acceso — DDL emitido por el ORM cuando falta la tabla

```sql
CREATE TABLE copilot_chats (
	id SERIAL NOT NULL,
	usuario_id INTEGER NOT NULL,
	titulo VARCHAR NOT NULL,
	contexto_analitico TEXT NOT NULL,
	creado_en TIMESTAMP WITHOUT TIME ZONE,
	actualizado_en TIMESTAMP WITHOUT TIME ZONE,
	PRIMARY KEY (id),
	FOREIGN KEY(usuario_id) REFERENCES usuarios (id)
);
CREATE INDEX ix_copilot_chats_id ON copilot_chats (id);

CREATE TABLE copilot_messages (
	id SERIAL NOT NULL,
	chat_id INTEGER NOT NULL,
	rol VARCHAR NOT NULL,
	contenido VARCHAR NOT NULL,
	creado_en TIMESTAMP WITHOUT TIME ZONE,
	PRIMARY KEY (id),
	FOREIGN KEY(chat_id) REFERENCES copilot_chats (id)
);
CREATE INDEX ix_copilot_messages_id ON copilot_messages (id);

CREATE TABLE copilot_turns (
	usuario_id INTEGER NOT NULL,
	request_id VARCHAR(36) NOT NULL,
	chat_id INTEGER NOT NULL,
	pregunta_id INTEGER NOT NULL,
	respuesta_id INTEGER,
	opciones TEXT NOT NULL,
	PRIMARY KEY (usuario_id, request_id),
	FOREIGN KEY(usuario_id) REFERENCES usuarios (id),
	FOREIGN KEY(chat_id) REFERENCES copilot_chats (id) ON DELETE CASCADE,
	FOREIGN KEY(pregunta_id) REFERENCES copilot_messages (id) ON DELETE CASCADE,
	FOREIGN KEY(respuesta_id) REFERENCES copilot_messages (id) ON DELETE CASCADE
);
CREATE INDEX ix_copilot_turns_chat_id ON copilot_turns (chat_id);

CREATE TABLE copilot_turn_metrics (
	pregunta_id INTEGER NOT NULL,
	respuesta_id INTEGER,
	ruta VARCHAR(16) NOT NULL,
	modelo_efectivo VARCHAR(100),
	esfuerzo VARCHAR(16),
	tokens_entrada INTEGER,
	tokens_cacheados INTEGER,
	tokens_salida INTEGER,
	servicio_narracion VARCHAR(16),
	coste_narracion_usd FLOAT,
	decision_router TEXT,
	origen_turno VARCHAR(16),
	empresa_turno_id INTEGER,
	primera_tarjeta_ms INTEGER,
	total_ms INTEGER NOT NULL,
	reformulo_60s BOOLEAN NOT NULL,
	valoracion VARCHAR(4),
	motivo VARCHAR(32),
	creado_en TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (pregunta_id),
	FOREIGN KEY(pregunta_id) REFERENCES copilot_messages (id) ON DELETE CASCADE,
	UNIQUE (respuesta_id),
	FOREIGN KEY(respuesta_id) REFERENCES copilot_messages (id) ON DELETE CASCADE
);
CREATE INDEX ix_copilot_turn_metrics_creado_en ON copilot_turn_metrics (creado_en);

CREATE TABLE copilot_preguntas_no_reconocidas (
	pregunta_id INTEGER NOT NULL,
	texto_cifrado TEXT NOT NULL,
	usuario_hash VARCHAR(64) NOT NULL,
	creado_en TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (pregunta_id),
	FOREIGN KEY(pregunta_id) REFERENCES copilot_messages (id) ON DELETE CASCADE
);
CREATE INDEX ix_copilot_preguntas_no_reconocidas_creado_en ON copilot_preguntas_no_reconocidas (creado_en);

CREATE TABLE copilot_preferencias (
	usuario_id INTEGER NOT NULL,
	empresa_id INTEGER NOT NULL,
	briefing_activo BOOLEAN NOT NULL,
	ultima_visita TIMESTAMP WITHOUT TIME ZONE,
	PRIMARY KEY (usuario_id, empresa_id),
	FOREIGN KEY(usuario_id) REFERENCES usuarios (id) ON DELETE CASCADE,
	FOREIGN KEY(empresa_id) REFERENCES empresas (id) ON DELETE CASCADE
);

CREATE TABLE copilot_vistas_fijadas (
	id SERIAL NOT NULL,
	usuario_id INTEGER NOT NULL,
	empresa_id INTEGER NOT NULL,
	origen_id INTEGER NOT NULL,
	contrato TEXT NOT NULL,
	creado_en TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_copilot_vista_origen UNIQUE (empresa_id, usuario_id, origen_id),
	FOREIGN KEY(usuario_id) REFERENCES usuarios (id) ON DELETE CASCADE,
	FOREIGN KEY(empresa_id) REFERENCES empresas (id) ON DELETE CASCADE
);
CREATE INDEX ix_copilot_vistas_fijadas_usuario_id ON copilot_vistas_fijadas (usuario_id);

CREATE TABLE usuario_permisos (
	usuario_id INTEGER NOT NULL,
	secciones JSON NOT NULL,
	PRIMARY KEY (usuario_id),
	FOREIGN KEY(usuario_id) REFERENCES usuarios (id) ON DELETE CASCADE
);

CREATE TABLE usuario_permisos_eventos (
	id SERIAL NOT NULL,
	empresa_id INTEGER NOT NULL,
	actor_id INTEGER NOT NULL,
	usuario_id INTEGER NOT NULL,
	anterior JSON NOT NULL,
	nuevo JSON NOT NULL,
	creado_en TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(empresa_id) REFERENCES empresas (id),
	FOREIGN KEY(actor_id) REFERENCES usuarios (id),
	FOREIGN KEY(usuario_id) REFERENCES usuarios (id)
);

```

### Control IA / uso LLM — DDL emitido por el ORM cuando falta la tabla

```sql
CREATE TABLE agent_executions (
	empresa_id INTEGER NOT NULL,
	run_id VARCHAR(36) NOT NULL,
	estado VARCHAR(24) NOT NULL,
	etapa VARCHAR(160) NOT NULL,
	agentes_json TEXT NOT NULL,
	inicio TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	actualizado_en TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	informe_id INTEGER,
	PRIMARY KEY (empresa_id),
	FOREIGN KEY(empresa_id) REFERENCES empresas (id)
);

CREATE TABLE agent_execution_runs (
	id SERIAL NOT NULL,
	empresa_id INTEGER NOT NULL,
	run_id VARCHAR(36) NOT NULL,
	estado VARCHAR(24) NOT NULL,
	etapa_final VARCHAR(160) NOT NULL,
	inicio TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	fin TIMESTAMP WITHOUT TIME ZONE,
	duracion_ms INTEGER,
	informe_id INTEGER,
	error_code VARCHAR(80),
	PRIMARY KEY (id),
	CONSTRAINT uq_agent_execution_run_company UNIQUE (empresa_id, run_id),
	FOREIGN KEY(empresa_id) REFERENCES empresas (id)
);
CREATE INDEX ix_agent_execution_runs_empresa_id ON agent_execution_runs (empresa_id);
CREATE INDEX ix_agent_execution_runs_id ON agent_execution_runs (id);
CREATE INDEX ix_agent_execution_runs_run_id ON agent_execution_runs (run_id);

CREATE TABLE agent_execution_members (
	id SERIAL NOT NULL,
	empresa_id INTEGER NOT NULL,
	run_id VARCHAR(36) NOT NULL,
	agent_name VARCHAR(40) NOT NULL,
	estado VARCHAR(24) NOT NULL,
	etapa_final VARCHAR(160) NOT NULL,
	inicio TIMESTAMP WITHOUT TIME ZONE,
	fin TIMESTAMP WITHOUT TIME ZONE,
	duracion_ms INTEGER,
	error_code VARCHAR(80),
	PRIMARY KEY (id),
	CONSTRAINT uq_agent_execution_member UNIQUE (empresa_id, run_id, agent_name),
	FOREIGN KEY(empresa_id) REFERENCES empresas (id)
);
CREATE INDEX ix_agent_execution_members_empresa_id ON agent_execution_members (empresa_id);
CREATE INDEX ix_agent_execution_members_id ON agent_execution_members (id);
CREATE INDEX ix_agent_execution_members_run_id ON agent_execution_members (run_id);

CREATE TABLE llm_usage_events (
	id SERIAL NOT NULL,
	empresa_id INTEGER NOT NULL,
	usuario_id INTEGER,
	run_id VARCHAR(36),
	agent_name VARCHAR(40),
	feature VARCHAR(80) NOT NULL,
	model VARCHAR(80) NOT NULL,
	input_tokens INTEGER NOT NULL,
	output_tokens INTEGER NOT NULL,
	total_tokens INTEGER NOT NULL,
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(empresa_id) REFERENCES empresas (id),
	FOREIGN KEY(usuario_id) REFERENCES usuarios (id)
);
CREATE INDEX ix_llm_usage_events_created_at ON llm_usage_events (created_at);
CREATE INDEX ix_llm_usage_events_empresa_id ON llm_usage_events (empresa_id);
CREATE INDEX ix_llm_usage_events_feature ON llm_usage_events (feature);
CREATE INDEX ix_llm_usage_events_id ON llm_usage_events (id);
CREATE INDEX ix_llm_usage_events_run_id ON llm_usage_events (run_id);

CREATE TABLE agent_decision_steps (
	id SERIAL NOT NULL,
	empresa_id INTEGER NOT NULL,
	decision_id INTEGER NOT NULL,
	orden INTEGER NOT NULL,
	etiqueta VARCHAR(500) NOT NULL,
	completado BOOLEAN NOT NULL,
	actualizado_en TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_agent_decision_step_order UNIQUE (decision_id, orden),
	FOREIGN KEY(empresa_id) REFERENCES empresas (id),
	FOREIGN KEY(decision_id) REFERENCES agent_decisions (id) ON DELETE CASCADE
);
CREATE INDEX ix_agent_decision_steps_decision_id ON agent_decision_steps (decision_id);
CREATE INDEX ix_agent_decision_steps_empresa_id ON agent_decision_steps (empresa_id);
CREATE INDEX ix_agent_decision_steps_id ON agent_decision_steps (id);

CREATE TABLE agent_notification_recipients (
	id SERIAL NOT NULL,
	empresa_id INTEGER NOT NULL,
	product_manager VARCHAR(255),
	nombre VARCHAR(255) NOT NULL,
	email VARCHAR(320) NOT NULL,
	activo BOOLEAN NOT NULL,
	creado_en TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	actualizado_en TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_agent_notification_recipient UNIQUE (empresa_id, product_manager, email),
	FOREIGN KEY(empresa_id) REFERENCES empresas (id)
);
CREATE INDEX ix_agent_notification_recipients_empresa_id ON agent_notification_recipients (empresa_id);
CREATE INDEX ix_agent_notification_recipients_id ON agent_notification_recipients (id);
CREATE INDEX ix_agent_notification_recipients_product_manager ON agent_notification_recipients (product_manager);

CREATE TABLE agent_notification_logs (
	id SERIAL NOT NULL,
	empresa_id INTEGER NOT NULL,
	product_manager VARCHAR(255) NOT NULL,
	destinatarios TEXT NOT NULL,
	enviada_por INTEGER NOT NULL,
	enviada_en TIMESTAMP WITHOUT TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(empresa_id) REFERENCES empresas (id),
	FOREIGN KEY(enviada_por) REFERENCES usuarios (id)
);
CREATE INDEX ix_agent_notification_logs_empresa_id ON agent_notification_logs (empresa_id);
CREATE INDEX ix_agent_notification_logs_enviada_en ON agent_notification_logs (enviada_en);
CREATE INDEX ix_agent_notification_logs_id ON agent_notification_logs (id);
CREATE INDEX ix_agent_notification_logs_product_manager ON agent_notification_logs (product_manager);

```

### Columnas incrementales, RLS y revocaciones

Los seis `ALTER ... ADD` se ejecutan individualmente solo si falta su columna. Los `REVOKE` de `anon` y `authenticated` se emiten solo cuando existe cada rol. Esquema según `search_path` efectivo, verificar que coincide con `public` previsto. El bloqueo asesor dura la transacción de cada auxiliar.

```sql
-- ensure_copilot_schema:
SELECT pg_advisory_xact_lock(409247, 1);
ALTER TABLE copilot_turn_metrics ADD COLUMN servicio_narracion VARCHAR(16);
ALTER TABLE copilot_turn_metrics ADD COLUMN coste_narracion_usd FLOAT;
ALTER TABLE copilot_turn_metrics ADD COLUMN decision_router TEXT;
ALTER TABLE copilot_turn_metrics ADD COLUMN origen_turno VARCHAR(16);
ALTER TABLE copilot_turn_metrics ADD COLUMN empresa_turno_id INTEGER;
ALTER TABLE copilot_chats ADD COLUMN contexto_analitico TEXT NOT NULL DEFAULT '{}';
ALTER TABLE copilot_chats ENABLE ROW LEVEL SECURITY;
ALTER TABLE copilot_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE copilot_turns ENABLE ROW LEVEL SECURITY;
ALTER TABLE copilot_turn_metrics ENABLE ROW LEVEL SECURITY;
ALTER TABLE copilot_preguntas_no_reconocidas ENABLE ROW LEVEL SECURITY;
ALTER TABLE copilot_preferencias ENABLE ROW LEVEL SECURITY;
ALTER TABLE copilot_vistas_fijadas ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE copilot_chats, copilot_messages, copilot_turns, copilot_turn_metrics,
    copilot_preguntas_no_reconocidas, copilot_preferencias, copilot_vistas_fijadas FROM PUBLIC;
REVOKE ALL ON TABLE copilot_chats, copilot_messages, copilot_turns, copilot_turn_metrics,
    copilot_preguntas_no_reconocidas, copilot_preferencias, copilot_vistas_fijadas FROM anon;
REVOKE ALL ON TABLE copilot_chats, copilot_messages, copilot_turns, copilot_turn_metrics,
    copilot_preguntas_no_reconocidas, copilot_preferencias, copilot_vistas_fijadas FROM authenticated;

-- ensure_access_schema:
SELECT pg_advisory_xact_lock(409247, 2);
ALTER TABLE usuario_permisos ENABLE ROW LEVEL SECURITY;
ALTER TABLE usuario_permisos_eventos ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON usuario_permisos, usuario_permisos_eventos FROM PUBLIC;
REVOKE ALL ON usuario_permisos, usuario_permisos_eventos FROM anon;
REVOKE ALL ON usuario_permisos, usuario_permisos_eventos FROM authenticated;
```

### Otros auxiliares de producción (incluye las dos escrituras en señales)

```sql
CREATE TABLE IF NOT EXISTS inventario_historico (
    id SERIAL PRIMARY KEY,
    producto_id INTEGER NOT NULL REFERENCES productos(id) ON DELETE CASCADE,
    fecha_inventario DATE NOT NULL,
    inventario_eur DOUBLE PRECISION NOT NULL DEFAULT 0,
    unidades_inventario INTEGER NOT NULL DEFAULT 0,
    CONSTRAINT uq_inventario_historico_producto_fecha UNIQUE (producto_id, fecha_inventario)
);

CREATE INDEX IF NOT EXISTS ix_inventario_historico_producto_fecha
ON inventario_historico (producto_id, fecha_inventario);

CREATE INDEX IF NOT EXISTS ix_inventario_historico_fecha
ON inventario_historico (fecha_inventario);

ALTER TABLE productos ADD COLUMN IF NOT EXISTS marca VARCHAR;

ALTER TABLE productos ADD COLUMN IF NOT EXISTS familia_marca VARCHAR;

ALTER TABLE productos ADD COLUMN IF NOT EXISTS product_manager VARCHAR;

ALTER TABLE productos ADD COLUMN IF NOT EXISTS seccion VARCHAR;

CREATE TABLE IF NOT EXISTS clientes (
    id SERIAL PRIMARY KEY,
    empresa_id INTEGER NOT NULL REFERENCES empresas(id) ON DELETE CASCADE,
    cliente_pk VARCHAR(120) NOT NULL,
    nombre VARCHAR(255) NOT NULL,
    tipo_cliente VARCHAR(120),
    comercial_cliente VARCHAR(255),
    CONSTRAINT uq_clientes_empresa_cliente_pk UNIQUE (empresa_id, cliente_pk)
);

ALTER TABLE ventas_historicas ADD COLUMN IF NOT EXISTS margen_bruto_eur DOUBLE PRECISION NOT NULL DEFAULT 0;

ALTER TABLE ventas_historicas ADD COLUMN IF NOT EXISTS margen_destino_eur DOUBLE PRECISION NOT NULL DEFAULT 0;

ALTER TABLE ventas_historicas ADD COLUMN IF NOT EXISTS cliente_id INTEGER REFERENCES clientes(id) ON DELETE SET NULL;

ALTER TABLE ventas_historicas ADD COLUMN IF NOT EXISTS comercial_factura VARCHAR(255);

CREATE TABLE IF NOT EXISTS producto_metricas (
    producto_id INTEGER PRIMARY KEY REFERENCES productos(id),
    abc VARCHAR, xyz VARCHAR, matriz_abc VARCHAR,
    dias_cobertura INTEGER, riesgo_rotura BOOLEAN DEFAULT FALSE
);

CREATE INDEX IF NOT EXISTS ix_clientes_empresa_id ON clientes (empresa_id);

CREATE INDEX IF NOT EXISTS ix_ventas_historicas_cliente_id ON ventas_historicas (cliente_id);

CREATE TABLE IF NOT EXISTS agent_signals (
    id SERIAL PRIMARY KEY, empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    agente VARCHAR(40) NOT NULL, detector VARCHAR(120) NOT NULL,
    entidad_tipo VARCHAR(40), entidad_id VARCHAR(255), periodo_inicio DATE, periodo_fin DATE,
    severidad SMALLINT NOT NULL DEFAULT 1, impacto_eur DOUBLE PRECISION NOT NULL DEFAULT 0,
    impacto_tipo VARCHAR(20) NOT NULL DEFAULT 'en_riesgo', impacto_ponderado_eur DOUBLE PRECISION NOT NULL DEFAULT 0,
    naturaleza VARCHAR(20) NOT NULL DEFAULT 'riesgo',
    confianza DOUBLE PRECISION NOT NULL DEFAULT 0, valor_actual DOUBLE PRECISION,
    valor_esperado DOUBLE PRECISION, desviacion DOUBLE PRECISION, evidencia TEXT NOT NULL DEFAULT '{}',
    fingerprint VARCHAR(64) NOT NULL, estado VARCHAR(20) NOT NULL DEFAULT 'nueva',
    primera_deteccion TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ultima_deteccion TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_agent_signals_empresa_fingerprint UNIQUE (empresa_id, fingerprint)
);

CREATE INDEX IF NOT EXISTS ix_agent_signals_empresa_estado ON agent_signals (empresa_id, estado);

ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS impacto_tipo VARCHAR(20) NOT NULL DEFAULT 'en_riesgo';

ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS impacto_ponderado_eur DOUBLE PRECISION NOT NULL DEFAULT 0;

ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS naturaleza VARCHAR(20) NOT NULL DEFAULT 'riesgo';

ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS episodio_id INTEGER;

ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS descartada_por INTEGER;

ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS descartada_motivo TEXT;

ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS descartada_en TIMESTAMP;

ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS office_status VARCHAR(20) NOT NULL DEFAULT 'abierta';

ALTER TABLE agent_signals ADD COLUMN IF NOT EXISTS office_owner VARCHAR(255);

UPDATE agent_signals
SET impacto_tipo = CASE detector
    WHEN 'caida_facturacion_familia' THEN 'realizado'
    WHEN 'precio_volumen_familia' THEN 'realizado'
    WHEN 'erosion_mgd_familia' THEN 'realizado'
    WHEN 'rotura_stock_clase_a' THEN 'en_riesgo'
    WHEN 'cobertura_vs_lead_time' THEN 'en_riesgo'
    WHEN 'concentracion_clientes' THEN 'en_riesgo'
    WHEN 'exceso_cobertura' THEN 'capital'
    WHEN 'stock_muerto_90d' THEN 'capital'
    WHEN 'stock_muerto_180d' THEN 'capital'
    ELSE 'en_riesgo'
END;

UPDATE agent_signals
SET impacto_ponderado_eur = impacto_eur * CASE impacto_tipo
    WHEN 'realizado' THEN 1.00
    WHEN 'capital' THEN 0.30
    ELSE 0.60
END;

CREATE TABLE IF NOT EXISTS agent_episodes (
    id SERIAL PRIMARY KEY, empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    fingerprint VARCHAR(64) NOT NULL, titulo VARCHAR(500) NOT NULL,
    entidad_tipo VARCHAR(40), entidad_id VARCHAR(255), severidad_max SMALLINT NOT NULL DEFAULT 1,
    impacto_realizado_eur DOUBLE PRECISION NOT NULL DEFAULT 0,
    impacto_en_riesgo_eur DOUBLE PRECISION NOT NULL DEFAULT 0,
    impacto_capital_eur DOUBLE PRECISION NOT NULL DEFAULT 0,
    impacto_ponderado_eur DOUBLE PRECISION NOT NULL DEFAULT 0,
    estado VARCHAR(20) NOT NULL DEFAULT 'abierto',
    primera_deteccion TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ultima_deteccion TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_agent_episodes_empresa_fingerprint UNIQUE (empresa_id, fingerprint),
    CONSTRAINT ck_agent_episodes_estado CHECK (estado IN ('abierto', 'resuelto', 'descartado'))
);

CREATE TABLE IF NOT EXISTS agent_signal_links (
    id SERIAL PRIMARY KEY, empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    signal_origen_id INTEGER NOT NULL REFERENCES agent_signals(id) ON DELETE CASCADE,
    signal_destino_id INTEGER NOT NULL REFERENCES agent_signals(id) ON DELETE CASCADE,
    tipo_relacion VARCHAR(20) NOT NULL, regla VARCHAR(120) NOT NULL,
    solape_dias INTEGER NOT NULL DEFAULT 0, detalle TEXT NOT NULL DEFAULT '{}',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_agent_signal_links_rule UNIQUE (empresa_id, signal_origen_id, signal_destino_id, regla),
    CONSTRAINT ck_agent_signal_links_tipo CHECK (tipo_relacion IN ('explica', 'agrava', 'duplica', 'contradice'))
);

CREATE TABLE IF NOT EXISTS agent_signal_feedback (
    id SERIAL PRIMARY KEY, empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    usuario_id INTEGER NOT NULL REFERENCES usuarios(id), signal_id INTEGER NOT NULL REFERENCES agent_signals(id) ON DELETE CASCADE,
    veredicto VARCHAR(20) NOT NULL, motivo TEXT, created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT ck_agent_signal_feedback_veredicto CHECK (veredicto IN ('util', 'ya_conocida', 'no_accionable', 'falso_positivo'))
);

CREATE TABLE IF NOT EXISTS agent_decisions (
    id SERIAL PRIMARY KEY, empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    episodio_id INTEGER REFERENCES agent_episodes(id) ON DELETE SET NULL,
    signal_id INTEGER REFERENCES agent_signals(id) ON DELETE SET NULL,
    titulo VARCHAR(500) NOT NULL, descripcion TEXT NOT NULL DEFAULT '',
    responsable VARCHAR(255) NOT NULL DEFAULT 'Sin asignar',
    metrica_objetivo VARCHAR(500) NOT NULL DEFAULT 'Sin métrica definida', valor_objetivo DOUBLE PRECISION,
    horizonte_fecha DATE NOT NULL, origen VARCHAR(20) NOT NULL, estado VARCHAR(20) NOT NULL DEFAULT 'propuesta',
    resultado_texto TEXT, creada_por INTEGER REFERENCES usuarios(id),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, cerrada_en TIMESTAMP,
    CONSTRAINT ck_agent_decisions_origen CHECK (origen IN ('ceo', 'usuario')),
    CONSTRAINT ck_agent_decisions_estado CHECK (estado IN ('propuesta', 'aceptada', 'en_curso', 'completada', 'descartada'))
);

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_agent_signals_episodio') THEN
        ALTER TABLE agent_signals ADD CONSTRAINT fk_agent_signals_episodio
        FOREIGN KEY (episodio_id) REFERENCES agent_episodes(id) ON DELETE SET NULL;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_agent_signals_descartada_por') THEN
        ALTER TABLE agent_signals ADD CONSTRAINT fk_agent_signals_descartada_por
        FOREIGN KEY (descartada_por) REFERENCES usuarios(id) ON DELETE SET NULL;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS ix_agent_signals_empresa_impacto_ponderado ON agent_signals (empresa_id, impacto_ponderado_eur DESC);

CREATE INDEX IF NOT EXISTS ix_agent_signals_empresa_naturaleza ON agent_signals (empresa_id, naturaleza);

CREATE INDEX IF NOT EXISTS ix_agent_signal_links_empresa ON agent_signal_links (empresa_id);

CREATE INDEX IF NOT EXISTS ix_agent_episodes_empresa_estado ON agent_episodes (empresa_id, estado);

CREATE INDEX IF NOT EXISTS ix_agent_decisions_empresa_estado ON agent_decisions (empresa_id, estado);

CREATE TABLE IF NOT EXISTS empresa_reglas_negocio (
    id SERIAL PRIMARY KEY, empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    clave VARCHAR(80) NOT NULL, ambito_tipo VARCHAR(20), ambito_id VARCHAR(255),
    valor_num DOUBLE PRECISION, valor_texto VARCHAR(255), valor_json TEXT,
    vigente_desde DATE NOT NULL, vigente_hasta DATE,
    actualizado_por INTEGER REFERENCES usuarios(id), updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_regla_negocio_vigencia UNIQUE (empresa_id, clave, ambito_tipo, ambito_id, vigente_desde),
    CONSTRAINT ck_regla_negocio_clave CHECK (clave IN ('lead_time_dias', 'margen_objetivo_pct', 'cliente_estrategico', 'sku_discontinuado', 'familia_estacional', 'umbral_detector')),
    CONSTRAINT ck_regla_negocio_ambito CHECK (ambito_tipo IN ('empresa', 'familia', 'sku', 'cliente', 'comercial'))
);

CREATE INDEX IF NOT EXISTS ix_reglas_negocio_empresa_clave ON empresa_reglas_negocio (empresa_id, clave);

CREATE TABLE IF NOT EXISTS usuario_onboarding (
    id SERIAL PRIMARY KEY, usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
    empresa_id INTEGER NOT NULL REFERENCES empresas(id), flujo VARCHAR(80) NOT NULL,
    estado VARCHAR(20) NOT NULL DEFAULT 'pendiente', paso_ultimo INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_usuario_onboarding_flujo UNIQUE (usuario_id, empresa_id, flujo),
    CONSTRAINT ck_usuario_onboarding_estado CHECK (estado IN ('pendiente', 'completado', 'saltado'))
);

CREATE TABLE IF NOT EXISTS usuario_onboarding_eventos (
    id SERIAL PRIMARY KEY, onboarding_id INTEGER NOT NULL REFERENCES usuario_onboarding(id) ON DELETE CASCADE,
    evento VARCHAR(30) NOT NULL, paso INTEGER, detalle VARCHAR(500),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS ix_usuario_onboarding_usuario_flujo ON usuario_onboarding (usuario_id, empresa_id, flujo);
```
