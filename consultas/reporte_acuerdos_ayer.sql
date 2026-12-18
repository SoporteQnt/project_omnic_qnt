/* Reporte de acuerdos de ayer (reporte_acuerdos.py, bcrodriguez 10/12/2026)
   La consulta del área tal cual, con dos cambios que no alteran el resultado:
   - El mes sale de @dia (el día del reporte, ayer) y no de CURRENT_DATE: el día 1 a las 7:00
     ayer es del mes anterior y con CURRENT_DATE la tabla dinámica saldría vacía.
   - Filtra también por la partición Fecha_Acuerdo_de_Pago (DATE, el mismo día que
     Fecha_Acuerdo_de_Pago__c en todas las filas, docs/performance.md): lee solo el mes.
   El cambio de Vr_Cuota_Inicial = 0 → Vr_Total_Acuerdo__c se hace en Python (reporte_acuerdos.py). */
WITH
Acuerdo AS (
  SELECT * EXCEPT(RW)
  FROM (
    SELECT
      Id,
      Contacto__c,
      Canal_Acuerdo__c,
      CAST(SUBSTR(CAST(CreatedDate AS STRING), 12, 2) AS INT64) - 5 AS Hora,
      Vr_Cuota_1__c,
      Vr_Cuota_Mensual__c,
      Vr_Total_Acuerdo__c,
      Estado__c,
      Plan_Especial__c,
      Fecha_Acuerdo_de_Pago__c,
      Fecha_Cuota_1__c,
      Plazo_aceptado__c,
      User_RBK__c,
      ROW_NUMBER() OVER(
        PARTITION BY Id, Contacto__c
        ORDER BY LastModifiedDate DESC
      ) AS RW
    FROM SalesForce.Acuerdo_Pago__c
    WHERE Fecha_Acuerdo_de_Pago BETWEEN DATE_TRUNC(@dia, MONTH) AND LAST_DAY(@dia, MONTH)
      AND LEFT(CAST(Fecha_Acuerdo_de_Pago__c AS STRING), 7) = SUBSTR(CAST(@dia AS STRING), 1, 7)
      AND (
        LOWER(Plan_Especial__c) NOT IN (
          'tarjeta de credito',
          'membresia suscripcion'
        )
        OR Plan_Especial__c IS NULL
      )
      AND LOWER(Estado__c) IN (
        'vigente',
        'pendiente aprobacion',
        'generado',
        'pagado pte pys'
      )
  )
  WHERE RW = 1
),

Entidad AS (
  SELECT * EXCEPT(rw)
  FROM (
    SELECT DISTINCT
      Contacto__c,
      Entidad__c,
      ROW_NUMBER() OVER(
        PARTITION BY Contacto__c
        ORDER BY Valor_Capital__c DESC
      ) AS rw
    FROM Tablas_Reporteria.reporteMes
    WHERE Estado_Base__c = 'Habilitado'
      AND entidades_habilitadas = 'Habilitado'
  )
  WHERE rw = 1
),

Capital AS (
  SELECT
    Contacto__c,
    Operado_Por__c,
    SUM(Valor_Capital__c) AS Capital,
    SUM(Valor_Pago_Producto) AS Recaudo,
    MAX(Fecha_Pago__c) AS Fecha_Pago__c
  FROM Tablas_Reporteria.reporteMes
  WHERE Estado_Base__c = 'Habilitado'
    AND entidades_habilitadas = 'Habilitado'
  GROUP BY
    Contacto__c,
    Operado_Por__c
),

Agentes AS (
  SELECT * EXCEPT(rw)
  FROM (
    SELECT
      Id,
      Name,
      Satelite__c,
      ROW_NUMBER() OVER(
        PARTITION BY Id
        ORDER BY LastModifiedDate DESC
      ) AS rw
    FROM SalesForce.User_RBK__c
  )
  WHERE rw = 1
),

intradia AS (
  SELECT
    Contacto__c,
    NombreCompleto,
    LEFT(CAST(Fecha_ultima_gestion AS STRING), 10) AS Fecha_ultima_gestion,
    LEFT(CAST(Fecha_Ultimo_contacto AS STRING), 10) AS Fecha_Ultimo_contacto,
    Recaudo_Mes_Actual,
    Telefono_1,
    Judicializado__c
  FROM Campanas.Campanas_intradia
),

POLI AS (
  SELECT * EXCEPT(rn)
  FROM (
    SELECT
      id_acuerdo_pago,
      Contacto__c,
      nivel_poligrafo,
      Fecha_Acuerdo_de_Pago__c,
      ROW_NUMBER() OVER(
        PARTITION BY id_acuerdo_pago
        ORDER BY Fecha_Acuerdo_de_Pago__c DESC
      ) AS rn
    FROM modelos_desarrollo.POLIGRAFO
  )
  WHERE rn = 1
),

GEST_POST AS (
  SELECT
    a.Id AS id_acuerdo_pago,
    COUNT(1) AS gestiones_post_acuerdo,
    MAX(g.Fecha) AS ultima_gestion_post_acuerdo
  FROM Acuerdo a
  LEFT JOIN Operacion_Analitica.Gestiones_Historico g
    ON g.Contacto__c = a.Contacto__c
   AND g.Fecha_Dia >= DATE(a.Fecha_Acuerdo_de_Pago__c)
   AND g.Fecha_Dia >= DATE_SUB(
         CURRENT_DATE("America/Bogota"),
         INTERVAL 2 MONTH
       )
  GROUP BY a.Id
),

CONTACT_POST AS (
  SELECT
    a.Id AS id_acuerdo_pago,
    COUNT(1) AS contactos_post_acuerdo
  FROM Acuerdo a
  LEFT JOIN Operacion_Analitica.GestionesTitular gt
    ON gt.Contacto__c = a.Contacto__c
   AND gt.Fecha_dia >= DATE(a.Fecha_Acuerdo_de_Pago__c)
   AND gt.Fecha_dia >= DATE_SUB(
         CURRENT_DATE("America/Bogota"),
         INTERVAL 2 MONTH
       )
  GROUP BY a.Id
),

Preferente AS (
  SELECT * EXCEPT(rn)
  FROM (
    SELECT
      ID_salesforce,
      con_celularPreferente,
      con_correoPreferente,
      ROW_NUMBER() OVER(
        PARTITION BY ID_salesforce
        ORDER BY con_fechaActualiza DESC
      ) AS rn
    FROM `capable-arbor-209819.MySql.qnt_Contacto`
    WHERE (con_celularPreferente IS NOT NULL AND con_celularPreferente <> '')
       OR (con_correoPreferente IS NOT NULL AND con_correoPreferente <> '')
  )
  WHERE rn = 1
),

Tabla_final AS (
  SELECT
    t1.*,
    t5.* EXCEPT(Contacto__c),
    t2.Entidad__c,
    t3.Operado_Por__c,
    t3.Capital,
    t3.Recaudo,
    t3.Fecha_Pago__c,
    t4.Name,
    t4.Satelite__c,
    p.nivel_poligrafo,
    gp.gestiones_post_acuerdo,
    gp.ultima_gestion_post_acuerdo,
    cp.contactos_post_acuerdo,
    Pr.* EXCEPT(ID_salesforce)
  FROM Acuerdo t1
  LEFT JOIN Entidad t2
    ON t1.Contacto__c = t2.Contacto__c
  LEFT JOIN Capital t3
    ON t1.Contacto__c = t3.Contacto__c
  LEFT JOIN Agentes t4
    ON t1.User_RBK__c = t4.Id
  LEFT JOIN intradia t5
    ON t1.Contacto__c = t5.Contacto__c
  LEFT JOIN POLI p
    ON p.id_acuerdo_pago = t1.Id
  LEFT JOIN GEST_POST gp
    ON gp.id_acuerdo_pago = t1.Id
  LEFT JOIN CONTACT_POST cp
    ON cp.id_acuerdo_pago = t1.Id
  LEFT JOIN Preferente Pr
    ON t1.Contacto__c = Pr.ID_salesforce
)

SELECT *
FROM (
  SELECT
    Id,
    Contacto__c,
    NombreCompleto,
    Fecha_ultima_gestion,
    Fecha_Ultimo_contacto,
    Entidad__c,
    Operado_Por__c,
    Hora,
    Canal_Acuerdo__c,
    Capital,
    Vr_Total_Acuerdo__c,
    Vr_Cuota_1__c AS Vr_Cuota_Inicial,
    Vr_Cuota_Mensual__c,
    Recaudo,
    Estado__c,
    Plan_Especial__c,
    Fecha_Acuerdo_de_Pago__c,
    Fecha_Cuota_1__c,
    Fecha_Pago__c,
    Plazo_aceptado__c,
    Name,
    Satelite__c,
    (
      Recaudo /
      (
        CASE
          WHEN Vr_Cuota_1__c = 0
            THEN (Vr_Cuota_Mensual__c + 1)
          ELSE Vr_Cuota_1__c
        END
      )
    ) * 100 AS Porcentaje_pago,
    CASE
      WHEN Recaudo IS NULL OR Recaudo = 0
        THEN "No Pago"
      WHEN Recaudo <
        (
          CASE
            WHEN Vr_Cuota_1__c = 0
              THEN Vr_Cuota_Mensual__c
            ELSE Vr_Cuota_1__c
          END
        )
        THEN "Pago Parcial"
      WHEN Recaudo >=
        (
          CASE
            WHEN Vr_Cuota_1__c = 0
              THEN Vr_Cuota_Mensual__c
            ELSE Vr_Cuota_1__c
          END
        )
        THEN "Pago Completo"
    END AS Pago,
    DATE_DIFF(
      CAST(Fecha_Cuota_1__c AS DATE),
      CURRENT_DATE("America/Bogota"),
      DAY
    ) AS Dias_pago_cuota,
    Telefono_1,
    Judicializado__c,
    COALESCE(
      nivel_poligrafo,
      "1. Ilusionistas"
    ) AS nivel_poligrafo,
    gestiones_post_acuerdo,
    contactos_post_acuerdo,
    con_celularPreferente celularPreferente,
    con_correoPreferente correoPreferente
  FROM Tabla_final
  WHERE (
    Entidad__c NOT LIKE "%CD%"
    AND Contacto__c NOT IN ('0035A00003R7R4pQAF')
  )
)
