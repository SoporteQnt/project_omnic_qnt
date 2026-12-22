-- PM MISMO CORTE — contacto efectivo por llamada en la tarde (12:00-17:59) del día 1 al día de @hasta en el mes anterior
--   o en el de antes (bcrodriguez 15/12/2026, /bases). Sin contacto desde @desde; salen acuerdo no anulado o pago desde @desde.
-- Parametros: @desde = 1.º del mes, @hasta = ayer (el día del corte). Teléfono = el del último contacto en la tarde
--   que se pueda marcar: sin tutela, lista negra ni estado de telefonos_estado.NO_MARCAR para ese cliente (16/12/2026).
WITH m AS (   -- intradía general (cualquier operación; 16/12 para RBK). AsesorConfirmacion de Mantenimiento lo quita filtro_cartera.
  SELECT Contacto__c, Operado_Por__c, Altura_mora FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  WHERE (Altura_mora <> -99 OR Altura_mora IS NULL)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
ci AS (
  SELECT Contacto__c, Fecha_Ultimo_contacto,
    SAFE_CAST(SUBSTR(CAST(Fecha_Acuerdo_de_Pago__c_1 AS STRING), 1, 10) AS DATE) AS f_acuerdo_1
  FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  WHERE Contacto__c IN (SELECT Contacto__c FROM m)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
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
ub AS (
  SELECT ID_UbicacionSalesforce AS Id, ANY_VALUE(Ubi_NombreUbicacion) AS nombre FROM `capable-arbor-209819.MySql.qnt_Ubicaciones`
  WHERE ID_UbicacionSalesforce IS NOT NULL GROUP BY 1
),
g AS (   -- contactos efectivos por llamada (hora Colombia)
  SELECT g.ID_ContactoSalesforce AS cli, g.ges_fechaGestion AS f,
    EXTRACT(HOUR FROM g.ges_fechaGestion) BETWEEN 12 AND 17 AS tarde,
    (SELECT CASE WHEN REGEXP_CONTAINS(t, r'^(57)?(3\d{9}|60\d{8})$') THEN RIGHT(t, 10)
                 WHEN REGEXP_CONTAINS(t, r'^(57)?[1-8]\d{7}$') THEN CONCAT('60', RIGHT(t, 8)) END
     FROM UNNEST([REGEXP_REPLACE(IFNULL(CAST(COALESCE(g.ges_ubicacionContactoName, ub.nombre) AS STRING), ''), r'\D', '')]) t) AS tel
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad` g
  LEFT JOIN ub ON ub.Id = g.ges_ubicacionContacto
  WHERE UPPER(g.ges_estadoContacto) IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO')
    AND UPPER(IFNULL(g.ges_canal, '')) IN ('MARCADOR AUTOMATICO', 'LLAMADA', 'LLAMADA INBOUND', 'LLAMADA OUTBOUND')
    AND g.ID_ContactoSalesforce IN (SELECT Contacto__c FROM m)
),
dias AS (
  SELECT cli,
    COUNTIF(tarde AND dia >= DATE_SUB(@desde, INTERVAL 1 MONTH) AND EXTRACT(DAY FROM dia) <= EXTRACT(DAY FROM @hasta) AND dia < @desde) AS dias_tarde,
    COUNTIF(tarde AND dia >= DATE_SUB(@desde, INTERVAL 2 MONTH) AND dia < DATE_SUB(@desde, INTERVAL 1 MONTH) AND EXTRACT(DAY FROM dia) <= EXTRACT(DAY FROM @hasta)) AS dias_otra_franja,
    MAX(dia) AS ult_dia
  FROM (SELECT DISTINCT cli, DATE(f) AS dia, tarde FROM g) GROUP BY cli
),
proh AS (
  SELECT DISTINCT tel FROM (
    SELECT RIGHT(REGEXP_REPLACE(IFNULL(Telefono, ''), r'\D', ''), 10) AS tel FROM `capable-arbor-209819.Tablas_Reporteria.Telefonos_Tutela`
    UNION ALL SELECT telefono FROM `capable-arbor-209819.Temporal.Omnic_Telefonos_Estado` WHERE lista_negra OR estado = 'lista_negra')
  WHERE tel != ''
),
nm AS (   -- teléfonos que no se marcan para ese cliente (telefonos_estado.NO_MARCAR)
  SELECT DISTINCT Contacto__c AS cli, telefono AS tel FROM `capable-arbor-209819.Temporal.Omnic_Telefonos_Estado`
  WHERE estado IN ('desconectado', 'equivocado', 'lista_negra', 'ajeno', 'fuera_familia')
),
tel AS (   -- teléfono del último contacto en la tarde que se pueda marcar
  SELECT g.cli, g.tel, g.f FROM g LEFT JOIN proh ON proh.tel = g.tel LEFT JOIN nm ON nm.cli = g.cli AND nm.tel = g.tel
  WHERE g.tarde AND g.tel IS NOT NULL AND proh.tel IS NULL AND nm.tel IS NULL
  QUALIFY ROW_NUMBER() OVER (PARTITION BY g.cli ORDER BY g.f DESC) = 1
)
SELECT m.Contacto__c, tel.tel AS Telefono, m.Operado_Por__c AS Operador_mantenimiento,
  dias.dias_tarde AS Dias_tarde_mes_anterior, dias.dias_otra_franja AS Dias_tarde_mes_antes,
  DATETIME(tel.f) AS Fecha_ultimo_contacto_tarde, DATE(ci.Fecha_Ultimo_contacto) AS Fecha_ultimo_contacto, m.Altura_mora
FROM m
JOIN ci USING (Contacto__c)
JOIN dias ON dias.cli = m.Contacto__c
JOIN tel ON tel.cli = m.Contacto__c
LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c)
WHERE ci.Fecha_Ultimo_contacto IS NOT NULL AND DATE(ci.Fecha_Ultimo_contacto) < @desde
  AND dias.ult_dia < @desde
  AND (ci.f_acuerdo_1 < @desde OR ci.f_acuerdo_1 IS NULL)
  AND acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
  AND (dias.dias_tarde + dias.dias_otra_franja) > 0
