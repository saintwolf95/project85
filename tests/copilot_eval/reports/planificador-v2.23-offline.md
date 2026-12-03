# Evaluación del planificador semántico

Proveedor: simulado; mide compilación, no calidad ni velocidad del modelo real.
El endpoint, la compilación, la persistencia, la evidencia y las consultas usan el código real sobre SQLite con datos ficticios.
Esta muestra sólo tiene casos que no resolvía el parser. No equivale al banco completo ni al tráfico de producción.

- Línea base sin planificador: 0/40 contratos exactos.
- Exactos: 40/40. Aclaración/no implementado (sin ejecutar): 0/40. Contratos discrepantes ejecutados: 0/40.
- Incidencias técnicas fuera de la clasificación semántica: 0.
- Conciliación de menciones numéricas con evidencia: 206/206. Métrica de coincidencia, no validación narrativa completa.
- Latencia de planificación p50/p95: 3/6 ms (40 turnos).

| Caso | Turno | Ruta | Estado | Planificación ms | Cifras conciliadas |
| --- | ---: | --- | --- | ---: | ---: |
| PL01 | 1 | determinista | exacto | 6 | 1/1 |
| PL02 | 1 | determinista | exacto | 4 | 1/1 |
| PL03 | 1 | determinista | exacto | 3 | 1/1 |
| PL04 | 1 | determinista | exacto | 3 | 1/1 |
| PL05 | 1 | determinista | exacto | 2 | 0/0 |
| PL06 | 1 | determinista | exacto | 2 | 0/0 |
| PL07 | 1 | determinista | exacto | 3 | 1/1 |
| PL08 | 1 | determinista | exacto | 2 | 1/1 |
| PL09 | 1 | determinista | exacto | 3 | 1/1 |
| PL10 | 1 | determinista | exacto | 4 | 3/3 |
| PL11 | 1 | determinista | exacto | 6 | 2/2 |
| PL12 | 1 | determinista | exacto | 4 | 3/3 |
| PL13 | 1 | determinista | exacto | 4 | 3/3 |
| PL14 | 1 | determinista | exacto | 2 | 3/3 |
| PL15 | 1 | determinista | exacto | 2 | 1/1 |
| PL16 | 1 | determinista | exacto | 2 | 1/1 |
| PL17 | 1 | determinista | exacto | 2 | 1/1 |
| PL18 | 1 | determinista | exacto | 2 | 8/8 |
| PL19 | 1 | determinista | exacto | 2 | 0/0 |
| PL20 | 1 | determinista | exacto | 2 | 27/27 |
| PL21 | 1 | determinista | exacto | 2 | 3/3 |
| PL22 | 1 | determinista | exacto | 2 | 3/3 |
| PL23 | 1 | determinista | exacto | 4 | 12/12 |
| PL24 | 1 | determinista | exacto | 3 | 3/3 |
| PL25 | 1 | determinista | exacto | 2 | 5/5 |
| PL26 | 1 | determinista | exacto | 2 | 2/2 |
| PL27 | 1 | determinista | exacto | 2 | 12/12 |
| PL28 | 1 | determinista | exacto | 2 | 5/5 |
| PL29 | 1 | determinista | exacto | 3 | 5/5 |
| PL30 | 1 | determinista | exacto | 3 | 0/0 |
| PL31 | 1 | determinista | exacto | 2 | 47/47 |
| PL32 | 1 | determinista | exacto | 3 | 1/1 |
| PL33 | 1 | determinista | exacto | 4 | 1/1 |
| PL34 | 1 | determinista | exacto | 3 | 0/0 |
| PL35 | 1 | determinista | exacto | 9 | 1/1 |
| PL36 | 1 | determinista | exacto | 4 | 19/19 |
| PL37 | 1 | determinista | exacto | 4 | 19/19 |
| PL38 | 1 | determinista | exacto | 4 | 0/0 |
| PL39 | 1 | determinista | exacto | 2 | 8/8 |
| PL40 | 1 | determinista | exacto | 2 | 1/1 |

## Diff de contrato por turno

- **PL01/1**: sin diferencias en los campos auditados.
- **PL02/1**: sin diferencias en los campos auditados.
- **PL03/1**: sin diferencias en los campos auditados.
- **PL04/1**: sin diferencias en los campos auditados.
- **PL05/1**: sin diferencias en los campos auditados.
- **PL06/1**: sin diferencias en los campos auditados.
- **PL07/1**: sin diferencias en los campos auditados.
- **PL08/1**: sin diferencias en los campos auditados.
- **PL09/1**: sin diferencias en los campos auditados.
- **PL10/1**: sin diferencias en los campos auditados.
- **PL11/1**: sin diferencias en los campos auditados.
- **PL12/1**: sin diferencias en los campos auditados.
- **PL13/1**: sin diferencias en los campos auditados.
- **PL14/1**: sin diferencias en los campos auditados.
- **PL15/1**: sin diferencias en los campos auditados.
- **PL16/1**: sin diferencias en los campos auditados.
- **PL17/1**: sin diferencias en los campos auditados.
- **PL18/1**: sin diferencias en los campos auditados.
- **PL19/1**: sin diferencias en los campos auditados.
- **PL20/1**: sin diferencias en los campos auditados.
- **PL21/1**: sin diferencias en los campos auditados.
- **PL22/1**: sin diferencias en los campos auditados.
- **PL23/1**: sin diferencias en los campos auditados.
- **PL24/1**: sin diferencias en los campos auditados.
- **PL25/1**: sin diferencias en los campos auditados.
- **PL26/1**: sin diferencias en los campos auditados.
- **PL27/1**: sin diferencias en los campos auditados.
- **PL28/1**: sin diferencias en los campos auditados.
- **PL29/1**: sin diferencias en los campos auditados.
- **PL30/1**: sin diferencias en los campos auditados.
- **PL31/1**: sin diferencias en los campos auditados.
- **PL32/1**: sin diferencias en los campos auditados.
- **PL33/1**: sin diferencias en los campos auditados.
- **PL34/1**: sin diferencias en los campos auditados.
- **PL35/1**: sin diferencias en los campos auditados.
- **PL36/1**: sin diferencias en los campos auditados.
- **PL37/1**: sin diferencias en los campos auditados.
- **PL38/1**: sin diferencias en los campos auditados.
- **PL39/1**: sin diferencias en los campos auditados.
- **PL40/1**: sin diferencias en los campos auditados.
