# Reauditoría de calidad de AI Copilot — v2.23

03/12/2026 · `copilot-v215` · HEAD `1ddec37` más cambios locales. Seguimiento de la [auditoría independiente](auditoria-v2.14-v2.22.md). Verificación local, sin despliegue, migraciones ni llamadas a OpenAI.

| Control | Requisito | Estado | Evidencia verificable | Riesgo inicial |
| --- | --- | --- | --- | --- |
| 17.3 | Resolver filtros contra el catálogo sin ejecutar aproximaciones | **CUMPLE** | `app/copilot_compiler.py:160` usa coincidencia única y umbral del 72 % para candidatos por valor completo; `app/copilot_service.py:1044` lo comparte con la ruta nativa. La prueba `test_s5_catalogo_nativo_exacto_errata_y_valor_no_relacionado` cubre el valor exacto, la errata confirmada, un valor sin relación y un valor válido que no tiene ventas en el período. | Medio |
| 17.7 | Detectar y frenar discrepancias del contrato; evaluación de los 40 casos | **CUMPLE local / PARCIAL en validación live** | [Informe offline por turno](planificador-v2.23-offline.md): **40 exactos, 0 aclaraciones/no implementados, 0 discrepantes ejecutados**, con 206/206 menciones conciliadas. `tests/copilot_eval/test_planner.py:100,354` registra el diff y fuerza planes incorrectos plausibles. `app/copilot_planner.py:69` verifica la semántica explícita antes de ejecutar; `app/routers/copilot.py:1258` guarda una señal idempotente para «No era esto». No hubo nueva medición de exactitud o latencia con el proveedor real. | Alto |
| T6 | Lint y controles accesibles | **CUMPLE** | ESLint: salida 0 sin desactivar reglas. `CopilotResult.tsx:140` no escucha clics sobre `<tr>`; `CopilotAcciones.tsx:24` usa un botón en la celda con estado expandido, Escape y devolución de foco. `copilot-acciones.test.mjs` comprueba controles nativos, selección y animaciones condicionadas a movimiento reducido. | Medio |
| S1 | Texto útil con evidencia y sin narrador | **CUMPLE** | `app/copilot_service.py:779` genera texto desde la evidencia cuando no hay cliente o se produce un error; la interfaz lo muestra abierto. `test_s1_resumen_de_kpi_sin_narrador_o_tras_timeout`: 26.616,00 € ficticios, sin texto de configuración, sin llamada al planificador y con razón técnica privada registrada. | Medio |
| S5 | No sugerir una categoría sin relación | **CUMPLE** | La prueba S5 comprueba «Zapatillas Lunares» sin candidatos ni evidencia de resultados; «Portatles» ofrece «Portátiles», que solo se aplica al confirmar. | Medio |

### PL37 · Qué se puede demostrar

La corrida live previa guardó el estado discrepante y las 19 menciones conciliadas, pero no el contrato observado: **no se puede recuperar el campo exacto que difirió en esa corrida**. El contrato esperado es ventas en euros, puente de precio/volumen/mix por **marca**, noviembre de 2026 frente a noviembre de 2025, sin filtros, límite ni orden explícito.

La causa comprobable en código era que el prompt podía tratar «piezas» como otra métrica y que un contrato válido según el esquema no tenía por qué mantener el tipo de análisis, el fabricante ni las ventanas que la pregunta nombraba. No hay evidencia de un fallo de catálogo: «fabricantes» es una agrupación, no un valor de filtro. Las pruebas reproducen las alternativas —familia, desglose ordinario y otro mes—: se distinguen, se solicita un único reintento y, si el plan sigue contradiciendo la pregunta, no se emite ningún bloque analítico. Un tramo con día explícito no se ensancha a un mes completo. «No era esto» ofrece reformular sin ejecutar otra consulta automáticamente.

## Fase 0 · Comandos, totales y cambios

| Comprobación ejecutada | Estado | Resultado |
| --- | --- | --- |
| `python -B -m pytest -q -p no:cacheprovider --disable-warnings --tb=short -r s` | **CUMPLE** | **220 pasan, 53 subpruebas pasan, 4 se omiten**, salida 0 y sin errores de colección. Las omisiones corresponden a dos pruebas `--live` y dos de PostgreSQL aislado sin conexión de prueba configurada. |
| Batería focalizada de Copilot, señales y evidencia | **CUMPLE** | **76 pasan, 3 se omiten**, salida 0. Se conserva el conjunto de la auditoría original, ampliado con regresiones v2.22/v2.23. |
| Banco original `tests/copilot_eval/test_golden.py` | **CUMPLE** | Sus dos pruebas pasan dentro de la batería focalizada y de pytest global. El nuevo informe de planificación se genera explícitamente con `--informe-planificador`. |
| `node --test` en frontend | **CUMPLE** | **31 pasan**: 5 de Copilot y 26 de Power BI. |
| `tsc --noEmit -p tsconfig.app.json` y `tsconfig.node.json` | **CUMPLE** | Salida 0 en las dos configuraciones. |
| `npm run lint` | **CUMPLE** | Salida 0; solucionados los ocho errores previos, sin exenciones nuevas. |
| `npm run build` | **CUMPLE** | Salida 0; sigue el aviso no bloqueante de Vite sobre tamaño de paquetes. |
| Evaluaciones reales de modelos y PostgreSQL aislado | **OMITIDO JUSTIFICADO** | No se usó cuota externa ni una base real. Los resultados con el proveedor simulado no validan los límites de latencia ni la generalización live. |
| `git diff --check` | **CUMPLE** | Sin errores de espacios; permanecen avisos de conversión de fin de línea del entorno Windows. |

Correcciones de la Fase 0:

- **Importación:** `66bc51d` sustituyó el límite artificial del −200 % por `_margin_percentage` y dejó de recortar el porcentaje importado. Se corrigió el test obsoleto, no la carga: comprueba pérdida sin recorte y la base absoluta de MGD en importación.
- **Marginalidad:** la tasa de la vista no existe con ventas netas iguales o inferiores a cero. Se corrigió el cálculo ponderado en `app/margin_service.py:32`, no la expectativa: quedan N/D las tasas y diferencias en puntos, y se conservan los importes en euros.
- **Historial de agentes:** `app/agent_execution.py:39` ordena por inicio descendente y, si coincide, por ID descendente. El test fuerza el empate para que no dependa de la resolución del reloj.
