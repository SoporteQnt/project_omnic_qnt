WITH a AS (
  SELECT Fecha_Acuerdo_de_Pago d, COUNT(*) n_acu, 0 n_pag, 0.0 v_pag
  FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted,FALSE) AND Fecha_Acuerdo_de_Pago BETWEEN '2024-01-01' AND '2026-11-30'
    AND UPPER(IFNULL(Estado__c,'')) != 'CANCELACION TDC' AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c,'')),'ANULADO PROPUESTA')
  GROUP BY 1),
p AS (
  SELECT SAFE_CAST(SUBSTR(Fecha_Pago__c,1,10) AS DATE) d, 0 n_acu, COUNT(*) n_pag, SUM(Valor_Pago__c) v_pag
  FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
  WHERE NOT IFNULL(IsDeleted,FALSE) AND UPPER(IFNULL(Estado__c,'')) != 'ANULADO'
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c,1,10) AS DATE) BETWEEN '2024-01-01' AND '2026-11-30'
  GROUP BY 1)
SELECT d, SUM(n_acu) n_acu, SUM(n_pag) n_pag, SUM(v_pag) v_pag FROM (SELECT * FROM a UNION ALL SELECT * FROM p) GROUP BY 1 ORDER BY 1
