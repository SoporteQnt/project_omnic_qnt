/* ═══════════════════════════════════════════════════════════════════════════════════════════════
   MANTENIMIENTO · Localizados sin contacto este mes (predictivo)
   La misma consulta de la tarea del Terminator «MANTENIMIENTO · Mañana · Contacto LOCALIZADO» que pidió
   Juan Camilo el 14/12/2026 (Excel Ciclo_MANTO_ANALITICA_AM_SINC.xlsx → campaña CONTACT MANTO ANALITICA
   AM, #182607: 199 llamadas a asesor, 17 contactos el lunes). Generada desde terminator.sql_clientes.

   1. «base_terminator» = el Terminator tal cual: cada cliente del intradía en UNA campaña.
      Contacto / localizado = localizado_historico LOCALIZADO y sin contacto efectivo este mes
      (Cliente contactado, sin página web, Facebook ni Instagram).
      Fuera: pagaron este mes, acuerdo este mes, acuerdo AL DÍA (su próxima cuota sin cubrir vence en
      más de 7 días; los que tienen la cuota de esta semana van a Recaudo y los atrasados a Caídos),
      PAGADO PTE PYS, PAZ_SALVO, mora -99, fallecidos y operadores prohibidos.
   2. Filtros de Mantenimiento que la app aplica al cargar (filtro de cartera y skill 9028):
      solo MANTENIMIENTO-ESP-QNT y MANTENIMIENTO-QNT-MORAS-ALTAS, sin asesor de confirmación y sin etapa
      judicial cerrada (con IFNULL: sin etapa el cliente se queda).
   3. Sin los contactados hoy. Orden: respondieron este mes a un audio o SMS → voluntad de pago →
      contacto más reciente (el mes pasado primero).
   4. Teléfono: el mejor según su historia (h1: donde ya contestó el titular, luego tercero, contestó,
      buzón, sin probar, no contesta); si no hay, el del último contacto efectivo y luego Teléfono 1–5.
      Dos alternos. Nunca desconectados, equivocados, lista negra ni de otro cliente.
   Cuántos: LIMIT 1500. Lee ~12 GB (igual que el Terminator).
   No quita a los que ya están cargados hoy en otra campaña: eso lo hace la app al cargar
   (el lunes quitó 807 de 1.500 que ya estaban en «SIN CONTACTO RESIENTE»).
   ═══════════════════════════════════════════════════════════════════════════════════════════════ */
DECLARE p_hoy DATE DEFAULT CURRENT_DATE('America/Bogota');
DECLARE p_ini DATE DEFAULT DATE_TRUNC(p_hoy, MONTH);
DECLARE p_tipos_ivr ARRAY<STRING> DEFAULT ['Audio', 'Cola', 'ColaOpcion'];
DECLARE p_positivos_ivr ARRAY<STRING> DEFAULT ['Efectiva Audio 1', 'Cola Opcion (Marco 1)', 'Envia WhatsApp', 'Predictivo - Contesto Agente', 'Ingreso Cola'];
DECLARE p_desde DATE DEFAULT DATE_TRUNC(p_hoy, MONTH);
DECLARE p_hasta DATE DEFAULT p_hoy;
DECLARE p_mes_ini DATE DEFAULT DATE_TRUNC(p_hoy, MONTH);
DECLARE p_mes_fin DATE DEFAULT DATE_ADD(DATE_TRUNC(p_hoy, MONTH), INTERVAL 1 MONTH);
DECLARE p_sin_filtro_op BOOL DEFAULT TRUE;
DECLARE p_op_grupos ARRAY<STRING> DEFAULT [];
DECLARE p_op_operadores ARRAY<STRING> DEFAULT [];
DECLARE p_op_sin BOOL DEFAULT FALSE;
DECLARE p_campana STRING DEFAULT '';
DECLARE p_envio DATE DEFAULT p_hoy;
DECLARE p_desde_acu DATE DEFAULT DATE '2015-01-01';

WITH base_terminator AS (
  WITH i AS (
    SELECT * FROM `capable-arbor-209819.Campanas.Campanas_intradia`
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
  ),
  au AS (
    SELECT Id, Contacto__c, UPPER(IFNULL(Estado__c, '')) AS est, Fecha_Acuerdo_de_Pago AS fa, CreatedDate
    FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
    WHERE NOT IFNULL(IsDeleted, FALSE) AND UPPER(IFNULL(Estado__c, '')) != 'CANCELACION TDC'
  ),
  acu_mes AS (SELECT DISTINCT Contacto__c FROM au WHERE NOT STARTS_WITH(est, 'ANULADO') AND fa >= p_ini),
  ult AS (SELECT * FROM au WHERE NOT STARTS_WITH(est, 'ANULADO PROPUESTA')
          QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY fa DESC, CreatedDate DESC) = 1),
  det AS (
    SELECT Id, SAFE_CAST(SUBSTR(Fecha_Cuota_1__c, 1, 10) AS DATE) AS f_c1,
      SAFE_CAST(SUBSTR(Fecha_Acuerdo_de_Pago__c, 1, 10) AS DATE) AS f_firma,
      SAFE_CAST(SAFE_CAST(Dia_Pago_Cuota_Mensual__c AS FLOAT64) AS INT64) AS dia,
      IFNULL(SAFE_CAST(Vr_Cuota_1__c AS FLOAT64), 0) AS v_c1,
      IFNULL(SAFE_CAST(Vr_Cuota_Mensual__c AS FLOAT64), 0) AS v_mes,
      IFNULL(SAFE_CAST(Vr_Total_Acuerdo__c AS FLOAT64), 0) AS v_total
    FROM `capable-arbor-209819.SalesForce.Acuerdo_Pago__c`
    WHERE Fecha_Acuerdo_de_Pago >= p_desde_acu
      AND Id IN (SELECT Id FROM ult WHERE est IN ('VIGENTE', 'PENDIENTE APROBACION', 'GENERADO', 'ANULADO_VENCIMIENTO'))
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY SystemModstamp DESC, LastModifiedDate DESC) = 1
  ),
  pagos AS (
    SELECT Contacto__c, SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) AS f, SAFE_CAST(Valor_Pago__c AS FLOAT64) AS v FROM (
      SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
      QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
    WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND Valor_Pago__c > 0
  ),
  pag AS (SELECT Contacto__c, MAX(f) AS ult_pago, LOGICAL_OR(f >= p_ini) AS pago_mes FROM pagos GROUP BY 1),
  -- Caídos con la lógica oficial (jcdelgadillo 30/11/2026, consultas/catalogo/caidos.sql): por VALOR y sin días de gracia.
  -- Lo pagado desde 7 días antes de la firma contra lo acordado acumulado hasta cada cuota del calendario (cuota inicial
  -- en Fecha_Cuota_1__c; mensuales el Dia_Pago_Cuota_Mensual__c desde el mes siguiente). f_caida = primera cuota de antes
  -- de hoy que lo pagado no cubre; f_prox = primera cuota sin cubrir de hoy en adelante.
  pa AS (
    SELECT det.Id, SUM(p.v) AS pagado FROM det JOIN ult ON ult.Id = det.Id JOIN pagos p ON p.Contacto__c = ult.Contacto__c
    WHERE p.f >= DATE_SUB(det.f_firma, INTERVAL 7 DAY) GROUP BY 1
  ),
  cal AS (
    SELECT det.Id, k,
      IF(k = 0, det.f_c1, IF(det.dia IS NULL, DATE_ADD(det.f_c1, INTERVAL k MONTH),
         DATE_ADD(DATE_TRUNC(DATE_ADD(det.f_c1, INTERVAL k MONTH), MONTH),
                  INTERVAL LEAST(det.dia, EXTRACT(DAY FROM LAST_DAY(DATE_ADD(det.f_c1, INTERVAL k MONTH)))) - 1 DAY))) AS f_k,
      IF(k = 0, CASE WHEN det.v_c1 > 0 THEN det.v_c1 WHEN det.v_mes > 0 THEN det.v_mes ELSE det.v_total END, det.v_mes) AS v_k
    FROM det, UNNEST(GENERATE_ARRAY(0, IF(det.v_mes > 0,
        LEAST(120, CAST(CEIL(GREATEST(det.v_total - IF(det.v_c1 > 0, det.v_c1, det.v_mes), 0) / det.v_mes) AS INT64)), 0))) AS k
    WHERE det.f_c1 IS NOT NULL
  ),
  cum AS (SELECT Id, k, f_k, SUM(v_k) OVER (PARTITION BY Id ORDER BY k) AS esperado FROM cal),
  vz AS (
    SELECT cum.Id,
      MIN(IF(cum.f_k < p_hoy AND IFNULL(pa.pagado, 0) < cum.esperado - 1000, cum.f_k, NULL)) AS f_caida,
      MIN(IF(cum.f_k < p_hoy AND IFNULL(pa.pagado, 0) < cum.esperado - 1000, cum.k, NULL)) AS k_caida,
      MIN(IF(cum.f_k >= p_hoy AND IFNULL(pa.pagado, 0) < cum.esperado - 1000, cum.f_k, NULL)) AS f_prox,
      MIN(IF(cum.f_k >= p_hoy AND IFNULL(pa.pagado, 0) < cum.esperado - 1000, cum.k, NULL)) AS k_prox
    FROM cum LEFT JOIN pa USING (Id) GROUP BY 1
  ),
  pos AS (
    SELECT DISTINCT TRIM(Info1) AS cli FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
    WHERE Fecha >= p_ini AND Tipo IN UNNEST(p_tipos_ivr) AND resultado IN UNNEST(p_positivos_ivr) AND IFNULL(TRIM(Info1), '') != ''
    UNION DISTINCT
    SELECT DISTINCT Contacto__c FROM (
  WITH sms_mes AS (
    SELECT Contacto__c AS cli, IFNULL(NULLIF(TRIM(Communication_Name), ''), CONCAT('(Sin nombre) ', UPPER(TRIM(IFNULL(DESCRIPCION_CAMPANA, ''))), ' · ', IFNULL(Id_campana, ''))) AS envio, TRIM(REGEXP_REPLACE(IFNULL(IFNULL(NULLIF(TRIM(Communication_Name), ''), CONCAT('(Sin nombre) ', UPPER(TRIM(IFNULL(DESCRIPCION_CAMPANA, ''))), ' · ', IFNULL(Id_campana, ''))), ''), r'(\s*\d{1,2}-\d{1,2}-\d{4}|[_\s]*\d{4}_\d{2}_\d{2}).*$', '')) AS campana,
           IFNULL(Id_Mensaje_, '') AS id_mensaje, REGEXP_EXTRACT(UPPER(IFNULL(Id_Mensaje_, '')), r'-([A-Z]+)\d*$') AS destino, CAST(`To` AS STRING) AS telefono, Done_At AS dia,
           IFNULL(SAFE.PARSE_DATETIME('%d/%m/%Y %H:%M:%S', Communication_Start_Date), DATETIME(Done_At)) AS ts,
           IF(REGEXP_EXTRACT(UPPER(IFNULL(Id_Mensaje_, '')), r'-([A-Z]+)\d*$') IN ('LAN', 'LAND', 'DIAG'), CAST(IFNULL(Clicks, 0) AS INT64), 0) AS clics
    FROM `capable-arbor-209819.Mensajeria.Mensajeria_SMS`
    WHERE Done_At >= p_mes_ini AND Done_At < p_mes_fin AND Status = 'Delivered' AND IFNULL(Contacto__c, '') != ''
  ),
  sms AS (SELECT * FROM sms_mes WHERE dia BETWEEN p_desde AND p_hasta),
  intra AS (
    SELECT i.Contacto__c AS cli, i.NombreCompleto AS nombre, IFNULL(i.Operado_Por__c, '') AS operador, 
    CASE
      WHEN i.Operado_Por__c IN ('DIGITAL_2', 'DIGITAL_MONTOS_BAJOS', 'DIGITAL_1', 'DIGITAL_ESPECIAL') THEN 'DIGITAL'
      WHEN i.Operado_Por__c IN ('QNT_RBK_2', 'QNT_RBK_1.2', 'QNT_RBK_1.1') THEN 'RBK'
      WHEN i.Operado_Por__c IN ('QNT_RECAUDO', 'QNT_PERSONA_JURIDICA', 'QNT_JUD') THEN 'MONTOS_ALTOS'
      WHEN UPPER(TRIM(IFNULL(i.Operado_Por__c, ''))) IN ('ALVIA_TECH', 'AVALOGIC', 'AYS', 'CYC', 'ESTA_BIEN_GROUP', 'GENNIALS_BPO', 'GENNIALS_BPO_2', 'HELLO BPO', 'HELLO_BPO', 'MAPNOVA', 'QNT_COBRO', 'QNT_COBRO_2', 'SATELITE_1', 'VICBRA') THEN 'SATELITES'
      WHEN STRPOS(UPPER(IFNULL(i.Operado_Por__c, '')), 'MANT') > 0 THEN 'MANTENIMIENTO'
      ELSE 'OTRO'
    END AS grupo,
    FROM `capable-arbor-209819.Campanas.Campanas_intradia` i
    WHERE i.Contacto__c IN (SELECT DISTINCT cli FROM sms)
  ),
  ev AS (
    SELECT contacto_c AS cli, 'inbound' AS tipo,
           SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', CONCAT(fecha_llamada, ' ', hora_llamada)) AS ts, CAST(NULL AS FLOAT64) AS valor
    FROM (SELECT DISTINCT id_llamada, contacto_c, fecha_llamada, hora_llamada FROM `capable-arbor-209819.QNT_Comercial.inbound_qnt`
          WHERE fecha_llamada >= CAST(p_desde AS STRING) AND fecha_llamada < CAST(p_mes_fin AS STRING)
            AND skill = '9057' AND opcion = '1'
            AND contacto_c IN (SELECT DISTINCT cli FROM sms))
    UNION ALL
    SELECT Contacto__c, 'whatsapp', DATETIME(Fecha_Gestion__c, 'America/Bogota'), NULL
    FROM `capable-arbor-209819.SalesForce.Gestion_Oportunidad__c`
    WHERE Fecha_Gestion__c >= TIMESTAMP(DATETIME(p_desde), 'America/Bogota')
      AND Fecha_Gestion__c < LEAST(TIMESTAMP(DATETIME(p_mes_fin), 'America/Bogota'), CURRENT_TIMESTAMP())
      AND UPPER(Canal__c) = 'WHATSAPP INBOUND'
      AND Contacto__c IN (SELECT DISTINCT cli FROM sms)
    UNION ALL
    SELECT cli, 'pago', DATETIME(fecha, TIME '23:59:59'), valor
    FROM (SELECT Contacto__c AS cli, SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) AS fecha, Valor_Pago__c AS valor,
                 Estado__c, IsDeleted
          FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
          WHERE Fecha_Pago__c >= CAST(p_desde AS STRING) AND Fecha_Pago__c < CAST(p_mes_fin AS STRING)
            AND Contacto__c IN (SELECT DISTINCT cli FROM sms)
          QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC) = 1)
    WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND valor > 0 AND fecha IS NOT NULL
  ),
  -- Cada respuesta va al último SMS del mes anterior a ella que apuntaba a esa estrategia.
  atrib AS (
    SELECT e.cli, e.tipo, e.ts AS ts_ev, e.valor, s.envio, s.ts AS ts_sms
    FROM ev e JOIN sms_mes s ON s.cli = e.cli AND s.ts < e.ts
      AND ((e.tipo = 'inbound' AND s.destino IN ('PBX', 'OPBX')) OR (e.tipo = 'whatsapp' AND s.destino IN ('WS')) OR (e.tipo = 'pago' AND s.destino IN ('PAG')))
    QUALIFY ROW_NUMBER() OVER (PARTITION BY e.cli, e.tipo, e.ts ORDER BY s.ts DESC, s.envio DESC) = 1
  ),
  resp AS (
    SELECT cli, envio, ts_sms,
           COUNTIF(tipo = 'inbound') AS n_inbound, MIN(IF(tipo = 'inbound', ts_ev, NULL)) AS primera_inbound,
           COUNTIF(tipo = 'whatsapp') AS n_whatsapp, MIN(IF(tipo = 'whatsapp', ts_ev, NULL)) AS primera_whatsapp,
           COUNTIF(tipo = 'pago') > 0 AS pago, COUNTIF(tipo = 'pago') AS n_pagos,
           MIN(IF(tipo = 'pago', DATE(ts_ev), NULL)) AS fecha_pago, SUM(IF(tipo = 'pago', valor, 0)) AS valor_pago
    FROM atrib GROUP BY cli, envio, ts_sms
  ),
  -- Un renglón por cliente × SMS del filtro (un mismo envío puede repetir cliente: se deja uno).
  sms1 AS (
    SELECT * FROM sms
    QUALIFY ROW_NUMBER() OVER (PARTITION BY cli, envio, ts ORDER BY clics DESC, telefono) = 1
  ),
  pos AS (
    SELECT s.cli, s.envio, s.campana, s.id_mensaje, s.destino, s.telefono, s.ts AS ts_sms, s.clics,
           IFNULL(r.n_inbound, 0) AS n_inbound, r.primera_inbound,
           IFNULL(r.n_whatsapp, 0) AS n_whatsapp, r.primera_whatsapp, IFNULL(r.pago, FALSE) AS pago,
           IFNULL(i.grupo, 'SIN') AS grupo, IFNULL(i.operador, '') AS operador, i.nombre,
           IFNULL(r.n_pagos, 0) AS n_pagos, r.fecha_pago, r.valor_pago
    FROM sms1 s
    LEFT JOIN resp r ON r.cli = s.cli AND r.envio = s.envio AND r.ts_sms = s.ts
    LEFT JOIN intra i ON i.cli = s.cli
  )
  SELECT cli AS Contacto__c, nombre, telefono, operador, grupo, campana, envio, id_mensaje,
         destino,
         FORMAT_DATETIME('%Y-%m-%d %H:%M', ts_sms) AS fecha_sms, clics, n_inbound,
         FORMAT_DATETIME('%Y-%m-%d %H:%M', primera_inbound) AS primera_inbound, n_whatsapp,
         FORMAT_DATETIME('%Y-%m-%d %H:%M', primera_whatsapp) AS primera_whatsapp, pago,
         n_pagos, IF(pago, CAST(fecha_pago AS STRING), NULL) AS fecha_pago, IF(pago, valor_pago, NULL) AS valor_pago
  FROM pos
  WHERE (clics > 0 OR n_inbound > 0 OR n_whatsapp > 0 OR pago) 
    AND (p_sin_filtro_op OR (grupo IN UNNEST(p_op_grupos)) OR (operador IN UNNEST(p_op_operadores))
         OR (p_op_sin AND grupo = 'SIN'))
    AND (p_campana = '' OR campana = p_campana)
  ORDER BY ts_sms DESC, cli)
  ),
  g AS (
    SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f, IF(REGEXP_CONTAINS(RIGHT(REGEXP_REPLACE(IFNULL(ges_ubicacionContactoName, ''), r'\D', ''), 10), r'^(3\d{9}|60\d{8})$'), RIGHT(REGEXP_REPLACE(IFNULL(ges_ubicacionContactoName, ''), r'\D', ''), 10), NULL) AS tel
    FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
    WHERE ges_fechaGestion >= DATETIME(DATE_SUB(p_ini, INTERVAL 24 MONTH))
      AND IFNULL(ID_ContactoSalesforce, '') != ''
      AND UPPER(IFNULL(ges_estadoContacto, '')) = 'CLIENTE CONTACTADO' AND UPPER(IFNULL(ges_canal, '')) NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM')
  ),
  gm AS (SELECT cli, LOGICAL_OR(DATE(f) = p_hoy) AS hoy FROM g WHERE DATE(f) >= p_ini GROUP BY 1),
  uc AS (SELECT cli, tel FROM g WHERE tel IS NOT NULL QUALIFY ROW_NUMBER() OVER (PARTITION BY cli ORDER BY f DESC) = 1),
  -- teléfono del acuerdo: el del último contacto efectivo hasta el día en que se firmó
  tac AS (
    SELECT g.cli, g.tel FROM g JOIN ult ON ult.Contacto__c = g.cli AND DATE(g.f) <= ult.fa
    WHERE g.tel IS NOT NULL QUALIFY ROW_NUMBER() OVER (PARTITION BY g.cli ORDER BY g.f DESC) = 1
  ),
  tcli AS (
  WITH th AS (
    SELECT Contacto__c AS cli, telefono AS tel, ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY orden_estado, IF(ult_intento >= DATETIME(DATE_SUB(p_hoy, INTERVAL 1 DAY)), 1, 0),
      ult_contacto DESC, ult_contesta DESC, IFNULL(prioridad_familia, 0) DESC, telefono) AS rn
    FROM `capable-arbor-209819.Temporal.Omnic_Telefonos_Estado` t WHERE estado NOT IN ('desconectado', 'equivocado', 'lista_negra', 'ajeno', 'fuera_familia')
  ),
  hi AS (SELECT cli, MAX(IF(rn = 1, tel, NULL)) AS h1, MAX(IF(rn = 2, tel, NULL)) AS h2, MAX(IF(rn = 3, tel, NULL)) AS h3
         FROM th WHERE rn <= 3 GROUP BY 1),
  malos AS (SELECT Contacto__c AS cli, ARRAY_AGG(telefono) AS tels FROM `capable-arbor-209819.Temporal.Omnic_Telefonos_Estado`
            WHERE estado IN ('desconectado', 'equivocado', 'lista_negra', 'ajeno', 'fuera_familia') GROUP BY 1),
  -- los que sí se pueden marcar (de su familia o con contacto del titular, y no malos): el Ciclo solo usa
  -- de los teléfonos del intradía y de la observación los que están aquí (10/11/2026)
  buenos AS (SELECT Contacto__c AS cli, ARRAY_AGG(telefono) AS tels FROM `capable-arbor-209819.Temporal.Omnic_Telefonos_Estado`
             WHERE estado NOT IN ('desconectado', 'equivocado', 'lista_negra', 'ajeno', 'fuera_familia') GROUP BY 1),
  bar AS (
    SELECT Contacto__c AS cli, telefono AS tel FROM `capable-arbor-209819.Temporal.Omnic_Telefonos_Estado`
    WHERE estado IN ('sin_probar', 'por_confirmar', 'buzon', 'no_contesta')
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY
      CASE estado WHEN 'sin_probar' THEN 0 WHEN 'por_confirmar' THEN 1 WHEN 'buzon' THEN 2 ELSE 3 END,
      IF(ult_intento >= DATETIME(DATE_SUB(p_hoy, INTERVAL 1 DAY)), 1, 0), IFNULL(prioridad_familia, 0) DESC, telefono) = 1
  ),
  lcx AS (
    SELECT Contacto__c AS cli, telefono AS tel, COALESCE(ult_contesta, ult_intento) AS f FROM `capable-arbor-209819.Temporal.Omnic_Telefonos_Estado`
    WHERE estado IN ('contesta', 'tercero')
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY COALESCE(ult_contesta, ult_intento) DESC, telefono) = 1
  ),
  ids AS (SELECT cli FROM hi UNION DISTINCT SELECT cli FROM malos UNION DISTINCT SELECT cli FROM bar
          UNION DISTINCT SELECT cli FROM lcx)
  SELECT ids.cli, hi.h1, hi.h2, hi.h3, malos.tels AS malos, buenos.tels AS buenos, bar.tel AS bar, lcx.tel AS lc, lcx.f AS f_lc
  FROM ids
  LEFT JOIN hi ON hi.cli = ids.cli
  LEFT JOIN malos ON malos.cli = ids.cli
  LEFT JOIN buenos ON buenos.cli = ids.cli
  LEFT JOIN bar ON bar.cli = ids.cli
  LEFT JOIN lcx ON lcx.cli = ids.cli),
  c AS (
    SELECT i.Contacto__c AS cli, i.Operado_Por__c AS operador, CASE
        WHEN STARTS_WITH(UPPER(TRIM(IFNULL(i.Operado_Por__c, ''))), 'DIGITAL') THEN 'DIGITAL'
        WHEN UPPER(TRIM(IFNULL(i.Operado_Por__c, ''))) IN ('ALVIA_TECH', 'AVALOGIC', 'AYS', 'CYC', 'ESTA_BIEN_GROUP', 'GENNIALS_BPO', 'GENNIALS_BPO_2', 'HELLO BPO', 'HELLO_BPO', 'MAPNOVA', 'QNT_COBRO', 'QNT_COBRO_2', 'SATELITE_1', 'VICBRA') THEN 'SATELITES'
        WHEN STRPOS(UPPER(TRIM(IFNULL(i.Operado_Por__c, ''))), 'MANT') > 0 THEN 'MANTENIMIENTO'
        WHEN STARTS_WITH(UPPER(TRIM(IFNULL(i.Operado_Por__c, ''))), 'QNT_RBK') THEN 'RBK'
        WHEN UPPER(TRIM(IFNULL(i.Operado_Por__c, ''))) IN ('QNT_JUD', 'QNT_PERSONA_JURIDICA') THEN 'JURIDICO'
        WHEN UPPER(TRIM(IFNULL(i.Operado_Por__c, ''))) = 'QNT_RECAUDO' THEN 'RECAUDO'
        ELSE 'OTROS' END AS grupo,
      i.localizado_historico AS loc, i.Estado_Contacto_Inicio_Mes AS inicio_mes,
      IFNULL(i.Saldo_Capital_cliente, 0) AS saldo, IFNULL(i.Productos_cliente, 0) AS productos,
      UPPER(TRIM(IFNULL(CAST(i.Entidad_principal AS STRING), ''))) AS entidad, SAFE_CAST(i.TiempoCastigo__c AS FLOAT64) AS castigo,
      IFNULL(i.intensidad_Telefono_1, 0) AS intensidad, i.Fecha_Ultimo_contacto AS fuc,
      IFNULL(SAFE_CAST(i.Num_Barridos_mes AS INT64), 0) AS barridos,
      UPPER(IFNULL(i.Resultado_Detalle__c_mejor_gestion_mes, '')) AS mejor_det,
      IFNULL(i.Explicacion__c_mejor_gestion_mes, '') AS mejor_expl,
      UPPER(IFNULL(i.Resultado_Detalle__c_ultima_gestion, '')) AS ult_det,
      UPPER(IFNULL(i.Estado_Acuerdo_Pago_1, '')) AS est1, ult.est AS ult_est, ult.fa AS ult_fa,
      det.f_c1, vz.f_caida, vz.k_caida, vz.f_prox, vz.k_prox,
      pag.ult_pago,
      (IFNULL(i.Recaudo_Mes_Actual, 0) > 0 OR IFNULL(pag.pago_mes, FALSE)) AS pago_mes,
      (am.Contacto__c IS NOT NULL OR SAFE_CAST(SUBSTR(i.Fecha_Acuerdo_de_Pago__c_1, 1, 10) AS DATE) >= p_ini) AS acuerdo_mes,
      (gm.cli IS NOT NULL OR IFNULL(DATE(i.Fecha_Ultimo_contacto, 'America/Bogota') >= p_ini
         AND UPPER(IFNULL(i.Canal_Ult_Contacto, '')) NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM'), FALSE)) AS contacto_mes,
      IFNULL(gm.hoy, FALSE) AS contacto_hoy, p.cli IS NOT NULL AS positivo,
      IF(tac.tel IN UNNEST(IFNULL(tcli.buenos, [])), tac.tel, NULL) AS ta, IF(uc.tel IN UNNEST(IFNULL(tcli.buenos, [])), uc.tel, NULL) AS uc, tcli.h1, tcli.h2, tcli.h3, tcli.lc, tcli.bar,
      IF(IF(REGEXP_CONTAINS(RIGHT(REGEXP_REPLACE(IFNULL(i.Telefono_1, ''), r'\D', ''), 10), r'^(3\d{9}|60\d{8})$'), RIGHT(REGEXP_REPLACE(IFNULL(i.Telefono_1, ''), r'\D', ''), 10), NULL) IN UNNEST(IFNULL(tcli.buenos, [])), IF(REGEXP_CONTAINS(RIGHT(REGEXP_REPLACE(IFNULL(i.Telefono_1, ''), r'\D', ''), 10), r'^(3\d{9}|60\d{8})$'), RIGHT(REGEXP_REPLACE(IFNULL(i.Telefono_1, ''), r'\D', ''), 10), NULL), NULL) AS t1, IF(IF(REGEXP_CONTAINS(RIGHT(REGEXP_REPLACE(IFNULL(i.Telefono_2, ''), r'\D', ''), 10), r'^(3\d{9}|60\d{8})$'), RIGHT(REGEXP_REPLACE(IFNULL(i.Telefono_2, ''), r'\D', ''), 10), NULL) IN UNNEST(IFNULL(tcli.buenos, [])), IF(REGEXP_CONTAINS(RIGHT(REGEXP_REPLACE(IFNULL(i.Telefono_2, ''), r'\D', ''), 10), r'^(3\d{9}|60\d{8})$'), RIGHT(REGEXP_REPLACE(IFNULL(i.Telefono_2, ''), r'\D', ''), 10), NULL), NULL) AS t2, IF(IF(REGEXP_CONTAINS(RIGHT(REGEXP_REPLACE(IFNULL(i.Telefono_3, ''), r'\D', ''), 10), r'^(3\d{9}|60\d{8})$'), RIGHT(REGEXP_REPLACE(IFNULL(i.Telefono_3, ''), r'\D', ''), 10), NULL) IN UNNEST(IFNULL(tcli.buenos, [])), IF(REGEXP_CONTAINS(RIGHT(REGEXP_REPLACE(IFNULL(i.Telefono_3, ''), r'\D', ''), 10), r'^(3\d{9}|60\d{8})$'), RIGHT(REGEXP_REPLACE(IFNULL(i.Telefono_3, ''), r'\D', ''), 10), NULL), NULL) AS t3,
      IF(IF(REGEXP_CONTAINS(RIGHT(REGEXP_REPLACE(IFNULL(i.Tel_Prioridad_4, ''), r'\D', ''), 10), r'^(3\d{9}|60\d{8})$'), RIGHT(REGEXP_REPLACE(IFNULL(i.Tel_Prioridad_4, ''), r'\D', ''), 10), NULL) IN UNNEST(IFNULL(tcli.buenos, [])), IF(REGEXP_CONTAINS(RIGHT(REGEXP_REPLACE(IFNULL(i.Tel_Prioridad_4, ''), r'\D', ''), 10), r'^(3\d{9}|60\d{8})$'), RIGHT(REGEXP_REPLACE(IFNULL(i.Tel_Prioridad_4, ''), r'\D', ''), 10), NULL), NULL) AS t4, IF(IF(REGEXP_CONTAINS(RIGHT(REGEXP_REPLACE(IFNULL(i.Tel_Prioridad_5, ''), r'\D', ''), 10), r'^(3\d{9}|60\d{8})$'), RIGHT(REGEXP_REPLACE(IFNULL(i.Tel_Prioridad_5, ''), r'\D', ''), 10), NULL) IN UNNEST(IFNULL(tcli.buenos, [])), IF(REGEXP_CONTAINS(RIGHT(REGEXP_REPLACE(IFNULL(i.Tel_Prioridad_5, ''), r'\D', ''), 10), r'^(3\d{9}|60\d{8})$'), RIGHT(REGEXP_REPLACE(IFNULL(i.Tel_Prioridad_5, ''), r'\D', ''), 10), NULL), NULL) AS t5
    FROM i
    LEFT JOIN ult ON ult.Contacto__c = i.Contacto__c
    LEFT JOIN det ON det.Id = ult.Id
    LEFT JOIN vz ON vz.Id = ult.Id
    LEFT JOIN acu_mes am ON am.Contacto__c = i.Contacto__c
    LEFT JOIN pag ON pag.Contacto__c = i.Contacto__c
    LEFT JOIN pos p ON p.cli = i.Contacto__c
    LEFT JOIN gm ON gm.cli = i.Contacto__c
    LEFT JOIN uc ON uc.cli = i.Contacto__c
    LEFT JOIN tac ON tac.cli = i.Contacto__c
    LEFT JOIN tcli ON tcli.cli = i.Contacto__c
    WHERE IFNULL(i.Operado_Por__c, '') NOT IN ('GENNIALS_BPO_CD', 'GRADUADOS', 'MORACERO_CD', 'MORACERO_CD2', 'MORACERO_CD3', 'MORA_CERO_CD3', 'PAZ_SALVO', 'FALLECIDOS', 'QNT_FALLECIDOS', 'QNT_OPERADOR_ESPECIAL', 'VENTAS_TERCEROSJUD', 'VENTA_TERCEROSJUD', 'QNT_INSOLVENCIA') AND UPPER(IFNULL(i.Operado_Por__c, '')) != 'PAZ_SALVO'
      AND IFNULL(i.Altura_mora, 0) != -99 AND IFNULL(TRIM(i.Contacto__c), '') NOT IN (SELECT TRIM(Contacto__c) FROM `capable-arbor-209819.Temporal.Omnic_Clientes_Fallecidos` WHERE Contacto__c IS NOT NULL)
  ),
  e AS (
    SELECT *,
      ult_est IN ('VIGENTE', 'PENDIENTE APROBACION', 'GENERADO') AS abierto,
      -- caído (lógica oficial): una cuota de antes de hoy sin cubrir por valor, en los últimos 6 meses
      (ult_est IN ('VIGENTE', 'PENDIENTE APROBACION', 'GENERADO', 'ANULADO_VENCIMIENTO') AND f_caida >= DATE_SUB(p_hoy, INTERVAL 6 MONTH)) AS es_caido,
      -- recaudo: al día hasta hoy y la próxima cuota sin cubrir vence de hoy a 7 días después del envío
      (ult_est IN ('VIGENTE', 'PENDIENTE APROBACION', 'GENERADO') AND f_caida IS NULL AND f_prox <= DATE_ADD(p_envio, INTERVAL 7 DAY)) AS es_recaudo,
      COALESCE(f_caida, f_prox) AS vence
    FROM c
  ),
  k AS (
    SELECT *,
      CASE
        WHEN est1 = 'PAGADO PTE PYS' OR ult_est = 'PAGADO PTE PYS' THEN 'paz y salvo en trámite'
        WHEN grupo = 'OTROS' THEN 'operación OTROS'
        WHEN abierto AND f_c1 IS NULL THEN 'acuerdo sin fecha de pago'
        WHEN es_caido OR es_recaudo THEN NULL       -- por valor: un abono parcial no lo saca
        WHEN pago_mes THEN 'pagó este mes'
        WHEN abierto AND f_caida IS NULL AND f_prox IS NOT NULL THEN 'acuerdo al día'
        WHEN abierto AND f_caida IS NULL AND f_prox IS NULL THEN 'acuerdo pagado completo'
        WHEN acuerdo_mes THEN 'acuerdo este mes'
        WHEN contacto_mes OR loc IN ('LOCALIZADO', 'PERDIDO', 'NO_LOCALIZADO') THEN NULL
        ELSE 'sin localizado_historico'
      END AS fuera
    FROM e
  ),
  cl AS (
    SELECT *,
      CASE
        WHEN fuera IS NOT NULL THEN NULL
        WHEN es_caido THEN 'caidos'
        WHEN es_recaudo THEN 'recaudo'
        WHEN contacto_mes THEN 'venta'
        WHEN loc IN ('LOCALIZADO', 'PERDIDO') THEN 'contacto'
        WHEN loc = 'NO_LOCALIZADO' THEN 'localizacion'
      END AS campana
    FROM k
  )
  SELECT cli, operador, grupo, IF(grupo = 'SATELITES', UPPER(TRIM(operador)), grupo) AS archivo, campana, fuera,
    CASE campana
      WHEN 'recaudo' THEN IF(k_prox = 0, 'pendiente', 'cuota')
      WHEN 'caidos' THEN IF(ult_est = 'ANULADO_VENCIMIENTO', 'anulado', IF(k_caida = 0, 'pendiente', 'cuota'))
      WHEN 'venta' THEN IF(mejor_det LIKE '%RENUENTE%' OR ult_det LIKE '%RENUENTE%' OR LOWER(mejor_expl) = 'no interesado', 'calentar', 'venta')
      WHEN 'contacto' THEN IF(loc = 'LOCALIZADO', 'localizado', 'perdido')
      WHEN 'localizacion' THEN 'no_localizado'
    END AS sub,
    positivo, contacto_hoy, vence, ult_fa, saldo, barridos, entidad, castigo, loc, DATE(fuc, 'America/Bogota') AS f_ult_contacto,
    -- orden dentro de la campaña (k1 y k2 ascendentes)
    CASE campana
      WHEN 'venta' THEN CASE WHEN inicio_mes IN ('NO_LOCALIZADO', 'PERDIDO') THEN 0
                             WHEN STARTS_WITH(mejor_expl, 'Otras Prioridades') THEN 1 WHEN positivo THEN 2 ELSE 3 END
      WHEN 'contacto' THEN CASE WHEN positivo THEN 0 WHEN loc = 'LOCALIZADO' AND (mejor_det LIKE '%VOLUNTAD DE PAGO%'
                                OR ult_det LIKE '%VOLUNTAD DE PAGO%') THEN 1 WHEN loc = 'LOCALIZADO' THEN 2 ELSE 3 END
      WHEN 'localizacion' THEN CASE WHEN positivo THEN 0 WHEN saldo > 4000000 AND productos >= 3 THEN 1
                                    WHEN saldo > 4000000 THEN 2 ELSE 3 END
      ELSE 0 END AS k1,
    CASE campana
      WHEN 'recaudo' THEN UNIX_DATE(vence)
      WHEN 'caidos' THEN -UNIX_DATE(vence)
      WHEN 'localizacion' THEN -saldo
      WHEN 'contacto' THEN IF(loc = 'PERDIDO', -IFNULL(UNIX_SECONDS(fuc), 0) - intensidad, -IFNULL(UNIX_SECONDS(fuc), 0))
      ELSE -IFNULL(UNIX_SECONDS(fuc), 0) END AS k2,
    ta, uc, h1, h2, h3, lc, bar, t1, t2, t3, t4, t5
  FROM cl
)
SELECT
  b.cli AS Contacto__c,
  b.Telefono,
  alt[SAFE_OFFSET(0)] AS Alterno_1,
  alt[SAFE_OFFSET(1)] AS Alterno_2,
  b.operador AS Operado_Por__c,
  b.positivo AS Respondio_mes,
  b.f_ult_contacto AS Ultimo_contacto
FROM (
  SELECT b.*, COALESCE(b.h1, b.uc, b.t1, b.t2, b.t3, b.t4, b.t5, b.h2, b.h3, b.lc) AS Telefono
  FROM base_terminator b
) b
CROSS JOIN UNNEST([STRUCT(ARRAY(
  SELECT x FROM UNNEST([b.ta, b.uc, b.h1, b.t1, b.t2, b.t3, b.t4, b.t5, b.h2, b.h3, b.lc]) x WITH OFFSET o
  WHERE x IS NOT NULL AND x != b.Telefono GROUP BY x ORDER BY MIN(o) LIMIT 2) AS alt)])
JOIN `capable-arbor-209819.QNT_Comercial.Intradia_Mantenimiento` m ON m.Contacto__c = b.cli
JOIN (SELECT Contacto__c, ANY_VALUE(Etapa_Judicial__c) AS etapa, ANY_VALUE(SubEtapa_Judicial__c) AS subetapa
      FROM `capable-arbor-209819.Campanas.Campanas_intradia` GROUP BY 1) ij ON ij.Contacto__c = b.cli
WHERE b.archivo = 'MANTENIMIENTO' AND b.campana = 'contacto' AND b.sub = 'localizado'
  AND NOT b.contacto_hoy
  AND b.Telefono IS NOT NULL
  AND b.operador IN ('MANTENIMIENTO-ESP-QNT', 'MANTENIMIENTO-QNT-MORAS-ALTAS')
  AND m.AsesorConfirmacion IS NULL
  AND UPPER(TRIM(IFNULL(ij.etapa, ''))) NOT IN ('CONCURSAL', 'DEMANDA RECHAZADA', 'INEFICAZ', 'LIQUIDACION PATRIMONIAL', 'TERMINADA', 'VENTA A TERCERO CESION', 'VENTA A TERCEROS CESION', 'VENTA DEUDU', 'TERMINADO')
  AND UPPER(TRIM(IFNULL(ij.subetapa, ''))) NOT IN ('CONCURSAL', 'DESISTIMIENTO TACITO', 'GARANTIA', 'FRACASO', 'DESISTIMIENTO', 'PAGO TOTAL')
ORDER BY b.k1, b.k2, b.cli
LIMIT 1500
