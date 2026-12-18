-- ESTRATEGIA DE CONTACTO DIGITAL (jcdelgadillo 04/12/2026) — diagnóstico: cada cliente de DIGITAL en UN grupo.
-- Intradía de hoy. Fecha_Ultimo/Primer_contacto vienen en hora Colombia marcada UTC: DATE(col).
-- Grupos (en este orden, gana el primero):
--   X0 fuera: paz y salvo, mora -99, saldo 0
--   A0 acompañar: acuerdo (no anulado) o pago desde el 01/11/2026
--   L1 nuevos localizados: primer contacto desde el 01/09/2026
--   L2 recuperar: LOCALIZADO con último contacto en sep–oct 2026 (nada en nov–dic)
--   L3 resto de localizados (último contacto jun–ago o ya contactado en nov–dic)
--   P1 perdidos 2026: PERDIDO con último contacto ene–may 2026
--   P2 perdidos viejos: PERDIDO con último contacto antes de 2026
--   N0 no localizados
WITH i AS (
  SELECT * FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  WHERE STARTS_WITH(UPPER(Operado_Por__c), 'DIGITAL')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
acu AS (
  SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
    AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC' AND Fecha_Acuerdo_de_Pago >= '2026-11-01'
),
pag AS (  -- filtra la fecha ANTES de quedarse con la última versión (leer toda la tabla era lo lento)
  SELECT DISTINCT Contacto__c FROM (
    SELECT Contacto__c, Estado__c, Valor_Pago__c, IsDeleted FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
    WHERE SUBSTR(Fecha_Pago__c, 1, 10) >= '2026-11-01'
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND SAFE_CAST(Valor_Pago__c AS FLOAT64) > 0
),
c AS (
  SELECT i.Contacto__c, UPPER(i.Operado_Por__c) AS Operador, i.localizado_historico AS Estado,
    DATE(i.Fecha_Ultimo_contacto) AS fuc, DATE(i.Fecha_Primer_contacto) AS fpc,
    IFNULL(i.Saldo_Capital_cliente, 0) AS Saldo_capital, IFNULL(i.Saldo_Total_cliente, 0) AS Saldo_total,
    (COALESCE(i.email_1, i.email_2, i.email_3) IS NOT NULL) AS Tiene_correo,
    CASE
      WHEN UPPER(IFNULL(i.Operado_Por__c, '')) LIKE '%PAZ%SALVO%' OR i.Altura_mora = -99
           OR IFNULL(i.Saldo_Capital_cliente, 0) <= 0 THEN 'X0'
      WHEN acu.Contacto__c IS NOT NULL OR pag.Contacto__c IS NOT NULL
           OR IFNULL(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) >= '2026-11-01', FALSE) THEN 'A0'
      WHEN i.localizado_historico = 'LOCALIZADO' AND DATE(i.Fecha_Primer_contacto) >= '2026-09-01' THEN 'L1'
      WHEN i.localizado_historico = 'LOCALIZADO' AND DATE(i.Fecha_Ultimo_contacto) BETWEEN '2026-09-01' AND '2026-10-31' THEN 'L2'
      WHEN i.localizado_historico = 'LOCALIZADO' THEN 'L3'
      WHEN i.localizado_historico = 'PERDIDO' AND DATE(i.Fecha_Ultimo_contacto) BETWEEN '2026-01-01' AND '2026-05-31' THEN 'P1'
      WHEN i.localizado_historico = 'PERDIDO' THEN 'P2'
      ELSE 'N0' END AS Grupo
  FROM i LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c)
)
SELECT * FROM c
