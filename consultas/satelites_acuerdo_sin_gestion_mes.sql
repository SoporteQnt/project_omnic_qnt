-- SATÉLITES · clientes con ACUERDO (sin pagos), sin gestión este mes (jtortiz 17/12/2026)
-- COBRO (QNT_COBRO + QNT_COBRO_2), AVALOGIC, CyC y AyS. Mora distinta de -99.
-- Son los del segmento «2 ACUERDO» de satelites_mejores_sin_gestion_mes.sql: tuvieron al menos un acuerdo de pago y
-- nunca pagaron. Este mes (desde el 01/12) NO: acuerdo, contacto ni pago.
-- Teléfono (columna Origen_telefono):
--   1. «último contacto»: el del último contacto con el titular en las gestiones que se puede marcar (sin lista
--      negra, desconectado ni tutela; prefiere llamada a WhatsApp).
--   2. «llamada con contacto»: si no tiene el 1, el de su última llamada contestada del marcador (el número va en el
--      nombre del audio), con los mismos bloqueos.
--   3. «intradía»: si no tiene ninguno, el Telefono_1 del intradía.
-- El 17/12/2026: 5.798 clientes (COBRO 1.713, AVALOGIC 1.741, CyC 1.537, AyS 807).
WITH a AS (
  SELECT * FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  WHERE Operado_Por__c IN ('QNT_COBRO', 'QNT_COBRO_2', 'AVALOGIC', 'CyC', 'AyS')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
g AS (   -- contactos con el titular (sin canales web)
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f, UPPER(IFNULL(ges_canal, '')) AS canal,
    RIGHT(REGEXP_REPLACE(IFNULL(ges_ubicacionContactoName, ''), r'\D', ''), 10) AS tel
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE UPPER(IFNULL(ges_estadoContacto, '')) = 'CLIENTE CONTACTADO'
    AND UPPER(IFNULL(ges_canal, '')) NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM')
    AND ID_ContactoSalesforce IN (SELECT Contacto__c FROM a)
),
dias AS (
  SELECT cli, COUNT(DISTINCT DATE(f)) AS dias_contacto FROM g GROUP BY 1
),
bloq AS (
  SELECT Contacto__c AS cli, telefono AS tel FROM `capable-arbor-209819.Temporal.Omnic_Telefonos_Estado`
  WHERE estado IN ('lista_negra', 'desconectado')
  UNION DISTINCT
  SELECT g.cli, g.tel FROM g JOIN `capable-arbor-209819.Tablas_Reporteria.Telefonos_Tutela` t
    ON RIGHT(REGEXP_REPLACE(IFNULL(t.Telefono, ''), r'\D', ''), 10) = g.tel
),
uc AS (   -- teléfono del último contacto que se puede marcar
  SELECT g.cli, g.tel, g.f FROM g LEFT JOIN bloq ON bloq.cli = g.cli AND bloq.tel = g.tel
  WHERE bloq.tel IS NULL AND REGEXP_CONTAINS(g.tel, r'^(3\d{9}|60\d{8})$')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY g.cli ORDER BY IF(STARTS_WITH(g.canal, 'WHATSAPP'), 1, 0), g.f DESC) = 1
),
tut AS (
  SELECT DISTINCT RIGHT(REGEXP_REPLACE(IFNULL(Telefono, ''), r'\D', ''), 10) AS tel
  FROM `capable-arbor-209819.Tablas_Reporteria.Telefonos_Tutela`
),
m AS (   -- llamadas contestadas del marcador: el teléfono va en el nombre del audio (…-3001234567-20261130-9047-…)
  SELECT cm.Info1 AS cli, cm.Fecha AS f, SAFE_CAST(cm.Tiempo_Hablado AS INT64) AS seg,
    REGEXP_EXTRACT(CAST(cm.audio AS STRING), r'-(\d{10})-\d{8}-') AS tel
  FROM `capable-arbor-209819.SalesForce.Campanas_Marcador` cm
  WHERE cm.audio IS NOT NULL
    AND cm.Info1 IN (SELECT Contacto__c FROM a)
),
um AS (   -- teléfono de la última llamada contestada que se puede marcar
  SELECT m.cli, m.tel FROM m
  LEFT JOIN `capable-arbor-209819.Temporal.Omnic_Telefonos_Estado` e
    ON e.Contacto__c = m.cli AND e.telefono = m.tel AND e.estado IN ('lista_negra', 'desconectado')
  LEFT JOIN tut ON tut.tel = m.tel
  WHERE e.telefono IS NULL AND tut.tel IS NULL AND REGEXP_CONTAINS(m.tel, r'^(3\d{9}|60\d{8})$')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY m.cli ORDER BY m.f DESC, m.seg DESC) = 1
),
base AS (
  SELECT a.*,
    IF(a.Operado_Por__c IN ('QNT_COBRO', 'QNT_COBRO_2'), 'COBRO', a.Operado_Por__c) AS Satelite,
    CASE
      WHEN IFNULL(a.Saldo_Pagado_cliente, 0) > 0 OR a.Fecha_Ultimo_Pago IS NOT NULL
        OR IFNULL(a.Recaudo_Mes_Pasado_1, 0) + IFNULL(a.Recaudo_Mes_Pasado_2, 0) + IFNULL(a.Recaudo_Mes_Pasado_3, 0) > 0
        THEN '1 RECAUDO'
      WHEN IFNULL(a.numero_acuerdos, 0) > 0 OR a.Id_Acuerdo_Pago_1 IS NOT NULL THEN '2 ACUERDO'
      WHEN a.Fecha_Ultimo_contacto IS NOT NULL THEN '3 CONTACTO'
    END AS Segmento,
    IFNULL(d.dias_contacto, 0) AS Dias_con_contacto,
    uc.tel AS tel_contacto,
    um.tel AS tel_llamada
  FROM a
  LEFT JOIN dias d ON d.cli = a.Contacto__c
  LEFT JOIN uc ON uc.cli = a.Contacto__c
  LEFT JOIN um ON um.cli = a.Contacto__c
  WHERE (a.Altura_mora != -99 OR a.Altura_mora IS NULL)
    -- sin acuerdo este mes
    AND (a.Fecha_Acuerdo_de_Pago__c_1 < '2026-12-01' OR a.Fecha_Acuerdo_de_Pago__c_1 IS NULL)
    -- sin contacto este mes
    AND (DATE(a.Fecha_Ultimo_contacto, 'America/Bogota') < '2026-12-01' OR a.Fecha_Ultimo_contacto IS NULL)
    -- sin pago este mes
    AND a.Recaudo_Mes_Actual IS NULL
    AND IFNULL(a.Pago_mes_actual, 'NO') != 'SI'
    AND (a.Fecha_Ultimo_Pago < '2026-12-01' OR a.Fecha_Ultimo_Pago IS NULL)
)
SELECT b.Contacto__c,
       COALESCE(b.tel_contacto, b.tel_llamada, b.Telefono_1) AS Telefono_1,
       CASE WHEN b.tel_contacto IS NOT NULL THEN 'último contacto'
            WHEN b.tel_llamada IS NOT NULL THEN 'llamada con contacto'
            ELSE 'intradía' END AS Origen_telefono,
       b.Satelite,
       b.Operado_Por__c,
       b.localizado_historico AS Estado,
       DATE(b.Fecha_Ultimo_contacto, 'America/Bogota') AS Ultimo_contacto,
       b.Dias_con_contacto,
       b.numero_acuerdos,
       b.Fecha_Acuerdo_de_Pago__c_1 AS Fecha_ultimo_acuerdo,
       b.Saldo_Capital_cliente
FROM base b
WHERE b.Segmento = '2 ACUERDO'
  AND COALESCE(b.tel_contacto, b.tel_llamada, b.Telefono_1) IS NOT NULL
ORDER BY b.Satelite, b.Dias_con_contacto DESC, b.Fecha_Ultimo_contacto DESC, b.Contacto__c
