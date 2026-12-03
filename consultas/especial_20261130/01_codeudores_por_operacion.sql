-- Codeudores con celular de los clientes del intradia, por operacion (grupos del tablero del marcador: DIGITAL, RBK, MONTOS_ALTOS,
--   SATELITES, MANTENIMIENTO, OTRO; el operador Operado_Por__c va en su columna). Una fila por cliente x codeudor (documento).
-- Fuente: MySql.qnt_Codeudor (cada codeudor viene cargado ~18 veces: se junta por cliente + documento con sus celulares).
-- Celular: 3xxxxxxxxx (quita el 57), sin tutela (Tablas_Reporteria.Telefonos_Tutela) ni lista negra (Telefonos_Familia_2).
--   Telefono_Codeudor = el primero en orden celular1 > celular2 > celular3; los otros van en Celular_2 / Celular_3.
-- Fuera: clientes PAZ_SALVO, Altura_mora -99, con acuerdo desde el 1.o del mes (Temporal.Omnic_Acuerdos_Ultima),
--   con pago del mes (regla del comite: RegistroPagoProducto + MySql, o Pago_mes_actual = SI) y codeudor con el mismo documento del cliente.
--   Cambiar '2026-11-01' al primer dia del mes que se corra.
-- Telefono_Es_De_Otro_Cliente = el numero esta en la familia de telefonos de otro cliente.
-- Lista para CSV: enteros, textos sin tildes ni comas, fechas AAAA-MM-DD, telefonos y documentos como texto.
-- Un archivo por operacion: filtrar por Operacion (Consecutivo ya reinicia en cada operacion).
CREATE TEMP FUNCTION limpio(x STRING) AS (
  TRIM(REGEXP_REPLACE(REGEXP_REPLACE(REGEXP_REPLACE(NORMALIZE(UPPER(IFNULL(x, '')), NFD), r'\p{M}', ''), r'[,;"\']', ' '), r'\s+', ' ')));
CREATE TEMP FUNCTION cel(x STRING) AS (
  CASE WHEN REGEXP_CONTAINS(REGEXP_REPLACE(IFNULL(x, ''), r'\D', ''), r'^573\d{9}$') THEN SUBSTR(REGEXP_REPLACE(x, r'\D', ''), 3)
       WHEN REGEXP_CONTAINS(REGEXP_REPLACE(IFNULL(x, ''), r'\D', ''), r'^3\d{9}$') THEN REGEXP_REPLACE(x, r'\D', '') END);
WITH it AS (
  SELECT Contacto__c AS cid, Operado_Por__c AS operador,
    CASE
      WHEN Operado_Por__c IN ('DIGITAL_2', 'DIGITAL_MONTOS_BAJOS', 'DIGITAL_1', 'DIGITAL_ESPECIAL') THEN 'DIGITAL'
      WHEN Operado_Por__c IN ('QNT_RBK_2', 'QNT_RBK_1.2', 'QNT_RBK_1.1') THEN 'RBK'
      WHEN Operado_Por__c IN ('QNT_RECAUDO', 'QNT_PERSONA_JURIDICA', 'QNT_JUD') THEN 'MONTOS_ALTOS'
      WHEN UPPER(TRIM(IFNULL(Operado_Por__c, ''))) IN ('ALVIA_TECH', 'AVALOGIC', 'CYC', 'ESTA_BIEN_GROUP', 'GENNIALS_BPO', 'GENNIALS_BPO_2',
        'HELLO BPO', 'HELLO_BPO', 'MAPNOVA', 'QNT_COBRO', 'QNT_COBRO_2', 'SATELITE_1', 'VICBRA') THEN 'SATELITES'
      WHEN STRPOS(UPPER(IFNULL(Operado_Por__c, '')), 'MANT') > 0 THEN 'MANTENIMIENTO'
      ELSE 'OTRO' END AS operacion,
    NombreCompleto, ESTADO, localizado_historico,
    CAST(ROUND(IFNULL(Saldo_Capital_cliente, 0)) AS INT64) AS saldo
  FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  WHERE Operado_Por__c != 'PAZ_SALVO' AND IFNULL(CAST(Altura_mora AS STRING), '') != '-99'
    AND IFNULL(Pago_mes_actual, '') != 'SI'
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1),
rec AS (SELECT Contacto__c, CAST(ROUND(SUM(Valor_Pago_Producto)) AS INT64) AS recaudo
        FROM (SELECT Contacto__c, Oportunidad_Producto__c, Fecha_Pago__c, Canal__c, Valor_Pago_Producto
  FROM `capable-arbor-209819.Tablas_Reporteria.RegistroPagoProducto` WHERE Fecha_Pago__c >= '2026-11-01'
  UNION ALL
  SELECT * FROM (
    SELECT r.ID_ContactoSalesforce Contacto__c, ap.ID_oportunidadProductoSalesforce Oportunidad_Producto__c,
           SUBSTR(CAST(r.reg_fechaRecaudo AS STRING), 1, 10) Fecha_Pago__c, r.reg_canal Canal__c,
           ap.acp_participacionProductoOportunidad / 100 * (IFNULL(r.reg_valorAplicado, r.reg_valorPago)
             - IF(r.reg_valorGacs IS NOT NULL, r.reg_valorGacs + IFNULL(r.reg_valorGacsIva, 0), 0)) Valor_Pago_Producto
    FROM (SELECT * FROM `capable-arbor-209819.MySql.qnt_RegistroPago` WHERE SUBSTR(CAST(reg_fechaRecaudo AS STRING), 1, 10) >= '2026-11-01'
          QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_RegistroPago ORDER BY reg_fechaActualiza DESC) = 1) r
    JOIN (SELECT * FROM `capable-arbor-209819.MySql.qnt_AcuerdoProductos`
          QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_AcuerdoProductos ORDER BY acp_FechaActualiza DESC) = 1) ap
      ON ap.ID_AcuerdoPagoSalesforce = r.ID_AcuerdoPagoSalesforce
    WHERE r.reg_fechaRegistro > (SELECT DATETIME(SAFE.PARSE_TIMESTAMP('%Y-%m-%d %H:%M:%E*S%z', MAX(LastModifiedDate)), 'America/Bogota')
                 FROM `capable-arbor-209819.Tablas_Reporteria.RegistroPagoProducto`)
      AND LOWER(IFNULL(r.reg_nombreDeRegistroDePago, '')) NOT LIKE '%programa de rebancarizacion%'
      AND UPPER(IFNULL(r.reg_nombreDeRegistroDePago, '')) NOT LIKE '%AMR%'
      AND LOWER(IFNULL(r.reg_identificadorUnico, '')) NOT LIKE '%programa de rebancarizacion%'
      AND r.ID_AcuerdoPagoSalesforce NOT IN (SELECT ID_AcuerdoSalesforce FROM `capable-arbor-209819.MySql.qnt_AcuerdoPago` WHERE LOWER(acu_Estado) = 'anulado')
      AND r.ID_RegistroPagoSalesforce NOT IN (SELECT Id FROM `capable-arbor-209819.Tablas_Mensuales.Borrados_Registro_Pago__c`)
    UNION ALL
    SELECT a.ID_ContactoSalesforce, b.Oportunidad_Producto__c, SUBSTR(CAST(a.pag_fechaPago AS STRING), 1, 10), a.pag_canalPago,
           CAST(a.pag_valorPagado AS FLOAT64)
    FROM (SELECT * FROM `capable-arbor-209819.MySql.qnt_PagosSinAcuerdo` WHERE SUBSTR(CAST(pag_fechaPago AS STRING), 1, 10) >= '2026-11-01'
          QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_PagosSinAcuerdo ORDER BY pag_fechaActualiza DESC) = 1) a
    JOIN (SELECT DISTINCT Id, Oportunidad_Producto__c FROM `capable-arbor-209819.Tablas_Reporteria.maestra_producto`) b ON b.Id = a.ID_ProductoContactoSalesforce
    WHERE a.pag_fechaRegistro > (SELECT DATETIME(SAFE.PARSE_TIMESTAMP('%Y-%m-%d %H:%M:%E*S%z', MAX(LastModifiedDate)), 'America/Bogota')
                 FROM `capable-arbor-209819.Tablas_Reporteria.RegistroPagoProducto`)
      AND a.pag_nombreDePagosSinAcuerdo NOT LIKE '%GACS%' AND a.pag_nombreDePagosSinAcuerdo NOT LIKE '%IVA%'
      AND UPPER(IFNULL(a.pag_Estado, '')) NOT LIKE '%ANULADO%'
      AND a.ID_PagosSinAcuSalesforce NOT IN (SELECT Id FROM `capable-arbor-209819.Tablas_Mensuales.Borrados_Registro_Pago__c`))) GROUP BY 1),
acu AS (SELECT DISTINCT Contacto__c FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
        WHERE Fecha_Acuerdo_de_Pago >= '2026-11-01' AND NOT IFNULL(IsDeleted, FALSE)),
dc AS (SELECT Contacto__c AS cid, ANY_VALUE(REGEXP_REPLACE(CAST(ID_Cliente__c AS STRING), r'\D', '')) AS doc_cliente
       FROM `capable-arbor-209819.Tablas_Reporteria.maestra_clientes` GROUP BY 1),
cod AS (
  SELECT c.ID_ContactoSalesforce AS cid, REGEXP_REPLACE(IFNULL(c.cod_documento, ''), r'\D', '') AS doc, c.*
  FROM `capable-arbor-209819.MySql.qnt_Codeudor` c
  WHERE c.ID_ContactoSalesforce IN (SELECT cid FROM it)),
fam AS (
  SELECT RIGHT(REGEXP_REPLACE(IFNULL(Telefono_Depurado, ''), r'\D', ''), 10) AS t, Contacto__c, IFNULL(FECHA_LISTANEGRA, '') != '' AS ln
  FROM `capable-arbor-209819.Motor_Localizacion.Telefonos_Familia_2`),
bloq AS (
  SELECT RIGHT(REGEXP_REPLACE(Telefono, r'\D', ''), 10) AS t FROM `capable-arbor-209819.Tablas_Reporteria.Telefonos_Tutela` WHERE IFNULL(Telefono, '') != ''
  UNION DISTINCT SELECT t FROM fam WHERE ln),
tels AS (
  SELECT cid, doc, cel(x.c) AS t, MIN(x.pos) AS pos
  FROM cod, UNNEST([STRUCT(1 AS pos, cod_celular1 AS c), STRUCT(2, cod_celular2), STRUCT(3, cod_celular3)]) x
  WHERE cel(x.c) IS NOT NULL
  GROUP BY 1, 2, 3),
tel_ok AS (
  SELECT cid, doc, ARRAY_AGG(t ORDER BY pos, t LIMIT 3) AS a
  FROM tels WHERE t NOT IN (SELECT t FROM bloq WHERE t IS NOT NULL)
  GROUP BY 1, 2),
datos AS (
  SELECT cid, doc, ARRAY_AGG(STRUCT(cod_nombreDeCodeudor AS nombre, con_tipoDocumento AS tipo, cod_direccion1 AS dir1, cod_direccion2 AS dir2)
                             ORDER BY cod_fechaActualiza DESC LIMIT 1)[OFFSET(0)] AS d,
         MIN(DATE(cod_fechaRegistro)) AS fecha_registro
  FROM cod GROUP BY 1, 2),
x AS (
  SELECT it.operacion, it.operador, t.a[OFFSET(0)] AS tel, d.d.nombre, it.NombreCompleto, it.cid, d.d.tipo, d.doc,
    IF(ARRAY_LENGTH(t.a) > 1, t.a[OFFSET(1)], '') AS cel2, IF(ARRAY_LENGTH(t.a) > 2, t.a[OFFSET(2)], '') AS cel3,
    d.d.dir1, d.d.dir2, d.fecha_registro, it.saldo, it.localizado_historico, it.ESTADO
  FROM datos d
  JOIN tel_ok t USING (cid, doc)
  JOIN it USING (cid)
  LEFT JOIN dc USING (cid)
  WHERE d.doc != IFNULL(dc.doc_cliente, '-')
    AND it.cid NOT IN (SELECT Contacto__c FROM acu WHERE Contacto__c IS NOT NULL)
    AND it.cid NOT IN (SELECT Contacto__c FROM rec WHERE recaudo > 0 AND Contacto__c IS NOT NULL)),
otro AS (SELECT x.cid, x.doc, LOGICAL_OR(f.Contacto__c != x.cid) AS si
         FROM x JOIN fam f ON f.t = x.tel GROUP BY 1, 2)
SELECT
  ROW_NUMBER() OVER (PARTITION BY x.operacion ORDER BY x.saldo DESC, x.cid, x.doc) AS Consecutivo,
  x.tel AS Telefono_Codeudor,
  limpio(x.nombre) AS Nombre_Codeudor,
  limpio(x.NombreCompleto) AS Nombre_Cliente,
  x.cid AS Id_Cliente,
  x.operacion AS Operacion,
  x.operador AS Operador,
  limpio(x.tipo) AS Tipo_Documento_Codeudor,
  x.doc AS Documento_Codeudor,
  x.cel2 AS Celular_2_Codeudor,
  x.cel3 AS Celular_3_Codeudor,
  limpio(x.dir1) AS Direccion_1_Codeudor,
  limpio(x.dir2) AS Direccion_2_Codeudor,
  IFNULL(FORMAT_DATE('%Y-%m-%d', x.fecha_registro), '') AS Fecha_Registro_Codeudor,
  IF(IFNULL(o.si, FALSE), 'SI', 'NO') AS Telefono_Es_De_Otro_Cliente,
  IF(COUNT(DISTINCT x.doc) OVER (PARTITION BY x.tel) > 1, 'SI', 'NO') AS Telefono_Compartido_Entre_Codeudores,
  x.saldo AS Saldo_Capital_Cliente,
  limpio(x.localizado_historico) AS Localizado_Historico,
  limpio(x.ESTADO) AS Estado_Cliente
FROM x LEFT JOIN otro o USING (cid, doc)
ORDER BY Operacion, Consecutivo
