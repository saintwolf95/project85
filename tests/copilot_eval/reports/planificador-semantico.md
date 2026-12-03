# Evaluación del planificador semántico · 03/12/2026

Estado: v2.21 local, mejora documentada como v2.17. El planificador queda desactivado por defecto. Sin despliegue.

Se usó el endpoint real con datos ficticios en SQLite, fecha de referencia 30/11/2026 y el [banco de 40 preguntas](../golden-planner.yaml) que el parser no resolvía. En modo live solo la interpretación llamó a GPT-6 Luna (esfuerzo low); el cálculo y la evidencia son del backend. El contrato se compara con expectativas escritas antes de la ejecución.

| Medición | Parser sin planificador | Modelo simulado | GPT-6 Luna real |
| --- | ---: | ---: | ---: |
| Preguntas resueltas | 0/40 | 40/40 | 38/40 (95 %) |
| Contratos exactos | 0/40 | 40/40 | 38/40 (95 %) |
| Menciones monetarias o porcentuales conciliadas | — | 206/206 | 168/168 |
| Latencia de planificación p50 / p95 | — | 4 / 11 ms | 1.792 / 2.261 ms |

- En el subconjunto de rescate, las orientaciones bajaron un 95 % (de 40 a 2). No es una estimación de la reducción en todo el banco original ni en producción. El 95 % de exactitud se observa en este subconjunto y esta ejecución, sin afirmar que sea estable.
- La conciliación compara menciones monetarias y porcentuales con la evidencia firmada; para el puente reconstruye las sumas desde las filas firmadas. No mide afirmaciones narrativas, ni todos los valores sin símbolo. Las pruebas del banco original siguen verificando que la ruta rápida no cae por debajo de la línea base.
- La mediana real excede los 1.200 ms exigidos. Las dos preguntas que quedaron en orientación en la corrida final son puentes que el compilador no pudo aceptar con el contrato emitido. En las primeras dos corridas exploratorias, la resolución fue 37/40 y 36/40, con p50 de 2.095 y 2.040 ms; entre éstas y la definitiva se corrigieron la presentación determinista de KPI y las instrucciones de orientación temporal.
- La métrica de latencia incluye llamada, validación y compilación (y reintento si lo hubo); no es la latencia total del turno. El tiempo con el modelo simulado no sirve para estimar la latencia del proveedor.

Reproducir: `python -m pytest -q tests/copilot_eval/test_planner.py -k golden --informe-planificador resultado.md`. Añadir `--live` con `OPENAI_API_KEY` para repetir con el proveedor. [Contrato oficial de function calling estricto](https://developers.openai.com/api/docs/guides/function-calling).

## Detalle de la corrida final con Luna

| Caso | Ruta | Resuelto | Contrato exacto | Planificación ms | Cifras conciliadas |
| --- | --- | --- | --- | ---: | ---: |
| PL01 | determinista | Sí | Sí | 2253 | 1/1 |
| PL02 | determinista | Sí | Sí | 1601 | 1/1 |
| PL03 | determinista | Sí | Sí | 2095 | 1/1 |
| PL04 | determinista | Sí | Sí | 1753 | 1/1 |
| PL05 | determinista | Sí | Sí | 1477 | 0/0 |
| PL06 | determinista | Sí | Sí | 1645 | 0/0 |
| PL07 | determinista | Sí | Sí | 1492 | 1/1 |
| PL08 | determinista | Sí | Sí | 1620 | 1/1 |
| PL09 | determinista | Sí | Sí | 1509 | 1/1 |
| PL10 | determinista | Sí | Sí | 1816 | 3/3 |
| PL11 | determinista | Sí | Sí | 1725 | 2/2 |
| PL12 | determinista | Sí | Sí | 1707 | 3/3 |
| PL13 | determinista | Sí | Sí | 2409 | 3/3 |
| PL14 | determinista | Sí | Sí | 1546 | 3/3 |
| PL15 | determinista | Sí | Sí | 1640 | 1/1 |
| PL16 | determinista | Sí | Sí | 4047 | 1/1 |
| PL17 | determinista | Sí | Sí | 1604 | 1/1 |
| PL18 | determinista | Sí | Sí | 1633 | 8/8 |
| PL19 | determinista | Sí | Sí | 1816 | 0/0 |
| PL20 | determinista | Sí | Sí | 2161 | 27/27 |
| PL21 | determinista | Sí | Sí | 1688 | 3/3 |
| PL22 | determinista | Sí | Sí | 1776 | 3/3 |
| PL23 | determinista | Sí | Sí | 1874 | 12/12 |
| PL24 | determinista | Sí | Sí | 2091 | 3/3 |
| PL25 | determinista | Sí | Sí | 1544 | 5/5 |
| PL26 | determinista | Sí | Sí | 1833 | 2/2 |
| PL27 | determinista | Sí | Sí | 1847 | 12/12 |
| PL28 | determinista | Sí | Sí | 1926 | 5/5 |
| PL29 | determinista | Sí | Sí | 2162 | 5/5 |
| PL30 | determinista | Sí | Sí | 2009 | 0/0 |
| PL31 | determinista | Sí | Sí | 1809 | 47/47 |
| PL32 | determinista | Sí | Sí | 1916 | 1/1 |
| PL33 | determinista | Sí | Sí | 1628 | 1/1 |
| PL34 | determinista | Sí | Sí | 1659 | 0/0 |
| PL35 | determinista | Sí | Sí | 1917 | 1/1 |
| PL36 | orientacion | No | No | 2110 | 0/0 |
| PL37 | orientacion | No | No | 1932 | 0/0 |
| PL38 | determinista | Sí | Sí | 1925 | 0/0 |
| PL39 | determinista | Sí | Sí | 1726 | 8/8 |
| PL40 | determinista | Sí | Sí | 1614 | 1/1 |

- PL36: No implementado: ese criterio de ordenación. No he calculado una alternativa distinta.
- PL37: No implementado: ese desglose de precio, volumen y mix. No he calculado una alternativa distinta.
