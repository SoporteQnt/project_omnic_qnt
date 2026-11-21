/* ─────────────────────────────────────────────────────────────────────────────
   Intradía provisional con la última y la mejor gestión corregidas
   ─────────────────────────────────────────────────────────────────────────────
   jcdelgadillo 19/11/2026. Para revisar y luego compartir con IT.
   Copia de Campanas.Campanas_intradia (la última foto, cada hora a las :45)
   en la que se recalculan, desde las fuentes en vivo, los campos de:
     · Última gestión  (antes: Tablas_Reporteria.ultima_gestion)
     · Mejor gestión del mes (antes: Tablas_Reporteria.gestion_mes)
   Mismas fuentes que IT (Gestion_Oportunidad__c, Campanas_Marcador desde
   2026, datos_wolkvox y TeleAmigo vía Temporal.Omnic_Marcador_Antiguo_Ultimo);
   ALCANCE MÍNIMO (decidido 19/11/2026): solo se quita el texto fijo; todas
   las demás reglas de IT se dejan igual (numeración, -1.Observar, Renuente,
   orden del rango como texto en la mejor del mes, gestiones borradas).
     1. El marcador ya no entra como «No contactado-wolkvox» fijo: lleva su
        resultado real («Marcador - No contestó», «Marcador - Pasó a asesor sin
        tipificar», …). Su categoría sigue siendo 0.No contactado.
     2. Si el asesor tipificó en Salesforce ese día, manda la tipificación
        sobre el marcador (antes empataban y salía al azar, o perdía si
        caía en -1.Observar).
     3. Mejor del mes: si hubo gestión de Salesforce en el mes gana la de IT;
        si no, el mejor intento real del marcador del mes.
   Las columnas originales de IT quedan al final con sufijo _IT para comparar,
   más Fuente_* y el último intento del marcador para desglosar.
   Las categorías (ult_gestion, mejor_gestion_mes) son las mismas de IT.
*/
CREATE OR REPLACE TABLE `capable-arbor-209819.Temporal.Omnic_Intradia_Provisional` AS
WITH
mes AS (
  SELECT DATE_TRUNC(DATE_ADD(CURRENT_DATE('America/Bogota'),
           INTERVAL (SELECT Indicador FROM `capable-arbor-209819.Produccion.Indicador_Mes` WHERE Periodicidad = 'mes_0') MONTH), MONTH) AS ini
),
-- Gestiones de Salesforce (toda la historia), con las mismas categorías de IT:
-- lab_u = Tablas_Reporteria.ultima_gestion, lab_m = Tablas_Reporteria.gestion_mes
sf AS (
  SELECT *,
    CASE
      WHEN det = 'acuerdo cumplido' THEN '9.Acuerdo cumplido'
      WHEN expl = 'confirma pago' THEN '8.Confirma pago'
      WHEN det = 'acuerdo nuevo' THEN '7.Acuerdo nuevo'
      WHEN det = 'acuerdo incumplido' THEN '6.Acuerdo incumplido'
      WHEN expl = 'no confirma pago' THEN '5.No_comfirma pago'
      WHEN det IN ('en negociación: con voluntad de pago', 'en negociacin: con voluntad de pago') THEN '4.En negociacion'
      WHEN det = 'renuente' THEN '3.Renuente'
      WHEN det = 'tercero relacionado' THEN '2.Tercero relacionado'
      WHEN det = 'tercero no relacionado' THEN '1.Tercero no relacionado'
      WHEN est = 'no contactado' OR canal IN ('email', 'sms') THEN '0.No contactado'
      ELSE '-1.Observar'
    END AS lab_u,
    CASE
      WHEN det = 'acuerdo cumplido' THEN '10.Acuerdo cumplido'
      WHEN expl = 'confirma pago' THEN '9.Confirma pago'
      WHEN det = 'acuerdo nuevo' THEN '8.Acuerdo nuevo'
      WHEN det = 'acuerdo incumplido' THEN '7.Acuerdo incumplido'
      WHEN expl = 'no confirma pago' THEN '6.No_comfirma pago'
      WHEN det IN ('en negociación: con voluntad de pago', 'en negociacin: con voluntad de pago') THEN '5.En negociacion'
      WHEN res IN ('titular cuelga llamada', 'acuerdo vigente', 'localizado sin acuerdo', 'respuesta cliente', 'localizado con acuerdo') THEN '4.Contacto Titular'
      WHEN det = 'renuente' THEN '3.Renuente'
      WHEN det = 'tercero relacionado' THEN '2.Tercero relacionado'
      WHEN det = 'tercero no relacionado' THEN '1.Tercero no relacionado'
      WHEN est = 'no contactado' OR canal IN ('email', 'sms') THEN '0.No contactado'
      ELSE '-1.Observar'
    END AS lab_m
  FROM (
    SELECT DISTINCT
      Contacto__c,
      DATETIME(Fecha_Gestion__c, 'America/Bogota') AS f,
      Resultado_Principal__c, Accion__c, Explicacion__c, Resultado_Detalle__c, Estado_Contacto__c,
      Observacion__c, Fecha_Recall__c,
      LOWER(TRIM(Resultado_Detalle__c)) AS det, LOWER(TRIM(Explicacion__c)) AS expl,
      LOWER(TRIM(Resultado_Principal__c)) AS res, LOWER(TRIM(Estado_Contacto__c)) AS est,
      LOWER(TRIM(Canal__c)) AS canal
    FROM `capable-arbor-209819.SalesForce.Gestion_Oportunidad__c`
    WHERE DATE(Fecha_Gestion__c, 'America/Bogota') <= CURRENT_DATE('America/Bogota')
  )
),
-- Intentos del marcador (EstaQ) desde 2026, como IT, con su resultado real
cm AS (
  SELECT Info1 AS Contacto__c, f, Tipo,
    CASE
      WHEN r = 'Predictivo - Contesto Agente' THEN 'Pasó a asesor sin tipificar'
      WHEN r IN ('Ingreso Cola', 'Cola Opcion (Marco 1)', 'Envia WhatsApp') THEN 'Interactuó con el IVR'
      WHEN r = 'Efectiva Audio 1' THEN 'Escuchó el audio'
      WHEN r = 'Contestada sin Procesar' THEN 'Contestó y colgó'
      WHEN r = 'Maquina Contestadora' THEN 'Buzón / máquina'
      WHEN r IN ('Marcado, no contestado', 'Ocupado') THEN 'No contestó'
      WHEN r = 'Desconectado' THEN 'Desconectado'
      WHEN r = 'No Marcado' OR r LIKE 'Pendiente Marcar%' OR r = 'Remarcar' THEN 'Marcado, pendiente de remarcar'
      ELSE r
    END AS resultado,
    CASE
      WHEN r = 'Predictivo - Contesto Agente' THEN 8
      WHEN r IN ('Ingreso Cola', 'Cola Opcion (Marco 1)', 'Envia WhatsApp') THEN 7
      WHEN r = 'Efectiva Audio 1' THEN 6
      WHEN r = 'Contestada sin Procesar' THEN 5
      WHEN r = 'Maquina Contestadora' THEN 4
      WHEN r IN ('Marcado, no contestado', 'Ocupado') THEN 3
      WHEN r = 'Desconectado' THEN 2
      ELSE 1
    END AS rango_m
  FROM (
    SELECT DISTINCT Info1, SAFE_CAST(NULLIF(FechaMod, '') AS DATETIME) AS f, TRIM(resultado) AS r, Tipo
    FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
    WHERE Fecha >= '2025-12-01'
      AND FechaMod IS NOT NULL AND FechaMod > '2026-01-01'
      AND UPPER(IFNULL(resultado, '')) NOT IN ('CONGESTION', 'FAILED')
  )
  WHERE f IS NOT NULL AND DATE(f) <= CURRENT_DATE('America/Bogota')
),
-- Todo junto en un mismo formato (fuente_sf = 1 gana el empate del día)
todo AS (
  SELECT Contacto__c, f, 1 AS fuente_sf, lab_u, lab_m, 0 AS rango_m, 'Salesforce' AS fuente,
         Resultado_Principal__c AS res_p, Accion__c AS acc, Explicacion__c AS expl_p, Resultado_Detalle__c AS det_p,
         Estado_Contacto__c AS est_p, Observacion__c AS obs, Fecha_Recall__c AS recall
  FROM sf
  UNION ALL
  SELECT Contacto__c, f, 0, '0.No contactado', '0.No contactado', rango_m, 'Marcador',
         CONCAT('Marcador - ', resultado), 'No aplica', 'No aplica', 'No aplica', 'No Contactado', 'No aplica', NULL
  FROM cm
  UNION ALL
  SELECT Contacto__c, Fecha, 0, '0.No contactado', '0.No contactado', Rango_marcador, 'Marcador antiguo',
         Resultado, 'No aplica', 'No aplica', 'No aplica', 'No Contactado', 'No aplica', NULL
  FROM `capable-arbor-209819.Temporal.Omnic_Marcador_Antiguo_Ultimo`
),
-- Última gestión: el último día con movimiento; ese día manda Salesforce,
-- luego la categoría de IT (ordenada como texto, igual que IT), luego la hora
ultima AS (
  SELECT * FROM todo
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c
                             ORDER BY DATE(f) DESC, fuente_sf DESC, lab_u DESC, rango_m DESC, f DESC) = 1
),
-- Mejor gestión del mes: la de IT (categoría ordenada como texto, como IT); si no hubo
-- ninguna, el mejor intento del marcador del mes
mejor AS (
  SELECT * FROM todo
  WHERE DATE(f) >= (SELECT ini FROM mes) AND DATE(f) < DATE_ADD((SELECT ini FROM mes), INTERVAL 1 MONTH)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c
                             ORDER BY fuente_sf DESC, lab_m DESC, rango_m DESC, f DESC) = 1
),
-- Último intento del marcador (para desglosar), aunque haya gestión después
ult_marcador AS (
  SELECT Contacto__c, f, resultado, Tipo FROM cm
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY DATE(f) DESC, rango_m DESC, f DESC) = 1
)
SELECT
  i.* REPLACE (
    m.f AS Fecha_mejor_gestion_mes,
    m.res_p AS Resultado_Principal__c_mejor_gestion_mes,
    m.acc AS Accion__c_mejor_gestion_mes,
    m.expl_p AS Explicacion__c_mejor_gestion_mes,
    m.det_p AS Resultado_Detalle__c_mejor_gestion_mes,
    DATETIME_SUB(SAFE_CAST(SUBSTR(REPLACE(NULLIF(TRIM(m.recall), ''), 'T', ' '), 1, 19) AS DATETIME), INTERVAL 5 HOUR) AS Fecha_Recall__c_mejor_gestion_mes,
    IF(m.Contacto__c IS NULL, NULL, m.lab_m) AS mejor_gestion_mes,
    u.f AS Fecha_ultima_gestion,
    IF(u.Contacto__c IS NULL, NULL, u.lab_u) AS ult_gestion,
    u.res_p AS Resultado_Principal__c_ultima_gestion,
    u.acc AS Accion__c_ultima_gestion,
    u.expl_p AS Explicacion__c_ultima_gestion,
    u.det_p AS Resultado_Detalle__c_ultima_gestion,
    SAFE_CAST(SUBSTR(REPLACE(NULLIF(TRIM(u.recall), ''), 'T', ' '), 1, 19) AS DATETIME) AS Fecha_Recall__c_ultima_gestion,
    u.est_p AS Estado_contacto__c_ultima_gestion,
    u.obs AS Observacion__c_ultima_gestion
  ),
  -- Para desglosar
  u.fuente AS Fuente_ultima_gestion,
  m.fuente AS Fuente_mejor_gestion_mes,
  um.f AS Fecha_ultimo_marcador,
  CONCAT('Marcador - ', um.resultado) AS Resultado_ultimo_marcador,
  um.Tipo AS Tipo_ultimo_marcador,
  -- Lo que dice hoy IT, para comparar
  i.Fecha_ultima_gestion AS Fecha_ultima_gestion_IT,
  i.Resultado_Principal__c_ultima_gestion AS Resultado_Principal__c_ultima_gestion_IT,
  i.ult_gestion AS ult_gestion_IT,
  i.Fecha_mejor_gestion_mes AS Fecha_mejor_gestion_mes_IT,
  i.Resultado_Principal__c_mejor_gestion_mes AS Resultado_Principal__c_mejor_gestion_mes_IT,
  i.mejor_gestion_mes AS mejor_gestion_mes_IT,
  CURRENT_DATETIME('America/Bogota') AS Fecha_calculo
FROM `capable-arbor-209819.Campanas.Campanas_intradia` AS i
LEFT JOIN ultima AS u ON u.Contacto__c = i.Contacto__c
LEFT JOIN mejor AS m ON m.Contacto__c = i.Contacto__c
LEFT JOIN ult_marcador AS um ON um.Contacto__c = i.Contacto__c
