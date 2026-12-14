-- OTRAS PRIORIDADES POR ASESORAS — pedido bcrodriguez 11/12/2026 (contacto unico 03-09/12 de Emily Gonzalez Osorio,
-- Carol Calderon Babativa y Angela Cadavid; «Angela Suarez» no existe en gestiones, se confirmo Angela Cadavid).
-- Parametros: @desde, @hasta = ventana de la gestion. Salen acuerdo y pago del mes.
-- Quienes: cualquier gestion CLIENTE CONTACTADO de una de las asesoras (sin No contesta, Fallas, reclamo, no reconoce, acuerdo cumplido),
--   para pasarla a otro asesor. Salen acuerdo no anulado o pago desde el 1.o del mes de @desde (cambio 11/12).
-- Una fila por cliente (su ultima gestion que cumple).
WITH g AS (
  SELECT ID_ContactoSalesforce AS Contacto__c, ges_userRbkName AS Asesora, ges_explicacion AS Explicacion,
         DATETIME(ges_fechaGestion) AS Fecha_gestion
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE DATE(ges_fechaGestion) BETWEEN @desde AND @hasta
    AND ges_estadoContacto = 'CLIENTE CONTACTADO'
    AND NOT REGEXP_CONTAINS(UPPER(IFNULL(ges_explicacion, '')), r'NO CONTESTA|FALLAS|RECLAMO|NO RECONOCE|ACUERDO CUMPLIDO')
    AND (ges_userRbk IN ('a0d6e00000aMOiHAAW', 'a0dPj000009K4DZIA0') OR ges_userRbkName LIKE 'Emily Geraldyn Gonzalez%')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_ContactoSalesforce ORDER BY ges_fechaGestion DESC) = 1
),
pag AS (
  SELECT DISTINCT Contacto__c FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND SAFE_CAST(Valor_Pago__c AS FLOAT64) > 0
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) >= DATE_TRUNC(@desde, MONTH)
),
acu AS (
  SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
    AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC' AND Fecha_Acuerdo_de_Pago >= DATE_TRUNC(@desde, MONTH)
),
i AS (
  SELECT Contacto__c, Fecha_Acuerdo_de_Pago__c_1, Recaudo_Mes_Actual FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
)
SELECT g.* FROM g LEFT JOIN pag USING (Contacto__c) LEFT JOIN acu USING (Contacto__c) LEFT JOIN i USING (Contacto__c)
WHERE pag.Contacto__c IS NULL AND acu.Contacto__c IS NULL
  AND IFNULL(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) < DATE_TRUNC(@desde, MONTH), TRUE)
  AND IFNULL(i.Recaudo_Mes_Actual, 0) <= 0
