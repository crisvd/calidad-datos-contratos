# calidad-datos-contratos — Contratos de datos, frescura, volumen y deriva, incidentes y linaje, con medición de qué detectan y cuántas veces dan falsas alarmas

🇬🇧 Documentación completa en inglés: [README.md](README.md)

> Parte 3 de 3. Parte 1: [lakehouse-chile](https://github.com/crisvd/lakehouse-chile). Parte 2: [orquestacion-datos](https://github.com/crisvd/orquestacion-datos).

"Tenemos controles de calidad" es barato de decir. Lo útil: ¿en qué puede confiar exactamente un consumidor? ¿qué detectaríamos y qué no? ¿cuántas veces alertamos por nada? ¿a quién se avisa, con qué urgencia y qué hace primero? Este proyecto lo responde con un **contrato por dataset**, verificaciones guiadas por él, una **línea base aprendida de un período de entrenamiento**, un **flujo de incidentes**, eventos **OpenLineage** y una evaluación que **inyecta fallas y reproduce historia limpia** para medir detección y falsas alarmas.

## Un hallazgo real

Al ejecutar los contratos sobre el almacén real al 2026-12-04 falla exactamente una verificación: **`freshness[ipc]`: la serie de IPC tiene 368 días.** La fuente no actualiza el IPC mensual desde diciembre de 2025. Nada "falló" en el pipeline: cargas exitosas, pruebas dbt verdes, la completitud bien (no puede ver datos que dejan de llegar al final). Un contrato de frescura con tolerancia por indicador lo detectó (primera vez: 2026-02-15 en la reproducción).

## Qué detectan (medido)

| Falla | Niveles | Menor nivel detectado |
|-------|---------|-----------------------|
| nulos | 0,05%, 1%, 10% | **0,05%** |
| claves duplicadas | 1, 5, 50 filas | **1 fila** |
| columna renombrada / tipo cambiado / eliminada | 1 | **detectada** |
| valor fuera de rango | 1, 5 | **1 valor** |
| serie del dólar sin datos | 2 a 30 días | **6 días** (la tolerancia es 5) |
| pérdida de volumen | 10% a 75% | **50%** |
| cambio de volatilidad | ×1,5 a ×5 | **×5** (×3 en otra fecha) |
| **deriva lenta** (+0,5% diario por un mes) | | **nunca** |

**Lectura honesta:** las reglas deterministas detectan lo más pequeño; las estadísticas tienen un **tamaño mínimo detectable** que cambia con la fecha (en mercado tranquilo lo "normal" es más estrecho). Una **deriva lenta es invisible** para todos los controles: ningún valor es incorrecto y ningún día falta; requiere compararse con una referencia independiente.

## Falsas alarmas (período posterior, datos limpios)

De 152 semanas, 53 dieron alarma: 42 fueron la serie IPC detenida (**verdadero positivo**), 11 fueron **falsas alarmas de distribución** (7%, advertencias, por regímenes de volatilidad distintos a 2020–2023) y **0 de volumen**. El umbral de distribución es alto (0,7–0,8) porque el propio entrenamiento llegó a PSI 0,65: no se puede ser sensible y silencioso a la vez.

Un incidente se cierra solo cuando su verificación vuelve a correr y pasa; si no pudo correr (columna o tabla ausente), queda como `error` y el incidente sigue abierto. Un grupo sin línea base se informa como advertencia.

## Límites honestos

Un almacén, una fuente, 11 mil filas: la matriz y la tasa de falsas alarmas son de estos datos; muestran el *método* y los equilibrios. Las fallas son las que se me ocurrieron. La severidad es por verificación (un IPC mensual atrasado es error aquí y solo advertencia en el orquestador). No hay integración de paging ni backend de linaje.

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt      # Windows: .venv\Scripts\pip
# el almacén viene de lakehouse-chile: ejecuta allí `python -m ingest run`
python -m dq contracts
python -m dq run --db ../lakehouse-chile/data/warehouse.duckdb --as-of 2026-12-04
pip install -r requirements-test.txt && python -m unittest discover -s tests      # 48 tests
```
