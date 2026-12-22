-- JURÍDICO · localizados y perdidos de 1 a 10 millones, sin los 1.500 de «MEJOR 1.5M PERDIDOS JUD ANA AM» (jtortiz 18/12/2026)
-- Igual a jud_loc_1a10M_y_perdidos_restantes.sql, pero los perdidos también solo de saldo capital >= 1.000.000 y < 10.000.000.
-- QNT_JUD y QNT_PERSONA_JURIDICA, sin etapas judiciales cerradas (con IFNULL), mora distinta de -99, sin acuerdo desde
-- el 01/12, sin recaudo del mes y con último contacto antes del 01/12. Teléfono: el del último contacto efectivo; si no, el del intradía.
-- El 18/12/2026: 308 localizados + 1.126 perdidos = 1.434 clientes.
WITH a AS (
  SELECT * FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
dias AS (
  SELECT ID_ContactoSalesforce AS Contacto__c, COUNT(DISTINCT DATE(ges_fechaGestion)) AS dias_contacto
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE UPPER(IFNULL(ges_estadoContacto, '')) = 'CLIENTE CONTACTADO'
    AND UPPER(IFNULL(ges_canal, '')) NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM')
    AND ID_ContactoSalesforce IN (SELECT Contacto__c FROM a WHERE Operado_Por__c IN ('QNT_JUD', 'QNT_PERSONA_JURIDICA'))
  GROUP BY 1
),
g AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f, UPPER(IFNULL(ges_canal, '')) AS canal,
    RIGHT(REGEXP_REPLACE(IFNULL(ges_ubicacionContactoName, ''), r'\D', ''), 10) AS tel
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE UPPER(IFNULL(ges_estadoContacto, '')) = 'CLIENTE CONTACTADO'
    AND UPPER(IFNULL(ges_canal, '')) NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM')
    AND ID_ContactoSalesforce IN (SELECT Contacto__c FROM a WHERE Operado_Por__c IN ('QNT_JUD', 'QNT_PERSONA_JURIDICA'))
),
bloq AS (
  SELECT Contacto__c AS cli, telefono AS tel FROM `capable-arbor-209819.Temporal.Omnic_Telefonos_Estado`
  WHERE estado IN ('lista_negra', 'desconectado')
  UNION DISTINCT
  SELECT g.cli, g.tel FROM g JOIN `capable-arbor-209819.Tablas_Reporteria.Telefonos_Tutela` t
    ON RIGHT(REGEXP_REPLACE(IFNULL(t.Telefono, ''), r'\D', ''), 10) = g.tel
),
uc AS (
  SELECT g.cli, g.tel FROM g LEFT JOIN bloq ON bloq.cli = g.cli AND bloq.tel = g.tel
  WHERE bloq.tel IS NULL AND REGEXP_CONTAINS(g.tel, r'^(3\d{9}|60\d{8})$')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY g.cli ORDER BY IF(STARTS_WITH(g.canal, 'WHATSAPP'), 1, 0), g.f DESC) = 1
),
base AS (   -- los mismos filtros de la programación «MEJOR 1.5M PERDIDOS JUD ANA AM» (#11)
  SELECT a.*, IFNULL(d.dias_contacto, 0) AS Dias_con_contacto, uc.tel AS tel_contacto
  FROM a
  LEFT JOIN dias d USING (Contacto__c)
  LEFT JOIN uc ON uc.cli = a.Contacto__c
  WHERE a.Operado_Por__c IN ("QNT_JUD", "QNT_PERSONA_JURIDICA")
    AND IFNULL(a.Etapa_Judicial__c, "") NOT IN ("CONCURSAL", "DEMANDA RECHAZADA", "INEFICAZ", "LIQUIDACION PATRIMONIAL",
        "TERMINADA", "VENTA A TERCERO CESION", "VENTA A TERCEROS CESION", "VENTA DEUDU", "TERMINADO")
    AND IFNULL(a.SubEtapa_Judicial__c, "") NOT IN ("CONCURSAL", "DESISTIMIENTO TACITO", "GARANTIA", "FRACASO",
        "DESISTIMIENTO", "PAGO TOTAL")
    AND (a.Altura_mora != -99 OR a.Altura_mora IS NULL)
    AND (a.Fecha_Acuerdo_de_Pago__c_1 < "2026-12-01" OR a.Fecha_Acuerdo_de_Pago__c_1 IS NULL)
    AND a.Recaudo_Mes_Actual IS NULL
    AND a.Fecha_Ultimo_contacto < "2026-12-01"
    AND a.Telefono_1 IS NOT NULL
),
mejores_1500 AS (   -- los que carga la programación #11: perdidos, mismo orden y LIMIT 1500
  SELECT Contacto__c FROM base
  WHERE localizado_historico = "PERDIDO"
  ORDER BY Fecha_Ultimo_contacto DESC, Dias_con_contacto DESC
  LIMIT 1500
)
SELECT b.Contacto__c,
       COALESCE(b.tel_contacto, b.Telefono_1) AS Telefono_1,
       IF(b.tel_contacto IS NOT NULL AND b.tel_contacto != RIGHT(REGEXP_REPLACE(b.Telefono_1, r'\D', ''), 10), b.Telefono_1, NULL) AS tel2,
       b.localizado_historico AS Estado,
       IF(b.tel_contacto IS NOT NULL, 'último contacto', 'intradía') AS Origen_telefono,
       b.Operado_Por__c,
       DATE(b.Fecha_Ultimo_contacto) AS Ultimo_contacto,
       b.Dias_con_contacto,
       b.Saldo_Capital_cliente,
       b.Etapa_Judicial__c,
       b.SubEtapa_Judicial__c
FROM base b
WHERE b.Saldo_Capital_cliente >= 1000000 AND b.Saldo_Capital_cliente < 10000000   -- todos de 1 a 10 millones
  AND b.localizado_historico IN ("LOCALIZADO", "PERDIDO")
  AND b.Contacto__c NOT IN (SELECT Contacto__c FROM mejores_1500)                     -- sin los de «MEJOR 1.5M PERDIDOS JUD ANA AM»
ORDER BY IF(b.localizado_historico = "LOCALIZADO", 0, 1), b.Fecha_Ultimo_contacto DESC, b.Dias_con_contacto DESC, b.Contacto__c
