# Comparación live de AI Copilot — 3 de diciembre de 2026

**Decisión: mantener GEN=5 por defecto.** GEN=6 igualó el contrato, pero concilió menos menciones y su p95 total excedió el tope de +15 %.

| Métrica | [GEN=5](gen5-secuencial.md) | [GEN=6](gen6-secuencial.md) |
|---|---:|---:|
| Modelo efectivo (perfil Terra) | GPT‑5.6 Terra | GPT‑6.2 Sol |
| Resueltos con evidencia | 89/137 | 89/137 |
| Contrato o conducta exactos | 74/137 (54,0 %) | 74/137 (54,0 %) |
| Importes y porcentajes conciliados | 1.170/1.223 (95,67 %) | 1.048/1.109 (94,50 %) |
| p50 / p95 del endpoint | 9,78 ms / 6.142,71 ms | 9,61 ms / 7.869,12 ms |
| p50 / p95 del tramo de modelo | 4.297,79 ms / 10.505,95 ms | 5.045,79 ms / 10.030,84 ms |
| Turnos con invocación completada | 40/40 | 39/40 |
| Llamadas con tokens en caché | 12/40 | 11/39 |
| Tokens de entrada cacheados | 31,90 % (25.471/79.848) | 26,47 % (26.574/100.406) |
| Coste medio estimado por turno del banco | USD 0,002120 | USD 0,001777 |
| Coste estimado total | USD 0,290401 | USD 0,243439 |

El p95 total subió **28,11 %**. El máximo aceptable era 7.064,12 ms. Hubo un timeout en GEN=6, sin información de tokens devuelta. Los costes son estimaciones, no factura ni ahorro garantizado. El p50 total está dominado por los 97 turnos que no necesitaron invocar al proveedor.

## Alcance y comprobaciones

- Mismos 127 casos y 137 turnos, endpoint real sobre SQLite en memoria con la misma empresa ficticia. Ejecuciones secuenciales, con 2,1 s mínimos entre inicios de llamadas cuando fue necesario; la espera artificial no se cuenta como latencia. No se conectó con producción.
- Se probó el perfil Terra de extremo a extremo. Pruebas independientes y sintéticas confirmaron que los tres modelos de GEN=6 admiten el modo `all_turns`. En una comprobación separada con la configuración final, GPT‑6.2 Sol reutilizó el identificador de la primera respuesta en el segundo turno; la interpretación y las fechas de ambos turnos coincidieron con el contrato esperado.
- La corrida completa mide la ruta Responses con continuidad habilitada. La opción explícita `reasoning.context=all_turns` se verificó aparte; no se atribuye a esa opción una mejora en el banco completo.
- La conciliación es por aparición del valor redondeado en la evidencia, no por atribución a una fila o evaluación de calidad narrativa. GEN=6 y GEN=5 no enunciaron el mismo número de cifras. No se puede atribuir la diferencia solo al modelo: también varían transporte y composición del prompt.
- Primera corrida exploratoria: [GEN=5](gen5-live.md) y [GEN=6](gen6-live.md). Se descartó para la decisión porque solo completó 18/40 y 15/40 invocaciones, respectivamente.
