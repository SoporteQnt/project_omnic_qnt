-- OTRAS PRIORIDADES CON EL TELEFONO DE LA OBSERVACION — (bcrodriguez 17/12/2026, comando /bases; primer pedido: RBK, oct-dic).
-- Parametros: @desde (DATE) = 1.o del primer mes de la ventana (2026-10-01 = ultimos tres meses); @hasta no se usa (hasta hoy).
-- Quienes: alguna gestion con explicacion «Otras prioridades…» (MySql.qnt_GestionOportunidad, cualquier canal) desde @desde.
-- Telefono = el primer celular (3XXXXXXXXX) o fijo (60XXXXXXXX) escrito en la OBSERVACION de su gestion OP mas reciente que
--   tenga uno que se pueda marcar (sin tutela, lista negra ni equivocado/desconectado/ajeno/fuera de familia para ese cliente).
--   Sin telefono en ninguna observacion OP: sale. La observacion NO va al Excel, solo el numero.
-- Fecha_prioridad = fecha de la gestion OP de la que sale el telefono; Fecha_ultima_OP = la OP mas reciente; OP_en_ventana = cuantas.
-- Salen acuerdo no anulado o pago ESTE MES (regla por defecto de bcrodriguez); acuerdos mas viejos se quedan.
WITH op AS (
  SELECT ID_ContactoSalesforce AS cli, DATETIME(ges_fechaGestion) AS f, ges_canal AS canal,
    REGEXP_REPLACE(REGEXP_REPLACE(IFNULL(ges_observacion, ''), r'(\d)[ \-\.]+(\d)', r'\1\2'), r'(\d)[ \-\.]+(\d)', r'\1\2') AS obs
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE DATE(ges_fechaGestion) >= @desde AND UPPER(IFNULL(ges_explicacion, '')) LIKE 'OTRAS PRIORIDADES%'
    AND ID_ContactoSalesforce IS NOT NULL
),
opc AS (SELECT cli, DATE(MAX(f)) AS Fecha_ultima_OP, COUNT(*) AS OP_en_ventana FROM op GROUP BY 1),
nums AS (
  SELECT op.cli, op.f, op.canal, pos,
    CASE WHEN REGEXP_CONTAINS(n, r'^(57)?(3\d{9}|60\d{8})$') THEN RIGHT(n, 10) END AS tel
  FROM op, UNNEST(REGEXP_EXTRACT_ALL(op.obs, r'\d+')) n WITH OFFSET pos
),
proh AS (
  SELECT DISTINCT tel FROM (
    SELECT RIGHT(REGEXP_REPLACE(IFNULL(Telefono, ''), r'\D', ''), 10) AS tel FROM `capable-arbor-209819.Tablas_Reporteria.Telefonos_Tutela`
    UNION ALL SELECT telefono FROM `capable-arbor-209819.Temporal.Omnic_Telefonos_Estado` WHERE lista_negra OR estado = 'lista_negra')
  WHERE tel != ''
),
nm AS (
  SELECT DISTINCT Contacto__c AS cli, telefono AS tel FROM `capable-arbor-209819.Temporal.Omnic_Telefonos_Estado`
  WHERE estado IN ('desconectado', 'equivocado', 'lista_negra', 'ajeno', 'fuera_familia')
),
tel AS (
  SELECT nums.cli, nums.tel, nums.f, nums.canal FROM nums
  LEFT JOIN proh ON proh.tel = nums.tel LEFT JOIN nm ON nm.cli = nums.cli AND nm.tel = nums.tel
  WHERE nums.tel IS NOT NULL AND proh.tel IS NULL AND nm.tel IS NULL
  QUALIFY ROW_NUMBER() OVER (PARTITION BY nums.cli ORDER BY nums.f DESC, nums.pos) = 1
),
i AS (
  SELECT Contacto__c, Fecha_Acuerdo_de_Pago__c_1, Fecha_Ultimo_contacto
  FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
acu AS (
  SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
    AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC'
    AND Fecha_Acuerdo_de_Pago >= DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH)
),
pag AS (
  SELECT DISTINCT Contacto__c FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND SAFE_CAST(Valor_Pago__c AS FLOAT64) > 0
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) >= DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH)
)
SELECT opc.cli AS Contacto__c, tel.tel AS Telefono, DATE(tel.f) AS Fecha_prioridad, FORMAT_DATETIME('%H:%M', tel.f) AS Hora_prioridad,
  tel.canal AS Canal_prioridad, opc.Fecha_ultima_OP, opc.OP_en_ventana, DATE(i.Fecha_Ultimo_contacto) AS Fecha_ultimo_contacto
FROM opc LEFT JOIN tel ON tel.cli = opc.cli
LEFT JOIN i ON i.Contacto__c = opc.cli
LEFT JOIN acu ON acu.Contacto__c = opc.cli LEFT JOIN pag ON pag.Contacto__c = opc.cli
WHERE acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
  AND IFNULL(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) < DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH), TRUE)
