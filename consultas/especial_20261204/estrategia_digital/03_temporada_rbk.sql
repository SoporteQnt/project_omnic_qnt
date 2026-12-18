-- RBK: inbound y pagos por semana de nov-2025 a ene-2026 (efecto prima / Navidad / año nuevo). jcdelgadillo 04/12/2026
WITH inb AS (
  SELECT DATE_TRUNC(SAFE.PARSE_DATE('%Y-%m-%d', fecha_llamada), WEEK(MONDAY)) AS semana,
         COUNT(DISTINCT id_llamada) AS llamadas_inbound, COUNT(DISTINCT contacto_c) AS clientes_inbound
  FROM `capable-arbor-209819.QNT_Comercial.inbound_qnt`
  WHERE fecha_llamada BETWEEN '2025-11-03' AND '2026-02-01' AND STARTS_WITH(UPPER(IFNULL(operador, '')), 'QNT_RBK')
  GROUP BY 1
),
pag AS (
  SELECT DATE_TRUNC(SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE), WEEK(MONDAY)) AS semana,
         COUNT(DISTINCT Contacto__c) AS clientes_pagan, SUM(SAFE_CAST(Valor_Pago__c AS FLOAT64)) / 1e6 AS recaudo_MM
  FROM (SELECT * FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
        WHERE SUBSTR(Fecha_Pago__c, 1, 10) BETWEEN '2025-11-03' AND '2026-02-01'
        QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND SAFE_CAST(Valor_Pago__c AS FLOAT64) > 0
  GROUP BY 1
)
SELECT semana, llamadas_inbound, clientes_inbound, clientes_pagan, ROUND(recaudo_MM) AS recaudo_MM
FROM inb FULL JOIN pag USING (semana) ORDER BY semana
