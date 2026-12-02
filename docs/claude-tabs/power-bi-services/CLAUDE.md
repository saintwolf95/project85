# Power BI Services

## v2.20 · Piloto local «Explícame esta vista»

- El visor privado se conserva y es el comportamiento predeterminado. El modo análisis es optativo, limitado a la empresa configurada y a `05 Ventas Det.`. Cambiar del visor normal al modo análisis abre una sesión separada: los filtros se ajustan en el modo análisis y abrir el resumen no reconstruye el iframe.
- Cada persona autoriza su cuenta corporativa con permiso delegado `Report.Read.All`. Se usa el SDK de Power BI y la sesión de Microsoft del usuario; no hay credencial de servicio, lecturas subyacentes, almacenamiento de exportaciones ni llamadas a proveedores de IA. La apertura de la app sigue exigiendo acceso a la sección `powerbi`. El resumen es determinista.
- Registro de aplicación de un único tenant en Microsoft Entra, tipo SPA, sin secreto. Para Vite local registra `http://localhost:4000/powerbi-auth.html` como URI de retorno. El retorno es un documento HTML independiente de la SPA; no se le deben añadir cabeceras COOP. En una previsualización, registrar la URL exacta y comprobar que el hosting sirva ese documento sin devolver `index.html`.
- Configuración local en el frontend: `VITE_POWERBI_PILOTO_ACTIVO=true`, `VITE_POWERBI_PILOTO_EMPRESA` (ID devuelto por `/access/me`), `VITE_POWERBI_PILOTO_CLIENTE` (ID público de la app Entra), `VITE_POWERBI_PILOTO_ENLACE` (URL privada de incrustación SDK del informe, no «Publicar en la web»), `VITE_POWERBI_PILOTO_PAGINA` y `VITE_POWERBI_PILOTO_VISUAL` (nombres internos, no títulos). El piloto queda oculto si falta la configuración o no coincide la empresa; no se ha activado en producción.

### Contrato del visual y validación real pendiente

- La comprobación local autenticada en G01 devolvió una fila con la columna Ventas. No generalizar a otros visuales o cuentas. Para reaprovechar las dos tablas de la copia, configurar `VITE_POWERBI_PILOTO_VISUAL` (totales) y `VITE_POWERBI_PILOTO_VISUAL_CLIENTES` (ranking), identificadores internos distintos en la misma página. Sin la segunda variable se conserva el contrato de un visual. El informe y la empresa permitidos no cambian.
- En la tabla de totales, conservar los ocho encabezados de negocio y actualizar en la copia la medida **Contexto Copilot** con `contexto-copilot.dax`, sin quitarla ni renombrarla en la tabla. El contexto `v2` informa del período individual seleccionado (sin una lista fija en la app) y del intervalo efectivo de `Calendario`, con o sin selección de período. No acredita cobertura de ventas. Una selección vacía, discontinua o de varios períodos devuelve un aviso específico. El prototipo conserva la lectura del contexto anterior mientras se valida la copia.
- Validar en el servicio de Power BI y en la vista previa local: `PreviousWeek`, `Laboral Yesterday`, `RollingMonth -1`, un período histórico, fechas sin período, `CurrentYTD FY` recortado por fechas y una combinación sin solapamiento. Verificar que ambas tablas tengan las mismas interacciones con los segmentadores y que el tramo E-1 coincida con las medidas oficiales. Si el tramo no está verificado, se muestran los valores actuales sin porcentajes de variación ni ranking. No cambiar las medidas de negocio ni publicar sobre el informe habitual.
- En la tabla de clientes, conservar solo **ClientePK**, **Nombre Cliente**, **Ventas** y **Ventas E-1**, desactivar la fila total y filtrar **ClientePK → N principales → 5** por `Impacto cliente Copilot` (medida en `impacto-cliente-copilot.dax`). Usar la medida solo como filtro (excluir valores en blanco), no como columna exportada. Si el filtro deja un empate de cinco o más con más de cinco filas, resolver el desempate en el modelo; el lector rechaza la sexta fila, no recorta silenciosamente.
- La app obtiene los dos visuales en secuencia y comprueba que la página y el estado de la vista no cambiaron. No consulta el ranking cuando las ventas comparables están ausentes. Probar el formato devuelto por el SDK, no solo el CSV manual, antes de publicar.
- La copia PBIX guardada confirma nueve columnas de totales y cuatro en clientes con Top N. Para la prueba conjunta, publicar solo `G01 - Prueba Copilot` como informe nuevo en un espacio de pruebas autorizado y restringido. No sustituir G01 ni ampliar permisos generales. Pegar en el diagnóstico local la URL privada de la barra de Power BI Service; el diagnóstico exige la página e identificadores de visual comprobados en la copia y solo muestra el estado, el período y el número de impactos.

- Antes de crear medidas o publicar otra copia, probar la lectura SDK en local desde `/powerbi-diagnostico.html`. Esta entrada no forma parte del build. Requiere Vite ligado a localhost:4000, el ID de aplicación en `VITE_POWERBI_DIAGNOSTICO_CLIENTE` y la URI SPA ya registrada. Con la identidad corporativa abre el G01 privado fijado en la app y solicita una sola fila resumida de «Detalle ventas por PM» en «05 Ventas Det.». No muestra ni guarda la fila. Si no funciona no inferir el motivo de un error genérico: Microsoft documenta limitaciones del SDK para visuales con medidas; que la exportación manual funcione no las descarta. Evaluar otra vía antes de solicitar un cambio de permisos o del modelo.

- Modelo indicado por el propietario: `Calendario[Fecha]`, `Cliente[ClientePK]`, `Cliente[Nombre Cliente]`, medidas `[Ventas]`, `[Margen]`, `[MGD]`, `[Ventas E-1]` y `[Margen E-1]`. Las medidas E-1 usan `REMOVEFILTERS(Periodos[Periodo])` y `SAMEPERIODLASTYEAR(Calendario[Fecha])`. No asumir que equivalen automáticamente al corte fiscal deseado: contrastar el conjunto de fechas, selección del período y cobertura. MGD es reciente y no hay datos para el ejercicio anterior: exportar `mgd_anterior` y `pct_mgd_anterior` como vacíos, nunca como cero, mientras no exista una base verificable.
- El catálogo facilitado confirma las medidas `[% MG]`, `[% MG E-1]` y `[% MGD]`. En particular, `[% MGD]` divide entre `ABS([Ventas])`, mientras `[% MG]` divide entre `[Ventas]`; ambas usan cero como alternativa de división. Reutilizar sus definiciones y no suponer que un cero significa un margen válido con ventas nulas; resolver y probar expresamente esa presentación en Power BI antes de activar el piloto.
- El propietario prepara **una tabla agregada exportable en la propia página** con las columnas de `frontend/src/powerbi/resumenVista.ts`. Una fila `tipo=total` contiene las medidas oficiales, cortes y `contexto` (etiquetas y valores de los filtros aplicados relevantes para la vista); hasta cinco filas `tipo=cliente` con `clave` estable, `elemento` y ventas de ambos ejercicios. Calcular el ranking en el modelo, sobre todos los clientes autorizados en la selección, por la magnitud absoluta de la variación. No usar subtotales del visual ni recalcular el total a partir de los clientes del ranking.
- El contrato experimental requiere un campo `periodo` explícito: `CurrentYTD FY`, `Current FY` o `RollingMonth`. Las fechas proceden del modelo y no se infieren del reloj ni de la última venta; la UI advierte que no certifican la cobertura. La equivalencia de períodos y de las medidas E-1 debe probarse con los filtros reales, especialmente en años bisiestos y períodos móviles.
- El lector admite dos esquemas explícitos: encabezados del contrato con medidas en céntimos/centésimas enteros, o los ocho encabezados de negocio de `exportacionPowerBi.ts` con `€` y `%` en formato español. Ambos exigen los campos de período, fechas ISO, contexto y tipo de fila. Dejar en blanco los datos no disponibles, incluso las fechas comparables si el modelo no puede certificar el corte. En el esquema de encabezados de negocio no hay columnas de MGD anterior. No alternar escalas en una misma exportación.
- Los dos CSV manuales de prueba tienen selecciones distintas y no incluyen fechas efectivas. Se leen de forma independiente solo para diagnóstico: el detalle ordena por variación absoluta únicamente clientes con los dos importes presentes y no transforma los vacíos en ceros. No se carga el listado completo en el piloto; el visual autorizado sigue limitado a un total y hasta cinco clientes. **No activar hasta validar el visual con contexto y la respuesta real del SDK.**
- En local, `npm run test:powerbi` prueba datos sintéticos y comprueba que un redibujado no invalida la captura si coinciden la página, los filtros y los segmentadores. La lectura conjunta en la copia privada ya se verificó con `CurrentYTD FY` y `RollingMonth` desde el diagnóstico autenticado.
- La vista previa `http://localhost:4000/powerbi-piloto-local.html` reutiliza el componente «Explícame esta vista» con la copia privada. No forma parte del build, no guarda el enlace y no comparte la sesión con la app. Usa la cuenta Microsoft y la configuración ya probadas en el diagnóstico; la ruta real de Five Minutes conserva sus controles de acceso.
- El propietario ya publicó las dos tablas sobre el mismo informe privado de producción. En el PBIX actualizado se verificaron los identificadores de `05 Ventas Det.`: página `006178fcccfaf6072b6c`, tabla de totales `aebe0399540e9233a2a2`, tabla de clientes `685140aa0fc4c37caa3f`. Usarlos en la configuración de producción; no usar los identificadores de la copia. Confirmar previamente la URI SPA `https://fivemin-xi.vercel.app/powerbi-auth.html` y la empresa autorizada.
- El panel presenta la variación del margen bruto y la tasa cuando existe base, y separa subidas y caídas dentro del ranking recibido. Cuadra en euros la variación total con el saldo mostrado y el resto no desglosado; no atribuye causalidad ni presupone que todo el resto sean otros clientes comparables.

### Activación de la v2.20 en producción

En Vercel, configurar las siguientes variables para **Production** y desplegar de nuevo. Son datos de configuración públicos, sin secretos. Obtener el valor de empresa del perfil autenticado `/api/v1/access/me` en la empresa autorizada; no suponer que es `1`. Si no se configura o se desactiva el piloto, el visor normal sigue funcionando.

```dotenv
VITE_POWERBI_PILOTO_ACTIVO=true
VITE_POWERBI_PILOTO_EMPRESA=<empresa_id verificado>
VITE_POWERBI_PILOTO_CLIENTE=7745b461-a257-4acb-9d3c-e8cee6e90902
VITE_POWERBI_PILOTO_ENLACE=https://app.powerbi.com/reportEmbed?reportId=83ee2612-d43c-48d0-b449-3224b90a8ec1&ctid=8b9c9c3e-8efa-4ffd-944b-f0999a874cca
VITE_POWERBI_PILOTO_PAGINA=006178fcccfaf6072b6c
VITE_POWERBI_PILOTO_VISUAL=aebe0399540e9233a2a2
VITE_POWERBI_PILOTO_VISUAL_CLIENTES=685140aa0fc4c37caa3f
```

Para revertir la activación del panel sin quitar el visor ni tocar el informe, poner `VITE_POWERBI_PILOTO_ACTIVO=false` y volver a desplegar. Confirmar que `/powerbi-auth.html` sirve el retorno de Microsoft, no el HTML principal de Five Minutes.
- Criterio de aceptación con cada cuenta por separado (administración y Gerencia): acumulado fiscal, filtro por PM y filtro por familia. Comparar cortes, contexto, las cinco medidas y la lista ordenada de impactos con el informe. Probar también el cambio de página y filtro durante la captura, una cuenta sin acceso a Power BI y la salida al visor normal. No activar si el contexto del visual no coincide o si el permiso de exportación resumida no está permitido; no sustituir sin aprobación por exportación subyacente o permisos ampliados.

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
