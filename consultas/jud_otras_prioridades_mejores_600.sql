-- JURÍDICO · los 600 mejores con «Otras prioridades» (jtortiz 18/12/2026)
-- Quiénes: QNT_JUD y QNT_PERSONA_JURIDICA, LOCALIZADO, con gestión «Otras Prioridades - Negociación» u «Otras prioridades»
-- en 2026 (hasta el 30/11), sin etapas judiciales cerradas (con IFNULL: sin etapa se queda), sin fallecidos, mora
-- distinta de -99.
-- Nada del mes actual (desde el 01/12): ni acuerdo, ni contacto (intradía ni gestiones), ni pago.
-- Mejor = segmento (1 RECAUDO: ya pagó alguna vez; 2 ACUERDO: tuvo acuerdo; 3 CONTACTO), luego más días con contacto
-- del titular y la «otras prioridades» más reciente.
-- Teléfono (Telefono_1): el del último contacto del titular que se puede marcar (sin tutela, lista negra ni
-- desconectado; llamada antes que WhatsApp); si no hay, el Telefono_1 del intradía (columna Origen_telefono).
WITH
asesor AS (
  SELECT Id, Name FROM `capable-arbor-209819.SalesForce.User_RBK__c`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC) = 1
),
op AS (    -- última «otras prioridades» de cada cliente y cuántas tuvo
  SELECT b.Contacto__c, s.Name AS Asesor, b.Observacion__c AS Observacion, b.Fecha_Gestion__c AS Fecha_otras_prioridades,
    COUNT(*) OVER (PARTITION BY b.Contacto__c) AS Veces_otras_prioridades
  FROM `capable-arbor-209819.SalesForce.Gestion_Oportunidad__c` b
  LEFT JOIN asesor s ON s.Id = b.User_RBK__c
  WHERE b.Explicacion__c IN ('Otras Prioridades - Negociación', 'Otras prioridades')
    AND b.Fecha_Gestion__c >= '2026-01-01' AND b.Fecha_Gestion__c < '2026-12-01'
  QUALIFY ROW_NUMBER() OVER (PARTITION BY b.Contacto__c ORDER BY b.Fecha_Gestion__c DESC) = 1
),
a AS (
  SELECT * FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  WHERE Operado_Por__c IN ('QNT_JUD', 'QNT_PERSONA_JURIDICA')
    AND Contacto__c IN (SELECT Contacto__c FROM op)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
g AS (     -- contactos con el titular (sin canales web)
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
uc AS (    -- teléfono del último contacto que se puede marcar
  SELECT g.cli, g.tel FROM g LEFT JOIN bloq ON bloq.cli = g.cli AND bloq.tel = g.tel
  WHERE bloq.tel IS NULL AND REGEXP_CONTAINS(g.tel, r'^(3\d{9}|60\d{8})$')
    AND g.tel NOT IN ('3128945992')   -- numeros_excluidos.py
  QUALIFY ROW_NUMBER() OVER (PARTITION BY g.cli ORDER BY IF(STARTS_WITH(g.canal, 'WHATSAPP'), 1, 0), g.f DESC) = 1
),
base AS (
  SELECT a.*, op.Asesor, op.Observacion, op.Fecha_otras_prioridades, op.Veces_otras_prioridades,
    CASE
      WHEN IFNULL(a.Saldo_Pagado_cliente, 0) > 0 OR a.Fecha_Ultimo_Pago IS NOT NULL
        OR IFNULL(a.Recaudo_Mes_Pasado_1, 0) + IFNULL(a.Recaudo_Mes_Pasado_2, 0) + IFNULL(a.Recaudo_Mes_Pasado_3, 0) > 0
        THEN '1 RECAUDO'
      WHEN IFNULL(a.numero_acuerdos, 0) > 0 OR a.Id_Acuerdo_Pago_1 IS NOT NULL THEN '2 ACUERDO'
      ELSE '3 CONTACTO'
    END AS Segmento,
    IFNULL(d.dias_contacto, 0) AS Dias_con_contacto,
    uc.tel AS tel_contacto
  FROM a
  JOIN op ON op.Contacto__c = a.Contacto__c
  LEFT JOIN dias d ON d.cli = a.Contacto__c
  LEFT JOIN uc ON uc.cli = a.Contacto__c
  WHERE a.localizado_historico = 'LOCALIZADO'
    AND (a.Altura_mora != -99 OR a.Altura_mora IS NULL)
    AND IFNULL(a.Etapa_Judicial__c, '') NOT IN ('CONCURSAL', 'DEMANDA RECHAZADA', 'INEFICAZ', 'LIQUIDACION PATRIMONIAL',
        'TERMINADA', 'VENTA A TERCERO CESION', 'VENTA A TERCEROS CESION', 'VENTA DEUDU', 'TERMINADO')
    AND IFNULL(a.SubEtapa_Judicial__c, '') NOT IN ('CONCURSAL', 'DESISTIMIENTO TACITO', 'GARANTIA', 'FRACASO',
        'DESISTIMIENTO', 'PAGO TOTAL')
    AND IFNULL(TRIM(a.Contacto__c), '') NOT IN (
        SELECT TRIM(Contacto__c) FROM `capable-arbor-209819.Temporal.Omnic_Clientes_Fallecidos` WHERE Contacto__c IS NOT NULL)
    -- sin acuerdo este mes
    AND (a.Fecha_Acuerdo_de_Pago__c_1 < '2026-12-01' OR a.Fecha_Acuerdo_de_Pago__c_1 IS NULL)
    -- sin contacto este mes (ni en el intradía ni en las gestiones)
    AND (DATE(a.Fecha_Ultimo_contacto, 'America/Bogota') < '2026-12-01' OR a.Fecha_Ultimo_contacto IS NULL)
    AND a.Contacto__c NOT IN (SELECT cli FROM g WHERE DATE(f) >= '2026-12-01')
    -- sin pago este mes
    AND IFNULL(a.Recaudo_Mes_Actual, 0) = 0
    AND IFNULL(a.Pago_mes_actual, 'NO') != 'SI'
    AND (a.Fecha_Ultimo_Pago < '2026-12-01' OR a.Fecha_Ultimo_Pago IS NULL)
)
SELECT b.Contacto__c,
       COALESCE(b.tel_contacto, b.Telefono_1) AS Telefono_1,
       IF(b.tel_contacto IS NOT NULL, 'último contacto', 'intradía') AS Origen_telefono,
       b.NombreCompleto,
       b.Operado_Por__c,
       b.Segmento,
       b.Dias_con_contacto,
       DATE(b.Fecha_otras_prioridades) AS Fecha_otras_prioridades,
       b.Veces_otras_prioridades,
       b.Asesor,
       b.Observacion,
       b.localizado_historico AS Estado,
       DATE(b.Fecha_Ultimo_contacto, 'America/Bogota') AS Ultimo_contacto,
       b.Fecha_ultima_gestion,
       b.numero_acuerdos,
       b.Fecha_Acuerdo_de_Pago__c_1 AS Fecha_ultimo_acuerdo,
       b.Fecha_Ultimo_Pago,
       b.Saldo_Capital_cliente
FROM base b
WHERE COALESCE(b.tel_contacto, b.Telefono_1) IS NOT NULL
ORDER BY b.Segmento, b.Dias_con_contacto DESC, b.Fecha_otras_prioridades DESC, b.Contacto__c
LIMIT 600
