-- Agregado de 02_base_venta.sql por cada dimensión (la base cliente a cliente es muy grande para bajarla).
-- Se arma en corre.py: WITH base AS (<02_base_venta.sql>) + esto.
, d AS (
  SELECT mes, venta, contactado_mes, cuota1, barridos_mes, [
    STRUCT('01 Operador' AS dim, Operador AS v),
    ('02 Estado', IFNULL(Estado, 'NULL')),
    ('03 Meses sin contacto', CASE WHEN meses_sin_contacto IS NULL THEN 'nunca' WHEN meses_sin_contacto <= 1 THEN '0-1'
        WHEN meses_sin_contacto <= 3 THEN '2-3' WHEN meses_sin_contacto <= 6 THEN '4-6' WHEN meses_sin_contacto <= 12 THEN '7-12' ELSE '13+' END),
    ('04 Saldo capital (M)', CASE WHEN saldo < 1e6 THEN 'a <1' WHEN saldo < 3e6 THEN 'b 1-3' WHEN saldo < 5e6 THEN 'c 3-5'
        WHEN saldo < 10e6 THEN 'd 5-10' WHEN saldo < 20e6 THEN 'e 10-20' ELSE 'f 20+' END),
    ('05 Banco', IFNULL(CAST(Banco AS STRING), 'NULL')),
    ('06 Castigo (meses)', CASE WHEN castigo IS NULL THEN 'NULL' WHEN castigo < 24 THEN 'a <24' WHEN castigo < 48 THEN 'b 24-47'
        WHEN castigo < 72 THEN 'c 48-71' WHEN castigo < 96 THEN 'd 72-95' ELSE 'e 96+' END),
    ('07 Edad', CASE WHEN edad IS NULL THEN 'NULL' WHEN edad < 30 THEN 'a <30' WHEN edad < 40 THEN 'b 30-39' WHEN edad < 50 THEN 'c 40-49'
        WHEN edad < 60 THEN 'd 50-59' ELSE 'e 60+' END),
    ('08 Último acuerdo', ult_acuerdo),
    ('09 Acuerdos previos', CASE WHEN IFNULL(acuerdos_previos, 0) = 0 THEN '0' WHEN acuerdos_previos = 1 THEN '1' ELSE '2+' END),
    ('10 % oferta', CASE WHEN pct_oferta IS NULL THEN 'NULL' WHEN pct_oferta < 0.2 THEN 'a <20%' WHEN pct_oferta < 0.3 THEN 'b 20-29%'
        WHEN pct_oferta < 0.4 THEN 'c 30-39%' WHEN pct_oferta < 0.5 THEN 'd 40-49%' ELSE 'e 50%+' END),
    ('11 Segmento comercial', IFNULL(CAST(segmento_comercial AS STRING), 'NULL')),
    ('12 Segmentación analítica', IFNULL(CAST(segmentacion_analitica AS STRING), 'NULL')),
    ('13 Intención de pago', IFNULL(CAST(nivel_intencion_pago AS STRING), 'NULL')),
    ('14 Etapa black', IFNULL(CAST(Etapa_Black AS STRING), 'NULL')),
    ('15 Mejor gestión mes anterior', IFNULL(CAST(mejor_gestion_mes_ant AS STRING), 'NULL')),
    ('16 Canal último contacto', IFNULL(CAST(Canal_Ult_Contacto AS STRING), 'NULL')),
    ('17 Barridos del mes', CASE WHEN IFNULL(barridos_mes, 0) = 0 THEN 'a 0' WHEN barridos_mes <= 2 THEN 'b 1-2' WHEN barridos_mes <= 5 THEN 'c 3-5'
        WHEN barridos_mes <= 10 THEN 'd 6-10' ELSE 'e 11+' END),
    ('18 Pagó mes anterior', IF(IFNULL(rec_m1, 0) > 0, 'sí', 'no')),
    ('19 Tiene correo', IF(tiene_correo, 'sí', 'no')),
    ('20 Prioritario', IFNULL(CAST(Prioritario AS STRING), 'NULL')),
    ('21 Primer contacto hace', CASE WHEN meses_desde_primer_contacto IS NULL THEN 'nunca' WHEN meses_desde_primer_contacto <= 3 THEN '0-3 (nuevo loc)'
        WHEN meses_desde_primer_contacto <= 12 THEN '4-12' ELSE '13+' END),
    ('30 Estado x sin contacto x saldo', CONCAT(IFNULL(Estado, 'NULL'), ' | ', CASE WHEN meses_sin_contacto IS NULL THEN 'nunca' WHEN meses_sin_contacto <= 1 THEN '0-1'
        WHEN meses_sin_contacto <= 3 THEN '2-3' WHEN meses_sin_contacto <= 6 THEN '4-6' WHEN meses_sin_contacto <= 12 THEN '7-12' ELSE '13+' END, ' | ',
        CASE WHEN saldo < 3e6 THEN '<3M' WHEN saldo < 10e6 THEN '3-10M' ELSE '10M+' END)),
    ('31 Operador x Estado x sin contacto', CONCAT(Operador, ' | ', IFNULL(Estado, 'NULL'), ' | ', CASE WHEN meses_sin_contacto IS NULL THEN 'nunca' WHEN meses_sin_contacto <= 1 THEN '0-1'
        WHEN meses_sin_contacto <= 3 THEN '2-3' WHEN meses_sin_contacto <= 6 THEN '4-6' WHEN meses_sin_contacto <= 12 THEN '7-12' ELSE '13+' END))
  ] AS dims FROM base
)
SELECT FORMAT_DATE('%Y-%m', mes) AS mes, x.dim, x.v, COUNT(*) AS clientes, COUNTIF(contactado_mes) AS contactados,
  COUNTIF(venta) AS ventas, SUM(IF(venta, cuota1, 0)) AS cuota1, COUNTIF(IFNULL(barridos_mes, 0) > 0) AS marcados
FROM d, UNNEST(dims) x GROUP BY 1, 2, 3
