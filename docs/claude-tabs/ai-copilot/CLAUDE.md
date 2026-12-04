# AI Copilot

## Estado local · 03/12/2026 · v2.25 (sin desplegar)

- Verificado `AiCopilot.tsx` y `app/routers/copilot.py`: chats creables, renombrables y eliminables; conversación exportable a PDF/XLSX/CSV mediante `/copilot/chats/{chat_id}/export`.
- La exportación de datos de un mensaje es independiente de exportar la conversación. Conserva contexto de negocio, selector de documentos LibrerIA, capacidades y modelo elegido.

Índice común: [pestañas del sidebar](../README.md). Las notas siguientes conservan el historial de decisiones del módulo.

Hereda las normas de `CLAUDE.md` de la raíz, especialmente el versionado obligatorio.

## Actualización v2.25 — empresa de origen y arranque de solo lectura

- En PostgreSQL el proceso web no ejecuta DDL, cambios de permisos, backfills
  ni trabajos de escritura al iniciar. Comprueba esquema y acceso en una
  transacción de solo lectura; si falta un requisito, registra el nombre de
  la función deshabilitada, devuelve 503 en ese módulo y mantiene disponibles
  los módulos independientes que sí pasan. La inicialización automática se
  limita a SQLite de desarrollo con `ALLOW_SCHEMA_INIT=true`.
- Cada chat guarda el ID de empresa de origen y usuario propietario. Historial,
  descargas, recuperación de turnos, refresh, acciones, valoración y vistas
  aplican ambos. No se listan chats de otros usuarios ni siquiera para un
  administrador. Reasignar un usuario no mueve sus chats ni vistas previas.
  Los mensajes, turnos y preguntas del catálogo heredan el origen del chat.
- Modo compatible: con la columna ausente, nullable o sin verificación de
  permisos/RLS e inmutabilidad en PostgreSQL, el historial y los turnos
  persistentes no se abren ni se crean. Las capacidades, el contexto y el
  briefing son independientes si pasan sus propias comprobaciones.
- Las migraciones v2.25_01, _02 y _03 y sus reversas quedan pendientes de
  aprobación. No se reasigna al propietario actual ningún historial sin
  evidencia de origen o revisión acreditada. El mantenimiento de retención,
  ventas e informes queda fuera del proceso web.
- Dependencias directas fijadas, incluido pandas 2.2.3 y reportlab 5.1.3.
  Verificación local y condiciones aún pendientes de Render en el
  [informe de predespliegue v2.25](../../../tests/copilot_eval/reports/pre-despliegue-v2.25.md).

## Actualización v2.21 — capacidades locales del Copilot

Estas seis partes se trabajaron con una sola versión de aplicación: **v2.21**. Los números de objetivos de la auditoría identifican controles, no versiones publicadas.

### Evaluación y telemetría

- El [banco de evaluación](../../../tests/copilot_eval/golden.yaml) tiene 127 casos y 137 turnos representativos en español; no se extrajeron conversaciones privadas. Ejecuta el router real contra SQLite en memoria con una empresa ficticia adicional para comprobar el alcance de las cifras. La fecha del parser se fija al 30/11/2026. Las expectativas no se aprenden de la respuesta observada.
- Líneas base: [v2.13, b27c2cf](../../../tests/copilot_eval/reports/v2.13.md) y [v2.20, 1ddec37](../../../tests/copilot_eval/reports/v2.20.md). Son revisiones históricas extraídas sin cambios. Las discrepancias son resultados del banco; no se corrigió el parser ni se cambiaron los perfiles.
- Ejecutar con `python -m pip install -r requirements.txt -r tests/copilot_eval/requirements.txt` y `python -m pytest -q tests/copilot_eval --informe-copilot copilot-offline.md`. El flujo CI impone menos de cinco minutos en el paso de evaluación. `--live` permite medir con el proveedor y los mismos datos ficticios; necesita `OPENAI_API_KEY` en el entorno, consume cuota y no carga `.env`. No emplea OpenAI Evals ni juez narrativo. Para repetir contra una extracción histórica, indicar `COPILOT_EVAL_SOURCE` y `COPILOT_EVAL_REVISION`.
- `COPILOT_MODEL_FALLBACK` pasa a `gpt-6-luna` por defecto. Se verificó el identificador en el catálogo oficial y con la clave local del proyecto mediante la API de modelos (no se enviaron prompts). Confirmar que Render usa una clave con el mismo acceso y que su variable no sigue forzando GPT-4o. Únicamente se reintenta un error explícito de disponibilidad o permisos del modelo, no cuota, red ni un parámetro inválido. Los tres perfiles no cambian.
- `copilot_turn_metrics` guarda la ruta, modelo devuelto por el proveedor, esfuerzo, tokens de entrada/cacheados/salida, tiempo del servidor hasta guardar el resultado, y tiempo desde el envío hasta que el navegador renderiza tarjetas (sin tarjeta o con pestaña no visible, queda vacío). El indicador de reformulación es heurístico: pregunta parecida o corrección explícita en el mismo chat dentro de 60 s; no equivale a fallo confirmado. No contiene texto de preguntas ni resultados. La opinión es opcional, con motivos de lista cerrada, y solo el dueño del chat puede guardarla. Las respuestas anteriores sin telemetría no tienen valoración.
- Las preguntas que llegan a la orientación por falta de reconocimiento se guardan en `copilot_preguntas_no_reconocidas` con texto cifrado, fecha y hash con clave del usuario. Activar solo con `COPILOT_CATALOG_KEY` aleatoria en el servidor (mínimo 32 caracteres), separada de JWT y nunca en frontend; si no se configura, no se duplica texto del chat. No es anonimización. No se envía al proveedor desde el catálogo ni se expone por API pública.
- Creación aditiva en `ensure_copilot_schema`; PostgreSQL retira acceso directo a roles web y activa RLS. El backend usa su conexión de escritura; no se conceden permisos a la conexión analítica. La purga de métricas y catálogo se ejecuta al arrancar y cada hora con corte de 30 días. No publicar ni ejecutar el arranque en producción sin aprobación y validación de los permisos del rol de escritura.

### Modelos configurables y comparación GEN=5/6

- `COPILOT_MODEL_GEN=5` (por defecto) conserva GPT‑5.6 y Chat Completions para la narración; `6` activa Responses API para ese texto. El planificador, cuando está habilitado, usa su propia llamada tipada a Responses. Las herramientas de negocio y SQL se ejecutan localmente desde el backend.
- Con GEN=6: Luna usa `gpt-6-luna/low`; Terra, `gpt-6.2-sol/medium`; Sol, `gpt-6.2-astra/high`. Los ajustes son exclusivos del servidor: `COPILOT_LUNA_MODEL`/`COPILOT_LUNA_EFFORT`, y equivalentes para `TERRA` y `SOL`. El navegador no envía IDs de modelos. Responses elimina muestreo y logprobs de esta ruta; una configuración `none` incompatible se normaliza a `medium`.
- GEN=6 coloca instrucciones, diccionario y catálogo genérico al principio, sin evidencia comercial. Ante cambios de empresa o versión del diccionario usa otra `prompt_cache_key`. La tasa de caché se obtiene de `copilot_turn_metrics`: tokens cacheados / tokens de entrada, o porcentaje de turnos que tienen algún token cacheado. La clave no garantiza un acierto. GEN=5 conserva la configuración anterior para que sirva de control.
- GEN=6 usa `store=false` por defecto. `COPILOT_PERSIST_REASONING=true` lo habilita explícitamente para narración analítica sin archivos de LibrerIA y solo en el mismo chat/propietario/empresa. Guarda una referencia interna en el turno, conserva un máximo de tres respuestas en cadena y reinicia si cambia el alcance, el modelo, el esfuerzo o el prefijo, o si la referencia caduca. Actualizar un informe desde el historial no continúa la cadena. Se verificó `all_turns` con los tres IDs predeterminados en peticiones sin datos. El contrato de filtros, período y consultas sigue resolviéndose localmente; cada narración recibe evidencia fresca.
- No habilitar almacenamiento remoto de datos reales sin revisar la [retención del proveedor](https://developers.openai.com/api/docs/guides/your-data#v1responses): `store=true` tiene su propia retención y borrar un chat local no elimina automáticamente la copia del proveedor. No se activó en producción.
- Para reproducir la comparación, ejecutar `COPILOT_MODEL_GEN=5` y `6` por separado con `python -m pytest -q tests/copilot_eval --live --pausa-live 2.1 --informe-copilot <destino>`. El banco usa el perfil predeterminado Terra en ambos modos. La pausa evita presionar artificialmente el proveedor y se excluye de las latencias. Todos los datos son sintéticos; se mide texto, no un juez LLM ni usuarios reales.
- Decisión de la [comparación live](../../../tests/copilot_eval/reports/comparacion-gen5-gen6.md): conservar GEN=5. GEN=6 empató en 74/137 contratos o conductas exactos, bajó de 95,67 % a 94,50 % en conciliación y elevó el p95 total 28,11 %, frente a un máximo permitido de 15 %.

### Streaming y recuperación del turno

- `POST /copilot/chat/stream` admite el mismo contrato que `POST /copilot/chat`, exige `request_id` y comparte su procesamiento, límite y persistencia. Acepta `refresh_message_id`: la actualización genera una respuesta nueva pero no sobrescribe la anterior. Al repetir un turno concluido se devuelve solo `done` con el resultado persistido, sin consultar de nuevo datos o IA. El cliente no conserva un cursor SSE: recupera la respuesta definitiva por el identificador original.
- El servidor emite `interpretation` al resolver el contrato; `block_started`, `block_done` o `block_failed` cuando se ejecuta cada bloque; `cards`, `table` y `chart` a partir de proyecciones firmadas generadas por el backend. No se publica una comparación antes de validar cobertura y coherencia. Una consulta sin datos no se marca como error ni se convierte en cero. Mensajes de mantenimiento SSE son comentarios de conexión, no progreso.
- `narrative_delta` transmite el texto que emite el proveedor, nunca su razonamiento. La interfaz lo distingue del resultado guardado y no habilita exportaciones para resultados parciales. El dossier conserva su comprobación de evidencia: `evidence_check` avisa al empezar y sustituye la narración rechazada por el informe determinista. No se simula la validación en rutas que no la ejecutan. `done` se emite después de guardar y se usa como versión definitiva en todos los casos.
- Si falla el canal, el navegador repite el POST JSON con el mismo identificador. Si la reserva está procesándose, consulta el resultado por el identificador del turno con permiso del dueño. Un conflicto por contenido diferente no se usa para recuperar otro resultado. Si se corta el SSE, su worker libera la conexión de autenticación y termina el turno con su propia sesión. La cola de eventos es acotada; el evento final es autocontenido.
- Presentación incremental en `AiCopilot.tsx` con `aria-live="polite"` para el estado, animación condicionada a la preferencia del usuario y medición de la primera tarjeta cuando entra en pantalla. El test ASGI comprueba la primera **emisión** antes de 2,5 s p50; el tiempo real de pantalla a través de navegador y proxy se verifica con la telemetría `primera_tarjeta_ms` antes de dar producción por validada.
- `COPILOT_NARRATIVE_TIER=fast` es un experimento opcional, solo para la narración con GPT‑6.2 Sol (GEN=6). [Medición live](../../../tests/copilot_eval/reports/fast-narracion.md): en ocho turnos por modalidad, el p95 del primer texto bajó de 3,46 s a 2,42 s; el coste estimado medio subió de USD 0,001202 a USD 0,002553. No se activa por defecto. El nivel efectivo y el coste estimado quedan en `copilot_turn_metrics`. Consulta las tarifas del proveedor antes de repetir la evaluación.
- Sin despliegue. Antes de publicar: validar el SSE a través del proxy real, probar la recuperación desde el navegador y aprobar explícitamente las columnas aditivas de telemetría al arrancar PostgreSQL.

### Planificador semántico

- La ruta rápida sigue siendo el parser: métricas y períodos reconocidos, comparativas fiscales, agrupaciones, rankings, inventario/ABC, seguimientos del parser, resumen fiscal y señales verificadas. No se llama al planificador si esa ruta devuelve un contrato utilizable. Las aclaraciones concretas se conservan; la elección entre comercial asignado y de factura se ofrece como botones. Con un contrato previo del planificador, un seguimiento que el parser no puede conservar fielmente vuelve al planificador.
- En v2.21 el respaldo era experimental y se habilitaba con `COPILOT_SEMANTIC_PLANNER=true`; v2.24 sustituye esa configuración. Se envían a Responses API la pregunta, fecha de Madrid, calendario fiscal desde mayo, último día registrado y el contrato previo reducido (sin valores de filtros heredados ni resultados). Se usa `store=false`. No se entregan filas, cifras, catálogos privados, contexto de negocio, adjuntos ni historial libre.
- [El compilador](../../../app/copilot_compiler.py) genera el JSON Schema estricto desde el diccionario de código y modelos Pydantic. Puede exportar también los enumerables internamente para una empresa autorizada; no existe un endpoint público de catálogos. Los filtros se validan en su catálogo de empresa. Una coincidencia dudosa ofrece candidatos y nunca se selecciona sola. Las opciones de catálogo están ligadas al turno, chat y propietario; el backend recompila la selección confirmada sin pedirle otra interpretación al modelo.
- El planificador no produce ni tiene acceso a SQL. El backend usa exclusivamente las plantillas parametrizadas y el `empresa_id` autenticado. Valida tipos y coherencia y da un único reintento con códigos de error saneados. Si faltan datos de la pregunta, pide una aclaración; si la combinación no está soportada (p. ej. exclusiones, listas de varios valores, clientes activos fuera del dossier o un orden no soportado), lo indica sin calcular un sustituto que cambie el significado.
- Un seguimiento usa `null` para conservar lo anterior, una lista vacía para limpiar los filtros o agrupaciones y cambios explícitos por dimensión. El servidor calcula el diff y emite `intent_diff`. La aclaración se emite como `clarification` y persiste para el dueño con el resultado definitivo. Los KPI planificados se presentan directamente desde sus filas de evidencia; una comparación con cobertura no verificada no muestra una variación aceptada como definitiva.
- El contrato compilado se guarda como contexto de chat y en el artefacto firmado del resultado. «Actualizar» vuelve a ejecutar ese contrato, con sus ventanas originales y los datos disponibles en ese momento; no se vuelve a llamar al planificador. La descarga sale de la evidencia guardada, no de la prosa. Sin tablas, permisos ni migraciones adicionales para este cambio.
- [Banco ampliado](../../../tests/copilot_eval/golden-planner.yaml): 40 preguntas sintéticas que el parser no resolvía, y pruebas separadas de seguimiento, rechazo de SQL, aclaración, aislamiento, reintento y actualización. Offline: `python -m pytest -q tests/copilot_eval/test_planner.py --informe-planificador planificador-offline.md`. Real: añadir `--live -k golden`; requiere `OPENAI_API_KEY` y sólo envía el banco ficticio. [Resultados y decisión](../../../tests/copilot_eval/reports/planificador-semantico.md). El flag queda desactivado; la ampliación es una muestra de rescate, no una prueba de calidad de todo el tráfico.

### Perfil Auto y Decisions

- Contrato contrastado el 03/12/2026 en la [referencia oficial](https://developers.openai.com/api/reference/resources/decisions/methods/create), la [guía de Decisions](https://developers.openai.com/api/docs/guides/decisions) y el [historial de cambios](https://developers.openai.com/api/docs/changelog). `POST /v1/decisions` salió de beta el 22/10/2026 y admite `gpt-6-luna`. El cuerpo usa `model`, `input` y `questions`. Acepta 1–400 preguntas: `predicate` (probabilidad), `choice` (2–255 opciones únicas, elección, confianza y probabilidades) y `score` (2–10 niveles). Las respuestas están en `answers` en el mismo orden y pueden incluir `refusal`. El precio estándar es USD 0,10 por millón de tokens de entrada sin caché, 0,01 por lecturas de caché y 0,125 por escrituras de 30 min; sin cobro por salida. Pueden aplicar recargos regionales o de contexto largo. No hay un SLA de 150 ms para la aplicación.
- [Clasificador](../../../app/copilot_router.py): hace una petición por turno Auto con dos `choice` (ruta y complejidad) y dos `predicate` (seguimiento y aclaración). Solo recibe la pregunta y metadatos estructurados del contrato, sin valores de filtros, filas, documentos ni contexto libre. El servidor aplica la recomendación de perfil con confianza ≥0,65; ante baja confianza, rechazo, saturación, error o plazo total de 400 ms usa Terra. La clasificación es consultiva: el parser y el planificador vigente deciden qué se puede calcular, y una predicción nunca autoriza consultas ni inventa aclaraciones.
- Auto es la opción inicial si el usuario no ha guardado otra en ese navegador. No cambia la preferencia predeterminada de clientes antiguos de la API. El resultado muestra el perfil aplicado. «Repetir con análisis profundo» usa `refresh_message_id` y Sol. Cuando Luna no supera la comprobación de evidencia o no reconoce una consulta analítica soportada, se ofrecen Terra y Sol; no se ejecuta una escalada automáticamente. Una repetición respeta la cuenta, el chat, el contexto y el contrato firmado si existe; se guarda como un nuevo resultado. Un KPI determinista puede quedar igual con otro perfil.
- La escalada en producto inicia otra petición y no reutiliza una cadena de un modelo distinto ni una narración rechazada. [Experimento sintético](../../../tests/copilot_eval/reports/decisions-escalada-live.md): cambiar de low a medium en el mismo GPT‑6 Luna conservando `previous_response_id` funcionó, pero no mejoró la mediana en tres pares (1.039 ms encadenada, 697 ms nueva). No se activa un cambio de esfuerzo en cadenas reales.
- `copilot_turn_metrics.decision_router` guarda etiquetas, confianza, tiempo, perfil, coste conocido y resultado observado, no texto ni cifras de negocio. El botón «Informe semanal de enrutado» descarga una ventana móvil de siete días; también `GET /api/v1/copilot/router/informe-semanal` devuelve JSON. Solo administrador de su empresa y sin envío programado. La columna es aditiva al arranque; no se habilita ni aplica en producción sin aprobación.
- **Sin activar Decisions: `COPILOT_DECISIONS_ROUTER=false`.** [Golden set real de 177 turnos](../../../tests/copilot_eval/reports/decisions-golden-live.md): 31/33 rutas exactas cuando llegó una respuesta válida, pero 31/177 contando abstenciones; p95 de espera 395 ms. No pasa el 92 % global ni el presupuesto de 300 ms. [Comparación de coste y latencia](../../../tests/copilot_eval/reports/decisions-coste-live.md): ocho pares Auto/Terra, siete Auto con coste de Decisions desconocido por timeout; no confirma que Auto cueste lo mismo o menos. No hay despliegue. Para repetir: `python -m pytest -q tests/copilot_eval/test_decisions.py -k banco_decisions --live --informe-decisions decisions.md`.

### Exploración visual

- Las filas guardadas de familia, sección, cliente y SKU y las barras con una correspondencia única abren las mismas opciones: detalle compatible, mismo tramo del FY anterior y evolución mensual. «¿Por qué ha cambiado?» usa el puente existente de precio, volumen y mix cuando admite exactamente los filtros; si no, se explica por qué no está disponible. Ese puente separa efectos aritméticos, no demuestra causas. Los menús permiten entrar por teclado y cerrarse con Escape. Las tablas muestran hasta 50 filas interactivas por bloque; una etiqueta de gráfico ambigua no ejecuta nada.
- El navegador envía un identificador de acción y de respuesta con un `request_id` nuevo. El servidor autoriza al propietario, comprueba empresa y chat, lee solo el resultado firmado y reconstruye el contrato modificado con el compilador. El texto se genera en el servidor (p. ej. «Detalle por SKU de familia Portátiles»), no se interpreta. Se conservan las ventanas y los filtros no modificados. Los filtros aparecen como chips; quitar uno vuelve a ejecutar el contrato sin ese filtro. Los resultados sin contrato compatible o con filtros que no se pueden conservar íntegros no ofrecen un recálculo aproximado.
- Hasta tres sugerencias pueden sustituir los seguimientos genéricos. Los candidatos se derivan de filas/evidencia guardadas: caída y subida verificadas dentro de lo mostrado, top 3 con más de la mitad del total firmado, y bloque fallido que tiene una plantilla compatible. GPT‑6 Luna puede ordenar y elegir entre redacciones permitidas (`COPILOT_SUGGESTION_LUNA`); recibe únicamente IDs, categorías y variantes, sin nombres ni cifras. Una salida inválida o un fallo del proveedor mantienen las sugerencias deterministas. El timeout por defecto es de 1,2 s (`COPILOT_SUGGESTION_LUNA_TIMEOUT`); el esquema se verificó con una llamada real de tres candidatos ficticios, que tardó 3,13 s con plazo ampliado.
- Al entrar, «Desde tu última visita» muestra hasta tres señales nuevas y activas de Control IA, ordenadas por impacto estimado en euros. Comprueba el evidence bundle de la señal y cita la evidencia [e1]; el botón «Analizar» abre un turno del Copilot con el mismo origen verificado, no una inferencia de causa. Requiere acceso a Control IA y se puede desactivar por usuario y empresa. La primera visita cubre los siete días previos.
- «Fijar respuesta» guarda el contrato, no las filas ni la narración. Las vistas fijadas se administran desde el panel de historial y se actualizan con `refresh_message_id` y la ID de la vista, aun si el chat original ya caducó. El refresco conserva las fechas guardadas y consulta los datos disponibles en ese momento; no desplaza automáticamente el período. Límite: 30 vistas por usuario y empresa.
- `copilot_turn_metrics` registra `origen_turno` y la empresa del turno. El informe semanal existente muestra el porcentaje de turnos completados con origen conocido que se iniciaron con una acción visual verificada, una señal o una vista fijada. No atribuye clics al texto escrito o a sugerencias antiguas que solo enviaban texto. Las nuevas tablas de preferencias y vistas son privadas y aditivas; no se han aplicado en producción.
- Verificación: `npm run test:copilot` en frontend y `python -m pytest -q tests/copilot_eval/test_interacciones.py` en backend. Incluye teclas, selección de barras, mutación por SSE/JSON, deduplicación, autorización, tres señales verificadas, vista tras caducidad de origen y medición de clics.

## Actualización v2.22 — seguridad

- **T1 · Exportación histórica.** Se usa primero la evidencia firmada ya guardada. Si solo existe una referencia histórica, se ejecuta la plantilla registrada por ID, versión y huella SHA‑256 del SQL canónico, nunca el texto del mensaje. La compatibilidad con marcadores antiguos se limita a las huellas conocidas en `app/copilot_query_registry.py`. La empresa se toma de la sesión autenticada y los parámetros de período se validan. Si no hay coincidencia, se ofrece «Regenerar con datos actuales»: crea otro turno con la pregunta original, sin alterar el histórico. Si la pregunta no está disponible, se pide reenviarla. Se eliminó `generate_sql`.
- **T2 · Clientes por empresa.** Los JOIN de ventas con clientes usan `app/sql_scope.py`: el producto y el cliente deben pertenecer a la empresa autenticada. Una referencia cruzada no aporta identidad ni cuenta como cliente. Con LEFT JOIN, el importe del producto propio puede seguir en el total bajo «sin identificar». La protección está en la plantilla, no en un reemplazo posterior. El control de empresa independiente del propietario del chat queda pendiente: [migración separada](../../../migrations/V2.22__copilot_empresa_pendiente.sql) y [procedimiento para reasignaciones](../../../migrations/README.md). No reasignar cuentas con historial hasta reconciliar el origen.
- **T4 · Privacidad de diagnósticos.** Los errores SQL y del proveedor se registran con tipo, código SQLSTATE cuando existe, correlación y huella de plantilla cuando está disponible. No se registran sentencias, parámetros, prompts, evidencia, respuestas ni trazas de esas excepciones. El texto libre que escribe el usuario puede contener datos sensibles: el catálogo de preguntas no reconocidas conserva el cifrado y la purga a los 30 días; no se copia al log ni se considera anonimizado.
- Validación y límites: [reauditoría T1/T2/T4](../../../tests/copilot_eval/reports/reauditoria-seguridad-v2.22.md). No se conectó a producción, no se desplegó y la migración no se ejecutó.

## Actualización v2.23 — calidad de contratos y experiencia

- El [runner del planificador](../../../tests/copilot_eval/test_planner.py) distingue exacto, aclaración/no implementado sin ejecutar y discrepancia ejecutada. Publica el diff campo a campo por turno. La conciliación de cifras se informa aparte; no acredita el contrato.
- PL37: el informe histórico confirmó una discrepancia ejecutada, pero no guardó el contrato observado. La ruta ahora verifica los anclajes inequívocos de un puente explícito: tipo, métrica monetaria, dimensión solicitada y los dos meses cuando se piden como tramos completos. Un plan contradictorio recibe un único reintento; si no se corrige, se pide aclaración sin ejecutar.
- Los resultados planificados muestran «Interpreté» encima de las cifras. «No era esto» prepara la reformulación sin reenviar la consulta ni sustituir un borrador activo. Guarda una señal booleana por turno, solo para su propietario y empresa; no guarda otro texto libre ni requiere cambios de esquema.
- El parser nativo y el compilador resuelven filtros contra el mismo catálogo de empresa. Las coincidencias no exactas se confirman con botones, nunca por aproximación automática. Con similitud inferior a 0,72 no se propone el candidato; un valor inexistente no equivale a un valor válido sin ventas.
- Si falta o falla el narrador, se muestra un resumen determinista de la evidencia. La razón técnica se registra en los logs saneados y en los metadatos privados del turno. Las filas, cifras y exportaciones no dependen de la narración.
- [Reauditoría v2.23](../../../tests/copilot_eval/reports/reauditoria-calidad-v2.23.md) y [resultado offline por turno](../../../tests/copilot_eval/reports/planificador-v2.23-offline.md). Sin despliegue. Los experimentos live no se repitieron para esta revisión y los flags conservan sus valores.

## Actualización v2.24 — activación medida del planificador y Auto

- **Planificador: `COPILOT_PLANNER_MODE=fallback` por defecto.** GPT‑6 Luna con esfuerzo `low` y diccionario completo obtuvo 39/40 y 40/40 exactos, cero discrepancias ejecutadas y p95 de 1,716 y 1,785 s. El banco principal local conservó los 89 turnos que ya devolvían resultado nativo, sin llamar al planificador para ellos. La variante de diccionario reducido ahorró entrada, pero ejecutó un contrato discrepante y no se adopta. El modelo medido se aplica al respaldo, no a la narración ni al selector de usuario.
- `off` impide nuevas llamadas; `always` es un modo experimental que intenta planificar preguntas analíticas aunque el parser resuelva, sin volver a interpretar contratos guardados o confirmados ni llamadas de rutas especiales. Durante v2.24, si no se define el modo nuevo, el booleano anterior explícito `true` conserva el respaldo y `false` conserva el apagado. El modo nuevo prevalece; un valor inválido se interpreta como `off`. Esto no cambia las variables ya definidas en producción.
- **Auto conserva Terra: `COPILOT_AUTO_PROFILE_MODE=terra`.** La opción `contract` aplica Luna a KPI simple sin comparación, Terra a desgloses/rankings/series/comparaciones y Sol a gerencial, puente y al menos tres bloques. El enrutado local acertó 94/177 etiquetas de ruta, frente a los 31/177 históricos de Decisions: no alcanza el 90 %. El perfil explícito del usuario no cambia.
- **Decisions: `COPILOT_DECISIONS_ROUTER=off`.** `shadow` hace una petición paralela para Auto sin aplicar el resultado y sin esperar desde el turno. Registra el tiempo real y, cuando se pudo observar, si reutilizó la conexión; la actualización de métricas es posterior al guardado. `on` conserva la opción experimental con plazo total de 400 ms. Mantener `off` por defecto: seis pares sintéticos de una pregunta frente a cuatro no demuestran cobertura del banco ni un menor tiempo típico.
- Se agotó el presupuesto de 320 turnos sintéticos: **GEN=5 permanece por defecto**; no se compararon los perfiles opcionales GEN=6. [Informe y reauditoría v2.24](../../../tests/copilot_eval/reports/v2.24.md). Sin despliegue ni migración.

## Historial de capacidades anteriores

### v2.15 — interfaz, recuperación e informes

- Los informes abren por el resumen. Las tarjetas de resultados incluyen las fechas efectivas y el ejercicio fiscal (empieza en mayo). Los períodos del mismo ejercicio se distinguen por sus fechas en tablas y gráficos principales. En escritorio se puede plegar el historial; en móvil las tablas se desplazan en su propio recuadro.
- Los borradores se conservan por conversación mientras la pestaña sigue abierta. Si falla un envío, la pregunta permanece visible y se puede editar como copia o reintentar sin crear otra pregunta. Volver a ejecutar una consulta completada sí crea una consulta nueva. El indicador solo anuncia que está esperando una respuesta, sin simular etapas.
- `POST /copilot/chat` admite `request_id` (UUID). El servidor guarda una única pregunta por usuario y solicitud, y devuelve su respuesta guardada si ya existe. Un turno sin respuesta se puede recuperar desde el historial. `copilot_turns` se crea de forma aditiva al iniciar el backend con la conexión de la aplicación; no requiere permisos nuevos en `DATABASE_RO_URL`. Desplegar el backend antes que el frontend para activar la protección frente a duplicados.

### v2.18 — lectura administrada del historial

- Los administradores pueden leer los chats recientes de usuarios no administradores de su propia empresa. Estos chats se mezclan en la lista habitual y muestran su nombre (por ejemplo, «Gerencia»). No se pueden responder, editar, borrar, repetir ni exportar desde esa vista. Sigue aplicándose la ventana de 30 días y el listado conserva su límite de 100 chats. Se excluyen otros administradores y otras empresas.
- El backend es la vía de acceso al historial. En PostgreSQL, el arranque retira el acceso directo a `copilot_chats`, `copilot_messages` y `copilot_turns` de `PUBLIC`, `anon` y `authenticated`, y activa RLS en esas tablas. El rol de la conexión de escritura debe poder administrarlas. Verificar los accesos del dueño y del administrador tras desplegar.

### Resultado analítico guardado — base del worktree

- Las respuestas analíticas nuevas incluyen un resultado versionado y firmado: métrica, unidades, filtros aplicados, ventanas fiscales, último dato observado cuando lo devuelve la consulta, estados por bloque, indicadores y series del gráfico. El texto explicativo se conserva aparte y no es la fuente de las tablas o los archivos.
- Excel, PDF y CSV se construyen desde ese resultado, sin volver a ejecutar la consulta. Excel conserva las celdas numéricas; PDF muestra euros sin decimales; CSV tiene una fila por campo de cada registro y conserva el bloque, la unidad y el estado. El historial antiguo sigue leyéndose; si un mensaje previo conserva solo SQL, se aplica el control de plantillas de v2.22: descargar desde una plantilla conocida o regenerar.
- `POST /copilot/chat` con `refresh_message_id` reutiliza la pregunta original, su contexto analítico anterior y su configuración, recalcula con los datos actuales y guarda una respuesta nueva. Mantiene la protección por usuario/conversación y `request_id`; no sobrescribe el resultado anterior. `structured=true` expone únicamente la vista pública, sin el contenido de las marcas firmadas.
- En la auditoría A–C se unificó la selección de tarjetas para pantalla y archivos (incluida la variación y sus unidades). Se aceptan series e indicadores autenticados por el servidor. Los reintentos usan el contexto analítico del primer envío y no sustituyen el de un turno posterior completado. La lectura del chat no depende de la disponibilidad del contexto global ni de las sugerencias de inventario.

## Historial v2.01 — perfiles Luna, Terra y Sol

- El selector presenta tres perfiles con nombres y objetivos explícitos: **Luna** (`gpt-5.6-luna`, razonamiento `none`) para consultas frecuentes; **Terra** (`gpt-5.6-terra`, `medium`) para análisis equilibrado y predeterminado; y **Sol** (`gpt-5.6-sol`, `high`) para análisis complejos.
- Los perfiles se resuelven exclusivamente en `app/copilot_service.py`; el navegador en v2.01 enviaba `luna`, `terra` o `sol`; v2.21 añadió Auto. Durante el despliegue se normalizan los valores heredados `fast`, `thinking` y `ultra_thinking` para no romper una pestaña en caché.
- Si una cuenta no tiene acceso a un perfil, el servidor solo usa `COPILOT_MODEL_FALLBACK` (entonces `gpt-4o`; sustituido en v2.21) ante un error explícito de modelo o permisos y registra el modelo efectivo; no oculta fallos de red ni de cuota con reintentos.
- Luna conserva respuestas concisas. Terra y Sol habilitan el dossier analítico para consultas gerenciales sobre ventas y rentabilidad, sin modificar consultas parametrizadas, límites, exportaciones ni aislamiento por `empresa_id`.

- Ruta: `/copilot`; componente: `frontend/src/pages/AiCopilot.tsx`; API: `app/routers/copilot.py`; lógica: `app/copilot_service.py` y `app/copilot_orchestrator.py`.
- Todos los perfiles deben responder desde los mismos datos verificados.
- Las consultas semánticas frecuentes se resuelven de forma determinista y parametrizada. Se ejecutan solo plantillas de confianza, de lectura y con `empresa_id`. El modelo no genera SQL.
- El parser debe conservar el contexto en aclaraciones: métrica, período, agrupación, filtros y comparación. Admite fechas explícitas, año fiscal, últimos N días y meses escritos/abreviados, incluidos rangos entre años.
- Terra y Sol deben producir análisis de negocio con importes, comparación, impulsores por familia/marca/sección y Top 5 SKU cuando proceda. Evitar lenguaje genérico e inferencias causales no demostradas.
- Los mensajes están persistidos hasta 30 días en `copilot_chats` y `copilot_messages`; `creado_en` se guarda en UTC y se visualiza como `HH:mm dd-MM-yyyy` en local.
- Las marcas ocultas de exportación, tarjetas métricas y seguimientos clicables no deben exponerse en texto. Mantener exportación CSV/XLSX autorizada solo desde el mensaje correspondiente.
## Actualización v1.25

Cuando el Copilot o Cerebro del Negocio consuma hallazgos de Control IA, debe citar su evidence bundle verificado; no debe pedir al LLM que los calcule ni que invente explicaciones.

## Actualización v1.28 — herramientas compartidas

- `app/copilot_business_tools.py` es la única capa de herramientas de lectura compartida con Control IA: buscar señales, puente precio/volumen/mix y serie temporal usan consultas parametrizadas.
- Inyectar el diccionario semántico relevante antes de interpretar una pregunta. El catálogo de consultas validadas existente actúa como few-shot dinámico; no sustituirlo por SQL generado libremente.

## Actualización v1.29

`descomponer_variacion` devuelve el puente de precio, volumen y mix de SKU, además de los cinco clientes que más explican la variación por entidad.

## Actualización v1.30

El módulo no mantiene un catálogo de herramientas decorativo: las funciones compartidas se invocan desde las rutas deterministas reales del Copilot.

## Actualización v1.31

- Las respuestas gerenciales de Thinking usan ventanas comparables de igual duración, muestran sus fechas y ordenan el contenido como resumen, impulsores, movimientos, ABC, acciones y calidad.
- El frontend presenta KPI en tarjetas y las tablas Markdown con bordes, separación, ancho útil y desplazamiento horizontal. Mantener `copilot-markdown` al cambiar el renderizador.
- Limitar el cuerpo a hallazgos que cambien una decisión. No repetir tablas en prosa ni atribuir ventas negativas a precio, inventario o demanda sin evidencia adicional.

## Actualización v1.35

- Un desglose mensual devuelve en una sola consulta ventas netas, unidades, margen, MGD, SKU con venta, fecha mínima y fecha máxima de cada mes.
- La salida mensual es determinista: separa ejercicios fiscales, muestra cobertura por fila, suma las métricas y declara el último día real con datos. No permitir tablas con `N/D` si existen ventas diarias.
- El parser admite días expresados con meses naturales y no confunde `número de SKU con venta` con un filtro de artículo.

## Actualización v1.43

- La carga inicial recupera historial, contexto de negocio y capacidades en un único flujo; evita carreras entre el saludo y la disponibilidad de inventario.
- Los gráficos embebidos, errores de carga y componentes Markdown deben permanecer tipados y accesibles. No introducir `any`, bloques `catch` vacíos ni fondos clicables sin semántica de botón.
- Mantener identificadores locales estables con `crypto.randomUUID()` cuando la API todavía no haya devuelto un identificador persistente.

## Actualización v1.48 — interfaz Apple UI

- La presentación de AI Copilot usa superficies blancas/neutras, azul único para acciones y tipografía de sistema. No volver a introducir degradados, brillos decorativos ni colores por modelo.
- Los mensajes, gráficos, tablas Markdown, selector de modelo, exportaciones y modal Cerebro del negocio conservan su funcionalidad y accesibilidad; las variaciones y errores mantienen colores semánticos.
- El modo oscuro usa las mismas jerarquías visuales con superficies oscuras y foco visible, sin alterar la semántica de las respuestas.

## Actualización v2.02 — Copilot analítico verificable

- `copilot_chats.contexto_analitico` conserva el último `IntentoSemantico` validado (métrica, fechas, comparación, agrupación, filtros y límite). Un seguimiento reutiliza ese contrato, no cifras ni períodos extraídos de la prosa generada.
- El Copilot reconoce rankings de referencias/SKU, incluido “las 5 mejores referencias por margen absoluto”, y conserva el límite tras aclarar el período. La salida muestra SKU, producto, familia, ventas, MG, MGD y porcentaje de margen.
- Las comparativas explícitas `FY2025 vs FY2026` se traducen a ventanas equivalentes mayo–abril; cuando se solicita un corte, cada FY usa el mismo mes/día. Un día imposible se normaliza y se declara, por ejemplo 31 de septiembre → 30 de septiembre.
- Las comparativas mensuales y los totales conjuntos de ventas, MG y MGD se renderizan de forma determinista. Incluyen meses sin registros como cero, cobertura registrada y conciliación de la suma mensual.
- Las preguntas no reconocidas ya no pasan por una ruta de SQL libre generada por IA. El usuario recibe una orientación en lenguaje de negocio y las consultas conocidas siguen usando plantillas parametrizadas y aisladas por `empresa_id`.

### Comparativas visuales verificadas

- Las comparativas mensuales deterministas incluyen un gráfico doble `FY actual` frente a `FY comparable`, además de la tabla con cobertura y los totales conciliados.
- La serie del gráfico se genera en backend desde las mismas filas SQL autorizadas que construyen la tabla, conserva explícitamente los meses sin registros con valor cero y se transporta como marcador interno. El LLM no construye ni formatea esta visualización.
- El frontend elimina el marcador antes de renderizar, muestra leyenda, colores semánticos y valores formateados en euros, unidades o porcentaje. La exportación continúa usando exactamente la consulta parametrizada original.
- Los rankings de referencias/SKU se presentan también de forma determinista: tabla con SKU, producto, familia, ventas, MG, MGD y MG %, más un gráfico del criterio solicitado. No se delega al LLM la selección, suma ni ordenación de las filas.
- Ante un error de ejecución, no culpar al usuario ni pedir nombres de columnas o términos técnicos. La respuesta debe conservar la seguridad, indicar que se reintente y orientar a registrar la hora para diagnóstico si persiste.
- Los modelos de lenguaje no generan configuraciones JSON de gráficos. El frontend solo interpreta el marcador de gráfico emitido por backend, construido desde una consulta semántica autorizada; un bloque JSON del modelo permanece como texto y no se convierte en una visualización.
- Los informes gerenciales del dossier pasan un control de evidencia adicional: cada importe o porcentaje narrado debe existir en las filas del dossier SQL. Si no supera el control, se publica el informe determinista con las mismas secciones y tablas, no una aproximación del modelo.
- Los desgloses comerciales de ventas o rentabilidad por familia, marca, sección, Product Manager, cliente, tipo de cliente, comercial, KD o cuadrante se renderizan directamente desde SQL: tabla de hasta 20 segmentos por impacto, gráfico de los 12 principales y exportación completa. No dejar que Thinking resuma u omita segmentos por iniciativa propia.

### Seguimientos analíticos coherentes

- El siguiente mensaje de un chat reutiliza el contrato estructurado del último análisis validado. Si pide un nuevo desglose, mantiene el período y los filtros activos; un filtro o período explícito posterior los sustituye.
- La expresión «mismo período del año anterior», «ejercicio anterior» o «interanual» desplaza ambas fechas un año de forma equivalente; no la reemplaza por los 30/90 días inmediatamente anteriores.
- Las frases naturales de ranking («muéstrame los cinco peores») se resuelven como SKU, límite 5 y orden ascendente SQL. «Mejores» y «mayores» conservan el orden descendente.

### Puente comercial verificable

- Una pregunta sobre precio y volumen, o una solicitud de descomposición, muestra un puente determinista: ventas comparables, efecto volumen, mix, precio, variación observada y diferencia sin explicar.
- La diferencia sin explicar es la conciliación aritmética entre la variación observada y los tres efectos. Si excede 0,01 €, se etiqueta como pendiente de revisar, no como explicación de negocio.
- El gráfico de barras por familia, marca o sección se firma en backend a partir del puente calculado. Para otros desgloses comerciales se usa familia; no se filtran clientes o comerciales con una columna de producto por error.

### Visualizaciones y artefactos

- «Serie temporal» y «tendencia diaria» generan tabla determinista, cobertura, máximo, mínimo y gráfico de línea desde las filas diarias autorizadas. Las fechas del gráfico se formatean en español.
- Los informes gerenciales añaden un marcador firmado de evidence bundle. La interfaz ofrece «Descargar informe Excel» y «Descargar informe PDF» sin depender de la prosa generada por IA.
- El XLSX separa trazabilidad y cada bloque de evidencia en hojas; el PDF muestra hasta 20 filas por bloque e indica cuándo el Excel conserva filas adicionales. El exportador rechaza un marcador ausente o alterado.

### Informe ejecutivo presentable

- El PDF abre con período actual, comparable y trazabilidad; muestra KPI de ventas, variación, MG y MGD disponibles, además de un gráfico de ventas comparable frente a actual cuando ambos valores son no negativos.
- La hoja Resumen del XLSX incluye las mismas KPI antes de las pestañas de evidencia. Los estilos mejoran legibilidad sin modificar ningún valor calculado.
- `reportlab` es una dependencia declarada. Si faltase en un entorno, el endpoint devuelve 503 explicando que el Excel sigue disponible, en vez de entregar un 500 opaco.

## Actualización v2.03 — ejecución estable del dossier

- `execute_sql` no recibe ni registra `usage_context`: no invoca modelos y su contrato queda limitado a consulta parametrizada de solo lectura.
- El dossier pasa la telemetría a `interpret_results`, donde se ejecuta la llamada LLM. Así se registra el consumo real sin provocar un `TypeError` en los bloques SQL.

## Actualización v2.04 — acciones bajo preguntas

- Iconos Reintentar y Editar con nombre accesible, tooltip, foco de teclado y deshabilitados mientras se responde. Reintentar añade una pregunta con el modelo/contexto actuales: no reproduce una rama histórica ni sobreescribe respuestas.
- Editar prepara una copia en el editor y explica que se enviará como pregunta nueva. Permite cancelar; cambiar de chat limpia la edición. Antes de reemplazar un borrador se solicita confirmación.

## Actualización v2.05 — primer análisis multidimensional

Actualización v2.05: inicio parcial del punto 1. Preguntas de ventas con dos o más de «clientes», «secciones», «familias», «marcas», «productos/artículos/referencias/SKU» o comerciales (asignado al cliente o de factura) ejecutan total y bloques separados usando el período y filtros compartidos. Si no se identifica el tipo de comercial, se pide aclaración. Los fallos aparecen explícitamente por bloque. Los desgloses combinados por meses y los rankings ascendentes se declaran no implementados en vez de omitirse o ordenarse incorrectamente. Se pueden combinar ventas, unidades, margen bruto y MGD; porcentajes de margen combinados requieren una pregunta separada. El caso de una sola dimensión mantiene la ruta anterior. Los límites explícitos por dimensión se conservan en el contrato y se aplican a SQL, con un máximo de 50; si no se indica uno se muestran hasta 20. XLSX/PDF reutilizan exactamente los bloques calculados y sus estados en un bundle firmado. El total muestra fechas extremas y días con registros, sin tratar la ausencia de movimientos diarios como prueba de un hueco de importación. Cuando no hay ningún registro en uno de los períodos se muestra N/D y no se calcula la variación; detectar la cobertura parcial sigue pendiente. Las siguientes fases siguen pendientes.

En comparaciones multidimensionales, los extremos de los registros se contrastan con las posiciones relativas de cada período. Si no coinciden, no se publica ni exporta una variación: se informa que puede ser consecuencia de actividad comercial o carga incompleta. Esto es una comprobación conservadora, no prueba de datos ausentes ni de integridad; el importador aún no registra cobertura certificada por fecha.

## Actualización v2.06 — avance de los puntos 1 y 2

- Las consultas múltiples admiten el desglose mensual junto a otras dimensiones: máximo 50 meses sin comparación o 12 al comparar; se informa si el rango excede el límite. Los meses ausentes no se rellenan como cero. Continúan pendientes los rankings ascendentes combinados y la certificación de cobertura.
- La pregunta gerencial se compara por defecto con el mismo tramo del año anterior y recorta el período al último día con ventas disponible; una comparación explícita se respeta. Las preguntas con filtros que el dossier global no aplica no deben usarlo. El resumen presenta hasta seis tarjetas: ventas, variación porcentual cuando es evaluable, MG, MGD, unidades y clientes activos identificados. Clientes activos: cliente distinto con al menos una venta positiva, sin contar la clave `SIN-CLIENTE`. El usuario ve fechas y último día con registros.
- Las tablas de clientes y productos se ordenan por venta actual; la de secciones recoge las diez menores variaciones. Proceden del dossier parametrizado. Si el resumen o un bloque falla, se informa en lugar de sustituirlo por cero. Ante tramos no equivalentes o base anterior no positiva no se publica una variación ni una interpretación comparativa. La coincidencia de extremos no garantiza que no existan huecos de importación.
- Esta actualización es parcial: las tarjetas todavía no se fuerzan para cada tipo de consulta ni se completan las demás fases del plan. Verificar el despliegue antes de darla por activa.

## Actualización v2.07 — aislamiento de errores y retención

- El resumen básico no consulta `clientes`. El conteo de clientes activos y el desglose de clientes se ejecutan como bloques independientes; si fallan, se muestra el resumen verificable, no se presenta el conteo como cero y no se permite al modelo inferir cifras de clientes ausentes.
- Para habilitar los bloques de clientes se debe conceder `SELECT` sobre `public.clientes` al rol real de `DATABASE_RO_URL`, previa identificación con `SELECT current_user` desde esa misma conexión y revisión de RLS/alcance. No usar credenciales de escritura como alternativa. El permiso es sobre toda la tabla salvo que RLS u otra política lo restrinja; el filtro de empresa de la aplicación sigue siendo obligatorio.
- `cleanup_old_chats` utiliza cascada ORM y una transacción con bloqueo y lote de hasta 100 chats del usuario. Al desplegarlo se reanudará la eliminación efectiva de chats y mensajes con más de 30 días sin actividad: comunicarlo y obtener confirmación consciente antes de activar en producción; conservar una copia antes si el usuario necesita esos históricos.

### Diagnóstico histórico anterior a v2.05 (no describe el estado actual)

- `detectar_agrupacion` devuelve un solo valor y prioriza SKU ante «Top 10 productos». La petición «Dame un resumen de ventas para este mes, con clientes, secciones y Top 10 productos» se reduce a SKU; `es_pregunta_gerencial` no reconoce «resumen de ventas» como dossier.
- `DIMENSIONES_VENTAS` del dossier no incluye clientes. Sus consultas de impulsores ordenan variación ascendente y limitan a 10; el detalle SKU a 5. No existen bloques simétricos de subidas ni cálculo de demanda caliente ligado a stock en ese plan.
- El plan gerencial calcula por defecto el período anterior con `_rango_anterior`, sin usar las fechas comparativas explícitas del contrato. Un plan nuevo debe respetar el contrato y distinguir YoY de MoM.
- Las tarjetas ya existen (`build_metrics_marker` y `CopilotMetricCards`), pero la evidencia del dossier no llega siempre al frontend: el respaldo por ausencia de API añade tarjetas; el respaldo por excepción de API retorna solo texto. El camino normal con LLM pasa un dossier a un constructor de tarjetas pensado también para ese formato, pero se deben comprobar todos los retornos y completar MG/MGD, comparables y cobertura.
- Hay caché TTL de contexto operativo en `copilot_context.py`; no equivale a precálculos persistentes multidimensionales. Reutilizar las métricas y señales compartidas, no crear una segunda definición de ABC, cobertura o márgenes.

### Actualización v2.08 — contrato de consultas múltiples

- La ruta multidimensional ya reconocía la petición de clientes, secciones y productos desde v2.05; el diagnóstico histórico anterior no debe presentarse como estado vigente. Incluye total y una consulta parametrizada por dimensión, declara los errores por bloque y conserva filas y estados en el informe firmado.
- Se amplían las dimensiones a familia/marca, tipo de cliente, Product Manager y Kit Digital, y se reconocen formulaciones singulares y SKU sin inventar un filtro; los filtros de valores citados no se convierten en una dimensión adicional.
- El contrato persiste límites y órdenes explícitos por dimensión. Los rankings ascendentes y descendentes se ordenan en SQL y la presentación multidimensional respeta ese orden; en comparaciones ascendentes se ordena por diferencia absoluta. No confundir menores valores con el catálogo pendiente de caídas/subidas estrictamente negativas/positivas del punto 3.
- Si la petición multidimensional solicita expresamente caídas o subidas, se informa que ese ranking aún no está preparado: no sustituirlo por un ranking de ventas. Las dimensiones geográficas o de proveedor no soportadas se declaran en lugar de omitirlas silenciosamente.
- Los JOIN de clientes de esta ruta comprueban también que cliente y producto pertenecen a la misma empresa. Los datos de clientes siguen dependiendo del permiso RO real de producción, que esta versión no modifica.
- Las métricas múltiples admitidas siguen siendo ventas, unidades, MG y MGD en euros; porcentajes de margen combinados requieren consulta separada. Las series combinadas mantienen los límites de 50 meses sin comparación o 12 con comparación y la cobertura de cargas sigue sin certificarse.
- `tests/test_copilot_multidimensional_endpoint.py` ejercita el endpoint real, persistencia y consultas con SQLite en memoria y dependencias sustituidas; no abre ni modifica la base de datos del usuario.

### Actualización v2.09 — resumen ejecutivo gerencial

- El dossier gerencial genera seis tarjetas estables (ventas, variación, MG, MGD, unidades y clientes identificados); cuando no hay dato muestra «No disponible», nunca un cero supuesto. El período y el último día con registros se presentan por separado.
- Si no se puede verificar la comparación por los extremos y la duración de ambos períodos, se conserva el detalle actual de clientes y productos, se marcan las comparativas como N/D y se eliminan del informe los rankings basados en variaciones no verificadas. La igualdad de extremos no certifica la cobertura de cargas.
- Las tablas muestran importe actual, comparable, diferencia y porcentaje cuando existe una base positiva. Si falla un bloque o la narración, se muestran los datos verificables y el aviso correspondiente. El PDF no dibuja una barra cero para un dato comparable ausente.
- La cabecera se genera también para «resumen de ventas» con varias dimensiones, utilizando el mismo período y filtros; si no se solicitó otra comparación usa el mismo tramo del año anterior hasta el último registro tanto en las tarjetas como en las tablas. La conclusión determinista describe el cambio y el mejor producto entre los mostrados, sin atribuir causas. Si el bloque de clientes falla, las demás tarjetas siguen visibles y se indica la limitación. El catálogo de subidas y caídas del punto 3 sigue pendiente.
- Las filas Markdown comparativas y mensuales se construyen como una tabla continua; el detalle de SKU incluye referencia y nombre. Una base anterior cero o negativa se presenta como N/D en el porcentaje, sin alterar la diferencia absoluta cuando es verificable.

### Actualización v2.10 — ventas compartidas

- `shared_sales.py` es la definición común de variación EUR para rankings del Copilot, impulsores por familia del Dashboard y señales comerciales de Control IA. Caídas son diferencias estrictamente negativas y subidas positivas, ordenadas por impacto absoluto; un comparable no positivo se muestra como N/D en porcentaje. Los nombres y secciones proceden del catálogo actual, no de una dimensión histórica certificada.
- Los agregados diarios se persisten; los rankings se calculan al solicitarlos desde la revisión vigente, con orden y límite en SQL. No hay aún una tabla persistente de rankings precalculados para cada período y filtro.
- La migración `V2.10__ventas_compartidas.sql` crea agregados diarios por empresa, fecha, producto y cliente, estado de revisión y cola de fechas modificadas. La vista `shared_sales_effective` usa datos originales mientras la revisión esté sin inicializar o pendiente. Los cambios de ventas por carga web o sincronización SQL marcan fechas; una tarea en segundo plano actualiza las pendientes y la carga web reconstruye su ventana en la misma transacción.
- El estado se expone en la respuesta de Data Engineering y Dashboard. Los extremos registrados no certifican cobertura de importación. El usuario confirmó una única empresa y ausencia de RLS; la migración concede SELECT al rol `copilot_readonly` sobre estas tablas y vista si existe. No ejecutar la migración ni publicar sin aprobación y pruebas en PostgreSQL; deben verificarse los permisos del rol de escritura.
- Los resúmenes y cálculos que no usan el motor compartido continúan consultando la fuente original. No afirmar que todas las consultas de la aplicación utilicen el agregado ni que la cobertura esté certificada.

## Actualización v2.11

- La página utiliza el ancho disponible del área principal.
- Si los períodos tienen registros pero sus duraciones o extremos no son equivalentes, muestra las diferencias observadas como provisionales, con aviso de cobertura; no las considera variaciones verificadas. El artefacto mantiene la variación verificada en N/D y añade diferencia observada y su carácter provisional. Sin registros en un período, no inventa diferencias.
## Actualización v2.12

- Los resúmenes multidimensionales y rankings indican el FY por año de inicio en mayo junto a las fechas. Si el rango atraviesa ejercicios se muestran ambos; una comparación dentro de un mismo ejercicio puede mostrar el mismo FY en ambas columnas.
## PDF ejecutivo

- El PDF usa etiquetas de negocio y formato español; importes monetarios sin decimales, porcentajes con dos decimales. Las diferencias provisionales se identifican y no se convierten en variaciones verificadas. El Excel conserva los datos completos y su precisión.
## Actualización v2.16 — resumen ejecutivo fiscal

- Las preguntas ejecutivas sobre el ejercicio fiscal en curso siguen el perfil `ejecutivo_fiscal` (`app/copilot_fiscal.py`): breve introducción y cinco tarjetas (ventas, MG, MGD, %MG, %MGD), top 10 de clientes/secciones y ABC del período. No se incluye la tendencia diaria por defecto; los desgloses explícitos siguen su ruta habitual.
- Un solo SELECT parametrizado lee la fuente de ventas compartida, acota desde el 1 de mayo hasta el último dato observado y compara con el mismo tramo del FY previo. Si no coinciden los extremos esperados, muestra fechas observadas y omite cambios y alertas; esa prueba no certifica que no existan huecos internos. Las tasas requieren ventas positivas y se comparan en puntos porcentuales.
- El ABC fiscal cuenta clientes identificados y productos con ventas netas positivas; los cortes 80/95 conservan en su clase la entidad que cruza el corte. No sustituye el ABC de 90 días. Las caídas muestran la contribución de la sección con mayor descenso dentro del cliente, sin inferir su causa comercial. PDF, Excel y CSV reutilizan el resultado firmado sin consultar la base de nuevo.

## Pendiente

- **Investigación ampliada en Copilot:** no se implementó un agente de investigación multietapa. El briefing abre evidencia de Control IA y «¿Por qué ha cambiado?» usa un puente aritmético compatible, sin atribuir causas ni equivaler a una investigación autónoma.
- **Previsión y suficiencia de inventario:** no se implementó una nueva previsión en Copilot. La propuesta requiere cobertura de ventas certificada, demanda diaria positiva, stock fechado, lead time y evaluación separada. No asumir cobertura ni prometer disponibilidad a partir de ventas parciales.
- **Validación operativa:** repetir el banco con el proveedor solo con autorización y cuota; comprobar SSE a través del proxy real y la persistencia histórica por empresa antes de aprobar la migración v2.22.
## Actualización v2.26 — marco analítico de ventas (candidato local)

Con `COPILOT_MARCO_V226=true`, KPI, desgloses, rankings, series y turnos multidimensionales o planificados compatibles utilizan el mismo cálculo de ventanas, árbol y cuadre. En rankings y desgloses la comparación figura por fila; en series se conservan ambas líneas. Los puentes compatibles adjuntan su bloque al marco. «Solo la cifra» conserva el KPI único. El flag queda en `false`: los 95 casos nuevos y el umbral agregado del banco de 127 pasan, pero la suite completa con el flag activo todavía registra 19 fallos, incluidas subpruebas.

El árbol y la narración factual se generan con evidencia del turno; no se llama al narrador ni se adjunta el contexto operativo al marco. Las consultas usan parámetros, la conexión de solo lectura y el filtro de empresa. Las ramas se ordenan por impacto, se conserva lo que no se muestra en «resto» y se oculta la atribución si los dos totales independientes no cuadran. El umbral es 10.000 € salvo regla vigente de empresa `umbral_detector/copilot_marco_impacto_eur`. Una consulta de stock tiene su marco propio: última carga fechada ante la carga de hace 30 días, cobertura, sobrestock, rotura y evolución interanual de ventas para los SKU afectados. El diagnóstico de margen muestra por separado precio y brecha MG−MGD, sin identificar esta última con un coste logístico medido.

La asesoría, hipótesis y recomendaciones quedan para v2.27. No se toca el arranque en producción, ni se añaden migraciones. Ver `tests/copilot_eval/reports/v2.26.md` para el inventario, las transcripciones y la validación.
