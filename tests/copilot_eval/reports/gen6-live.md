# Línea base de AI Copilot

- Revisión: `v2.21 local, GEN=6` · fecha de referencia fija: 2026-11-30.
- Modo: live con datos ficticios.
- 127 casos; 137 turnos de endpoint real sobre SQLite en memoria.
- Resueltos con evidencia: **66/137 (48.2%)**. Aclaraciones y orientación no cuentan como resolución.
- Contrato o conducta exactos: **74/137 (54.0%)**.
- Importes y porcentajes visibles conciliados: **992/1049**.
- Conciliación por valor y redondeo; no valida atribución a una fila, unidades, causas ni calidad narrativa.
- Las latencias son locales; las etapas pueden solaparse y no deben sumarse. Sin juez LLM.

| Grupo | Turnos | Resueltos | Exactos | Cifras conciliadas |
|---|---:|---:|---:|---:|
| ventas | 18 | 14 | 14 | 13/19 |
| comparativas | 15 | 3 | 6 | 22/22 |
| rankings | 14 | 12 | 6 | 244/244 |
| multidimension | 12 | 12 | 9 | 233/233 |
| mensuales | 10 | 8 | 7 | 148/166 |
| puente | 8 | 6 | 3 | 70/103 |
| seguimientos | 18 | 7 | 12 | 20/20 |
| ambiguas | 8 | 0 | 2 | 0/0 |
| fuera_alcance | 10 | 0 | 9 | 0/0 |
| coloquiales | 12 | 4 | 4 | 242/242 |
| ortografia | 12 | 0 | 2 | 0/0 |

| Etapa | Turnos medidos | p50 ms | p95 ms |
|---|---:|---:|---:|
| Consultas y evidencia | 84 | 0.58 | 1.98 |
| Contexto | 120 | 0.00 | 0.01 |
| Endpoint total | 137 | 7.15 | 3943.01 |
| Interpretación | 137 | 0.82 | 1.42 |
| Modelo remoto | 40 | 488.64 | 5285.98 |
| Presentación/narración | 40 | 690.79 | 5462.12 |
| SQLite (incluye persistencia) | 137 | 0.34 | 1.40 |

## Proveedor y coste
- Modelos efectivos observados: {'gpt-6.2-sol': 15}.
- Turnos con llamada remota completada: 15/40; 97 turnos no invocaron al proveedor.
- Acierto de caché por llamada: 0/15; tokens cacheados: 0/34529.
- Coste medio estimado por turno del banco: USD 0.000737.
- Coste estimado de las llamadas con tarifa y uso conocidos: USD 0.100960. Sin estimación: 0.
- Tarifas estándar del 03/12/2026; no es una factura. No imputa posibles tokens de peticiones fallidas sin uso devuelto.

## Diferencias y casos sin resolver

| Caso/turno | Resultado | Campos distintos | Cifras |
|---|---|---|---|
| ventas-1/1 | aclaracion | medida, fechas | 0/0 |
| ventas-4/1 | resuelto | — | 1/2 |
| ventas-5/1 | aclaracion | medida, fechas | 0/0 |
| ventas-6/1 | orientacion | medida, fechas | 0/0 |
| ventas-9/1 | resuelto | — | 1/2 |
| ventas-13/1 | resuelto | — | 1/2 |
| ventas-15/1 | resuelto | — | 1/2 |
| ventas-16/1 | aclaracion | filtros, medida, fechas | 0/0 |
| ventas-17/1 | resuelto | — | 1/2 |
| ventas-18/1 | resuelto | — | 1/2 |
| comparativas-1/1 | aclaracion | comparable, medida, fechas | 0/0 |
| comparativas-3/1 | error | — | 0/0 |
| comparativas-4/1 | error | comparable | 0/0 |
| comparativas-5/1 | error | comparable | 0/0 |
| comparativas-6/1 | orientacion | comparable, medida, fechas | 0/0 |
| comparativas-7/1 | error | — | 0/0 |
| comparativas-8/1 | error | comparable, fechas | 0/0 |
| comparativas-9/1 | error | — | 0/0 |
| comparativas-10/1 | error | comparable | 0/0 |
| comparativas-11/1 | error | — | 0/0 |
| comparativas-12/1 | orientacion | medida, fechas | 0/0 |
| comparativas-13/1 | error | comparable | 0/0 |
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
| puente-6/1 | error | — | 0/0 |
| puente-7/1 | resuelto | comparable | 12/19 |
| puente-8/1 | aclaracion | comparable, medida, fechas | 0/0 |
| seguimientos-1/1 | error | — | 0/0 |
| seguimientos-2/1 | error | — | 0/0 |
| seguimientos-3/1 | error | — | 0/0 |
| seguimientos-4/2 | orientacion | agrupacion, medida, fechas | 0/0 |
| seguimientos-5/1 | error | comparable | 0/0 |
| seguimientos-5/2 | aclaracion | comparable, agrupacion, medida, fechas | 0/0 |
| seguimientos-6/2 | orientacion | agrupacion, filtros, medida, fechas | 0/0 |
| seguimientos-7/1 | error | — | 0/0 |
| seguimientos-7/2 | error | — | 0/0 |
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
| coloquiales-5/1 | error | — | 0/0 |
| coloquiales-6/1 | orientacion | medida, fechas | 0/0 |
| coloquiales-7/1 | aclaracion | medida, fechas | 0/0 |
| coloquiales-8/1 | error | — | 0/0 |
| coloquiales-9/1 | resuelto | comparable | 44/44 |
| coloquiales-10/1 | error | — | 0/0 |
| coloquiales-12/1 | resuelto | comparable | 98/98 |
| ortografia-1/1 | orientacion | medida, fechas | 0/0 |
| ortografia-2/1 | aclaracion | medida, fechas | 0/0 |
| ortografia-3/1 | aclaracion | medida, fechas | 0/0 |
| ortografia-4/1 | error | — | 0/0 |
| ortografia-5/1 | orientacion | medida, fechas | 0/0 |
| ortografia-6/1 | orientacion | medida, fechas | 0/0 |
| ortografia-7/1 | orientacion | medida, fechas | 0/0 |
| ortografia-8/1 | orientacion | agrupacion, medida, fechas | 0/0 |
| ortografia-9/1 | error | — | 0/0 |
| ortografia-10/1 | error | medida | 0/0 |
| ortografia-11/1 | error | comparable | 0/0 |
| ortografia-12/1 | orientacion | agrupacion, medida, fechas | 0/0 |
