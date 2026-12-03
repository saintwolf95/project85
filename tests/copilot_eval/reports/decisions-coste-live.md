# Comparación de coste y latencia Auto / Terra

GEN=5, 8 pares sintéticos del endpoint real, con fecha fija, SQLite y proveedor real. Coste estimado a tarifa estándar. No incluye intentos sin uso devuelto; el coste conocido es un mínimo.

| Caso | Solicitado | Aplicado | Endpoint ms | Decisions | Coste conocido USD | Completo |
| --- | --- | --- | ---: | --- | ---: | --- |
| ventas-1 | terra | terra | 21 | — | 0.00000000 | Sí |
| ventas-1 | auto | terra | 396 | timeout | 0.00000000 | No |
| comparativas-1 | terra | terra | 11 | — | 0.00000000 | Sí |
| comparativas-1 | auto | terra | 397 | timeout | 0.00000000 | No |
| rankings-13 | terra | terra | 10 | — | 0.00000000 | Sí |
| rankings-13 | auto | terra | 400 | timeout | 0.00000000 | No |
| multidimension-1 | terra | terra | 14 | — | 0.00000000 | Sí |
| multidimension-1 | auto | terra | 328 | ok | 0.00009130 | Sí |
| mensuales-5 | terra | terra | 9 | — | 0.00000000 | Sí |
| mensuales-5 | auto | terra | 369 | timeout | 0.00000000 | No |
| puente-1 | terra | terra | 7 | — | 0.00000000 | Sí |
| puente-1 | auto | terra | 404 | timeout | 0.00000000 | No |
| fuera_alcance-1 | terra | terra | 6 | — | 0.00000000 | Sí |
| fuera_alcance-1 | auto | terra | 399 | timeout | 0.00000000 | No |
| coloquiales-12 | terra | terra | 15583 | — | 0.03313750 | Sí |
| coloquiales-12 | auto | terra | 16432 | timeout | 0.02122580 | No |

- terra: media del coste conocido USD 0.00414219; coste completo en 8/8 turnos.
- auto: media del coste conocido USD 0.00266464; coste completo en 1/8 turnos.
- Diferencia de latencia por pareja Auto−Terra: p50 388 ms, p95 691 ms. Incluye variabilidad de la narración y posibles diferencias de perfil.
