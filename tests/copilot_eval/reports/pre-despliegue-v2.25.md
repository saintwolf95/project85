# AI Copilot v2.25 — verificación previa a despliegue

03/12/2026 · `copilot-v215`, HEAD `1ddec37` más cambios locales. Base: [pre-despliegue v2.24](pre-despliegue-v2.24.md). **No desplegado.** No se ejecutó SQL contra producción, no se cambiaron variables ni se programaron trabajos externos. Las migraciones y su reversión requieren aprobación independiente.

## Inventario: qué podía escribir la API al arrancar en v2.24

Las líneas de la segunda columna pertenecen a la copia v2.24 revisada. El [anexo DDL v2.24](pre-despliegue-v2.24.md#anexo-ddl-exacto-de-arranque) conserva el SQL anterior completo; no debe ejecutarse como bloque.

| Operación anterior | Origen v2.24 | Destino o tratamiento en v2.25 |
| --- | --- | --- |
| Historial de inventario: tabla e índices | `app/main.py:34–58` | Migración 01; comprobar existencia, no crear en la API. |
| Dashboard: columnas de productos/ventas; clientes, métricas e índices | `app/main.py:61–95` | Migración 01. |
| Control IA: señales, columnas, FKs, episodios, enlaces, feedback, decisiones, reglas y onboarding, e índices | `app/main.py:98–129,154–252` | Migración 01. |
| Clasificación y ponderación de señales: dos `UPDATE` sin `WHERE` | `app/main.py:130–152` | Migración 03 **opcional** y separada: únicamente diferencias, con valores previos privados para volver atrás. |
| Siete tablas e índices de Copilot; seis altas condicionales de columnas | `app/main.py:255–284` | Migración 01; la empresa de origen nueva es migración 02. |
| Activación de RLS de siete tablas de Copilot y dos de permisos; revocación de grants a PUBLIC y a `anon/authenticated` si existen | `app/main.py:285–310` | Migración 01, con registro de inversas. No se creaban políticas en v2.24 y tampoco se crean ahora. |
| Creación de tablas operativas de agentes y uso del proveedor | `app/main.py:314–322` | Migración 01. |
| Materialización de ventas: lecturas con bloqueo, `DELETE` del agregado y pendientes, `INSERT` agregado y `UPDATE` de estado | `app/main.py:325–326`; `app/shared_sales_materialized.py:50–93,95–121` | Tarea explícita `ventas`, no invocada por el proceso web. Los triggers de la migración histórica v2.10 siguen actuando ante cargas, no ante el arranque. |
| Retención de catálogo/métricas: `DELETE` de registros antiguos | `app/main.py:327–328`; `app/copilot_telemetria.py:186–200` | Tarea explícita `retencion`; incluye purga de chats caducados incluso si el propietario se trasladó. |
| Generación de informes y estudios: persistencia de insights y snapshots | `app/main.py:329–332`; `app/daily_agents.py:22–43,54–57`; `app/agents_service.py:98,281`; `app/agent_studies.py:277,312` | Tarea explícita `agentes`, no invocada por el proceso web. |
| `create_all`, semilla e inserciones de demostración, reparación automática del UID administrativo | `app/main.py:352–371`; `app/seed_data.py:53–316` | PostgreSQL presupone esquema base aprobado. La demo solo se permite para SQLite de desarrollo, nunca se copia a producción. Se retiró la reparación automática de identidades. |
| Columna de contexto empresarial, tres columnas Markdown y sincronización ABC/XYZ (upsert de métricas y estadísticas) | `app/main.py:373–410`; `app/services.py:266–343` | Columnas en migración 01. No hay un recálculo ABC/XYZ automático por reinicio; las operaciones de datos deben realizarse por mantenimiento/cargas explícitas. |

**Comportamiento nuevo:** `app/main.py:30–66` inicia PostgreSQL solo en lectura aun si por error el flag está en `true`; la opción `true` solo arranca demo/tareas en SQLite de desarrollo. `app/arranque_esquema.py:51–97` comprueba objetos en transacción PostgreSQL `READ ONLY`, RLS, permisos efectivos de roles de navegador e inmutabilidad de origen. Sin requisitos, emite aviso técnico por función, no registra filas ni parámetros y devuelve 503 en esa función. `/health` conserva la comprobación de conexión e indica `degraded` si hay funciones bloqueadas; no confundir un HTTP 200 allí con permiso para liberar frontend.

## Aislamiento y modo compatible

- Se guarda la empresa autenticada en `copilot_chats` al crear el chat. La aplicación no la actualiza; los triggers de migración 02 impiden cambiar la empresa de un chat/vista fijada. Enlaces de mensaje, turno y catálogo heredan el ámbito de su chat; la migración comprueba enlaces inconsistentes antes de rellenar. Las métricas conservan empresa propia obligatoria y las vistas fijadas conservan la suya aunque expire el chat original.
- Historial/lista, exportación completa o de mensaje, replay JSON/SSE, aclaración, valoración y `refresh_message_id` requieren propietario **y** empresa. Si la reasignación ya ocurrió se devuelve 404 en el recurso anterior, sin distinguir si existe. Ni siquiera un admin lista chats ajenos por rol. Una vista fijada de la empresa actual solo usa el contrato propio; si el mensaje referido existe en otro ámbito, la vista se excluye. Una vista propia cuyo mensaje caducó puede refrescarse desde su contrato almacenado.
- Durante un turno PostgreSQL se vuelve a verificar la empresa en el servidor (incluido al salir de la reserva) y se usa un bloqueo de lectura compartido sobre la fila del usuario durante el procesamiento: una reasignación simultánea debe esperar. Antes de liberar el turno no se utiliza la empresa enviada por el navegador. Medir en ensayo el tiempo máximo de espera de este bloqueo bajo latencia del proveedor.
- **Compatibilidad sin migración**: no se intenta mapear la empresa de un chat antiguo al usuario actual. Listar, abrir, exportar, crear, enviar, refrescar, reproducir o fijar historial devuelve **503** mientras falte el origen obligatorio o no pasen los controles de ese módulo. No se abre un historial temporal que pueda mezclarse con uno antiguo. Contexto/capacidades/briefing y los demás módulos siguen solo si sus propios objetos y permisos pasan la verificación. Reiniciar tras aplicar el esquema aprobado para refrescar ese diagnóstico.

## Migraciones para revisión

| Orden | SQL propuesto | Reversión |
| --- | --- | --- |
| 01 | [Esquema y accesos](../../../migrations/V2.25_01__esquema_y_accesos.sql) | [Rollback 01](../../../migrations/V2.25_01__esquema_y_accesos.rollback.sql) |
| 02 | [Empresa de origen](../../../migrations/V2.25_02__empresa_origen.sql) | [Rollback 02](../../../migrations/V2.25_02__empresa_origen.rollback.sql) |
| 03, solo si se aprueba | [Reponderación de señales](../../../migrations/V2.25_03__reponderacion_senales.sql) | [Rollback 03](../../../migrations/V2.25_03__reponderacion_senales.rollback.sql) |

No ejecutar la antigua propuesta v2.22. El 01 prepara el delta de tablas/columnas, índices, claves y ACL del arranque; requiere esquema base. El 02 añade la FK, `NOT NULL`, los índices, la comprobación de orígenes y los triggers. Rellena la empresa desde el propietario actual solo si no hay contenido previo o se acredita su origen (telemetría coherente por mensaje o inventario de propietarios revisado). Ante contradicción, enlace incoherente o historial que no se puede atribuir, la transacción **aborta**: reconciliar en una copia antes de ejecutar. No apartar ni borrar datos en la migración.

La estimación de filas y bloqueos depende del inventario real; revisar nulos, historial de traslados, ACL heredadas/de columna y RLS ya existentes, y ensayar tiempos y WAL en copia. Usar DBA separado del proceso web y confirmar que `search_path` apunta al esquema aprobado. El registro privado de reversión guarda solo estructuras y valores necesarios; revisar permisos efectivos de esa copia. Usar inversas en orden 03→02→01 **solo** con nueva aprobación y antes de reabrir escrituras; restaurar grants antiguos puede volver a abrir accesos. Si hubo escrituras nuevas, resolverlas conservando datos y validar restauración; no forzar un rollback a código sin aislamiento. [Documentación de bloqueos PostgreSQL](https://www.postgresql.org/docs/17/sql-altertable.html).

## Verificación y reauditoría

- Backend nuevo desde `requirements.txt` + requisitos de prueba: Python 3.12.8 en Windows, pandas **2.2.3**, reportlab **5.1.3**; `pip check` sin incoherencias. No se confirmó la versión efectiva de Python en Render ni se certifica equivalencia con su Linux.
- Frontend limpio: npm ci (571 paquetes), 31 pruebas de Node, lint y build con `tsc -b`, salida 0. Solo aviso de tamaño de bundle.
- PostgreSQL 17.6 únicamente en loopback, en tres bases desechables independientes. Las pruebas PostgreSQL de arranque, concurrencia, permisos, reversión y reasignación **no se omitieron**. El volcado lógico y las huellas después del rollback coinciden con la foto previa. No se verificaron datos, DDL ni credenciales de producción.
- Resultado de backend: **227 pruebas y 53 subpruebas pasan, 0 errores de colección, 0 fallos, 2 omisiones; 27,17 s, salida 0**. No se configuraron credenciales externas para pytest. Las dos pruebas de modelo/coste `--live` se omiten sin presupuesto real.

| Control | Requisito | Estado | Evidencia verificable | Riesgo |
| --- | --- | --- | --- | --- |
| T2 | Aislamiento en consultas e historial, también tras reasignar | **CUMPLE en QA aislado** | `app/models.py:158–242`, `app/copilot_scope.py:11–43`, `app/routers/copilot.py:348,395,544,812,950,1029,1278,1341`. Regresión de JOIN multiempresa `tests/copilot_eval/test_seguridad_v222.py:27` y la reasignación PostgreSQL en `tests/test_copilot_v225_postgres.py:67`. | Alto |
| T5 | Ninguna escritura al arrancar con flag false; DDL explícito | **CUMPLE en QA aislado** | `app/main.py:30–66`, `app/arranque_esquema.py:51–97`. La prueba PostgreSQL compara catálogo lógico de esquema, `pg_roles`, `information_schema.role_table_grants`, `pg_policies`, ACL/RLS, conteos y huellas de filas; observa las sentencias del lifespan y ensaya la ida y vuelta de los tres scripts. | Alto |
| Bloqueo 1 | No recuperar chats/vistas de A desde B tras reasignación | **CUMPLE en QA aislado** | La prueba cambia la empresa del usuario en la propia base; el historial y vistas previos desaparecen, lista/consulta usan la identidad real de prueba, exportaciones/refresh/replay de A devuelven 404, crear en B funciona y A conserva su empresa. | Alto |
| Bloqueo 2 | Arranque seguro también con esquema antiguo o faltante | **CUMPLE en QA aislado** | Misma prueba con columna ausente y permisos heredados, luego con esquema migrado. PostgreSQL sin efectos; en el incompleto, 503 en historial y otras funciones no afectadas operativas. | Alto |

## Render: lista para revisar, no modificada

| Variable | Valor recomendado para la ventana aprobada |
| --- | --- |
| `ALLOW_SCHEMA_INIT` | `false` |
| `COPILOT_PLANNER_MODE` | `fallback` |
| `COPILOT_SEMANTIC_PLANNER` | Eliminar (preferido) o `true` si se mantiene por compatibilidad. Si coexisten, el modo nuevo prevalece; con solo el booleano en `false` queda apagado. |
| `COPILOT_DECISIONS_ROUTER` | `off` |
| `COPILOT_MODEL_GEN` | `5` |
| `COPILOT_MODEL_FALLBACK` | `gpt-6-luna`; confirmar el valor explícito, sin revelar otras variables. |
| `PYTHON_VERSION` | Confirmar versión efectiva en logs de build y en Environment; si se elige 3.12.8, aún ensayar instalación limpia y suite en Linux para esa versión. No modificarla por inferencia. |

El valor por defecto de Render depende de cuándo se creó el servicio y puede tener override; no se puede deducir de que CI use Python 3.12. [Documentación de Python en Render](https://render.com/docs/python-version). Mantener acceso de analítica solo lectura, credenciales privadas y un DBA distinto del rol web. El plan de retención/ventas/agentes se aprueba fuera del proceso web: en v2.25 no se inicia por `ENABLE_DAILY_AGENT_REPORTS` en la API de producción.

## Orden final — pendiente de aprobación

1. **Backup verificado** antes de tocar nada: restauración aislada, verificar esquema/permisos/historial, tiempos y capacidad de volver. Confirmar versión de Python en Render; repetir instalación limpia y pruebas en su runtime. Antes de aplicar DDL, detener o drenar escrituras de app vieja, sincronizadores y tareas.
2. **Migraciones aprobadas** en orden 01→02 y 03 solo si se aprueba; reconciliar traslados/legacy; verificar ACL/RLS, FKs, trigger, NULL cero y roles app/RO. No dejar el backend antiguo escribiendo sin empresa cuando se cierre el NOT NULL.
3. **Variables de entorno**: revisar/guardar para la siguiente versión, sin reiniciar antes de tiempo el build anterior. [Opciones de Render](https://render.com/docs/configure-environment-variables#setting-environment-variables).
4. **Backend** antes del frontend: verificar que el arranque no escribe, `/health` y los módulos necesarios están operativos, autenticación/RO, y que reenvío de `request_id` no duplica. Si falla, no promover frontend.
5. **Frontend** correspondiente al artefacto aprobado; solo exponer cuando la API nueva sea compatible.
6. **Prueba de humo**: S1, S2, S4, S6, S8 y pregunta planificada de la [matriz v2.24](pre-despliegue-v2.24.md#42-prueba-de-humo-pospublicación-no-ejecutada), con período realmente cargado, métricas contrastadas y sin datos inventados. Confirmar también que usuario B no recupera los recursos de A en una prueba autorizada y con datos controlados. Activar retención/ventas/agentes explícitos una vez revisados y programar el seguimiento de 14 días solo con su aprobación y métricas disponibles.

**Salida de aprobación:** falta confirmar el runtime y los flags activos de Render, reconciliar el historial preexistente en una copia protegida, documentar la programación de retención y aprobar ejecución/reversión. Ningún resultado local autoriza publicar ni afirma el estado efectivo de producción.

### Ensayo adicional con el respaldo verificado

Se restauraron `public` y `auth` en PostgreSQL aislado de loopback y se
ejecutó únicamente en esa copia la secuencia 01 → 01b → 02. La migración
opcional 01b apartó los 2 chats acordados y sus 6 mensajes, sin asignarles
una empresa por inferencia. El recuento final de chats sin empresa fue 0.
La reversión 02 → 01b → 01 devolvió ambos chats y sus 6 mensajes. Esto no
valida que las filas de la base en vivo no hayan cambiado desde el respaldo;
confirmar el inventario exacto antes de aplicar y mantener pausadas las
escrituras durante la ventana.
