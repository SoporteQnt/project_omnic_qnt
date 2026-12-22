-- ============================================================================
-- Consultas para comprobar a mano el Dashboard del marcador (/ivr/dashboard).
-- Son las mismas reglas que usa dashboard_marcador.py. Solo lectura.
--
-- Cómo usarlas:
--   * Cambia las fechas en WHERE Fecha BETWEEN '2026-10-01' AND '2026-10-09' por las del filtro.
--   * Filtro "Tipo de campaña": agrega  AND Tipo = 'Predictivo'  (o 'Audio', 'Cola', 'ColaOpcion').
--   * Filtro "Operación" (operador): agrega debajo de la fecha
--       AND Info1 IN (SELECT Contacto__c FROM `capable-arbor-209819.Campanas.Campanas_intradia`
--                     WHERE Operado_Por__c = 'DIGITAL_2')
--     Grupo DIGITAL: WHERE Operado_Por__c IN ('DIGITAL_2','DIGITAL_MONTOS_BAJOS','DIGITAL_1','DIGITAL_ESPECIAL').
--     Varias operaciones (filtro múltiple): WHERE Operado_Por__c IN ('DIGITAL_1','DIGITAL_2').
--     Con este filtro la base de cada campaña = sus registros (COUNT(*)), no TotalBase.
--   * La tabla se sigue llenando durante el día: corre la consulta y dale "Actualizar" al dashboard
--     al mismo tiempo (el dashboard guarda los datos 5 minutos).
--   * Cada consulta es independiente: selecciona una sola y ejecútala.
-- ============================================================================

-- ----------------------------------------------------------------------------
-- 1. EMBUDO, POSITIVOS Y CALIDAD DE CONTACTO
-- Compara con: Contactabilidad, tarjetas del embudo (Marcados, Contactados, Positivos IVR,
-- Transferidos, Otros contestados), Calidad de contacto (máquina, no contesta, desconectado),
-- modal de Positivos (Efectiva Audio 1, Contestada sin Procesar) y Llamadas realizadas.
-- ----------------------------------------------------------------------------
WITH base AS (
  SELECT *,
    CASE
      WHEN resultado IN ('Predictivo - Contesto Agente', 'Efectiva Audio 1', 'Contestada sin Procesar',
                         'Ingreso Cola', 'Cola Opcion (Marco 1)', 'Envia WhatsApp') THEN 'contestado'
      WHEN resultado = 'Maquina Contestadora' THEN 'maquina'
      WHEN resultado IN ('Marcado, no contestado', 'Ocupado', 'Remarcar') THEN 'no_contesta'
      WHEN resultado = 'Desconectado' THEN 'desconectado'
      WHEN resultado = 'No Marcado' OR STARTS_WITH(IFNULL(resultado, ''), 'Pendiente Marcar') THEN 'pendiente'
      ELSE 'otro'
    END AS categoria
  FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
  WHERE Fecha BETWEEN '2026-10-01' AND '2026-10-09'
)
SELECT
  COUNT(DISTINCT CodCampanna) AS campanas,
  COUNTIF(categoria != 'pendiente') AS marcados,
  COUNTIF(categoria = 'contestado') AS contactados,
  ROUND(100 * SAFE_DIVIDE(COUNTIF(categoria = 'contestado'), COUNTIF(categoria != 'pendiente')), 1) AS pct_contactabilidad,
  COUNTIF(resultado IN ('Efectiva Audio 1', 'Contestada sin Procesar')) AS positivos_ivr,
  COUNTIF(resultado = 'Efectiva Audio 1') AS efectiva_audio_1,
  COUNTIF(resultado = 'Contestada sin Procesar') AS contestada_sin_procesar,
  COUNTIF(resultado = 'Predictivo - Contesto Agente') AS transferidos_agente,
  COUNTIF(categoria = 'contestado') - COUNTIF(resultado IN ('Efectiva Audio 1', 'Contestada sin Procesar'))
    - COUNTIF(resultado = 'Predictivo - Contesto Agente') AS otros_contestados,
  COUNTIF(categoria = 'maquina') AS maquina,
  COUNTIF(categoria = 'no_contesta') AS no_contesta,
  COUNTIF(categoria = 'desconectado') AS desconectado,
  SUM(IFNULL(SAFE_CAST(conteo_llamadas AS INT64), 0)) AS llamadas
FROM base;

-- ----------------------------------------------------------------------------
-- 2. BASE TOTAL Y SIN MARCAR
-- Compara con: tarjeta Base total (base y sin marcar) y '% de la base' de Marcados.
-- Base de cada campaña = TotalBase de EstaQ, pero nunca menor que los registros que trae la tabla.
-- ----------------------------------------------------------------------------
WITH base AS (
  SELECT *,
    CASE
      WHEN resultado IN ('Predictivo - Contesto Agente', 'Efectiva Audio 1', 'Contestada sin Procesar',
                         'Ingreso Cola', 'Cola Opcion (Marco 1)', 'Envia WhatsApp') THEN 'contestado'
      WHEN resultado = 'Maquina Contestadora' THEN 'maquina'
      WHEN resultado IN ('Marcado, no contestado', 'Ocupado', 'Remarcar') THEN 'no_contesta'
      WHEN resultado = 'Desconectado' THEN 'desconectado'
      WHEN resultado = 'No Marcado' OR STARTS_WITH(IFNULL(resultado, ''), 'Pendiente Marcar') THEN 'pendiente'
      ELSE 'otro'
    END AS categoria
  FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
  WHERE Fecha BETWEEN '2026-10-01' AND '2026-10-09'
),
camp AS (
  SELECT CodCampanna,
    GREATEST(IFNULL(MAX(SAFE_CAST(TotalBase AS INT64)), 0), COUNT(*)) AS base,
    COUNTIF(categoria != 'pendiente') AS marcados
  FROM base GROUP BY CodCampanna
)
SELECT SUM(base) AS base_total, SUM(marcados) AS marcados, SUM(base) - SUM(marcados) AS sin_marcar,
  ROUND(100 * SUM(marcados) / SUM(base), 1) AS pct_gestionado
FROM camp;

-- ----------------------------------------------------------------------------
-- 3. POR TIPO DE CAMPAÑA
-- Compara con: tabla 'Por tipo de campaña'.
-- ----------------------------------------------------------------------------
WITH base AS (
  SELECT *,
    CASE
      WHEN resultado IN ('Predictivo - Contesto Agente', 'Efectiva Audio 1', 'Contestada sin Procesar',
                         'Ingreso Cola', 'Cola Opcion (Marco 1)', 'Envia WhatsApp') THEN 'contestado'
      WHEN resultado = 'Maquina Contestadora' THEN 'maquina'
      WHEN resultado IN ('Marcado, no contestado', 'Ocupado', 'Remarcar') THEN 'no_contesta'
      WHEN resultado = 'Desconectado' THEN 'desconectado'
      WHEN resultado = 'No Marcado' OR STARTS_WITH(IFNULL(resultado, ''), 'Pendiente Marcar') THEN 'pendiente'
      ELSE 'otro'
    END AS categoria
  FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
  WHERE Fecha BETWEEN '2026-10-01' AND '2026-10-09'
),
camp AS (
  SELECT CodCampanna, ANY_VALUE(Tipo) AS tipo,
    COUNTIF(categoria != 'pendiente') AS marcados, COUNTIF(categoria = 'contestado') AS contactados,
    COUNTIF(categoria = 'maquina') AS maquina, COUNTIF(categoria = 'no_contesta') AS no_contesta,
    COUNTIF(resultado IN ('Efectiva Audio 1', 'Contestada sin Procesar')) AS positivos
  FROM base GROUP BY CodCampanna
)
SELECT tipo, COUNT(*) AS campanas, SUM(marcados) AS marcados,
  ROUND(100 * SAFE_DIVIDE(SUM(contactados), SUM(marcados)), 1) AS pct_contacto,
  ROUND(100 * SAFE_DIVIDE(SUM(maquina), SUM(marcados)), 1) AS pct_maquina,
  ROUND(100 * SAFE_DIVIDE(SUM(no_contesta), SUM(marcados)), 1) AS pct_no_contesta,
  SUM(positivos) AS positivos
FROM camp GROUP BY tipo ORDER BY tipo;

-- ----------------------------------------------------------------------------
-- 4. ESCALAR / MANTENER / REVISAR
-- Compara con: las tres tarjetas de 'Campañas que requieren una decisión'.
-- Regla: campañas con 500+ marcados; contactabilidad vs. promedio de su tipo (+5 pts Escalar, -5 pts Revisar).
-- ----------------------------------------------------------------------------
WITH base AS (
  SELECT *,
    CASE
      WHEN resultado IN ('Predictivo - Contesto Agente', 'Efectiva Audio 1', 'Contestada sin Procesar',
                         'Ingreso Cola', 'Cola Opcion (Marco 1)', 'Envia WhatsApp') THEN 'contestado'
      WHEN resultado = 'Maquina Contestadora' THEN 'maquina'
      WHEN resultado IN ('Marcado, no contestado', 'Ocupado', 'Remarcar') THEN 'no_contesta'
      WHEN resultado = 'Desconectado' THEN 'desconectado'
      WHEN resultado = 'No Marcado' OR STARTS_WITH(IFNULL(resultado, ''), 'Pendiente Marcar') THEN 'pendiente'
      ELSE 'otro'
    END AS categoria
  FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
  WHERE Fecha BETWEEN '2026-10-01' AND '2026-10-09'
),
camp AS (
  SELECT CodCampanna, ANY_VALUE(Tipo) AS tipo,
    COUNTIF(categoria != 'pendiente') AS marcados, COUNTIF(categoria = 'contestado') AS contactados
  FROM base GROUP BY CodCampanna
),
promedio_tipo AS (
  SELECT tipo, ROUND(100 * SAFE_DIVIDE(SUM(contactados), SUM(marcados)), 1) AS promedio
  FROM camp GROUP BY tipo
),
decision AS (
  SELECT c.*, ROUND(ROUND(100 * SAFE_DIVIDE(c.contactados, c.marcados), 1) - p.promedio, 1) AS diferencia
  FROM camp c JOIN promedio_tipo p USING (tipo)
  WHERE c.marcados >= 500
)
SELECT
  CASE WHEN diferencia >= 5 THEN 'Escalar' WHEN diferencia <= -5 THEN 'Revisar' ELSE 'Mantener' END AS grupo,
  COUNT(*) AS campanas, SUM(contactados) AS contactos, SUM(marcados - contactados) AS marcados_sin_contacto
FROM decision GROUP BY grupo ORDER BY grupo;

-- ----------------------------------------------------------------------------
-- 5. CAMPAÑAS MÁS RENTABLES (TOP 10)
-- Compara con: gráfica 'Campañas más rentables' y su 'Ver tabla'.
-- ----------------------------------------------------------------------------
WITH base AS (
  SELECT *,
    CASE
      WHEN resultado IN ('Predictivo - Contesto Agente', 'Efectiva Audio 1', 'Contestada sin Procesar',
                         'Ingreso Cola', 'Cola Opcion (Marco 1)', 'Envia WhatsApp') THEN 'contestado'
      WHEN resultado = 'Maquina Contestadora' THEN 'maquina'
      WHEN resultado IN ('Marcado, no contestado', 'Ocupado', 'Remarcar') THEN 'no_contesta'
      WHEN resultado = 'Desconectado' THEN 'desconectado'
      WHEN resultado = 'No Marcado' OR STARTS_WITH(IFNULL(resultado, ''), 'Pendiente Marcar') THEN 'pendiente'
      ELSE 'otro'
    END AS categoria
  FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
  WHERE Fecha BETWEEN '2026-10-01' AND '2026-10-09'
),
camp AS (
  SELECT CodCampanna AS id, TRIM(REGEXP_REPLACE(ANY_VALUE(Nombre), r'\s+', ' ')) AS campana, ANY_VALUE(Tipo) AS tipo,
    COUNTIF(categoria != 'pendiente') AS marcados, COUNTIF(categoria = 'contestado') AS contactos
  FROM base GROUP BY CodCampanna
)
SELECT id, campana, tipo, marcados, contactos, ROUND(100 * SAFE_DIVIDE(contactos, marcados), 1) AS pct_contacto
FROM camp WHERE marcados >= 500
ORDER BY pct_contacto DESC, contactos DESC
LIMIT 10;

-- ----------------------------------------------------------------------------
-- 6. CONTACTABILIDAD POR HORA
-- Compara con: la gráfica/tabla del botón de Horarios. La ventana óptima es la suma de dos horas
-- seguidas (solo horas con marcados >= 30 y >= 1 % del total) con mayor contactabilidad.
-- ----------------------------------------------------------------------------
WITH base AS (
  SELECT *,
    CASE
      WHEN resultado IN ('Predictivo - Contesto Agente', 'Efectiva Audio 1', 'Contestada sin Procesar',
                         'Ingreso Cola', 'Cola Opcion (Marco 1)', 'Envia WhatsApp') THEN 'contestado'
      WHEN resultado = 'Maquina Contestadora' THEN 'maquina'
      WHEN resultado IN ('Marcado, no contestado', 'Ocupado', 'Remarcar') THEN 'no_contesta'
      WHEN resultado = 'Desconectado' THEN 'desconectado'
      WHEN resultado = 'No Marcado' OR STARTS_WITH(IFNULL(resultado, ''), 'Pendiente Marcar') THEN 'pendiente'
      ELSE 'otro'
    END AS categoria
  FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
  WHERE Fecha BETWEEN '2026-10-01' AND '2026-10-09'
)
SELECT EXTRACT(HOUR FROM SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod)) AS hora,
  COUNTIF(categoria != 'pendiente') AS marcados, COUNTIF(categoria = 'contestado') AS contactados,
  ROUND(100 * SAFE_DIVIDE(COUNTIF(categoria = 'contestado'), COUNTIF(categoria != 'pendiente')), 1) AS pct_contacto
FROM base
WHERE SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod) IS NOT NULL
GROUP BY hora ORDER BY hora;

-- ----------------------------------------------------------------------------
-- 7. RENTABILIDAD POR INTENTO
-- Compara con: tarjetas y tabla de 'Rentabilidad por intento'. 'llegaron' = registros con N o más llamadas.
-- El 10 agrupa 10 o más (acumulado).
-- ----------------------------------------------------------------------------
WITH base AS (
  SELECT *,
    CASE
      WHEN resultado IN ('Predictivo - Contesto Agente', 'Efectiva Audio 1', 'Contestada sin Procesar',
                         'Ingreso Cola', 'Cola Opcion (Marco 1)', 'Envia WhatsApp') THEN 'contestado'
      WHEN resultado = 'Maquina Contestadora' THEN 'maquina'
      WHEN resultado IN ('Marcado, no contestado', 'Ocupado', 'Remarcar') THEN 'no_contesta'
      WHEN resultado = 'Desconectado' THEN 'desconectado'
      WHEN resultado = 'No Marcado' OR STARTS_WITH(IFNULL(resultado, ''), 'Pendiente Marcar') THEN 'pendiente'
      ELSE 'otro'
    END AS categoria
  FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
  WHERE Fecha BETWEEN '2026-10-01' AND '2026-10-09'
),
por_intento AS (
  SELECT LEAST(IFNULL(SAFE_CAST(conteo_llamadas AS INT64), 0), 10) AS intento,
    COUNTIF(categoria != 'pendiente') AS marcados, COUNTIF(categoria = 'contestado') AS contactados
  FROM base GROUP BY intento
)
SELECT intento,
  SUM(marcados) OVER (ORDER BY intento DESC) AS llegaron,
  contactados,
  ROUND(100 * SAFE_DIVIDE(contactados, SUM(marcados) OVER (ORDER BY intento DESC)), 1) AS tasa,
  ROUND(100 * SAFE_DIVIDE(contactados, SUM(contactados) OVER ()), 1) AS pct_de_contactos
FROM por_intento
WHERE intento >= 1
ORDER BY intento;

-- ----------------------------------------------------------------------------
-- 8. RESULTADOS DEL MARCADOR
-- Compara con: gráfica 'Resultados del marcador' y su 'Ver tabla'.
-- ----------------------------------------------------------------------------
WITH base AS (
  SELECT *,
    CASE
      WHEN resultado IN ('Predictivo - Contesto Agente', 'Efectiva Audio 1', 'Contestada sin Procesar',
                         'Ingreso Cola', 'Cola Opcion (Marco 1)', 'Envia WhatsApp') THEN 'contestado'
      WHEN resultado = 'Maquina Contestadora' THEN 'maquina'
      WHEN resultado IN ('Marcado, no contestado', 'Ocupado', 'Remarcar') THEN 'no_contesta'
      WHEN resultado = 'Desconectado' THEN 'desconectado'
      WHEN resultado = 'No Marcado' OR STARTS_WITH(IFNULL(resultado, ''), 'Pendiente Marcar') THEN 'pendiente'
      ELSE 'otro'
    END AS categoria
  FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
  WHERE Fecha BETWEEN '2026-10-01' AND '2026-10-09'
)
SELECT IFNULL(resultado, '(sin resultado)') AS resultado, ANY_VALUE(categoria) AS grupo, COUNT(*) AS registros
FROM base GROUP BY 1 ORDER BY registros DESC;

-- ----------------------------------------------------------------------------
-- 9. CAMPAÑAS CON EFECTIVA AUDIO 1
-- Compara con: modal Positivos IVR > clic en 'Efectiva Audio 1'.
-- Para 'Contestada sin Procesar' cambia 'Efectiva Audio 1' por 'Contestada sin Procesar'.
-- ----------------------------------------------------------------------------
WITH base AS (
  SELECT *,
    CASE
      WHEN resultado IN ('Predictivo - Contesto Agente', 'Efectiva Audio 1', 'Contestada sin Procesar',
                         'Ingreso Cola', 'Cola Opcion (Marco 1)', 'Envia WhatsApp') THEN 'contestado'
      WHEN resultado = 'Maquina Contestadora' THEN 'maquina'
      WHEN resultado IN ('Marcado, no contestado', 'Ocupado', 'Remarcar') THEN 'no_contesta'
      WHEN resultado = 'Desconectado' THEN 'desconectado'
      WHEN resultado = 'No Marcado' OR STARTS_WITH(IFNULL(resultado, ''), 'Pendiente Marcar') THEN 'pendiente'
      ELSE 'otro'
    END AS categoria
  FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
  WHERE Fecha BETWEEN '2026-10-01' AND '2026-10-09'
),
camp AS (
  SELECT CodCampanna AS id, TRIM(REGEXP_REPLACE(ANY_VALUE(Nombre), r'\s+', ' ')) AS campana,
    COUNTIF(categoria != 'pendiente') AS marcados, COUNTIF(resultado = 'Efectiva Audio 1') AS efectiva_audio_1
  FROM base GROUP BY CodCampanna
)
SELECT id, campana, marcados, efectiva_audio_1,
  ROUND(100 * SAFE_DIVIDE(efectiva_audio_1, marcados), 1) AS pct_de_sus_marcados,
  ROUND(100 * SAFE_DIVIDE(efectiva_audio_1, SUM(efectiva_audio_1) OVER ()), 1) AS pct_del_total
FROM camp WHERE efectiva_audio_1 > 0
ORDER BY efectiva_audio_1 DESC;
