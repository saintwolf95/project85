# Usuarios y permisos del cliente

## Alcance confirmado

- Usuario independiente vinculado a la empresa actual, sin acceso administrativo.
- Por defecto: Data Engineering, Predicción Demanda y Guía de Importación desactivados.
- El cliente puede ejecutar acciones de las secciones que tenga autorizadas.
- Las cargas de ventas e inventario quedan reservadas al administrador mientras Data Engineering esté desactivado.

## Dependencias verificadas

- La autenticación valida el token Supabase y busca `usuarios.supabase_uid`; una cuenta creada solo en Supabase no puede usar la API.
- `/integrations` usa `/api/v1/data-import/{template,validate,load,refresh-metrics,status}`. Todas esas operaciones requieren autorización en servidor.
- `/forecast` calcula proyecciones en el navegador usando `/analytics/inventory-abc`, compartido con Intelligence. Bloquear ese endpoint impediría también el uso legítimo de Intelligence. Ocultar la página no protege la información base ni prohíbe recalcular previsiones a partir de ella; no debe presentarse como confidencialidad de esos datos.
- `/import-guide` es contenido del frontend: una protección de ruta restringe la navegación, pero no convierte el código distribuido en secreto.
- El texto del rol en Sidebar procede de metadatos de usuario y usa `admin` como valor por defecto; no debe determinar autorizaciones.

## Uso y despliegue

- Publicar el backend antes que el frontend. El arranque del backend crea las tablas de permisos y auditoría sin cambiar los roles existentes; las tablas nuevas están cerradas a los roles web en PostgreSQL.
- Antes de crear cuentas, confirmar que Render puede leer `id`, `email` y `deleted_at` en `auth.users` del proyecto correcto. No se necesita guardar una clave secreta nueva. Si los roles web de Supabase tienen acceso a tablas de usuarios/permisos, o escritura directa en tablas de importación, el panel bloquea la vinculación. Revisar y corregir los grants antes de entregar credenciales; no abrir permisos para sortear la comprobación.
- Crear la identidad del cliente en **Supabase → Authentication → Users**. En **Usuarios y permisos**, vincular el UID y el correo verificados. El panel no recibe la contraseña.
- Seleccionar la cuenta, marcar las secciones y guardar. Cada petición protegida comprueba el permiso actual; el navegador vuelve a consultar el perfil cuando recupera el foco y una vez por minuto. La revocación no borra archivos ya descargados ni datos ya vistos.
- Los administradores conservan acceso completo y no se editan desde el panel. Las cuentas no administradoras existentes sin permisos registrados deben configurarse antes de darles acceso.
- Control IA permite crear y editar reglas y guardar decisiones con el permiso de sección; eliminar reglas, los avisos a PM y algunas acciones de Oficina siguen reservados a administradores.
- El permiso restringe las funciones y las rutas de cada sección, no todas las formas de obtener datos de negocio compartidos con otros módulos autorizados.
