# Migraciones de producción

Desde v2.25 la API solo verifica PostgreSQL al arrancar: no crea tablas, no
cambia permisos y no inicia trabajos de escritura. Cada script necesita
aprobación explícita. Los archivos `.rollback.sql` son exclusivamente de
reversión; **no** ejecutar la carpeta por comodines.

## V2.25 — Arranque de solo lectura y empresa de origen

1. Verificar backup restaurado, permisos, dependencias y tamaños en una copia
   privada; pausar escrituras y trabajadores de la versión vieja. El esquema
   base debe existir. Si un preflight no pasa, no iniciar el despliegue.
2. Aplicar `V2.25_01__esquema_y_accesos.sql`: prepara tablas/columnas e índices,
   habilita RLS y revoca grants directos a roles de navegador en las tablas
   privadas. No habilita RLS global ni modifica el esquema de Auth.
   Si se ha autorizado apartar los dos chats legados, ejecutar después
   `V2.25_01b__archivar_dos_chats_legados.sql`. Usar en la misma sesión
   `fivemin.v225_chats_archivar` con los dos ID verificados en la copia, sin
   seleccionar automáticamente los chats actuales. El script comprueba dos
   chats, seis mensajes, un propietario y ausencia de referencias cruzadas.
   Guarda todo en el esquema privado de reversión antes de retirar el
   historial del área activa. No aplicar si cambió el inventario.
3. Aplicar `V2.25_02__empresa_origen.sql`: conserva orígenes válidos. Para
   chats no vacíos sin origen, exige prueba por mensaje en métricas o revisión
   acreditada de todo el historial del dueño. Si se usa la variable de sesión
   `fivemin.v225_propietarios_verificados`, debe ser un array JSON de IDs como
   strings, aprobado y conservado en privado; no incluye propietarios con
   traslados sin reconciliar. Una contradicción conocida aborta aunque el
   dueño esté en la lista. No ejecutar a la vez con la antigua API que no
   escribe el origen.
4. `V2.25_03__reponderacion_senales.sql` es un cambio de datos opcional, con
   aprobación separada. No es requisito para iniciar v2.25.
5. Si es necesario revertir, detener escrituras y obtener nueva aprobación
   antes de usar los guiones en orden inverso (03 si se aplicó, 02, 01b si se aplicó, 01) en
   sesiones del DBA con `fivemin.v225_rollback_autorizado=on`. Esa marca no
   otorga permisos. El registro privado `fivemin_v225_reversion` guarda
   solo las inversas y los valores que la reversión necesita. Revisar ACL
   finales de ese esquema y la restauración de permisos anteriores: puede
   reabrir accesos. Si hubo nuevas escrituras o cambios posteriores en
   permisos/datos, no forzar un rollback: reconciliar con la copia verificada.

Mensajes, turnos y catálogo de preguntas heredan el origen del chat por FK.
Métricas y vistas fijadas tienen empresa propia obligatoria; las vistas
mantienen su contrato aunque expire el mensaje, sin trasladarse de empresa.
Si aún no se aplicó el DDL, se mantiene el funcionamiento de los módulos
con esquema verificado y Copilot persistente responde 503, sin inferir origen.

Planificar fuera del proceso web (no activado): `python -m app.mantenimiento_explicito retencion`
para la purga de 30 días y, si correspondientes a esa instalación,
`ventas` y `agentes` como trabajos explícitos de mantenimiento. No ejecutar
sin aprobación operativa, cuenta restringida y verificación previa de datos.

## V2.22 — Propuesta histórica, sustituida por v2.25_02

No ejecutar `V2.22__copilot_empresa_pendiente.sql`. La propuesta añadía y rellenaba
`empresa_id` desde el usuario propietario, solo si estaba vacío; conserva el
alcance existente de las vistas fijadas y aborta si la telemetría conocida
contradice el relleno propuesto.

Antes de aprobar: verificar en una copia los usuarios que hayan cambiado de
empresa. Si no hay telemetría, el propietario actual no prueba el origen del
historial: hay que reconciliarlo con los registros de altas y traslados o
impedir el acceso hasta aclararlo. Tras aprobar el relleno, completar la fase
de aplicación: escribir siempre la empresa autenticada, filtrar lectura y
escritura por la empresa de origen y hacer obligatoria la columna de chats.
Al reasignar una cuenta se abre un historial nuevo; no se reasignan los chats
ni las vistas existentes. Mientras esté pendiente, no trasladar una cuenta con
historial de Copilot sin revisar el acceso a su historial y a sus exportaciones.

## V2.10 - Ventas compartidas (pendiente de validación en PostgreSQL)

Antes de producción, probar `V2.10__ventas_compartidas.sql` en una base de ensayo con una copia representativa y verificar INSERT, UPDATE, DELETE, TRUNCATE, sincronización SQL y fallos de recalculo. La vista retorna ventas originales mientras la revisión esté pendiente. La migración concede SELECT sobre las tablas derivadas y la vista a `copilot_readonly` si existe; la cuenta del backend que ejecuta `DATABASE_URL` necesita SELECT, INSERT, UPDATE y DELETE en las tres tablas derivadas. Identificar ese rol y revisar su alcance antes de dar permisos. No se altera ni borra la tabla original de ventas. El proceso de la app reconstruye el histórico inicial en segundo plano; dimensionar y supervisar su carga en una copia antes del despliegue.

## V1.93 - Dashboard ejecutivo

El backend v1.93 verifica estas columnas al arrancar de forma idempotente. Si se
mantiene una política de migraciones manuales, ejecutar también
`V1.93__dashboard_schema.sql` antes del despliegue.

## V1.02 - fivemin_ventas

1. Abre el proyecto en Supabase.
2. Entra en **SQL Editor** y crea una consulta nueva.
3. Ejecuta el contenido completo de `V1.02__fivemin_ventas.sql`.
4. Comprueba que la consulta termina sin errores.
5. Despliega el backend actualizado en Render.
6. En **Data Engineering**, valida `fivemin_ventas.xlsx` antes de cargarlo.

La migración solo añade columnas. No elimina ni modifica las ventas existentes.

La primera carga real debe realizarse con **Sustituir los datos actuales** activado para retirar la demo. Las cargas posteriores deben dejar esa opción desactivada.
