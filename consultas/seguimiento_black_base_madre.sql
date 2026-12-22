-- Base madre de la hoja black: un registro por cliente del universo (mismo universo y mismos eventos que
-- consultas/seguimiento_black_diario.sql, sumados en el mes) con segmento, operador, saldo, barridos e intensidades.
-- jcdelgadillo 23/11/2026. Mismos marcadores: {INTRADIA} {REPORTE} {FECHA_FOTO} {DESDE} {HASTA} {AAAA} {MM}.
-- Intensidades y barridos = los del intradía de la consulta (mes en curso: el de hoy; mes cerrado: el del cierre).

WITH 



-- -----------------------------------------------------------------------------

-- 1. UNIÓN LIGERA DE FOTOS INTRADÍA MENSUALES

-- -----------------------------------------------------------------------------

intradia_mensual_unida AS (

  SELECT 

    a.Contacto__c, 

    a.Operado_Por__c, 

    a.Estado_Contacto_Inicio_Mes, 

    a.Num_Barridos_mes, 

    a.intensidad_telefono_1, 

    -- QNT_COBRO_2 y CyC no están en t_intradia_cliente_dia_black (su filtro de operadores es viejo): mismo segmento
    -- que arma esa tabla, sacado de m_contactos_black
    COALESCE(b.segmento, IF(a.Estado_Contacto_Inicio_Mes = 'NO_LOCALIZADO', '5. No localizado', m.segmento_clasificacion)) AS segmento,

    a.Saldo_Capital_cliente

  FROM `capable-arbor-209819.{INTRADIA}` as a

  LEFT JOIN `capable-arbor-209819.Operacion_Analitica.t_intradia_cliente_dia_black` as b

    ON a.Contacto__c = b.Contacto__c 

   AND b.fecha_foto = "{FECHA_FOTO}"

  LEFT JOIN (SELECT Contacto__C AS Contacto__c, ANY_VALUE(segmento_clasificacion) AS segmento_clasificacion
             FROM `capable-arbor-209819.Operacion_Analitica.m_contactos_black` GROUP BY 1) as m
    ON a.Contacto__c = m.Contacto__c

  WHERE a.Contacto__c not in ('0036e00003xfjGlAAI', '0036e00003xfjigAAA')
    AND (b.Contacto__c IS NOT NULL OR UPPER(TRIM(a.Operado_Por__c)) IN ('QNT_COBRO_2', 'CYC'))

),



-- -----------------------------------------------------------------------------

-- 2. UNIVERSO FOTO FIJA (1 fila por cliente)

-- -----------------------------------------------------------------------------

intradia_universo AS (

  SELECT

    Contacto__c,

    IF(Operado_Por__c IN ('GENNIALS_BPO', 'GENNIALS_BPO_2'), 'GENNIALS', Operado_Por__c) AS operador_entrega,

    Estado_Contacto_Inicio_Mes,

    Num_Barridos_mes AS num_barridos_mes,

    intensidad_telefono_1,

    Estado_Contacto_Inicio_Mes AS grupo_estado_inicio,

    segmento,

    Saldo_Capital_cliente

  FROM intradia_mensual_unida

  -- Satélites actuales (contacto.OPERADORES_EXTERNOS, 11/2026); antes solo GENNIALS, HELLO_BPO, AVALOGIC y QNT_COBRO
  WHERE UPPER(TRIM(Operado_Por__c)) IN ('QNT_COBRO', 'QNT_COBRO_2', 'CYC', 'AVALOGIC', 'HELLO BPO', 'HELLO_BPO', 'VICBRA',
                                        'GENNIALS_BPO', 'GENNIALS_BPO_2', 'ALVIA_TECH', 'SATELITE_1')

  and  Contacto__c not in ('0036e00003xfjGlAAI','0036e00003xfjigAAA')

  QUALIFY ROW_NUMBER() OVER (

    PARTITION BY Contacto__c ORDER BY 1

  ) = 1

),



-- -----------------------------------------------------------------------------

-- 3. CALENDARIO DEL MES

-- -----------------------------------------------------------------------------

calendario_mes AS (

  SELECT fecha_dia 

  FROM UNNEST(GENERATE_DATE_ARRAY('{DESDE}', '{HASTA}', INTERVAL 1 DAY)) AS fecha_dia

),



-- -----------------------------------------------------------------------------

-- 4. UNIVERSO REPLICADO HACIA ATRÁS (Foto Fija * Todos los días del mes)

-- -----------------------------------------------------------------------------

universo_diario AS (

  SELECT 

    c.fecha_dia,

    u.*

  FROM calendario_mes c

  CROSS JOIN intradia_universo u

),



-- -----------------------------------------------------------------------------

-- 5. CTE SMS (Dataset: Mensajeria)

-- -----------------------------------------------------------------------------

sms_historico AS (

  SELECT

    Contacto__c,

    DATE(Done_At) AS fecha_evento,

    COUNT(1) AS sms_enviados,

    COUNTIF(status = 'Delivered') AS sms_entregados

  -- Omnic_SMS = COCOM + Raptor (portal y API) desde 09/2026; antes Mensajeria_SMS (solo COCOM)
  FROM `capable-arbor-209819.Mensajeria.Omnic_SMS`

  WHERE EXTRACT(YEAR FROM DATE(Done_At)) = {AAAA}

    AND EXTRACT(MONTH FROM DATE(Done_At)) = {MM}

  GROUP BY 1, 2

),



-- -----------------------------------------------------------------------------

-- 6. CTE IVR (Dataset: SalesForce)

-- -----------------------------------------------------------------------------

ivr_historico AS (

  SELECT

    Info1 AS Contacto__c,

    DATE(Fecha) AS fecha_evento,

    COUNTIF(Tipo IN ('ColaOpcion', 'Audio')) AS ivr_enviados

  FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`

  WHERE EXTRACT(YEAR FROM DATE(Fecha)) = {AAAA}

    AND EXTRACT(MONTH FROM DATE(Fecha)) = {MM}

    AND COALESCE(resultado, '') NOT IN ('No Marcado')

  GROUP BY 1, 2

),



-- -----------------------------------------------------------------------------

-- 7. CTE GESTIÓN Y CONTACTO TITULAR (Dataset: SalesForce)

-- -----------------------------------------------------------------------------

gestion_diaria AS (

  SELECT

    g.Contacto__c,

    DATE(SUBSTR(CAST(g.Fecha_Gestion__c AS STRING), 1, 10)) AS fecha_evento,

    COUNTIF(

      LOWER(g.Resultado_Principal__c) IN (

        SELECT LOWER(resultado_principal__c)

        FROM `capable-arbor-209819.Produccion.parametros_contacto_titular`

      ) AND UPPER(g.Canal__c) <> 'CANAL_EXCLUIDO'

    ) AS contactos_titular

  FROM `capable-arbor-209819.SalesForce.Gestion_Oportunidad__c` g

  WHERE EXTRACT(YEAR FROM DATE(SUBSTR(CAST(g.Fecha_Gestion__c AS STRING), 1, 10))) = {AAAA}

    AND EXTRACT(MONTH FROM DATE(SUBSTR(CAST(g.Fecha_Gestion__c AS STRING), 1, 10))) = {MM}

  GROUP BY 1, 2

),



-- -----------------------------------------------------------------------------

-- 8. CTE CIERRES (Dataset: SalesForce)

-- -----------------------------------------------------------------------------

cierres_historico AS (

  SELECT

    Contacto__c,

    fecha_acuerdo AS fecha_evento,

    COUNT(DISTINCT ID) AS cierres,

    CAST(SUM(vr_cuota) AS INT64) AS vr_cierres

  FROM (

    SELECT

      ID,

      Contacto__c,

      DATE(SUBSTR(CAST(Fecha_Acuerdo_de_Pago__c AS STRING), 1, 10)) AS fecha_acuerdo,

      IF(Vr_Cuota_1__c <= 0, Vr_Cuota_Mensual__c, Vr_Cuota_1__c) AS vr_cuota

    FROM `capable-arbor-209819.SalesForce.Acuerdo_Pago__c`

    WHERE EXTRACT(YEAR FROM DATE(SUBSTR(CAST(Fecha_Acuerdo_de_Pago__c AS STRING), 1, 10))) = {AAAA}

      AND EXTRACT(MONTH FROM DATE(SUBSTR(CAST(Fecha_Acuerdo_de_Pago__c AS STRING), 1, 10))) = {MM}

      AND (Plan_Especial__c IS NULL OR LOWER(Plan_Especial__c) <> 'tarjeta de credito')

      ---AND LOWER(Estado__c) IN ('vigente', 'cumplido', 'activo')

      AND LOWER(Estado__c) IN ('vigente','pendiente aprobacion','generado','pagado pte pys')

    QUALIFY ROW_NUMBER() OVER (PARTITION BY ID, fecha_acuerdo ORDER BY LastModifiedDate DESC) = 1

  )

  GROUP BY 1, 2

),



-- -----------------------------------------------------------------------------

-- 9. CTE RECAUDO (Datasets: Tablas_Reporteria & Produccion)

-- -----------------------------------------------------------------------------

recaudo_historico AS (

  SELECT

    A.Contacto__c,

    DATE(A.Fecha_Pago__c) AS fecha_evento,

    SUM(ROUND(IF(A.Contacto__c = '0036e00004EGoiJAAT', 215000 / 2, A.Valor_Pago_Producto), 0)) AS vr_recaudo

  FROM `capable-arbor-209819.Tablas_Reporteria.RegistroPagoProducto` A

  WHERE EXTRACT(YEAR FROM DATE(A.Fecha_Pago__c)) = {AAAA}

    AND EXTRACT(MONTH FROM DATE(A.Fecha_Pago__c)) = {MM}

    AND A.Oportunidad_Producto__c IN (

      SELECT Oportunidad_Producto__c

      FROM `capable-arbor-209819.{REPORTE}`

      WHERE LOWER(entidades_habilitadas) = 'habilitado' OR Contacto__c = '003Pj00000k4V4NIAU'

    )

    AND UPPER(A.Canal__c) NOT IN (

      SELECT UPPER(Canal_Pago)

      FROM `capable-arbor-209819.Produccion.Canal_Pagos_Excluir_Tableros`

    )

  GROUP BY 1, 2

),



-- -----------------------------------------------------------------------------

-- 10. CONSOLIDACIÓN DE ACTIVIDADES POR DÍA Y CLIENTE

-- -----------------------------------------------------------------------------

actividades_consolidadas AS (

  SELECT Contacto__c, fecha_evento, sms_enviados, 0 AS ivr_enviados, 0 AS contactos_titular, 0 AS cierres, 0 AS vr_cierres, 0 AS vr_recaudo FROM sms_historico

  UNION ALL

  SELECT Contacto__c, fecha_evento, 0, ivr_enviados, 0, 0, 0, 0 FROM ivr_historico

  UNION ALL

  SELECT Contacto__c, fecha_evento, 0, 0, contactos_titular, 0, 0, 0 FROM gestion_diaria

  UNION ALL

  SELECT Contacto__c, fecha_evento, 0, 0, 0, cierres, vr_cierres, 0 FROM cierres_historico

  UNION ALL

  SELECT Contacto__c, fecha_evento, 0, 0, 0, 0, 0, vr_recaudo FROM recaudo_historico

),



actividad_diaria AS (

  SELECT

    Contacto__c,

    fecha_evento,

    SUM(sms_enviados)      AS sms_enviados,

    SUM(ivr_enviados)      AS ivr_enviados,

    SUM(contactos_titular) AS contactos_titular,

    SUM(cierres)           AS cierres,

    SUM(vr_cierres)        AS vr_cierres,

    SUM(vr_recaudo)        AS vr_recaudo

  FROM actividades_consolidadas

  GROUP BY 1, 2

)

SELECT
  u.Contacto__c,
  IFNULL(u.segmento, '(sin segmento)')                AS segmento,
  u.operador_entrega,
  i.Operado_Por__c                                    AS operador_crudo,
  u.Estado_Contacto_Inicio_Mes,
  CAST(u.Saldo_Capital_cliente AS INT64)              AS saldo_capital,
  u.num_barridos_mes,
  i.intensidad_Telefono_1,
  i.intensidad_Telefono_2,
  i.intensidad_Telefono_3,
  GREATEST(IFNULL(i.intensidad_Telefono_1, 0), IFNULL(i.intensidad_Telefono_2, 0), IFNULL(i.intensidad_Telefono_3, 0)) AS intensidad_max_telefonos,
  i.Intensidad_Minima_Mes,
  i.Intensidad_Maxima_Mes,
  IFNULL(SUM(a.sms_enviados), 0)                      AS sms_enviados,
  IFNULL(SUM(a.ivr_enviados), 0)                      AS ivr_enviados,
  IFNULL(SUM(a.contactos_titular), 0)                 AS contactos_titular,
  IFNULL(SUM(a.cierres), 0)                           AS cierres,
  CAST(IFNULL(SUM(a.vr_cierres), 0) AS INT64)         AS vr_cierres,
  CAST(IFNULL(SUM(a.vr_recaudo), 0) AS INT64)         AS vr_recaudo,
  COUNT(DISTINCT IF(a.sms_enviados + a.ivr_enviados + a.contactos_titular + a.cierres + a.vr_recaudo > 0, a.fecha_evento, NULL)) AS dias_gestionado
FROM intradia_universo u
LEFT JOIN actividad_diaria a
  ON a.Contacto__c = u.Contacto__c AND a.fecha_evento BETWEEN '{DESDE}' AND '{HASTA}'
LEFT JOIN (SELECT * FROM `capable-arbor-209819.{INTRADIA}` QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY 1) = 1) i
  ON i.Contacto__c = u.Contacto__c
GROUP BY 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13
ORDER BY segmento, saldo_capital DESC
