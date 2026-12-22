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

### Recuento final de la ronda 5

Se repitió el recorrido quincenal con el catálogo de 1.852 partidos y resultados hasta el **19 de diciembre**. El control liquidó una selección por encuentro y mercado: 169 de 1X2 (ROI −8,0 %), 154 de goles (−10,2 %), 111 de ambos anotan (+9,6 %), 75 de tarjetas (+3,2 %) y 78 de córners (−11,0 %). Las 15 comparaciones de la tabla anterior conservaron sus recuentos y ROI. El límite de cuota 1X2 dio +15,2 % en 82 selecciones durante partes de tres meses. No acreditó rentabilidad durante varios meses completos fuera de muestra.

El registro general de `/modelos` liquida todas las selecciones elegibles con una unidad. Su ROI fue −6,44 % en 233 selecciones 1X2, −4,04 % en 480 de goles, +6,62 % en 139 de ambos anotan, −0,57 % en 293 de córners y +1,08 % en 216 de tarjetas. La diferencia con la simulación quincenal proviene de la regla de selección y el período evaluado.

### Investigación de los marcadores

La cohorte solicitada son los **95 partidos anteriores al 19 de diciembre** sin ambos goles al inicio de la revisión. Incluía 85 pendientes, siete marcados como finalizados sin marcador y tres aplazados. El cruce del respaldo firmado del 14 por competición, edición, fecha y ambos clubes recuperó **Viborg 2–0 Sønderjyske**, del 7 de diciembre. Football-data.org falló en la primera consulta de agenda y el colector detuvo las llamadas. Tampoco se hallaron marcadores finales adicionales por ID operativo en PostgreSQL ni en el respaldo.

Quedaron 94 fichas con resultado no disponible. En 67 la competición carecía de correspondencia habilitada en el colector de football-data.org. En 27 faltó confirmación del proveedor. Los ocho pedidos por fecha están incluidos: el día 15, Europa FC–Málaga, Zamora–Betis, Antequera–Villarreal, Cartagena–Sevilla, Zaragoza–Barcelona y Bologna–Palermo. El día 17, Ajax–Getafe y Twente–Kairat. Ninguno tiene un marcador verificado. En `vivo.sqlite`, `revision_resultados` conserva la identidad de cada encuentro, la fecha de comprobación y el motivo. La etiqueta se aplica solo si siguen faltando goles en esa misma fecha. Los 16 partidos adicionales del día 19 sin marcador pertenecen a la jornada siguiente a esta cohorte.

## Ronda 6

Se probó si la localía cambia por competición. Tres correcciones usan la diferencia de victorias locales y visitantes, el margen de goles local truncado a tres goles y la frecuencia de empate. Cada liga se regulariza con 80 encuentros de la distribución global. Cada ensayo comparó 51 pesos entre cero y uno. El estado se actualiza al cerrar el día. La selección usa octubre de 2025 a marzo de 2026, con abril a junio reservados y una segunda comparación en los 1.375 partidos evaluables del catálogo. En la agenda el control reproduce el pronóstico que muestra cada ficha, incluida su versión congelada.

| Hipótesis | Peso | Log-loss reservado, control → candidato | Log-loss agenda, control → candidato |
|---|---:|---:|---:|
| Resultado por liga | 1,00 | 1,03480 → 1,03554 | 1,00351 → 1,00399 |
| Margen local por liga | 0,92 | 1,03480 → 1,03701 | 1,00351 → 1,00581 |
| Empate por liga | 0,76 | 1,03480 → 1,03474 | 1,00351 → 1,00342 |

El ajuste de empate ganó dos de tres meses en ambas muestras. Su Brier reservado pasó de 0,62187 a 0,62184 y el ECE empeoró de 0,00942 a 0,01095. El intervalo emparejado por día incluyó cero. Se descartaron las tres correcciones. El CSV recoge Brier, acierto, ECE y la simulación plana de recomendaciones 1X2 con cuotas prepartido disponibles.

**Siguiente ronda.** Medir cómo cambia el 1X2 al añadir por separado el ataque dinámico, la defensa dinámica y el rendimiento del equipo en su sede.


## Ronda 7

**Decisión.** Se conserva el modelo 1X2 y el stake máximo de tres unidades, con la etiqueta de baja confianza. La mezcla con cuotas mejoró el ROI agregado, pero 53 de sus 62 selecciones 1X2 liquidadas corresponden a una sola quincena.

**Predicción.** El CSV ya contenía los tres ensayos del 20 de diciembre. Para ataque dinámico, defensa dinámica y rendimiento por sede, la búsqueda de 51 pesos en seis meses seleccionó cero. En los 2.686 partidos reservados, los tres candidatos igualaron al control en log-loss (1,03480), Brier (0,62187), acierto (48,36 %) y ECE (0,00942). En las 1.401 fichas de aquella reconstrucción también empataron (1,00407, 0,59826, 51,39 % y 0,01540). Entre los mercados binarios de la prueba de referencia, córners conservaba el peor log-loss (0,69094).

**Recomendaciones.** El catálogo local con resultados hasta el 21 de diciembre registraba ROI negativo en el conjunto de opciones elegibles de 1X2 (−6,59 %), goles (−4,75 %) y córners (−0,57 %). Para evaluar lo que vería el usuario se tomó únicamente la selección Kelly de cada ficha, con una unidad por selección liquidada. La primera quincena de octubre sirvió de ajuste inicial. Los cinco bloques de prueba arrancan el 16 de octubre y terminan el 21 de diciembre. El control emitió 312 selecciones y permitió liquidar 281. Las políticas filtran la selección inicial sin sustituirla por otra. Son reconstrucciones con cuotas prepartido, sin comprobación de ejecución real.

| Mercado | Control ROI (n) | Umbral por mercado y liga | Confianza y cupo diario | Mezcla con cuota sin margen |
|---|---:|---:|---:|---:|
| 1X2 | −2,63 % (102) | −1,77 % (81) | −11,29 % (35) | +4,53 % (62) |
| Goles | +5,92 % (98) | +3,14 % (97) | +40,88 % (17) | +6,25 % (85) |
| Ambos anotan | −12,91 % (23) | −12,91 % (23) | +31,00 % (5) | −12,91 % (23) |
| Córners | −0,14 % (28) | −0,14 % (28) | −100,00 % (2) | −0,14 % (28) |
| Tarjetas | −11,90 % (30) | −11,90 % (30) | +0,14 % (7) | −11,90 % (30) |
| **Conjunto** | **−1,23 % (281)** | **−1,92 % (259)** | **+3,88 % (66)** | **+0,68 % (228)** |

Cada ajuste maximiza el beneficio neto a una unidad en las quincenas anteriores, excluyendo la víspera. Se supone que los resultados disponibles en el catálogo estaban liquidados tras ese margen. El umbral usa 51 valores del 3 al 28 %, con 20 liquidaciones mínimas por mercado, ocho por liga y regularización equivalente a 30 partidos hacia el umbral del mercado. El filtro de confianza cruza 11 límites de dispersión del ensamble sobre el favorito 1X2 con cinco cupos diarios compartidos por todos los mercados. Esa dispersión es una señal indirecta para los mercados secundarios. Los cupos se consumen por orden de inicio incluso si el resultado queda sin liquidar. La mezcla prueba 51 pesos por mercado para recalcular la ventaja. En 1X2 usa el consenso sin margen de la ficha. En mercados binarios normaliza los inversos de las dos mejores cuotas de la misma línea, que pueden proceder de casas distintas.

El filtro con cupo ganó dinero en dos de cuatro quincenas con liquidaciones. La mezcla también terminó positiva en dos de cuatro. El umbral perdió 4,96 unidades frente a 3,46 del control. Ninguna política acreditó rentabilidad estable. El desglose de las cinco quincenas, los parámetros elegidos y los recuentos se reproducen con `python experimentos/politicas_ronda7.py` y figuran en `resultados.csv` bajo `ronda_7_politicas`.

**Verificación.** SQLite pasó la comprobación rápida de integridad. La ficha IA, la página de modelos y sus dos respuestas API devolvieron HTTP 200 con cuentas temporales. Pasaron las cuatro pruebas nuevas sobre cortes temporales, selección sin conocer el resultado, cupos y pares de cuotas. Ocho módulos de la suite completa quedaron pendientes porque el intérprete accesible carecía de NumPy.

**Siguiente ronda.** Congelar los pesos de mezcla y validarlos en meses completos nuevos. Medir la discrepancia específica de cada mercado secundario. Comparar la señal con la apertura de una sola casa y liquidarla con la siguiente cuota observada antes del inicio.

## Ronda 8

Se conserva la recomendación de baja confianza con un máximo de tres unidades. La apertura concordante mejoró el pronóstico 1X2 en los tres meses con cobertura, pero empeoró la calibración. La prueba de ejecución en una sola casa apenas permitió liquidar dos apuestas de control. El catálogo disponible llegaba al 21 de diciembre, el mismo corte que en la ronda 7. Los ensayos son reconstrucciones históricas.

### Recomendación de la ficha

Se evaluaron cuatro quincenas desde el 1 de noviembre, arriesgando una unidad por selección. Se congeló el peso del mercado tras el ajuste de octubre (76 % en 1X2, 4 % en goles y cero en los demás). Cada quincena se recalculó el umbral de ventaja con 51 valores por mercado y regularización por liga. El segundo ensayo usó 55 combinaciones de tolerancia y cupo diario compartido, por orden de inicio. Midió la dispersión entre los cinco modelos base para el lado elegido en 1X2, la diferencia con la logística directa en ambos anotan y goles a 2,5, y la diferencia con Poisson en tarjetas y córners. El filtro exige una alternativa para la misma línea. Ambos ajustes excluyeron la víspera y supusieron ya liquidados los resultados anteriores disponibles en el catálogo.

| Mercado | Control ROI (n) | Mezcla congelada y umbral por liga | Discrepancia y cupo |
|---|---:|---:|---:|
| 1X2 | +3,00 % (25) | +13,67 % (9) | −53,67 % (12) |
| Goles | +7,07 % (76) | +3,36 % (72) | −100 % (1) |
| Ambos anotan | −18,89 % (18) | −18,89 % (18) | −100 % (1) |
| Córners | +4,10 % (20) | +4,10 % (20) | −39,00 % (3) |
| Tarjetas | −6,46 % (24) | −6,46 % (24) | −7,50 % (2) |
| **Total** | **+1,22 % (163)** | **−0,34 % (143)** | **−51,37 % (19)** |

La mezcla con umbral ganó 1,24 unidades en la primera quincena y perdió 0,76 y 0,96 en las dos siguientes. La última quedó sin liquidaciones. El filtro con cupo perdió en las cuatro. En el registro más amplio de todas las opciones de producción siguen negativos 1X2 (−6,59 %), goles (−4,75 %) y córners (−0,57 %). Córners también conserva el mayor log-loss binario de referencia, 0,69094.

### Cuotas de apertura

El extracto local contenía aperturas para 373 partidos y precios posteriores antes del inicio para 70. Ningún partido tenía aperturas de dos proveedores. Se compararon tres señales sobre los mismos 281 encuentros fuera de ajuste, con 51 pesos y selección quincenal por log-loss.

| Pronóstico 1X2 | Log-loss | Brier | Acierto | ECE | Meses con menor log-loss que el control |
|---|---:|---:|---:|---:|---:|
| Producción | 0,96637 | 0,57095 | 54,80 % | 0,02757 | — |
| Apertura por proveedor | 0,93157 | 0,54877 | 58,72 % | 0,04427 | 2/3 |
| Peso por precisión previa | 0,95238 | 0,56209 | 55,16 % | 0,02863 | 3/3 |
| Apertura concordante entre casas | 0,92949 | 0,54746 | 58,01 % | 0,04546 | 3/3 |

La simulación que elige al observar el precio posterior liquidó 17 controles y entre 7 y 15 recomendaciones por candidato. En un ensayo separado se eligió la primera casa observada antes de medianoche en Lima y se fijó el lado con su precio de apertura. La liquidación exigió la siguiente lectura observada y recibida después del corte y antes del inicio, del mismo proveedor y casa. En las tres quincenas con aperturas desde noviembre, el ajuste eligió 100 % de probabilidad implícita sin margen. Ninguna selección superó el umbral. El control emitió 41 y liquidó dos (+1,60 unidades). El ROI del candidato queda sin estimar.

**Reproducción y verificación.** Se ejecutó `python -m experimentos.rondas --ronda 8 --cuotas .qa-nube/experimentos/aperturas-fuentes.csv`. Los resultados por corte están en `resultados.csv` bajo `ronda_8`. Pasaron 69 pruebas y la comprobación de integridad de SQLite. Con cuentas temporales devolvieron HTTP 200 la ficha IA, la página de modelos y sus dos rutas API.

**Siguiente ronda.** Validar prospectivamente los pesos congelados durante meses completos posteriores al 21 de diciembre. Medir calibración por rango y cobertura de la apertura concordante. Registrar lecturas sucesivas de la misma casa para comparar precio de señal, ejecución y cierre.
