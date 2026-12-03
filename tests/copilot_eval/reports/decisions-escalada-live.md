# Escalada de esfuerzo con GPT‑6 Luna

Tres pares sintéticos: mismo modelo, low→medium con previous_response_id frente a petición nueva a medium. La respuesta semilla se crea solo para el experimento y se elimina. No se usaron datos de negocio.

| Par | Modalidad | ms | Correcta | Tokens entrada | Tokens salida |
| --- | --- | ---: | --- | ---: | ---: |
| 1 | encadenada | 1039 | Sí | 65 | 23 |
| 1 | nueva | 697 | Sí | 65 | 22 |
| 2 | nueva | 910 | Sí | 65 | 21 |
| 2 | encadenada | 863 | Sí | 65 | 25 |
| 3 | encadenada | 1065 | Sí | 65 | 22 |
| 3 | nueva | 659 | Sí | 65 | 28 |
