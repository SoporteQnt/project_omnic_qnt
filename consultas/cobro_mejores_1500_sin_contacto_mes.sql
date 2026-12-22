-- COBRO · los 1.500 mejores para contacto, nada de este mes (jtortiz 18/12/2026)
-- Quiénes: QNT_COBRO y QNT_COBRO_2 del intradía, con la lógica de la súper base (man_super_base_contacto_tel.sql):
--   mora distinta de -99, sin etapa judicial cerrada (IFNULL: sin etapa se queda) y sin fallecidos.
-- Este mes (desde el 01/12) NADA: ni contacto (intradía ni gestiones), ni acuerdo, ni pago. Meses pasados sí.
-- Tienen que haber tenido contacto con el titular (gestiones «Cliente contactado», sin página web, Facebook ni
-- Instagram) Y un teléfono de ese último contacto que se pueda marcar (sin lista negra, desconectado, tutela ni
-- números excluidos; prefiere llamada a WhatsApp). Sin ese teléfono no sale (no se usa el del intradía).
-- Segmento (el mejor que tenga): 1 RECAUDO ya pagó alguna vez · 2 ACUERDO tuvo acuerdo · 3 CONTACTO solo contacto.
-- Orden: segmento, más días con contacto, contacto más reciente. LIMIT 1500.
WITH a AS (
  SELECT * FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  WHERE Operado_Por__c IN ('QNT_COBRO', 'QNT_COBRO_2')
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
    AND g.tel NOT IN ('3128945992')   -- numeros_excluidos.py
  QUALIFY ROW_NUMBER() OVER (PARTITION BY g.cli ORDER BY IF(STARTS_WITH(g.canal, 'WHATSAPP'), 1, 0), g.f DESC) = 1
),
base AS (
  SELECT a.*,
    CASE
      WHEN IFNULL(a.Saldo_Pagado_cliente, 0) > 0 OR a.Fecha_Ultimo_Pago IS NOT NULL
        OR IFNULL(a.Recaudo_Mes_Pasado_1, 0) + IFNULL(a.Recaudo_Mes_Pasado_2, 0) + IFNULL(a.Recaudo_Mes_Pasado_3, 0) > 0
        THEN '1 RECAUDO'
      WHEN IFNULL(a.numero_acuerdos, 0) > 0 OR a.Id_Acuerdo_Pago_1 IS NOT NULL THEN '2 ACUERDO'
      ELSE '3 CONTACTO'
    END AS Segmento,
    IFNULL(d.dias_contacto, 0) AS Dias_con_contacto,
    uc.tel AS tel_contacto,
    DATE(uc.f) AS fecha_tel_contacto
  FROM a
  JOIN uc ON uc.cli = a.Contacto__c                                        -- con teléfono de último contacto
  LEFT JOIN dias d ON d.cli = a.Contacto__c
  WHERE (a.Altura_mora != -99 OR a.Altura_mora IS NULL)
    AND UPPER(TRIM(IFNULL(a.Etapa_Judicial__c, ''))) NOT IN ('CONCURSAL', 'DEMANDA RECHAZADA', 'INEFICAZ',
        'LIQUIDACION PATRIMONIAL', 'TERMINADA', 'VENTA A TERCERO CESION', 'VENTA A TERCEROS CESION', 'VENTA DEUDU', 'TERMINADO')
    AND UPPER(TRIM(IFNULL(a.SubEtapa_Judicial__c, ''))) NOT IN ('CONCURSAL', 'DESISTIMIENTO TACITO', 'GARANTIA',
        'FRACASO', 'DESISTIMIENTO', 'PAGO TOTAL')
    AND IFNULL(TRIM(a.Contacto__c), '') NOT IN (
        SELECT TRIM(Contacto__c) FROM `capable-arbor-209819.Temporal.Omnic_Clientes_Fallecidos` WHERE Contacto__c IS NOT NULL)
    -- sin acuerdo este mes
    AND (a.Fecha_Acuerdo_de_Pago__c_1 < '2026-12-01' OR a.Fecha_Acuerdo_de_Pago__c_1 IS NULL)
    -- sin contacto este mes (ni en el intradía ni en las gestiones)
    AND (DATE(a.Fecha_Ultimo_contacto, 'America/Bogota') < '2026-12-01' OR a.Fecha_Ultimo_contacto IS NULL)
    AND a.Contacto__c NOT IN (SELECT cli FROM g WHERE DATE(f) >= '2026-12-01')
    -- sin pago este mes
    AND a.Recaudo_Mes_Actual IS NULL
    AND IFNULL(a.Pago_mes_actual, 'NO') != 'SI'
    AND (a.Fecha_Ultimo_Pago < '2026-12-01' OR a.Fecha_Ultimo_Pago IS NULL)
)
SELECT b.Contacto__c,
       b.tel_contacto AS Telefono_1,
       b.fecha_tel_contacto AS Fecha_contacto_telefono,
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
ORDER BY b.Segmento, b.Dias_con_contacto DESC, b.Fecha_Ultimo_contacto DESC, b.Contacto__c
LIMIT 1500
