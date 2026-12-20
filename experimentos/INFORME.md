# Evaluación temporal de Gool al 90

## Banco de referencia

El histórico SQLite con SHA-256 aportó 171.326 partidos para construir el estado previo de los equipos. El banco exigió ocho partidos previos por club. La búsqueda usó los seis meses de octubre de 2025 a marzo de 2026 (5.082 partidos). Los tres meses reservados, abril a junio de 2026, aportaron 2.686. Los resultados de un día entran en el estado después de construir todas sus filas. Cada ajuste, imputación, calibración y estimación de dispersión usa el pasado del corte. Los costes 1X2 se expresan por partido, con Brier multiclase sumado y ECE sobre las tres probabilidades agrupadas en deciles. El CSV desglosa las configuraciones y los meses.

| Familia | Búsqueda | Log-loss en prueba | Brier | Acierto | ECE |
|---|---|---:|---:|---:|---:|
| Red de producción anterior | Apilamiento reproducido en cada corte | 1,03656 | 0,62283 | 48,51 % | 0,01306 |
| Promedio ponderado | 96 mezclas aleatorias, 150 de dos modelos y 6 modelos solos | **1,03480** | **0,62187** | 48,36 % | **0,00942** |
| Logística histórica | Referencia individual | 1,03487 | 0,62192 | 48,36 % | 0,00994 |
| Elo | 60 combinaciones de K, localía, margen, regresión estacional y K de copa | 1,03865 | 0,62435 | 48,32 % | 0,01120 |
| Poisson, Dixon-Coles y bivariado | 60 combinaciones de semivida, regularización, componente común y rho por liga | 1,04181 | 0,62662 | 47,13 % | 0,01065 |
| Características | 8 conjuntos con logística entrenada en el año previo | 1,03616 | 0,62272 | 47,88 % | 0,01277 |
| Ordinal | 50 ajustes de L2 y épocas | 1,03716 | 0,62266 | 47,84 % | 0,01112 |
| MLP profunda | 50 ajustes con tres capas y penalización L2 | 1,03643 | 0,62259 | 47,92 % | 0,00949 |
| Boosting NumPy | 50 ajustes de tasa, pasos y cuantiles | 1,03686 | 0,62328 | 48,25 % | 0,01011 |
| Calibración de la red | Identidad, temperatura, Platt e isotónica elegidos por ECE | 1,07063 | 0,62393 | 48,40 % | 0,01384 |

La combinación de 95 % logística y 5 % Elo ganó por log-loss en cada mes reservado. La calibración adicional de esta combinación tampoco ganó en la búsqueda por ECE. Las mejoras absolutas son pequeñas. La logística sola quedó muy cerca. El bivariado con semivida de 240 días, prior 8, componente común del 6 % y rho global mejoró el 1X2 de Dixon-Coles (1,05155), pero quedó detrás del promedio elegido. Se conserva la matriz de Dixon-Coles para el marcador exacto, que tiene un objetivo distinto del 1X2.

Los ensayos de forma ponderada, descanso y congestión, posición, fuerza de liga, diferencia de Elo, xG y remates al arco dejaron al conjunto base en primer lugar. Entre los 7.768 partidos de selección y prueba había xG previo del local en 770 y remates al arco en 3.961. La comparación de ciudad para derbis tuvo cero observaciones completas. El histórico portable carece de una serie de árbitros con identidad fiable.

| Mercado | Modelo previo | Modelo comparado | Log-loss en prueba, previo → candidato | Decisión |
|---|---|---|---:|---|
| Más de 2,5 goles | Dixon-Coles | Logística directa, 365 días | 0,69722 → 0,68382 | Mostrar la estimación directa |
| Ambos anotan | Dixon-Coles | Logística directa, 365 días | 0,69769 → 0,68614 | Mostrar la estimación directa |
| Más de 9,5 córners | Poisson | Binomial negativa | 0,69160 → 0,69094 | Adoptar dispersión del año previo |
| Más de 4,5 tarjetas | Poisson | Binomial negativa | 0,64934 → 0,64723 | Adoptar dispersión del año previo |
| Más de 24,5 remates | Poisson | Binomial negativa | 0,64392 → 0,64576 | Mantener Poisson |

Las tres líneas de conteo tuvieron 857 observaciones en prueba. Las regresiones directas complementan el análisis de goles. La matriz, las cuotas justas del registro histórico y las selecciones con ventaja conservan su metodología documentada. Las publicaciones previas mantienen la versión con la que salieron.

La primera cuota completa observada **antes del día del partido en Lima** solo estuvo disponible después del período de búsqueda principal. El ajuste con meses anteriores dio un log-loss de 0,89032 frente a 0,93990 en noviembre (116 partidos) y 1,09877 frente a 1,13163 en diciembre (29). Se deja como señal experimental por su cobertura y el período corto.

La simulación inicial probó cinco umbrales y tres fracciones de Kelly por mercado. Seleccionó reglas con los meses anteriores, apostó desde un saldo común al comienzo de cada día y limitó cada posición al 3 %. En noviembre, ambos anotan rindió +21,2 % en 60 selecciones y cayó a −21,5 % en ocho de diciembre. Ninguna familia acreditó rentabilidad estable. Se mantiene `STAKE_MAX=3`.

## Operación y fuentes

El catálogo de partida del 14 de diciembre contenía 1.798 partidos, 1.300 marcados como finalizados, 1.293 con ambos goles, 761 con estadísticas reales y 103 pasados aún programados o pendientes al aplicar la fecha de referencia del 18 de diciembre (86 ya etiquetados como pendientes). Su último resultado era del día 13. La red de partida registró en el bloque de diciembre 1,00678 de log-loss, 0,60168 de Brier y 50,88 % de acierto (2.775 partidos). La reconstrucción dio 0,99805, 0,59465 y 51,86 % (1.290). Los porcentajes de referencia del 12 de diciembre, 48,6 % y 52,9 %, corresponden a otra revisión del catálogo.

El 15 hubo dos inicios a las 00:24 y 00:29 sin fin registrado. SQLite registró dos llamadas de agenda de API-Football con HTTP 200 durante esas ejecuciones. El orquestador solo escribía el resultado de cada paso al terminar. La interrupción quedó en el paso de datos en vivo. La evidencia conservada no permite atribuirla con certeza a la siguiente petición, un bloqueo o una terminación externa. El Programador de tareas no devolvió la tarea bajo el nombre consultado en esta sesión.

La actualización del 18 intentó ambos proveedores con 45 llamadas como máximo para agenda y detalle, y 30 para el relleno desde el 8. La conexión falló para los dos proveedores. El colector interrumpió las peticiones a cada proveedor tras el fallo de transporte. El plan gratuito de API-Football solo permite detalle de ayer a mañana. Se usaron PostgreSQL de solo lectura, el respaldo verificado del 14 y la base local. El orquestador registra el inicio y límite de cada paso, tipos de fallo, salida final y código de proceso, y evita ejecuciones simultáneas mediante un bloqueo SQLite independiente.

## Protocolo del ciclo

Cada ronda compara la producción de partida con cambios de un solo mecanismo. La búsqueda y las comparaciones posteriores se conservan en `resultados.csv`. Se informa el resultado de los candidatos descartados. Los pronósticos reconstruidos del catálogo y las publicaciones congeladas antes del inicio tienen identificadores independientes. Las fechas de partidos sin marcador siguen sin etiqueta.

## Ronda 1

Se probaron 51 parámetros por hipótesis en seis meses previos. Cada fila muestra el mejor parámetro de esa búsqueda, congelado para las dos evaluaciones. Las victorias se cuentan por mes y log-loss. Brier, acierto y ECE por corte figuran en el CSV.

| Hipótesis | Parámetro | Histórico reservado, base → candidata (victorias) | Reconstrucción, base → candidata (victorias) |
|---|---:|---|---|
| localia | 0.00 | 1,03480 → 1,03480 (0/3, n=2686) | 1,00334 → 1,00334 (0/3, n=1306) |
| empate_equilibrio | -0.06 | 1,03480 → 1,03526 (0/3, n=2686) | 1,00334 → 1,00321 (2/3, n=1306) |
| favorito_extremo | 0.12 | 1,03480 → 1,03510 (1/3, n=2686) | 1,00334 → 1,00390 (1/3, n=1306) |

Se conserva la producción. La adopción exige menor Brier y log-loss, ganar la mayoría de los meses en ambas muestras y un límite superior del 95 % por día inferior a cero en la prueba histórica.

Catálogo íntegro, versión `2026-12-01-88be0036b7c163d2`, ficha y métricas web/API con HTTP 200. Pasaron 51 pruebas.

**Siguiente ronda.** Ponderar la red cuando coincida el favorito, sustituir solo la masa de empate por Dixon-Coles y reforzar Elo en encuentros equilibrados.

## Ronda 2

Se probaron 51 parámetros por hipótesis en seis meses previos. Cada fila muestra el mejor parámetro de esa búsqueda, congelado para las dos evaluaciones. Las victorias se cuentan por mes y log-loss. Brier, acierto y ECE por corte figuran en el CSV.

| Hipótesis | Parámetro | Histórico reservado, base → candidata (victorias) | Reconstrucción, base → candidata (victorias) |
|---|---:|---|---|
| consenso_red | 0.10 | 1,03480 → 1,03481 (1/3, n=2686) | 1,00334 → 1,00245 (3/3, n=1306) |
| empate_dc | 0.00 | 1,03480 → 1,03480 (0/3, n=2686) | 1,00334 → 1,00334 (0/3, n=1306) |
| elo_paridad | 0.00 | 1,03480 → 1,03480 (0/3, n=2686) | 1,00334 → 1,00334 (0/3, n=1306) |

Se conserva la producción. La adopción exige menor Brier y log-loss, ganar la mayoría de los meses en ambas muestras y un límite superior del 95 % por día inferior a cero en la prueba histórica.

Catálogo íntegro, versión `2026-12-01-88be0036b7c163d2`, ficha y métricas web/API con HTTP 200. Pasaron 56 pruebas.

**Siguiente ronda.** Mezclar la estimación directa con Dixon-Coles para goles y para ambos anotan, y ajustar ambos anotan por desequilibrio esperado.

## Ronda 3

Se probaron 51 parámetros por hipótesis en seis meses previos. Cada fila muestra el mejor parámetro de esa búsqueda, congelado para las dos evaluaciones. Las victorias se cuentan por mes y log-loss. Brier, acierto y ECE por corte figuran en el CSV.

| Hipótesis | Parámetro | Histórico reservado, base → candidata (victorias) | Reconstrucción, base → candidata (victorias) |
|---|---:|---|---|
| mezcla_goles | 0.04 | 0,68382 → 0,68376 (3/3, n=2686) | 0,68478 → 0,68441 (2/3, n=1299) |
| mezcla_btts | 0.10 | 0,68614 → 0,68589 (3/3, n=2686) | 0,69169 → 0,68973 (3/3, n=1299) |
| btts_desigualdad | -0.06 | 0,68614 → 0,68682 (1/3, n=2686) | 0,69169 → 0,69053 (2/3, n=1299) |

Se conserva la producción. La adopción exige menor Brier y log-loss, ganar la mayoría de los meses en ambas muestras y un límite superior del 95 % por día inferior a cero en la prueba histórica.

Catálogo íntegro, versión `2026-12-01-88be0036b7c163d2`, ficha y métricas web/API con HTTP 200. Pasaron 56 pruebas.

**Siguiente ronda.** Evaluar el margen esperado del favorito en córners, la paridad en tarjetas y el ritmo esperado en remates.

## Ronda 4

Se probaron 51 parámetros por hipótesis en seis meses previos. Cada fila muestra el mejor parámetro de esa búsqueda, congelado para las dos evaluaciones. Las victorias se cuentan por mes y log-loss. Brier, acierto y ECE por corte figuran en el CSV.

| Hipótesis | Parámetro | Histórico reservado, base → candidata (victorias) | Reconstrucción, base → candidata (victorias) |
|---|---:|---|---|
| corners_favorito | 0.08 | 0,69094 → 0,68920 (2/2, n=857) | 0,70202 → 0,70079 (3/3, n=614) |
| cards_paridad | 0.28 | 0,64723 → 0,65117 (0/2, n=857) | 0,66740 → 0,66277 (3/3, n=611) |
| shots_ritmo | 0.06 | 0,64392 → 0,64298 (2/2, n=857) | 0,58589 → 0,58679 (0/3, n=609) |

Se conserva la producción. La adopción exige menor Brier y log-loss, ganar la mayoría de los meses en ambas muestras y un límite superior del 95 % por día inferior a cero en la prueba histórica.

Catálogo íntegro, versión `2026-12-01-88be0036b7c163d2`, ficha y métricas web/API con HTTP 200. Pasaron 56 pruebas.

**Siguiente ronda.** Ensayar un máximo de cuota, un mínimo de probabilidad y un cupo diario aplicado por orden de inicio.

## Ronda 5

Cada quincena usa las quincenas anteriores para elegir uno de 51 parámetros por política y mercado. El control toma la mayor ventaja elegible por partido y mercado. Se liquidan las selecciones observables y se mantiene el saldo inicial del día para todas las posiciones. Sin 20 selecciones liquidadas en ajuste, se aplica la regla base. El cupo diario se consume por orden de inicio. El ROI es plano por unidad.

| Política | Mercado | ROI control (n) | ROI candidato (n) | Meses positivos con selección |
|---|---|---:|---:|---:|
| cuota_maxima | 1x2 | -8.0% (169) | +15.2% (82) | 2/3 |
| cuota_maxima | goals | -10.2% (154) | -0.6% (105) | 1/2 |
| cuota_maxima | btts | +9.6% (111) | +2.6% (38) | 1/2 |
| cuota_maxima | cards | +3.2% (75) | -3.6% (70) | 1/2 |
| cuota_maxima | corners | -11.0% (78) | -11.2% (71) | 1/2 |
| probabilidad_minima | 1x2 | -8.0% (169) | +13.4% (85) | 2/3 |
| probabilidad_minima | goals | -10.2% (154) | -3.1% (103) | 1/2 |
| probabilidad_minima | btts | +9.6% (111) | -8.1% (41) | 0/2 |
| probabilidad_minima | cards | +3.2% (75) | -5.1% (69) | 1/2 |
| probabilidad_minima | corners | -11.0% (78) | -13.2% (70) | 1/2 |
| tope_diario | 1x2 | -8.0% (169) | -7.0% (85) | 1/3 |
| tope_diario | goals | -10.2% (154) | -19.1% (36) | 0/2 |
| tope_diario | btts | +9.6% (111) | +13.8% (59) | 2/2 |
| tope_diario | cards | +3.2% (75) | +3.2% (75) | 1/2 |
| tope_diario | corners | -11.0% (78) | -11.4% (70) | 1/2 |

El período cubre parte de octubre, noviembre y parte de diciembre. Para declarar estable una política hacen falta varios meses completos fuera de muestra. Se mantiene la confianza baja y un máximo de tres unidades. El CSV incluye saldo final y drawdown por corte. No se calculó CLV con la cobertura actual de cuotas de cierre.

Catálogo íntegro, versión `2026-12-01-88be0036b7c163d2`, ficha y métricas web/API con HTTP 200. Pasaron 56 pruebas.

**Siguiente ronda.** Contrastar localía por liga con regularización, un rating dinámico de ataque y defensa, y la estabilidad de las cuotas de apertura por proveedor cuando se amplíe la muestra.

