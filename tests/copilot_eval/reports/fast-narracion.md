# Prueba live de Fast en narración · GPT‑6.2 Sol

Consulta determinista sobre ventas ficticias. Requests alternos por modalidad; primera tarjeta anterior al modelo.
Latencias de eventos backend (excluyen navegador y proxy). La muestra es exploratoria: no es un SLA.

| Solicitud | Modalidad efectiva | Primera tarjeta p50/p95 | Primer texto p50/p95 | Fin p50/p95 | Coste medio USD |
|---|---|---:|---:|---:|---:|
| default | default: 8 | 11 / 30 ms (n=8) | 1607 / 3464 ms (n=8) | 2945 / 4793 ms (n=8) | 0.001202 (n=8) |
| fast | fast: 8 | 9 / 11 ms (n=8) | 1080 / 2418 ms (n=8) | 1668 / 3200 ms (n=8) | 0.002553 (n=8) |

Costes estimados con las tarifas estándar/Fast publicadas para el nivel efectivo. No incluye llamadas sin uso conocido.
