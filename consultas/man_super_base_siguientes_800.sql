-- MANTENIMIENTO · Los ~800 que siguen a los 1.000 mejores (jtortiz 17/12/2026)
-- Misma súper base (man_super_base_contacto_tel.sql: Mantenimiento de siempre, nada de este mes, con teléfono de
-- último contacto). Saca los 1.000 de man_super_base_top1000_recaudo.sql y sigue el orden:
--   primero los que pagaron alguna vez (1 RECAUDO), luego los de acuerdo (2 ACUERDO), luego solo contacto;
--   dentro de cada uno, el contacto más reciente primero. Un cliente por teléfono.
-- Quita a los que ya están hoy en el marcador (SalesForce.Campanas_Marcador, por cliente o por teléfono), para que
-- no salgan como «ya cargados». BigQuery va ~30 min atrasado: lo último lo quita la app al cargar. LIMIT 950: el 17/12 la app quitó ~150 cargados hoy y quedan ~800.
WITH a AS (
  SELECT * FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  WHERE Operado_Por__c IN ('MANTENIMIENTO-ESP-QNT', 'MANTENIMIENTO-QNT-MORAS-ALTAS')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
m AS (
  SELECT Contacto__c, ANY_VALUE(AsesorConfirmacion) AS asesor
  FROM `capable-arbor-209819.QNT_Comercial.Intradia_Mantenimiento` GROUP BY 1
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
  JOIN m ON m.Contacto__c = a.Contacto__c
  JOIN uc ON uc.cli = a.Contacto__c                                        -- con teléfono de último contacto
  LEFT JOIN dias d ON d.cli = a.Contacto__c
  WHERE IFNULL(m.asesor, '') = ''                                           -- sin asesor de confirmación
    AND (a.Altura_mora != -99 OR a.Altura_mora IS NULL)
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
),
top1000 AS (   -- los mismos 1.000 de man_super_base_top1000_recaudo.sql
  SELECT Contacto__c FROM (
    SELECT b.Contacto__c, b.Fecha_Ultimo_contacto, b.Dias_con_contacto FROM base b
    WHERE b.Segmento = '1 RECAUDO'
    QUALIFY ROW_NUMBER() OVER (PARTITION BY b.tel_contacto ORDER BY b.Fecha_Ultimo_contacto DESC, b.Contacto__c) = 1
  )
  QUALIFY ROW_NUMBER() OVER (ORDER BY Fecha_Ultimo_contacto DESC, Dias_con_contacto DESC, Contacto__c) <= 1000
),
mk AS (   -- ya en el marcador hoy
  SELECT DISTINCT NULLIF(TRIM(Info1), '') AS cli, RIGHT(REGEXP_REPLACE(IFNULL(Telefono1, ''), r'\D', ''), 10) AS tel
  FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
  WHERE Fecha = CURRENT_DATE('America/Bogota')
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
WHERE b.Contacto__c NOT IN (SELECT Contacto__c FROM top1000)
  AND b.Contacto__c NOT IN (SELECT cli FROM mk WHERE cli IS NOT NULL)
  AND b.tel_contacto NOT IN (SELECT tel FROM mk WHERE tel IS NOT NULL)
QUALIFY ROW_NUMBER() OVER (PARTITION BY b.tel_contacto ORDER BY b.Segmento, b.Fecha_Ultimo_contacto DESC, b.Contacto__c) = 1
ORDER BY b.Segmento, b.Fecha_Ultimo_contacto DESC, b.Dias_con_contacto DESC, b.Contacto__c
LIMIT 950
