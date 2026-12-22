-- CONTACTO EN LA FRANJA 11:00-12:00 (antes 10:30) — (bcrodriguez 18/12/2026, /bases; primer pedido: RBK 01-15/12). Copia de contacto_franja_pm.sql
--   con otra franja.
-- Parametros: @desde, @hasta (DATE) = ventana del contacto (p. ej. 1.o del mes a ayer).
-- Quienes: contacto efectivo POR LLAMADA (MySql.qnt_GestionOportunidad: marcador, llamada, inbound, outbound) entre @desde y
--   @hasta con hora (Colombia) de 11:00:00 a 11:59:59. Un contacto en otra hora no lo saca. Salen los que firmaron acuerdo no
--   anulado o pagaron (Registro_Pago__c) desde @desde; acuerdos viejos se quedan.
-- Una fila por cliente: telefono, fecha y hora de su ULTIMO contacto en la franja que se pueda marcar (sin tutela, lista negra ni
--   estado telefonos_estado.NO_MARCAR para ese cliente) + dias con contacto en la franja en la ventana.
WITH ub AS (
  SELECT ID_UbicacionSalesforce AS Id, ANY_VALUE(Ubi_NombreUbicacion) AS nombre FROM `capable-arbor-209819.MySql.qnt_Ubicaciones`
  WHERE ID_UbicacionSalesforce IS NOT NULL GROUP BY 1
),
g AS (
  SELECT g.ID_ContactoSalesforce AS Contacto__c, DATETIME(g.ges_fechaGestion) AS f, g.ges_canal AS Canal,
    g.ges_userRbkName AS Asesor, g.ges_resultadoPrincipal AS Resultado,
    (SELECT CASE WHEN REGEXP_CONTAINS(t, r'^(57)?(3\d{9}|60\d{8})$') THEN RIGHT(t, 10)
                 WHEN REGEXP_CONTAINS(t, r'^(57)?[1-8]\d{7}$') THEN CONCAT('60', RIGHT(t, 8)) END
     FROM UNNEST([REGEXP_REPLACE(IFNULL(CAST(COALESCE(g.ges_ubicacionContactoName, ub.nombre) AS STRING), ''), r'\D', '')]) t) AS tel
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad` g
  LEFT JOIN ub ON ub.Id = g.ges_ubicacionContacto
  WHERE DATE(g.ges_fechaGestion) BETWEEN @desde AND @hasta
    AND TIME(DATETIME(g.ges_fechaGestion)) >= TIME '11:00:00' AND TIME(DATETIME(g.ges_fechaGestion)) < TIME '12:00:00'
    AND UPPER(g.ges_estadoContacto) IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO')
    AND UPPER(IFNULL(g.ges_canal, '')) IN ('MARCADOR AUTOMATICO', 'LLAMADA', 'LLAMADA INBOUND', 'LLAMADA OUTBOUND')
    AND g.ID_ContactoSalesforce IS NOT NULL
),
dias AS (SELECT Contacto__c, COUNT(DISTINCT DATE(f)) AS Dias_con_contacto_franja FROM g GROUP BY 1),
proh AS (
  SELECT DISTINCT tel FROM (
    SELECT RIGHT(REGEXP_REPLACE(IFNULL(Telefono, ''), r'\D', ''), 10) AS tel FROM `capable-arbor-209819.Tablas_Reporteria.Telefonos_Tutela`
    UNION ALL SELECT telefono FROM `capable-arbor-209819.Temporal.Omnic_Telefonos_Estado` WHERE lista_negra OR estado = 'lista_negra')
  WHERE tel != ''
),
nm AS (
  SELECT DISTINCT Contacto__c, telefono AS tel FROM `capable-arbor-209819.Temporal.Omnic_Telefonos_Estado`
  WHERE estado IN ('desconectado', 'equivocado', 'lista_negra', 'ajeno', 'fuera_familia')
),
ult AS (   -- ultimo contacto en la franja con un telefono que se pueda marcar
  SELECT g.* FROM g LEFT JOIN proh ON proh.tel = g.tel LEFT JOIN nm ON nm.Contacto__c = g.Contacto__c AND nm.tel = g.tel
  WHERE g.tel IS NOT NULL AND proh.tel IS NULL AND nm.tel IS NULL
  QUALIFY ROW_NUMBER() OVER (PARTITION BY g.Contacto__c ORDER BY g.f DESC) = 1
),
acu AS (
  SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
    AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC' AND Fecha_Acuerdo_de_Pago >= @desde
),
pag AS (
  SELECT DISTINCT Contacto__c FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND SAFE_CAST(Valor_Pago__c AS FLOAT64) > 0
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) >= @desde
),
i AS (
  SELECT Contacto__c, SAFE_CAST(SUBSTR(CAST(Fecha_Acuerdo_de_Pago__c_1 AS STRING), 1, 10) AS DATE) AS f_acuerdo_1
  FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
)
SELECT ult.Contacto__c, ult.tel AS Telefono, DATE(ult.f) AS Fecha_contacto_franja,
  FORMAT_DATETIME('%H:%M:%S', ult.f) AS Hora_contacto_franja, ult.Canal, ult.Asesor, ult.Resultado, dias.Dias_con_contacto_franja
FROM ult
JOIN dias USING (Contacto__c)
LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c) LEFT JOIN i USING (Contacto__c)
WHERE acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
  AND (i.f_acuerdo_1 < @desde OR i.f_acuerdo_1 IS NULL)
