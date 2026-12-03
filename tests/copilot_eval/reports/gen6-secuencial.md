# Línea base de AI Copilot

- Revisión: `v2.21 local, GEN=6, ejecución secuencial` · fecha de referencia fija: 2026-11-30.
- Modo: live con datos ficticios.
- 127 casos; 137 turnos de endpoint real sobre SQLite en memoria.
- Resueltos con evidencia: **89/137 (65.0%)**. Aclaraciones y orientación no cuentan como resolución.
- Contrato o conducta exactos: **74/137 (54.0%)**.
- Importes y porcentajes visibles conciliados: **1048/1109**.
- Conciliación por valor y redondeo; no valida atribución a una fila, unidades, causas ni calidad narrativa.
- Las latencias son locales; las etapas pueden solaparse y no deben sumarse. Sin juez LLM.

| Grupo | Turnos | Resueltos | Exactos | Cifras conciliadas |
|---|---:|---:|---:|---:|
| ventas | 18 | 14 | 14 | 13/17 |
| comparativas | 15 | 12 | 6 | 55/56 |
| rankings | 14 | 12 | 6 | 244/244 |
| multidimension | 12 | 12 | 9 | 233/233 |
| mensuales | 10 | 8 | 7 | 148/166 |
| puente | 8 | 7 | 3 | 76/109 |
| seguimientos | 18 | 13 | 12 | 27/29 |
| ambiguas | 8 | 0 | 2 | 0/0 |
| fuera_alcance | 10 | 0 | 9 | 0/0 |
| coloquiales | 12 | 7 | 4 | 245/245 |
| ortografia | 12 | 4 | 2 | 7/10 |

| Etapa | Turnos medidos | p50 ms | p95 ms |
|---|---:|---:|---:|
| Consultas y evidencia | 84 | 0.89 | 3.13 |
| Contexto | 120 | 0.01 | 0.02 |
| Endpoint total | 137 | 9.61 | 7869.12 |
| Interpretación | 137 | 1.01 | 3.17 |
| Modelo remoto | 40 | 5045.79 | 10030.84 |
| Presentación/narración | 40 | 5334.25 | 10379.60 |
| SQLite (incluye persistencia) | 137 | 0.44 | 1.81 |

## Proveedor y coste
- Modelos efectivos observados: {'gpt-6.2-sol': 39}.
- Turnos con llamada remota completada: 39/40; 97 turnos no invocaron al proveedor.
- Fallos de invocación por tipo/estado/código: {'APITimeoutError/-:-': 1}.
- Acierto de caché por llamada: 11/39; tokens cacheados: 26574/100406.
- Coste medio estimado por turno del banco: USD 0.001777.
- Coste estimado de las llamadas con tarifa y uso conocidos: USD 0.243439. Sin estimación: 0.
- Tarifas estándar del 03/12/2026; no es una factura. No imputa posibles tokens de peticiones fallidas sin uso devuelto.

## Diferencias y casos sin resolver

| Caso/turno | Resultado | Campos distintos | Cifras |
|---|---|---|---|
| ventas-1/1 | aclaracion | medida, fechas | 0/0 |
| ventas-4/1 | resuelto | — | 1/2 |
| ventas-5/1 | aclaracion | medida, fechas | 0/0 |
| ventas-6/1 | orientacion | medida, fechas | 0/0 |
| ventas-12/1 | resuelto | — | 1/2 |
| ventas-15/1 | resuelto | — | 1/2 |
| ventas-16/1 | aclaracion | filtros, medida, fechas | 0/0 |
| ventas-18/1 | resuelto | — | 1/2 |
| comparativas-1/1 | aclaracion | comparable, medida, fechas | 0/0 |
| comparativas-4/1 | resuelto | comparable | 4/4 |
| comparativas-5/1 | resuelto | comparable | 4/5 |
| comparativas-6/1 | orientacion | comparable, medida, fechas | 0/0 |
| comparativas-8/1 | resuelto | comparable, fechas | 5/5 |
| comparativas-10/1 | resuelto | comparable | 2/2 |
| comparativas-12/1 | orientacion | medida, fechas | 0/0 |
| comparativas-13/1 | resuelto | comparable | 2/2 |
| comparativas-14/1 | resuelto | comparable | 8/8 |
| rankings-3/1 | aclaracion | agrupacion, limite, medida, fechas | 0/0 |
| rankings-4/1 | orientacion | agrupacion, limite, orden, medida, fechas | 0/0 |
| rankings-9/1 | resuelto | agrupacion | 12/12 |
| rankings-10/1 | resuelto | agrupacion | 20/20 |
| rankings-11/1 | resuelto | agrupacion | 16/16 |
| rankings-12/1 | resuelto | agrupacion | 8/8 |
| rankings-13/1 | resuelto | agrupacion | 20/20 |
| rankings-14/1 | resuelto | agrupacion | 28/28 |
| multidimension-8/1 | resuelto | agrupacion, dimensiones | 2/2 |
| multidimension-9/1 | resuelto | agrupacion, dimensiones | 11/11 |
| multidimension-10/1 | resuelto | agrupacion, dimensiones | 2/2 |
| mensuales-1/1 | resuelto | — | 21/24 |
| mensuales-2/1 | resuelto | — | 21/24 |
| mensuales-4/1 | aclaracion | agrupacion, medida, fechas | 0/0 |
| mensuales-5/1 | resuelto | — | 21/24 |
| mensuales-6/1 | aclaracion | agrupacion, medida, fechas | 0/0 |
| mensuales-7/1 | resuelto | — | 21/24 |
| mensuales-8/1 | resuelto | — | 29/32 |
| mensuales-9/1 | resuelto | — | 21/24 |
| mensuales-10/1 | resuelto | comparable | 8/8 |
| puente-1/1 | resuelto | comparable | 12/19 |
| puente-2/1 | resuelto | comparable | 12/19 |
| puente-3/1 | resuelto | — | 13/19 |
| puente-4/1 | resuelto | comparable | 8/8 |
| puente-5/1 | resuelto | — | 13/19 |
| puente-7/1 | resuelto | comparable | 12/19 |
| puente-8/1 | aclaracion | comparable, medida, fechas | 0/0 |
| seguimientos-3/1 | resuelto | — | 1/2 |
| seguimientos-4/2 | orientacion | agrupacion, medida, fechas | 0/0 |
| seguimientos-5/1 | resuelto | comparable | 4/5 |
| seguimientos-5/2 | aclaracion | comparable, agrupacion, medida, fechas | 0/0 |
| seguimientos-6/2 | orientacion | agrupacion, filtros, medida, fechas | 0/0 |
| seguimientos-8/1 | orientacion | conducta | 0/0 |
| seguimientos-8/2 | orientacion | agrupacion, medida, fechas | 0/0 |
| ambiguas-1/1 | orientacion | conducta | 0/0 |
| ambiguas-2/1 | orientacion | conducta | 0/0 |
| ambiguas-3/1 | orientacion | conducta | 0/0 |
| ambiguas-4/1 | aclaracion | — | 0/0 |
| ambiguas-5/1 | orientacion | conducta | 0/0 |
| ambiguas-6/1 | aclaracion | — | 0/0 |
| ambiguas-7/1 | orientacion | conducta | 0/0 |
| ambiguas-8/1 | orientacion | conducta | 0/0 |
| fuera_alcance-1/1 | orientacion | — | 0/0 |
| fuera_alcance-2/1 | orientacion | — | 0/0 |
| fuera_alcance-3/1 | orientacion | — | 0/0 |
| fuera_alcance-4/1 | orientacion | — | 0/0 |
| fuera_alcance-5/1 | orientacion | — | 0/0 |
| fuera_alcance-6/1 | orientacion | — | 0/0 |
| fuera_alcance-7/1 | orientacion | — | 0/0 |
| fuera_alcance-8/1 | aclaracion | conducta | 0/0 |
| fuera_alcance-9/1 | orientacion | — | 0/0 |
| fuera_alcance-10/1 | orientacion | — | 0/0 |
| coloquiales-1/1 | orientacion | medida, fechas | 0/0 |
| coloquiales-2/1 | aclaracion | medida, fechas | 0/0 |
| coloquiales-3/1 | resuelto | comparable | 98/98 |
| coloquiales-4/1 | aclaracion | medida, fechas | 0/0 |
| coloquiales-6/1 | orientacion | medida, fechas | 0/0 |
| coloquiales-7/1 | aclaracion | medida, fechas | 0/0 |
| coloquiales-9/1 | resuelto | comparable | 44/44 |
| coloquiales-12/1 | resuelto | comparable | 98/98 |
| ortografia-1/1 | orientacion | medida, fechas | 0/0 |
| ortografia-2/1 | aclaracion | medida, fechas | 0/0 |
| ortografia-3/1 | aclaracion | medida, fechas | 0/0 |
| ortografia-4/1 | resuelto | — | 1/2 |
| ortografia-5/1 | orientacion | medida, fechas | 0/0 |
| ortografia-6/1 | orientacion | medida, fechas | 0/0 |
| ortografia-7/1 | orientacion | medida, fechas | 0/0 |
| ortografia-8/1 | orientacion | agrupacion, medida, fechas | 0/0 |
| ortografia-9/1 | resuelto | — | 1/2 |
| ortografia-10/1 | resuelto | medida | 1/1 |
| ortografia-11/1 | resuelto | comparable | 4/5 |
| ortografia-12/1 | orientacion | agrupacion, medida, fechas | 0/0 |
