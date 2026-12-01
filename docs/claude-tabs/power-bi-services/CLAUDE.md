# Power BI Services

## Integración privada · Pendiente de validación con cuenta Microsoft

- Ruta `/powerbi`, componente `frontend/src/pages/PowerBi.tsx`. Sustituye la maqueta por un iframe con el enlace privado aportado por el administrador, con `reportId=83ee2612-d43c-48d0-b449-3224b90a8ec1`. No contiene contraseñas, tokens ni claves secretas.
- La ruta conserva `RequireSection("powerbi")`. El iframe no concede permisos Microsoft: cada visitante debe autenticarse y tener permiso y licencia adecuados. No compartir la sesión del administrador con Gerencia.
- El enlace apunta al informe del tenant indicado por el administrador, no depende de parámetros del navegador ni acepta HTML editable. Esta configuración es para la empresa actual; no es una integración multiempresa.
- Controles reales: recargar el iframe (no actualizar el modelo), pantalla completa y apertura del mismo enlace privado en otra pestaña si hay problemas de cookies o ventanas de autenticación.
- No inferir del evento de carga del iframe que el usuario esté autenticado, que tenga permisos o que el informe haya cargado correctamente; es contenido de otro origen. No hay sincronización con Supabase ni lectura de estos datos por Copilot.
- Antes de entregar: probar el acceso del administrador y de Gerencia en sus respectivas cuentas Microsoft; comprobar que no se ha usado «Publicar en la web».

## Historial · 08/10/2026 · v1.60

- Verificado `PowerBiMock.tsx`: usa arrays locales y estado visual; no consulta una conexión productiva de Power BI.
- La propuesta botón Power Automate → SharePoint → validación/carga BBDD está pendiente de definición de conexión, permisos y ejecución. No presentar como operativos el refresco, la exportación o la sincronización por ver controles en la maqueta.

Índice común: [pestañas del sidebar](../README.md). Las notas siguientes conservan el historial de decisiones del módulo.

Hereda las normas de `CLAUDE.md` de la raíz, especialmente el versionado obligatorio.

- La implementación anterior de `/powerbi` usaba `frontend/src/pages/PowerBiMock.tsx`, ahora sustituida por `PowerBi.tsx`.
- Esa maqueta visual de servicios y KPIs de Power BI usaba arrays locales que no eran fuente oficial de negocio.
- No mezclar estos datos de demostración con `fivemin_ventas` ni `fivemin_inventario`, ni usarlos para alimentar ABCXYZ o Copilot.
- Si se sustituye por una integración real, definir autenticación, aislamiento por empresa, refresco, manejo de errores y procedencia de cada KPI antes de retirar la etiqueta de maqueta.

## Actualización v1.43

- Los controles visuales de la maqueta que no correspondan a campos de formulario no deben representarse mediante etiquetas `label`; conservar semántica accesible aun cuando no tengan funcionalidad real.
