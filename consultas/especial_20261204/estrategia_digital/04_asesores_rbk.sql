-- RBK: cuántos asesores atienden (inbound) y cuántos cierran (acuerdos) — noviembre 2026. jcdelgadillo 04/12/2026
WITH inb AS (
  SELECT DISTINCT id_llamada, agente, fecha_llamada, SUBSTR(hora_llamada, 1, 2) AS hora, SAFE_CAST(hablado AS INT64) AS hablado
  FROM `capable-arbor-209819.QNT_Comercial.inbound_qnt`
  WHERE fecha_llamada BETWEEN '2026-11-01' AND '2026-11-30' AND STARTS_WITH(UPPER(IFNULL(operador, '')), 'QNT_RBK')
),
acu AS (
  SELECT Agente_Call__c_1 AS agente, Canal_Acuerdo__c_1 AS canal, COUNT(DISTINCT Contacto__c) AS acuerdos
  FROM `capable-arbor-209819.Tablas_Mensuales.Campanas_intradia_2026_11`
  WHERE STARTS_WITH(UPPER(IFNULL(Operado_Por__c, '')), 'QNT_RBK')
    AND SAFE_CAST(SUBSTR(CAST(Fecha_Acuerdo_de_Pago__c_1 AS STRING), 1, 10) AS DATE) BETWEEN '2026-11-01' AND '2026-11-30'
  GROUP BY 1, 2
)
SELECT 'inbound' AS que,
  COUNT(*) AS llamadas, COUNTIF(IFNULL(agente, '') != '' AND hablado > 0) AS atendidas,
  COUNT(DISTINCT IF(IFNULL(agente, '') != '' AND hablado > 0, agente, NULL)) AS asesores,
  COUNT(DISTINCT fecha_llamada) AS dias, NULL AS acuerdos
FROM inb
UNION ALL
SELECT CONCAT('acuerdos ', IFNULL(canal, 'sin canal')), NULL, NULL, COUNT(DISTINCT agente), NULL, SUM(acuerdos) FROM acu GROUP BY canal
ORDER BY que
