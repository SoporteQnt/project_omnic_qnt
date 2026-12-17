-- JURÍDICO · LOCALIZADOS + PERDIDOS RESTANTES con saldo de 1 a 10 millones (jtortiz 16/12/2026)
-- QNT_JUD y QNT_PERSONA_JURIDICA con Saldo_Capital_cliente >= 1.000.000 y < 10.000.000:
--   · todos los LOCALIZADO (contacto efectivo en los últimos 6 meses, pero no este mes);
--   · los PERDIDO que NO están en los 1.500 mejores (consultas/jud_mejores_perdidos_1500.sql; aquí se recalculan con el
--     mismo orden: contacto más reciente, más días con contacto, Contacto__c), así ninguno se repite.
-- Mismos filtros y teléfono que los 1.500: etapas judiciales cerradas fuera (con IFNULL: sin etapa se queda), mora
-- distinta de -99, sin acuerdo desde el 01/12, sin recaudo del mes, último contacto antes del 01/12, con Telefono_1.
-- Telefono_1 = el del último contacto efectivo si se puede marcar; si no, el del intradía (tel2 = alterno).
-- Orden: localizados primero, luego perdidos; dentro de cada uno, contacto más reciente primero.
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
bloq AS (   -- números que no se marcan: tutela, lista negra o desconectado. El «equivocado» DESPUÉS del contacto no
            -- saca el número (regla del teléfono del contacto, 26/11/2026; el intradía hace lo mismo)
  SELECT Contacto__c AS cli, telefono AS tel FROM `capable-arbor-209819.Temporal.Omnic_Telefonos_Estado`
  WHERE estado IN ('lista_negra', 'desconectado')
  UNION DISTINCT
  SELECT g.cli, g.tel FROM g JOIN `capable-arbor-209819.Tablas_Reporteria.Telefonos_Tutela` t
    ON RIGHT(REGEXP_REPLACE(IFNULL(t.Telefono, ''), r'\D', ''), 10) = g.tel
),
uc AS (     -- teléfono del último contacto efectivo que se puede marcar
  SELECT g.cli, g.tel FROM g LEFT JOIN bloq ON bloq.cli = g.cli AND bloq.tel = g.tel
  WHERE bloq.tel IS NULL AND REGEXP_CONTAINS(g.tel, r'^(3\d{9}|60\d{8})$')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY g.cli ORDER BY IF(STARTS_WITH(g.canal, 'WHATSAPP'), 1, 0), g.f DESC) = 1
),
base AS (
  SELECT a.Contacto__c,
         COALESCE(uc.tel, a.Telefono_1) AS Telefono_1,
         IF(uc.tel IS NOT NULL AND uc.tel != RIGHT(REGEXP_REPLACE(a.Telefono_1, r'\D', ''), 10), a.Telefono_1, NULL) AS tel2,
         IF(uc.tel IS NOT NULL, 'último contacto', 'intradía') AS Origen_telefono,
         a.Operado_Por__c,
         a.localizado_historico AS Estado,
         a.Fecha_Ultimo_contacto,
         DATE(a.Fecha_Ultimo_contacto) AS Ultimo_contacto,
         IFNULL(d.dias_contacto, 0) AS Dias_con_contacto,
         a.Saldo_Capital_cliente,
         a.Etapa_Judicial__c,
         a.SubEtapa_Judicial__c,
         -- puesto dentro de su estado: entre los PERDIDO es el mismo orden de los 1.500 mejores
         ROW_NUMBER() OVER (PARTITION BY a.localizado_historico
                            ORDER BY a.Fecha_Ultimo_contacto DESC, IFNULL(d.dias_contacto, 0) DESC, a.Contacto__c) AS puesto
  FROM a
  LEFT JOIN dias d USING (Contacto__c)
  LEFT JOIN uc ON uc.cli = a.Contacto__c
  WHERE a.Operado_Por__c IN ("QNT_JUD", "QNT_PERSONA_JURIDICA")
    AND IFNULL(a.Etapa_Judicial__c, "") NOT IN ("CONCURSAL", "DEMANDA RECHAZADA", "INEFICAZ", "LIQUIDACION PATRIMONIAL",
        "TERMINADA", "VENTA A TERCERO CESION", "VENTA A TERCEROS CESION", "VENTA DEUDU", "TERMINADO")
    AND IFNULL(a.SubEtapa_Judicial__c, "") NOT IN ("CONCURSAL", "DESISTIMIENTO TACITO", "GARANTIA", "FRACASO",
        "DESISTIMIENTO", "PAGO TOTAL")
    AND a.localizado_historico IN ("LOCALIZADO", "PERDIDO")
    AND (a.Altura_mora != -99 OR a.Altura_mora IS NULL)
    AND (a.Fecha_Acuerdo_de_Pago__c_1 < "2026-12-01" OR a.Fecha_Acuerdo_de_Pago__c_1 IS NULL)
    AND a.Recaudo_Mes_Actual IS NULL
    AND a.Fecha_Ultimo_contacto < "2026-12-01"
    AND a.Telefono_1 IS NOT NULL
)
SELECT Contacto__c, Telefono_1, tel2, Estado, Origen_telefono, Operado_Por__c, Ultimo_contacto, Dias_con_contacto,
       Saldo_Capital_cliente, Etapa_Judicial__c, SubEtapa_Judicial__c
FROM base
WHERE Saldo_Capital_cliente >= 1000000
  AND Saldo_Capital_cliente < 10000000
  AND NOT (Estado = "PERDIDO" AND puesto <= 1500)      -- los perdidos que ya van en los 1.500 mejores, fuera
ORDER BY IF(Estado = "LOCALIZADO", 0, 1), Fecha_Ultimo_contacto DESC, Dias_con_contacto DESC, Contacto__c
