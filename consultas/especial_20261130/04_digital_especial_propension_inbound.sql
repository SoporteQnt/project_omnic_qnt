-- Variables por cliente DIGITAL_ESPECIAL a dos cortes: 2026-10-01 (entrenar, objetivo = llamó en octubre),
-- 2026-11-01 (validar, objetivo = llamó del 1 al 29 de noviembre) y 2026-11-30 (puntuar hoy).
WITH de AS (
  SELECT Contacto__c AS cli, SAFE_CAST(Saldo_Total_cliente AS FLOAT64) AS saldo, IFNULL(localizado_historico, 'NA') AS loc,
         IFNULL(Nivel_p, 'NA') AS nivel, IFNULL(CANAL_LEY, 'NA') AS canal_ley,
         REGEXP_EXTRACT(UPPER(IFNULL(Entidad_principal, '')), r'^[A-Z ]+') AS banco
  FROM `capable-arbor-209819.Campanas.Campanas_intradia` WHERE Operado_Por__c = 'DIGITAL_ESPECIAL'),
cortes AS (SELECT c FROM UNNEST([DATE '2026-10-01', DATE '2026-11-01', DATE '2026-11-30']) c),
inb AS (
  SELECT DISTINCT id_llamada, contacto_c AS cli, SAFE_CAST(fecha_llamada AS DATE) AS f, skill, opcion
  FROM `capable-arbor-209819.QNT_Comercial.inbound_qnt`
  WHERE fecha_llamada >= '2025-06-01' AND contacto_c IN (SELECT cli FROM de)),
sms AS (
  SELECT Contacto__c AS cli, DATE(Done_At) AS f, REGEXP_EXTRACT(UPPER(IFNULL(Id_Mensaje_, '')), r'-([A-Z]+)\d*$') AS destino,
         CAST(IFNULL(Clicks, 0) AS INT64) AS clics
  FROM `capable-arbor-209819.Mensajeria.Mensajeria_SMS`
  WHERE Done_At >= '2026-06-01' AND Status = 'Delivered' AND Contacto__c IN (SELECT cli FROM de)),
tel AS (
  SELECT Contacto__c AS cli, COUNTIF(tipo = 'celular' AND estado NOT IN ('desconectado', 'equivocado', 'lista_negra')) AS n_cel,
         COUNTIF(IFNULL(contacto, 0) > 0) AS n_tel_contacto
  FROM `capable-arbor-209819.Temporal.Omnic_Telefonos_Estado` WHERE Contacto__c IN (SELECT cli FROM de) GROUP BY 1)
SELECT k.c AS corte, de.*, IFNULL(tel.n_cel, 0) n_cel, IFNULL(tel.n_tel_contacto, 0) n_tel_contacto,
  (SELECT COUNT(*) FROM inb WHERE inb.cli = de.cli AND inb.f < k.c AND inb.f >= DATE_SUB(k.c, INTERVAL 30 DAY)) inb_30,
  (SELECT COUNT(*) FROM inb WHERE inb.cli = de.cli AND inb.f < k.c AND inb.f >= DATE_SUB(k.c, INTERVAL 90 DAY)) inb_90,
  (SELECT COUNT(*) FROM inb WHERE inb.cli = de.cli AND inb.f < k.c) inb_hist,
  (SELECT DATE_DIFF(k.c, MAX(f), DAY) FROM inb WHERE inb.cli = de.cli AND inb.f < k.c) dias_ult_inb,
  (SELECT COUNT(*) FROM sms WHERE sms.cli = de.cli AND sms.f < k.c AND sms.f >= DATE_SUB(k.c, INTERVAL 30 DAY)) sms_30,
  (SELECT COUNT(*) FROM sms WHERE sms.cli = de.cli AND sms.f < k.c AND sms.f >= DATE_SUB(k.c, INTERVAL 90 DAY) AND destino IN ('PBX', 'OPBX')) sms_pbx_90,
  (SELECT IFNULL(SUM(clics), 0) FROM sms WHERE sms.cli = de.cli AND sms.f < k.c AND sms.f >= DATE_SUB(k.c, INTERVAL 90 DAY)) clics_90,
  (SELECT COUNT(*) FROM inb WHERE inb.cli = de.cli AND inb.f >= k.c AND inb.f < DATE_ADD(k.c, INTERVAL 1 MONTH)) objetivo
FROM de CROSS JOIN cortes k LEFT JOIN tel USING (cli)
