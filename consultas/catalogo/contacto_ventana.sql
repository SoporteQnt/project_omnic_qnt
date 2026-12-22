-- CONTACTO EN UNA VENTANA SIN ACUERDO DEL MES — (bcrodriguez 17/12/2026, comando /bases; primer pedido: RBK 15/11 a 14/12).
-- Parametros: @desde, @hasta (DATE) = ventana del contacto.
-- Quienes: gestion CLIENTE CONTACTADO (MySql.qnt_GestionOportunidad) entre @desde y @hasta por cualquier canal con
--   telefono (sin pagina web, Facebook ni Instagram). Salen:
--   - los que tuvieron contacto efectivo DESPUES de @hasta (gestiones o Fecha_Ultimo_contacto del intradia, hora Colombia);
--   - los que firmaron acuerdo no anulado o pagaron (Registro_Pago__c) desde el 1.o del mes en curso; acuerdos viejos se quedan.
-- Una fila por cliente: fecha, hora, canal, asesor y explicacion de su ULTIMO contacto en la ventana + dias con contacto.
WITH g AS (
  SELECT ID_ContactoSalesforce AS Contacto__c, DATETIME(ges_fechaGestion) AS f, ges_canal AS Canal,
         ges_userRbkName AS Asesor, ges_resultadoPrincipal AS Resultado, ges_explicacion AS Explicacion
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE DATE(ges_fechaGestion) >= @desde
    AND ges_estadoContacto = 'CLIENTE CONTACTADO'
    AND UPPER(IFNULL(ges_canal, '')) NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM')
    AND ID_ContactoSalesforce IS NOT NULL
),
v AS (
  SELECT Contacto__c, DATE(f) AS Fecha_ultimo_contacto, FORMAT_DATETIME('%H:%M:%S', f) AS Hora_ultimo_contacto,
         Canal, Asesor, Resultado, Explicacion,
         COUNT(DISTINCT DATE(f)) OVER (PARTITION BY Contacto__c) AS Dias_con_contacto
  FROM g WHERE DATE(f) <= @hasta
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY f DESC) = 1
),
despues AS (SELECT DISTINCT Contacto__c FROM g WHERE DATE(f) > @hasta),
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
),
i AS (
  SELECT Contacto__c, Fecha_Acuerdo_de_Pago__c_1, Fecha_Ultimo_contacto, Canal_Ult_Contacto
  FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
)
SELECT v.* FROM v
LEFT JOIN despues d USING (Contacto__c) LEFT JOIN acu USING (Contacto__c) LEFT JOIN pag USING (Contacto__c)
LEFT JOIN i USING (Contacto__c)
WHERE d.Contacto__c IS NULL AND acu.Contacto__c IS NULL AND pag.Contacto__c IS NULL
  AND IFNULL(SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) < DATE_TRUNC(CURRENT_DATE('America/Bogota'), MONTH), TRUE)
  AND NOT IFNULL(DATE(i.Fecha_Ultimo_contacto) > @hasta
                 AND UPPER(IFNULL(i.Canal_Ult_Contacto, '')) NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM'), FALSE)
