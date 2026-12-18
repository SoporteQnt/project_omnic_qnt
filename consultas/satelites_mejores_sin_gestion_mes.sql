-- SATÉLITES · mejores clientes sin gestión este mes (jtortiz 17/12/2026)
-- COBRO (QNT_COBRO + QNT_COBRO_2), AVALOGIC, CyC y AyS. Mora distinta de -99.
-- Mejores = clientes que ya tuvieron contacto, acuerdo o recaudo, en un solo segmento (el mejor que tengan):
--   1 RECAUDO  : ya pagó alguna vez (saldo pagado, último pago o recaudo de los 3 meses anteriores).
--   2 ACUERDO  : tuvo al menos un acuerdo de pago.
--   3 CONTACTO : tuvo contacto con el titular (Fecha_Ultimo_contacto).
-- Este mes (desde el 01/12) NO: acuerdo, contacto ni pago.
-- Teléfono: el del último contacto con el titular que se puede marcar (sin lista negra, desconectado ni tutela;
-- prefiere llamada a WhatsApp); si no hay, el Telefono_1 del intradía (columna Origen_telefono).
-- Orden: satélite, segmento, más días con contacto y contacto más reciente.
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
    uc.tel AS tel_contacto
  FROM a
  LEFT JOIN dias d ON d.cli = a.Contacto__c
  LEFT JOIN uc ON uc.cli = a.Contacto__c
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
       COALESCE(b.tel_contacto, b.Telefono_1) AS Telefono_1,
       IF(b.tel_contacto IS NOT NULL, 'último contacto', 'intradía') AS Origen_telefono,
       b.Satelite,
       b.Operado_Por__c,
       b.Segmento,
       b.localizado_historico AS Estado,
       DATE(b.Fecha_Ultimo_contacto, 'America/Bogota') AS Ultimo_contacto,
       b.Dias_con_contacto,
       b.numero_acuerdos,
       b.Fecha_Acuerdo_de_Pago__c_1 AS Fecha_ultimo_acuerdo,
       b.Fecha_Ultimo_Pago,
       b.Saldo_Pagado_cliente,
       b.Saldo_Capital_cliente
FROM base b
WHERE b.Segmento IS NOT NULL
  AND COALESCE(b.tel_contacto, b.Telefono_1) IS NOT NULL
ORDER BY b.Satelite, b.Segmento, b.Dias_con_contacto DESC, b.Fecha_Ultimo_contacto DESC, b.Contacto__c
