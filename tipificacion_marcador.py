"""Tipificación de una campaña del marcador, de varias o de todas (bcrodriguez 20/11/2026).

Lo usan En vivo (botón «Tipificación» de cada campaña y «Tipificación de estas campañas», el
día que se califica) y el Marcador › Tablero (ventana de la campaña y botón «Tipificación» con
todo el filtro, el periodo del filtro), con GET /api/ivr/tipificacion.

1. Resultados del marcador: cada `resultado` de Campanas_Marcador de la campaña con sus
   registros (filas sin repetir) y clientes (Info 1). Campanas_Marcador repite filas enteras
   (dashboard_marcador.MARCADOR_SIN_REPETIDOS): sin el DISTINCT la 178572 del 18/11 daba 119
   filas «Contesto Agente» para 113 llamadas.
2. Tipificación de los que pasaron a asesor ("Predictivo - Contesto Agente"): a cada llamada
   le toca la gestión del cliente en MySql.qnt_GestionOportunidad que el asesor guardó en ella
   (GESTION_DE_LA_LLAMADA, desde el 30/11/2026: de las de 2 min antes a 3 min después de colgar,
   la del marcador, del asesor y de mayor contacto, a igual contacto la última; si no hay, la
   primera hasta la siguiente llamada con asesor del mismo cliente ese día o el fin del día;
   hasta el 30/11 era siempre la primera). Sin gestión en esa ventana = «Sin tipificar».
   No la última gestión de la vida del cliente (la primera consulta del área): en la 178572
   del 18/11, de 113 clientes 31 no tenían gestión ese día y salían con una de junio a
   noviembre, y 4 con la del 19/11. Medido el 18/11 en todas las campañas (12.325 llamadas
   con asesor): la gestión queda entre el inicio de la llamada y ~3 min después de colgar.
   Hora de la llamada = FechaMod (inicio): Fecha_Llamada es el fin y viene vacía en el 36 %
   (con Tiempo_Hablado también vacío), así que el tiempo hablado promedio es solo de las
   llamadas que lo traen y se dice cuántas no.
   Las llamadas sin cliente (Info 1 vacío o SENUELO) no se pueden tipificar: van aparte.

qnt_GestionOportunidad no tiene partición: cada lectura escanea ~1,1–1,5 GB sin importar las
fechas. Por eso no se recalcula solo: se pide al abrir la ventana y se guarda 5 min (hoy) o
1 h (días cerrados) con contacto._guardado.

3. Los clientes de una tipificación (bcrodriguez 20/11/2026: «hacer un flujo para ciertas
   tipificaciones enviarlas por predictivo a una campaña»): sql_clientes arma UNA consulta
   con los valores escritos (con_literales: los mismos @parámetros de la ventana) que sirve
   igual para el Excel, para copiarla y para Marcador › Enviar («Cargar en un Predictivo» abre
   Enviar con ella). Una fila por cliente cuya ÚLTIMA tipificación del periodo es esa (si
   después quedó con otra, no sale: del 1 al 20/11, de 1.969 clientes con MENSAJE CON TERCERO
   alguna vez, 1.033 seguían con ella), con Contacto__c, tel1 y tel2 = los teléfonos del
   registro en el marcador de esa llamada sin tutela (Tablas_Reporteria.Telefonos_Tutela) ni
   lista negra (Temporal.Omnic_Telefonos_Estado); el cliente sin ninguno permitido sale de la
   consulta (en el Excel se cuenta en Resumen). El Excel además pasa la lista de tutelas de los
   cargues (wolkvox_filtros) por el archivo final: nunca se entrega un teléfono bloqueado.
4. Alcance (bcrodriguez 20/11/2026: «coger todas las campañas que hemos cargado y que tienen
   MENSAJE CON TERCERO»): una campaña, una lista (En vivo › «Tipificación de estas campañas»)
   o todas las del filtro del Tablero (tipo, búsqueda y operación con dashboard_marcador._FILTRO).
   Con varias, la ventana de una llamada termina en la siguiente llamada con asesor del cliente
   ese día en cualquiera de ellas.
5. Observación en las de tercero (bcrodriguez 24/11/2026): el Excel de una tipificación de
   tercero (MENSAJE CON TERCERO, CONTACTO CON TERCERO…) y la hoja Llamadas del Excel completo
   traen ges_observacion (el asesor escribe el número al que llamó y el mensaje que dejó, o el
   número que le dio el tercero) y ges_explicacion (con quién habló). Los teléfonos con tutela o
   en lista negra que aparezcan en ese texto se tapan (tapar_prohibidos) y se revisa el archivo
   final. La consulta que se copia o va a Enviar no trae la observación.

Sin Flask ni base local: el cliente de BigQuery llega como parámetro.
"""

import io
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

import pytz
from google.cloud import bigquery

import contacto as ct
import dashboard_marcador as dm
import wolkvox_filtros as wf

TABLA_GESTIONES = f"{dm.PROJECT_ID}.MySql.qnt_GestionOportunidad"
TABLA_TUTELAS = f"{dm.PROJECT_ID}.Tablas_Reporteria.Telefonos_Tutela"
TABLA_TELEFONOS_ESTADO = f"{dm.PROJECT_ID}.Temporal.Omnic_Telefonos_Estado"
MAX_DIAS = 93          # como el Resultado de negocio del marcador (3 meses)
CACHE_HOY = 300        # periodo que incluye hoy: la gestión llega casi en vivo (MERGE cada 5–10 min)
CACHE_CERRADO = 3600
TOLERANCIA_MIN = 2     # la gestión puede quedar con reloj unos segundos antes del inicio de la llamada
SIN_TIPIFICAR = "Sin tipificar"
VACIO = "(vacío)"

MAX_CAMPANAS = 400     # lista de campañas (En vivo manda las que se ven en la lista)


class Alcance:
    """Qué campañas entran: una (campanas=("178782",)), una lista (las que se ven en En vivo) o
    todas las del filtro del Tablero (campanas vacía + tipo, buscar y operación como el Tablero,
    dashboard_marcador._FILTRO). bcrodriguez 20/11/2026: «coger todas las campañas que hemos
    cargado y que tienen MENSAJE CON TERCERO para cargarlos»."""

    def __init__(self, campanas=(), tipo: str = "", buscar: str = "", operacion: str = ""):
        campanas = tuple(sorted({str(c).strip() for c in campanas if str(c).strip()}))
        if any(not c.isdigit() or len(c) > 12 for c in campanas):
            raise ValueError("El ID de la campaña debe ser solo números.")
        if len(campanas) > MAX_CAMPANAS:
            raise ValueError(f"Máximo {MAX_CAMPANAS} campañas a la vez.")
        if tipo and tipo not in dm.TIPOS:
            raise ValueError("Tipo de campaña inválido.")
        self.campanas, self.tipo = campanas, tipo
        self.buscar = dm.normalizar_busqueda(buscar)
        self.grupos, self.operadores, self.sin_operacion, self.operacion = dm.leer_operacion(operacion)

    @property
    def una(self) -> str:
        """El ID si es una sola campaña sin más filtros; si no, ""."""
        return self.campanas[0] if len(self.campanas) == 1 else ""

    def clave(self) -> tuple:
        return (self.campanas, self.tipo, self.buscar, self.operacion)

    def describir(self) -> str:
        if len(self.campanas) == 1:
            base = f"la campaña {self.campanas[0]}"
        elif self.campanas:
            base = f"{len(self.campanas)} campañas ({', '.join(self.campanas[:8])}{'…' if len(self.campanas) > 8 else ''})"
        else:
            base = "todas las campañas del marcador"
        ops = [g.replace("_", " ").capitalize() for g in self.grupos] + list(self.operadores) + (
            ["sin operación"] if self.sin_operacion else [])
        extra = [f"tipo {self.tipo}" if self.tipo else "",
                 f"operación {', '.join(ops)}" if ops else "",
                 f"que contienen «{self.buscar}»" if self.buscar else ""]
        extra = [e for e in extra if e]
        return base + (f" ({', '.join(extra)})" if extra else "")

    def parametros(self, desde: date, hasta: date) -> list:
        return dm._parametros_filtro(desde, hasta, self.tipo, self.buscar, "", self.grupos, self.operadores,
                                     self.sin_operacion) + [
            bigquery.ArrayQueryParameter("campanas", "STRING", list(self.campanas))]


# Las filas de Campanas_Marcador del alcance: el filtro del Tablero (fechas, tipo, búsqueda,
# operación) y la lista de campañas (vacía = todas).
FILTRO_ALCANCE = dm._FILTRO + "\n      AND (IFNULL(ARRAY_LENGTH(@campanas), 0) = 0 OR CodCampanna IN UNNEST(@campanas))"

SQL_RESULTADOS = f"""
SELECT IFNULL(resultado, '(sin resultado)') AS resultado, ANY_VALUE(categoria) AS categoria,
       COUNT(*) AS registros, COUNT(DISTINCT NULLIF(TRIM(Info1), '')) AS clientes,
       COUNTIF(IFNULL(TRIM(Info1), '') IN ('', 'SENUELO')) AS sin_cliente,
       COUNT(DISTINCT CodCampanna) AS campanas, GROUPING(IFNULL(resultado, '(sin resultado)')) = 1 AS es_total
FROM (SELECT *, {dm._CATEGORIA_SQL} AS categoria FROM {dm.MARCADOR_SIN_REPETIDOS} WHERE {FILTRO_ALCANCE})
GROUP BY ROLLUP(IFNULL(resultado, '(sin resultado)'))
ORDER BY es_total, registros DESC"""

_FECHA_MOD = "SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod)"
_TEL = "RIGHT(REGEXP_REPLACE(IFNULL({}, ''), r'\\D', ''), 10)"
# El número al que se le marcó (bcrodriguez 30/11/2026: «las tipificaciones me deben traer el número
# al que se le marcó»): sale del nombre del audio de la llamada transferida
# (/var/spool/asterisk/monitor/AAAA/MM/DD/PREDICTIVO-<cliente>-<número>-<AAAAMMDD>-<skill>-<epoch>.WAV;
# el cliente puede traer guiones, CON_<uuid>, por eso se lee desde el final) o, en la doble vía,
# Doblevia-<AAAAMMDD>-<ext>-<número>-<hhmmss>.WAV. Del 24 al 29/11, de 73.488 llamadas a asesor:
# 66.032 sonaron al Telefono1 del registro, 6.072 al Telefono2, 1.288 a otro número (no está en
# el registro) y 96 sin número en el audio; 174 números marcados ya tienen tutela o lista negra
# (nunca se entregan: TAPADO en el informe, fuera en la base).
_AUDIO_NUMERO = ("COALESCE(REGEXP_EXTRACT(audio, r'(?i)-([0-9]+)-[0-9]{8}-[^-/]+-[0-9.]+[.]wav$'), "
                 "REGEXP_EXTRACT(audio, r'(?i)/Doblevia-[0-9]{8}-[^-/]+-([0-9]+)-[0-9]+[.]wav$'))")
_TEL_MARCADO = f"NULLIF({_TEL.format(_AUDIO_NUMERO)}, '')"

# Las llamadas que pasaron a asesor y la gestión que siguió a cada una (tip). LEAD sobre todo el
# alcance: con varias campañas, la ventana de una llamada termina en la siguiente llamada con
# asesor del cliente ese día en cualquiera de ellas (la gestión es de la llamada anterior).
# La gestión es de tercero (MENSAJE CON TERCERO / CONTACTO CON TERCERO…): solo esas traen la
# observación del asesor en los Excel.
_ES_TERCERO = ("STRPOS(UPPER(CONCAT(IFNULL(ges_resultadoPrincipal, ''), '|', IFNULL(ges_estadoContacto, ''))),"
               " 'TERCERO') > 0")

# GESTION_DE_LA_LLAMADA (bcrodriguez 30/11/2026: «me estás diciendo que el cliente está como NO
# CONTESTA pero en realidad está tipificado como LOCALIZADO SIN ACUERDO, RENUENTE»). Antes le tocaba
# la PRIMERA gestión de la ventana, y el asesor a veces guarda dos en la misma llamada: la 180335 del
# 30/11, llamada de 08:50:43 a 08:52:27 (104 s), NO CONTESTA a las 08:51:16 y LOCALIZADO SIN
# ACUERDO / RENUENTE a las 08:52:27, la misma asesora. Ahora:
#   1. Son de la llamada las gestiones desde 2 min antes de empezar hasta DESPUES_DE_COLGAR_MIN
#      después de colgar (Fecha_Llamada; si viene vacía, inicio + Tiempo_Hablado; si también,
#      inicio + SIN_FIN_MIN), nunca después de la siguiente llamada con asesor del cliente.
#   2. Entre ellas gana la del asesor que atendió (user_RBK = ges_userRbk: no la de otra persona
#      que lo gestionó al mismo tiempo por WhatsApp o en una entrante), luego la de mayor contacto
#      (titular > tercero > no contactado: un «NO CONTESTA» segundos después de un RENUENTE de una
#      llamada de 3 min es otra marcación) y, a igual contacto, la última (la corrección del
#      asesor: NO CONTESTA → EQUIVOCADO).
#   3. Sin ninguna ahí, la primera de la ventana amplia (hasta la siguiente llamada o el fin del
#      día), como antes: hay gestiones que llegan más tarde.
# Medido del 24 al 29/11 (73.488 llamadas con asesor, 54.436 con gestión; la consulta cuadra
# exacta con la regla hecha a mano en Python): cambian 135 llamadas (28 de no contactado a
# titular, 17 a tercero, 86 entre no contactados, 4 otras) y la última tipificación de 123 de
# 68.872 clientes × día. Mismo costo que antes (1,49 GB un día). Preferir además ges_canal =
# MARCADOR AUTOMATICO cambiaba solo 11 llamadas en la semana y subía cada lectura a 1,8 GB: no se lee.
DESPUES_DE_COLGAR_MIN = 3
SIN_FIN_MIN = 10
REGLA_GESTION = (f"A cada llamada le toca la gestión que el asesor guardó en ella: entre las del cliente desde "
                 f"{TOLERANCIA_MIN} min antes de empezar hasta {DESPUES_DE_COLGAR_MIN} min después de colgar, la del "
                 f"asesor que atendió y de mayor contacto (titular > tercero > no contactado); a igual contacto, la "
                 f"última (la corrección del asesor). Si no hay ninguna ahí, la primera hasta la siguiente llamada con "
                 f"asesor del cliente ese día o el fin del día. Sin ninguna = «{SIN_TIPIFICAR}».")


def orden_gestion(g: str, l: str, f: str = "f", usr: str = "usr", est: str = "est",
                  t: str = "t", cerca: str = "cerca", desde: str = "") -> str:
    """ORDER BY del ARRAY_AGG que elige la gestión de una llamada (GESTION_DE_LA_LLAMADA). g y l son
    los alias de la gestión y de la llamada; los demás, los nombres de sus columnas (la llamada
    trae t = inicio, cerca = hasta dónde la gestión es suya y usr = user_RBK; usr="" no mira quién
    la guardó). desde = columna de la llamada desde la que la gestión es suya, si el JOIN trae
    gestiones de antes (Destacadas); aquí el JOIN ya empieza TOLERANCIA_MIN antes del inicio."""
    de_ella = f"{g}.{f} < {l}.{cerca}" + (f" AND {g}.{f} >= {l}.{desde}" if desde else "")
    de_ella = f"({de_ella})"
    nivel = (f"CASE UPPER(TRIM({g}.{est})) WHEN 'CLIENTE CONTACTADO' THEN 3 "
             f"WHEN 'CONTACTO CON TERCERO' THEN 2 ELSE 1 END")
    mismo = (f"                            IF({de_ella}, IFNULL({g}.{usr} = {l}.{usr}, FALSE), FALSE) DESC,\n"
             if usr else "")
    return (f"{de_ella} DESC,\n"
            f"{mismo}"
            f"                            IF({de_ella}, {nivel}, 0) DESC,\n"
            f"                            IF({de_ella}, DATETIME_DIFF({l}.{t}, {g}.{f}, SECOND), "
            f"DATETIME_DIFF({g}.{f}, {l}.{t}, SECOND))")


def _sql_llamadas_tip(detalle: bool = False, observacion: bool = False) -> str:
    """CTE llam / g / tip (el agente del marcador y el usuario de la gestión van siempre).
    detalle=True (solo el Excel completo) agrega el día y, de la gestión, el detalle, el asesor
    que la dejó, el canal y su hora: más columnas de qnt_GestionOportunidad (sin partición: cada columna se
    lee entera), por eso la ventana y «Sacar clientes» no las piden.
    observacion=True (los Excel, bcrodriguez 24/11/2026) agrega, solo en las gestiones de
    tercero, la observación del asesor (el mensaje o el número que dejó) y la explicación (con
    quién habló): ~1,2 GB más por lectura.

    Cuál gestión le toca a cada llamada (bcrodriguez 30/11/2026): ver GESTION_DE_LA_LLAMADA."""
    g_ext = (",\n         ges_resultadoDetalle AS det, ges_userRbkName AS asesor, ges_canal AS canal" if detalle else "")
    if observacion:
        g_ext += (f",\n         IF({_ES_TERCERO}, ges_observacion, NULL) AS obs,"
                  f" IF({_ES_TERCERO}, ges_explicacion, NULL) AS expl")
    tip_ext = ", ANY_VALUE(l.dia) AS dia" if detalle else ""
    est_ext = ", g.det AS det, g.asesor AS asesor, g.canal AS canal, g.f AS f" if detalle else ""
    if observacion:
        est_ext += ", g.obs AS obs, g.expl AS expl"
    # id con orden fijo (jtortiz 04/12/2026): BigQuery no guarda un CTE, lo recalcula en cada lugar donde
    # se usa, y con ROW_NUMBER() OVER () sin ORDER BY cada vez numeraba distinto. Seguimiento une llam
    # dos veces (tip y acuerdos) y un acuerdo creado a las 14:01 quedó pegado a una llamada de 2 s de las
    # 10:12 (0035A00003XjzqEQAR, campaña 181117) que no tenía nada que ver: el id apuntaba a otra llamada.
    return f"""
WITH llam AS (
  SELECT ROW_NUMBER() OVER (ORDER BY cli, t, camp, seg, tel_m, agente, usuario, colgo, tel_a, tel_b) AS id,
         cli, camp, nombre, dia, t, seg, tel_a, tel_b, tel_m, agente, usr, usuario,
         COALESCE(IF(siguiente > t, siguiente, NULL), DATETIME(DATE_ADD(dia, INTERVAL 1 DAY))) AS fin,
         -- hasta dónde una gestión es de esta llamada: {DESPUES_DE_COLGAR_MIN} min después de colgar (sin pasar de la siguiente)
         LEAST(COALESCE(IF(siguiente > t, siguiente, NULL), DATETIME(DATE_ADD(dia, INTERVAL 1 DAY))),
               DATETIME_ADD(COALESCE(IF(colgo >= t, colgo, NULL), DATETIME_ADD(t, INTERVAL IFNULL(seg, {SIN_FIN_MIN} * 60) SECOND)),
                            INTERVAL {DESPUES_DE_COLGAR_MIN} MINUTE)) AS cerca
  FROM (
    SELECT TRIM(Info1) AS cli, CodCampanna AS camp, Nombre AS nombre, Fecha AS dia, {_FECHA_MOD} AS t,
           SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', Fecha_Llamada) AS colgo,
           SAFE_CAST(Tiempo_Hablado AS INT64) AS seg,
           NULLIF(TRIM(Agente), '') AS agente, NULLIF(TRIM(user_RBK), '') AS usr,
           -- usuario de EstaQ con que se atendió: viene aunque Agente llegue vacío (asesores que
           -- EstaQ no reporta como agentes: satélites, leads…; jtortiz 04/12/2026)
           NULLIF(TRIM(user), '') AS usuario,
           {_TEL.format('Telefono1')} AS tel_a, {_TEL.format('Telefono2')} AS tel_b,
           {_TEL_MARCADO} AS tel_m,
           LEAD({_FECHA_MOD}) OVER (PARTITION BY TRIM(Info1), Fecha ORDER BY {_FECHA_MOD}) AS siguiente
    FROM {dm.MARCADOR_SIN_REPETIDOS}
    WHERE {FILTRO_ALCANCE}
      AND resultado = @transferido
      AND IFNULL(TRIM(Info1), '') NOT IN ('', 'SENUELO')
      AND {_FECHA_MOD} IS NOT NULL)),
-- ges_fechaGestion ya está en hora Colombia (agentes.py), igual que FechaMod.
g AS (
  SELECT ID_ContactoSalesforce AS cli, ges_fechaGestion AS f,
         ges_resultadoPrincipal AS res, ges_estadoContacto AS est, NULLIF(TRIM(ges_userRbk), '') AS usr{g_ext}
  FROM `{TABLA_GESTIONES}`
  WHERE ges_fechaGestion >= DATETIME_SUB(DATETIME(@desde), INTERVAL {TOLERANCIA_MIN} MINUTE)
    AND ges_fechaGestion < DATETIME(DATE_ADD(@hasta, INTERVAL 1 DAY))
    AND ID_ContactoSalesforce IN (SELECT cli FROM llam)),
tip AS (
  SELECT l.id, ANY_VALUE(l.cli) AS cli, ANY_VALUE(l.camp) AS camp, ANY_VALUE(l.nombre) AS nombre,
         ANY_VALUE(l.t) AS t, ANY_VALUE(l.seg) AS seg, ANY_VALUE(l.tel_a) AS tel_a, ANY_VALUE(l.tel_b) AS tel_b,
         ANY_VALUE(l.tel_m) AS tel_m, ANY_VALUE(l.agente) AS agente, ANY_VALUE(l.usuario) AS usuario{tip_ext},
         ARRAY_AGG(IF(g.f IS NULL, NULL, STRUCT(g.res AS res, g.est AS est, g.usr AS usr{est_ext})) IGNORE NULLS
                   ORDER BY {orden_gestion("g", "l")} LIMIT 1)[SAFE_OFFSET(0)] AS gestion
  FROM llam l
  LEFT JOIN g ON g.cli = l.cli AND g.f >= DATETIME_SUB(l.t, INTERVAL {TOLERANCIA_MIN} MINUTE) AND g.f < l.fin
  GROUP BY l.id)"""


_SQL_LLAMADAS_TIP = _sql_llamadas_tip()

# Excel completo: una fila por llamada que pasó a asesor con su tipificación y el número al que se
# le marcó (leer_completo tapa los que tienen tutela o están en lista negra).
SQL_DETALLE = _sql_llamadas_tip(detalle=True, observacion=True) + """
SELECT dia AS fecha, FORMAT_DATETIME('%H:%M:%S', t) AS hora_llamada, camp AS campana_id, nombre AS campana,
       cli AS Contacto__c, tel_m AS telefono_marcado, agente, seg AS tiempo_hablado_seg, gestion IS NOT NULL AS tipificada,
       gestion.res AS resultado, gestion.det AS detalle, gestion.est AS estado,
       FORMAT_DATETIME('%H:%M:%S', gestion.f) AS hora_gestion, gestion.asesor AS asesor, gestion.canal AS canal,
       gestion.obs AS observacion, gestion.expl AS con_quien
FROM tip
ORDER BY fecha, campana_id, t"""

SQL_TIPIFICACION = _SQL_LLAMADAS_TIP + """
SELECT 'fila' AS nivel, gestion IS NOT NULL AS tipificada, gestion.res AS resultado, gestion.est AS estado,
       COUNT(*) AS llamadas, COUNT(DISTINCT cli) AS clientes, COUNT(DISTINCT camp) AS campanas,
       COUNTIF(seg IS NOT NULL) AS con_tiempo, IFNULL(SUM(seg), 0) AS segundos
FROM tip GROUP BY 2, 3, 4
UNION ALL
SELECT 'total', NULL, NULL, NULL, COUNT(*), COUNT(DISTINCT cli), COUNT(DISTINCT camp),
       COUNTIF(seg IS NOT NULL), IFNULL(SUM(seg), 0)
FROM tip"""


def _promedio(segundos, con_tiempo):
    return round(segundos / con_tiempo) if con_tiempo else None


def _pct(parte, total):
    return round(100.0 * parte / total, 1) if total else None


def armar(resultados, tipificacion) -> dict:
    """Respuesta de la ventana con las filas de SQL_RESULTADOS y SQL_TIPIFICACION (dicts).

    Puro: se puede probar con listas a mano."""
    total_res = next((r for r in resultados if r.get("es_total")), None) or {}
    resultados = [r for r in resultados if not r.get("es_total")]
    total_registros = sum(int(r["registros"] or 0) for r in resultados)
    filas_res = [{"resultado": r["resultado"], "categoria": r["categoria"] or "otro",
                  "registros": int(r["registros"] or 0), "clientes": int(r["clientes"] or 0),
                  "campanas": int(r.get("campanas") or 0),
                  "pct": _pct(int(r["registros"] or 0), total_registros)} for r in resultados]
    transferidas = next((r for r in resultados if r["resultado"] == dm.RESULTADO_TRANSFERIDO), None)

    total = next((t for t in tipificacion if t["nivel"] == "total"), None) or {}
    llamadas = int(total.get("llamadas") or 0)
    filas, sin = [], None
    for t in tipificacion:
        if t["nivel"] != "fila":
            continue
        fila = {"resultado": (t["resultado"] or VACIO) if t["tipificada"] else SIN_TIPIFICAR,
                "estado": (t["estado"] or VACIO) if t["tipificada"] else "",
                "tipificada": bool(t["tipificada"]),
                "llamadas": int(t["llamadas"] or 0), "clientes": int(t["clientes"] or 0),
                "campanas": int(t.get("campanas") or 0),
                "con_tiempo": int(t["con_tiempo"] or 0), "segundos": int(t["segundos"] or 0)}
        fila["promedio_seg"] = _promedio(fila["segundos"], fila["con_tiempo"])
        fila["pct"] = _pct(fila["llamadas"], llamadas)
        if fila["tipificada"]:
            filas.append(fila)
        else:
            sin = fila
    # Mayor primero; «Sin tipificar» siempre al final para que no tape las tipificaciones.
    filas.sort(key=lambda f: (-f["llamadas"], -f["clientes"], f["resultado"], f["estado"]))
    if sin:
        filas.append(sin)
    sin_llamadas = sin["llamadas"] if sin else 0
    segundos, con_tiempo = int(total.get("segundos") or 0), int(total.get("con_tiempo") or 0)
    return {
        "resultados": filas_res,
        "total_registros": total_registros,
        "campanas_marcaron": int(total_res.get("campanas") or 0),
        "asesor": {
            "llamadas": llamadas, "clientes": int(total.get("clientes") or 0),
            "campanas": int(total.get("campanas") or 0),
            "tipificadas": llamadas - sin_llamadas, "sin_tipificar": sin_llamadas,
            "pct_sin_tipificar": _pct(sin_llamadas, llamadas),
            "sin_cliente": int(transferidas["sin_cliente"] or 0) if transferidas else 0,
            "con_tiempo": con_tiempo, "segundos": segundos, "promedio_seg": _promedio(segundos, con_tiempo),
        },
        "tipificaciones": filas,
    }


def _leer(client, sql, params):
    job = client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params))
    return [dict(r) for r in job.result()]


def obtener_tipificacion(client, alcance: Alcance, desde: date, hasta: date, hoy: date,
                         refrescar: bool = False) -> dict:
    """Resultados y tipificación de las campañas del alcance entre desde y hasta (incluidos)."""
    params = alcance.parametros(desde, hasta)

    def calcular():
        with ThreadPoolExecutor(max_workers=2) as ex:
            f_res = ex.submit(_leer, client, SQL_RESULTADOS, params)
            f_tip = ex.submit(_leer, client, SQL_TIPIFICACION, params)
            datos = armar(f_res.result(), f_tip.result())
        datos["leido"] = datetime.now(pytz.timezone(ct.TZ)).strftime("%H:%M")
        return datos

    ttl = CACHE_HOY if hasta >= hoy else CACHE_CERRADO
    datos = ct._guardado(("tipificacion_marcador", alcance.clave(), desde, hasta), ttl, calcular, refrescar=refrescar)
    return {"campana": alcance.una, "alcance": alcance.describir(), "desde": desde.isoformat(),
            "hasta": hasta.isoformat(), **datos}


# ---------------------------------------------------------------------------
# Clientes de una tipificación: Excel, consulta y «Cargar en un Predictivo»
# ---------------------------------------------------------------------------

def _literal(texto) -> str:
    """Texto como literal de BigQuery: la consulta se copia a Marcador › Enviar, sin parámetros."""
    return "'" + str(texto).replace("\\", "\\\\").replace("'", "\\'").replace("\n", " ").replace("\r", " ") + "'"


def _valor_literal(p) -> str:
    """Un parámetro de BigQuery escrito como literal (STRING, DATE, BOOL o ARRAY<STRING>)."""
    if isinstance(p, bigquery.ArrayQueryParameter):
        return f"[{', '.join(_literal(v) for v in p.values)}]" if p.values else "ARRAY<STRING>[]"
    if p.type_ == "BOOL":
        return "TRUE" if p.value else "FALSE"
    if p.type_ == "DATE":
        return f"DATE '{p.value.isoformat()}'"
    return _literal(p.value)


def con_literales(sql: str, params: list) -> str:
    """La consulta con cada @parámetro cambiado por su valor escrito: así es la misma de la
    ventana (dashboard_marcador._FILTRO incluido) y se puede copiar a Marcador › Enviar.
    Una sola pasada (re.sub): lo que se escribe no se vuelve a revisar."""
    valores = {p.name: _valor_literal(p) for p in params}

    def cambiar(m):
        if m.group(1) not in valores:
            raise ValueError(f"Falta el parámetro @{m.group(1)}")
        return valores[m.group(1)]
    return re.sub(r"@(\w+)", cambiar, sql)


def _periodo(desde: date, hasta: date) -> str:
    return desde.strftime("%d/%m/%Y") if desde == hasta else f"{desde.strftime('%d/%m/%Y')} al {hasta.strftime('%d/%m/%Y')}"


def nombre_tipificacion(resultado: str, estado: str, sin_tipificar: bool) -> str:
    return SIN_TIPIFICAR if sin_tipificar else f"{resultado} / {estado}"


# ---------------------------------------------------------------------------
# Observación del asesor en las de tercero (bcrodriguez 24/11/2026: «MENSAJE CON TERCERO /
# CONTACTO CON TERCERO debería traer una columna que me diga el asesor cuál fue el mensaje o
# número en cada caso»). El asesor escribe ahí el teléfono al que llamó y lo que dejó
# («573… se deja mensaje con la hija»), a veces otro número: los que tienen tutela o están en
# lista negra se tapan antes de entregar el Excel (nunca se entrega un teléfono bloqueado).
# ---------------------------------------------------------------------------

TAPADO = "[número con tutela o lista negra]"
SQL_LISTA_NEGRA = f"SELECT DISTINCT telefono FROM `{TABLA_TELEFONOS_ESTADO}` WHERE lista_negra AND telefono IS NOT NULL"
_RX_NUMEROS = re.compile(r"\d+(?:[ .\-]\d+)*")   # «300 123 4567», «573001234567», «300-123-4567»


def es_tercero(resultado: str, estado: str, sin_tipificar: bool = False) -> bool:
    return not sin_tipificar and "TERCERO" in f"{resultado or ''}|{estado or ''}".upper()


def cargar_prohibidos(client) -> set:
    """Teléfonos con tutela (lista de los cargues) y en lista negra (Omnic_Telefonos_Estado),
    con las variantes de wolkvox_filtros.construir_blacklist. ErrorTutelas si falla: no se
    entrega el Excel."""
    bloqueados = wf.cargar_blacklist_tutelas(client)
    try:
        negra = [r["telefono"] for r in _leer(client, SQL_LISTA_NEGRA, [])]
    except Exception as exc:
        raise wf.ErrorTutelas(f"No fue posible consultar la lista negra: {exc}") from exc
    return bloqueados | wf.construir_blacklist(negra)


def _tramos_prohibidos(texto: str, bloqueados: set) -> list:
    """[(inicio, fin)] de los teléfonos bloqueados dentro del texto. Un número puede venir
    partido («300 123 4567») o pegado a otro: se prueban los pedazos seguidos de 7 a 12 dígitos
    y, en un bloque de más de 12 dígitos sin separar, cada tramo de 10."""
    tramos = []
    for grupo in _RX_NUMEROS.finditer(texto):
        partes = [(grupo.start() + m.start(), grupo.start() + m.end(), m.group())
                  for m in re.finditer(r"\d+", grupo.group())]
        i = 0
        while i < len(partes):
            hasta, digitos = None, ""
            for j in range(i, len(partes)):
                digitos += partes[j][2]
                if len(digitos) > 12:
                    break
                if len(digitos) >= 7 and wf.telefono_bloqueado(digitos, bloqueados):
                    hasta = j   # el más largo que esté bloqueado
            if hasta is not None:
                tramos.append((partes[i][0], partes[hasta][1]))
                i = hasta + 1
                continue
            bloque = partes[i][2]
            if len(bloque) > 12 and any(wf.telefono_bloqueado(bloque[k:k + 10], bloqueados)
                                        for k in range(len(bloque) - 9)):
                tramos.append((partes[i][0], partes[i][1]))
            i += 1
    return tramos


def tapar_prohibidos(texto, bloqueados: set) -> tuple:
    """(texto con cada teléfono bloqueado cambiado por TAPADO, cuántos se taparon)."""
    if texto is None or texto != texto:   # None o NaN
        return None, 0
    texto = str(texto)
    tramos = _tramos_prohibidos(texto, bloqueados)
    for ini, fin in reversed(tramos):
        texto = texto[:ini] + TAPADO + texto[fin:]
    return texto, len(tramos)


_ILEGALES_EXCEL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")   # openpyxl no los acepta (IllegalCharacterError)


def _texto_excel(texto):
    """Texto libre del asesor listo para una celda: sin caracteres de control y sin «=» al
    inicio (openpyxl lo escribiría como fórmula)."""
    if texto is None or texto != texto:
        return None
    texto = _ILEGALES_EXCEL.sub(" ", str(texto)).strip()
    return " " + texto if texto.startswith("=") else (texto or None)


def _tapar_filas(filas: list, bloqueados: set) -> int:
    """Tapa los teléfonos bloqueados de la observación de cada fila y revisa el resultado: si
    quedara uno, no se entrega (RuntimeError)."""
    tapados = 0
    for f in filas:
        if "con_quien" in f:
            f["con_quien"] = _texto_excel(f["con_quien"])
        if f.get("observacion"):
            f["observacion"], n = tapar_prohibidos(_texto_excel(f["observacion"]), bloqueados)
            tapados += n
    if any(f.get("observacion") and _tramos_prohibidos(f["observacion"], bloqueados) for f in filas):
        raise RuntimeError("La observación quedó con un teléfono con tutela o en lista negra: no se entrega. "
                           "Avisa a Analítica.")
    return tapados


def sql_clientes(alcance: Alcance, desde: date, hasta: date, resultado: str = "", estado: str = "",
                 sin_tipificar: bool = False, solo_con_telefono: bool = True, franja: tuple = None,
                 observacion: bool = False, resultados: tuple = (), clientes_de: tuple = ()) -> str:
    """Consulta (con los valores escritos) de los clientes del alcance que pasaron a asesor y cuya
    ÚLTIMA tipificación del periodo es esa: quien después quedó con otra no sale (ya no es de
    esa tipificación), y «Sin tipificar» es quien no tuvo ninguna llamada tipificada.

    franja = (inicio, fin) datetimes: solo cuentan las llamadas que empezaron en esa franja
    (correo de Sin tipificar por franja, sin_tipificar_correo.py). La gestión de cada llamada
    se sigue buscando hasta la siguiente llamada del cliente ese día, como en la ventana.

    observacion=True (solo el Excel de una tipificación de tercero, leer_clientes) agrega
    observacion y con_quien de la gestión. La consulta que se copia o va a Enviar no la trae:
    la observación puede tener teléfonos y allá no se tapan.

    resultados (Performance › Flujos, bcrodriguez 04/12/2026) = varias tipificaciones a la vez, solo por
    el resultado de la gestión (sin mirar el estado de contacto; SIN_TIPIFICAR también vale); si viene,
    manda sobre resultado / estado / sin_tipificar. clientes_de = IDs de campañas: solo los clientes que
    también tuvieron un registro en alguna de ellas en el periodo o los 7 días antes (los que llegaron
    por los pasos anteriores del flujo, no los de otras bases cargadas en la misma campaña)."""
    reales = [r for r in dict.fromkeys(str(x).strip() for x in resultados or ()) if r and r != SIN_TIPIFICAR]
    if resultados:
        partes = (["u.gestion IS NOT NULL AND u.gestion.res IN UNNEST(@resultados)"] if reales else []) + (
            ["u.gestion IS NULL"] if SIN_TIPIFICAR in resultados else [])
        if not partes:
            raise ValueError("Falta al menos una tipificación.")
        filtro = "(" + " OR ".join(f"({x})" for x in partes) + ")"
    else:
        filtro = ("u.gestion IS NULL" if sin_tipificar else
                  "u.gestion IS NOT NULL AND IFNULL(u.gestion.res, @vacio) = @resultado"
                  " AND IFNULL(u.gestion.est, @vacio) = @estado")
    previos = tuple(sorted({str(c).strip() for c in clientes_de or () if str(c).strip()}))
    if any(not c.isdigit() or len(c) > 12 for c in previos):
        raise ValueError("El ID de la campaña debe ser solo números.")
    if previos:
        filtro += (f"\n    AND cli IN (SELECT DISTINCT TRIM(Info1) FROM `{dm.TABLA_MARCADOR}`"
                   f" WHERE Fecha BETWEEN DATE_SUB(@desde, INTERVAL 7 DAY) AND @hasta AND CodCampanna IN UNNEST(@clientes_de))")
    solo_tel = "\nWHERE p.tels IS NOT NULL" if solo_con_telefono else ""
    cond = (f"t >= DATETIME '{franja[0]:%Y-%m-%d %H:%M:%S}' AND t < DATETIME '{franja[1]:%Y-%m-%d %H:%M:%S}'"
            if franja else "")
    en_franja, y_franja = (f"\n  WHERE {cond}", f" AND {cond}") if cond else ("", "")
    obs = ",\n       e.gestion.obs AS observacion, e.gestion.expl AS con_quien" if observacion else ""
    plantilla = (_sql_llamadas_tip(observacion=True) if observacion else _SQL_LLAMADAS_TIP) + f""",
-- Una fila por cliente: su última llamada tipificada del periodo (o la última, si ninguna lo fue).
ultima AS (
  SELECT cli, ARRAY_AGG(STRUCT(camp, nombre, t, seg, tel_a, tel_b, tel_m, agente, gestion)
                        ORDER BY gestion IS NOT NULL DESC, t DESC LIMIT 1)[OFFSET(0)] AS u
  FROM tip{en_franja} GROUP BY cli),
elegidos AS (
  SELECT cli, u.camp, u.nombre, u.t, u.seg, u.tel_a, u.tel_b, u.tel_m, u.agente, u.gestion FROM ultima WHERE {filtro}),
-- Agentes: el que atendió la llamada (Agente del marcador), el usuario que guardó la gestión
-- (ges_userRbk con el nombre que le da el marcador; si no aparece, el ID) y todos los que
-- atendieron al cliente en el periodo.
nombres_agente AS (
  SELECT usr, ANY_VALUE(agente) AS agente FROM llam WHERE usr IS NOT NULL AND agente IS NOT NULL GROUP BY usr),
agentes_cliente AS (
  SELECT cli, STRING_AGG(DISTINCT agente, ', ' ORDER BY agente) AS agentes
  FROM tip WHERE agente IS NOT NULL{y_franja} GROUP BY cli),
prohibidos AS (
  SELECT tel FROM (
    SELECT {_TEL.format('Telefono')} AS tel FROM `{TABLA_TUTELAS}`
    UNION DISTINCT
    SELECT {_TEL.format('telefono')} FROM `{TABLA_TELEFONOS_ESTADO}` WHERE lista_negra)
  WHERE tel IS NOT NULL AND tel != ''),
-- tel1 = el número al que se le marcó en esa llamada (el que contestó), luego los del registro.
tel_filas AS (
  SELECT e.cli, x AS tel, MIN(o) AS o
  FROM elegidos e, UNNEST([e.tel_m, e.tel_a, e.tel_b]) AS x WITH OFFSET o
  WHERE LENGTH(x) = 10
  GROUP BY 1, 2),
permitidos AS (
  SELECT tf.cli, ARRAY_AGG(tf.tel ORDER BY tf.o) AS tels
  FROM tel_filas tf LEFT JOIN prohibidos p ON p.tel = tf.tel
  WHERE p.tel IS NULL
  GROUP BY tf.cli)
SELECT e.cli AS Contacto__c, p.tels[SAFE_OFFSET(0)] AS tel1, p.tels[SAFE_OFFSET(1)] AS tel2,
       IF(pm.tel IS NULL, e.tel_m, NULL) AS telefono_marcado,
       IFNULL(e.gestion.res, @sin_tipificar) AS tipificacion, e.gestion.est AS estado_contacto,
       e.camp AS campana_origen, e.nombre AS campana_nombre,
       FORMAT_DATETIME('%Y-%m-%d %H:%M', e.t) AS llamada, e.seg AS tiempo_hablado_seg,
       e.agente AS agente_llamada, COALESCE(n.agente, e.gestion.usr) AS agente_gestion,
       a.agentes AS agentes_periodo{obs}
FROM elegidos e LEFT JOIN permitidos p ON p.cli = e.cli
LEFT JOIN prohibidos pm ON pm.tel = e.tel_m
LEFT JOIN nombres_agente n ON n.usr = e.gestion.usr
LEFT JOIN agentes_cliente a ON a.cli = e.cli{solo_tel}
ORDER BY campana_origen, llamada"""
    params = alcance.parametros(desde, hasta) + [
        bigquery.ScalarQueryParameter("vacio", "STRING", VACIO),
        bigquery.ScalarQueryParameter("resultado", "STRING", resultado),
        bigquery.ScalarQueryParameter("estado", "STRING", estado),
        bigquery.ScalarQueryParameter("sin_tipificar", "STRING", SIN_TIPIFICAR),
        bigquery.ArrayQueryParameter("resultados", "STRING", reales),
        bigquery.ArrayQueryParameter("clientes_de", "STRING", list(previos)),
    ]
    titulo = (" o ".join(dict.fromkeys(str(x).strip() for x in resultados if str(x).strip())) if resultados else
              nombre_tipificacion(resultado, estado, sin_tipificar)).replace("\n", " ").replace("\r", " ")
    if previos:
        titulo += f" (solo clientes que también estuvieron en {', '.join(previos)})"
    sin_tel = "; el cliente sin ninguno permitido no sale" if solo_con_telefono else ""
    cabeza = f"""-- Omnic › Tipificación: clientes de {alcance.describir()} ({_periodo(desde, hasta)}) que pasaron
-- a asesor ("{dm.RESULTADO_TRANSFERIDO}") y cuya última tipificación del periodo es: {titulo}
-- (a cada llamada le toca la gestión que el asesor guardó en ella: de 2 min antes a 3 min después de
-- colgar, la del asesor que atendió y de mayor contacto, a igual contacto la última; si después quedó con otra
-- tipificación, no sale). Una fila por cliente. telefono_marcado = el número al que se le marcó en esa
-- llamada (nombre del audio); tel1 = ese número y tel2 = otro del registro en el marcador, siempre sin
-- tutela ni lista negra (el marcado con tutela o lista negra no sale){sin_tel}."""
    return cabeza + con_literales(plantilla, params)


MESES = ["ENE", "FEB", "MAR", "ABR", "MAY", "JUN", "JUL", "AGO", "SEP", "OCT", "NOV", "DIC"]


def _origen(alcance: Alcance, separador: str) -> str:
    if len(alcance.campanas) == 1:
        return alcance.campanas[0]
    return f"{len(alcance.campanas)}{separador}CAMPANAS" if alcance.campanas else "TODAS"


def nombre_campana_sugerido(alcance: Alcance, resultado: str, estado: str, sin_tipificar: bool, hasta: date) -> str:
    """Nombre para la campaña nueva en Enviar (sin el prefijo del tipo, que pone el formulario)."""
    tip = SIN_TIPIFICAR.upper() if sin_tipificar else (resultado or VACIO).upper()
    return f"TIPIFICACION {tip} DE {_origen(alcance, ' ')} - {hasta.day} {MESES[hasta.month - 1]}"[:90]


def nombre_archivo(alcance: Alcance, resultado: str, sin_tipificar: bool, hasta: date) -> str:
    etiqueta = "SIN_TIPIFICAR" if sin_tipificar else re.sub(r"[^A-Za-z0-9]+", "_", resultado).strip("_")[:40]
    return f"tipificacion_{_origen(alcance, '_').lower()}_{etiqueta}_{hasta.isoformat()}.xlsx"


def leer_clientes(client, alcance: Alcance, desde: date, hasta: date, resultado: str, estado: str,
                  sin_tipificar: bool, franja: tuple = None) -> dict:
    """Clientes de la tipificación para el Excel: la misma consulta sin quitar a los que no tienen
    teléfono permitido (se cuentan aparte) y, al final, la lista de tutelas de los cargues sobre
    cada teléfono del archivo (ErrorTutelas si no se puede leer: no se entrega el Excel).
    En una tipificación de tercero trae la observación del asesor con los teléfonos con tutela
    o en lista negra tapados."""
    obs = es_tercero(resultado, estado, sin_tipificar)
    with ThreadPoolExecutor(max_workers=2) as ex:
        f_filas = ex.submit(_leer, client, sql_clientes(alcance, desde, hasta, resultado, estado, sin_tipificar,
                                                         solo_con_telefono=False, franja=franja, observacion=obs), [])
        f_bloq = ex.submit(cargar_prohibidos if obs else wf.cargar_blacklist_tutelas, client)
        filas, bloqueados = f_filas.result(), f_bloq.result()
    quitados = 0
    con_tel = []
    for f in filas:
        tels = []
        for k in ("tel1", "tel2"):
            if f.get(k) and wf.telefono_bloqueado(f[k], bloqueados):
                quitados += 1
            elif f.get(k):
                tels.append(f[k])
        f["tel1"], f["tel2"] = (tels + [None, None])[:2]
        if f.get("telefono_marcado") and wf.telefono_bloqueado(f["telefono_marcado"], bloqueados):
            f["telefono_marcado"] = None
        if f["tel1"]:
            con_tel.append(f)
    # Revisión final del archivo: 0 teléfonos con tutela (si no, no se entrega).
    if any(wf.telefono_bloqueado(f[k], bloqueados) for f in con_tel for k in ("tel1", "tel2", "telefono_marcado")
           if f.get(k)):
        raise RuntimeError("El archivo quedó con un teléfono con tutela: no se entrega. Avisa a Analítica.")
    tapados = _tapar_filas(con_tel, bloqueados) if obs else 0
    return {"filas": con_tel, "sin_telefono": len(filas) - len(con_tel), "quitados_revision": quitados,
            "observacion": obs, "tapados_observacion": tapados}


def excel_clientes(datos: dict, alcance: Alcance, desde: date, hasta: date, resultado: str, estado: str,
                   sin_tipificar: bool, periodo: str = "") -> bytes:
    """Excel con la hoja Clientes (lista para Marcador › Enviar: Contacto__c, tel1, tel2), Resumen
    y, si es de más de una campaña, Por campaña. periodo reemplaza el texto del periodo (franja)."""
    import pandas as pd
    from openpyxl.utils import get_column_letter
    columnas = ["Contacto__c", "tel1", "tel2", "telefono_marcado", "tipificacion", "estado_contacto",
                "campana_origen", "campana_nombre", "llamada", "tiempo_hablado_seg", "agente_llamada",
                "agente_gestion", "agentes_periodo"]
    obs = bool(datos.get("observacion"))
    if obs:
        columnas += ["observacion", "con_quien"]
    clientes = pd.DataFrame(datos["filas"], columns=columnas)
    filas_obs = [("Números tapados en la observación (tutela o lista negra)", datos.get("tapados_observacion", 0))] if obs else []
    resumen = pd.DataFrame([
        ("Campañas", alcance.describir()), ("Periodo", periodo or _periodo(desde, hasta)),
        ("Tipificación", nombre_tipificacion(resultado, estado, sin_tipificar)),
        ("Clientes en el archivo", len(clientes)),
        ("Sin teléfono permitido (tutela o lista negra): fuera del archivo", datos["sin_telefono"]),
        *filas_obs,
        ("", ""),
        ("Regla", "Clientes que pasaron a asesor (\"Predictivo - Contesto Agente\") y cuya última tipificación del "
                  "periodo es esta. Si después quedó con otra tipificación, no sale. Una fila por cliente."),
        ("Tipificación de cada llamada", REGLA_GESTION),
        ("Teléfonos", "telefono_marcado = el número al que se le marcó en esa llamada (sale del nombre del audio; "
                      "puede no ser el Telefono 1 del registro, o ni estar en él). tel1 = ese número y tel2 = otro "
                      "teléfono del registro en el marcador. Ninguno con tutela ni en lista negra: si el número "
                      "marcado los tiene, no sale y tel1 queda con otro del registro."),
        ("Agentes", "agente_llamada = quien atendió esa llamada en el marcador; agente_gestion = quien guardó la "
                    "gestión (tipificación); agentes_periodo = todos los que atendieron al cliente en el periodo."),
        *([("Observación", "observacion = lo que escribió el asesor en esa gestión (el número al que llamó y el mensaje "
                           "que dejó, o el número que le dio el tercero); con_quien = con quién habló (explicación de la "
                           f"gestión). Los teléfonos con tutela o en lista negra salen como {TAPADO}.")] if obs else []),
        ("Para cargarlo", "Marcador › Enviar › Excel: Telefono 1 = tel1, Telefono 2 = tel2 (Contacto__c va solo a Info 1)."),
    ], columns=["Dato", "Valor"])
    por_campana = None
    if len(alcance.campanas) != 1 and len(clientes):
        por_campana = (clientes.fillna({"campana_nombre": ""})
                       .groupby(["campana_origen", "campana_nombre"]).size()
                       .reset_index(name="clientes").sort_values("clientes", ascending=False))
    bio = io.BytesIO()
    with pd.ExcelWriter(bio, engine="openpyxl") as writer:
        clientes.to_excel(writer, sheet_name="Clientes", index=False)
        resumen.to_excel(writer, sheet_name="Resumen", index=False)
        ancho_col = {"Contacto__c": 22, "tel1": 13, "tel2": 13, "telefono_marcado": 17, "tipificacion": 28,
                     "estado_contacto": 24, "campana_origen": 15, "campana_nombre": 40, "llamada": 17,
                     "tiempo_hablado_seg": 18, "agente_llamada": 30, "agente_gestion": 30, "agentes_periodo": 50,
                     "observacion": 80, "con_quien": 22}
        anchos = [("Clientes", {get_column_letter(i): ancho_col.get(c, 15) for i, c in enumerate(columnas, start=1)}),
                  ("Resumen", {"A": 58, "B": 110})]
        if por_campana is not None:
            por_campana.to_excel(writer, sheet_name="Por campaña", index=False)
            anchos.append(("Por campaña", {"A": 15, "B": 50, "C": 10}))
        for nombre, ancho in anchos:
            hoja = writer.sheets[nombre]
            for col, w in ancho.items():
                hoja.column_dimensions[col].width = w
            hoja.freeze_panes = "A2"
    return bio.getvalue()


# ---------------------------------------------------------------------------
# Excel completo: todas las tipificaciones (bcrodriguez 23/11/2026: «que me deje descargar un
# Excel completo con todas las tipificaciones»)
# ---------------------------------------------------------------------------

MAX_FILAS_COMPLETO = 300_000   # un mes de todas las campañas son ~180.000 llamadas a asesor
NOMBRE_CATEGORIA = {"contestado": "Contestado", "maquina": "Máquina", "no_contesta": "No contesta",
                    "desconectado": "Desconectado", "pendiente": "Sin marcar todavía", "otro": "Otro"}


def leer_completo(client, alcance: Alcance, desde: date, hasta: date) -> dict:
    """Cada llamada que pasó a asesor con su tipificación (SQL_DETALLE) y todos los resultados del
    marcador (SQL_RESULTADOS) del alcance. Lee BigQuery cada vez (~3,7 GB): solo al descargar.
    Las de tercero traen la observación del asesor con los teléfonos bloqueados tapados."""
    params = alcance.parametros(desde, hasta)
    with ThreadPoolExecutor(max_workers=3) as ex:
        f_res = ex.submit(_leer, client, SQL_RESULTADOS, params)
        f_det = ex.submit(_leer, client, SQL_DETALLE, params)
        f_bloq = ex.submit(cargar_prohibidos, client)
        resultados, llamadas = f_res.result(), f_det.result()
        if len(llamadas) > MAX_FILAS_COMPLETO:
            raise ValueError(f"Son {len(llamadas):,} llamadas a asesor: más de {MAX_FILAS_COMPLETO:,}. "
                             "Pide menos días o menos campañas.".replace(",", "."))
        bloqueados = f_bloq.result()
    tapados = _tapar_filas(llamadas, bloqueados)
    tapados_marcado = tapar_marcados(llamadas, bloqueados)
    return {"resultados": resultados, "llamadas": llamadas, "tapados_observacion": tapados,
            "tapados_marcado": tapados_marcado}


def tapar_marcados(filas: list, bloqueados: set) -> int:
    """El número marcado con tutela o en lista negra sale como TAPADO (nunca se entrega) y se revisa
    el resultado. Devuelve cuántos se taparon."""
    tapados = 0
    for f in filas:
        tel = f.get("telefono_marcado")
        if tel and wf.telefono_bloqueado(tel, bloqueados):
            f["telefono_marcado"] = TAPADO
            tapados += 1
    if any(f.get("telefono_marcado") not in (None, TAPADO) and wf.telefono_bloqueado(f["telefono_marcado"], bloqueados)
           for f in filas):
        raise RuntimeError("El número marcado quedó con un teléfono con tutela o en lista negra: no se entrega. "
                           "Avisa a Analítica.")
    return tapados


def nombre_archivo_completo(alcance: Alcance, desde: date, hasta: date) -> str:
    fechas = hasta.isoformat() if desde == hasta else f"{desde.isoformat()}_a_{hasta.isoformat()}"
    return f"tipificaciones_{_origen(alcance, '_').lower()}_{fechas}.xlsx"


def tablas_completo(datos: dict) -> dict:
    """Las hojas del Excel completo como DataFrames (puro: se prueba con listas a mano)."""
    import pandas as pd
    cols = ["fecha", "hora_llamada", "campana_id", "campana", "Contacto__c", "telefono_marcado", "agente", "tiempo_hablado_seg",
            "tipificada", "resultado", "detalle", "estado", "hora_gestion", "asesor", "canal", "observacion", "con_quien"]
    ll = pd.DataFrame(datos["llamadas"], columns=cols)
    ll["tipificada"] = ll["tipificada"].fillna(False).astype(bool)
    ll["fecha"] = ll["fecha"].astype(str).str[:10]
    ll["tiempo_hablado_seg"] = pd.to_numeric(ll["tiempo_hablado_seg"], errors="coerce")
    for c in ("resultado", "detalle", "estado"):
        ll.loc[ll["tipificada"], c] = ll.loc[ll["tipificada"], c].fillna(VACIO)
    ll.loc[~ll["tipificada"], "resultado"] = SIN_TIPIFICAR
    total = len(ll)
    columnas = ["llamadas", "clientes", "campanas", "pct_llamadas", "tiempo_hablado_seg", "promedio_seg"]

    def resumir(por: list):
        if not total:
            return pd.DataFrame(columns=por + columnas)
        g = ll.fillna({c: "" for c in por}).groupby(por).agg(
            llamadas=("Contacto__c", "size"), clientes=("Contacto__c", "nunique"), campanas=("campana_id", "nunique"),
            con_tiempo=("tiempo_hablado_seg", "count"), tiempo_hablado_seg=("tiempo_hablado_seg", "sum")).reset_index()
        g["pct_llamadas"] = (100 * g["llamadas"] / total).round(1)
        g["promedio_seg"] = (g["tiempo_hablado_seg"] / g["con_tiempo"].where(g["con_tiempo"] > 0)).round()
        # «Sin tipificar» al final para que no tape las tipificaciones
        g["_sin"] = g["resultado"] == SIN_TIPIFICAR
        g.loc[g["_sin"], "estado"] = "Sin gestión después de la llamada"   # como la ventana
        g = g.sort_values(["_sin", "llamadas"], ascending=[True, False])
        return g[por + columnas]

    tipificacion = resumir(["resultado", "estado"])
    por_detalle = resumir(["resultado", "detalle", "estado"])
    res = armar(datos["resultados"], [])["resultados"]
    resultados = pd.DataFrame([{"resultado": r["resultado"], "grupo": NOMBRE_CATEGORIA.get(r["categoria"], "Otro"),
                                "registros": r["registros"], "pct_registros": r["pct"], "clientes": r["clientes"],
                                "campanas": r["campanas"]} for r in res],
                              columns=["resultado", "grupo", "registros", "pct_registros", "clientes", "campanas"])
    por_campana = None
    if ll["campana_id"].nunique() > 1:
        x = ll.assign(contactado=ll["estado"].fillna("").str.upper().eq("CLIENTE CONTACTADO"),
                      campana=ll["campana"].replace("", None))
        # una fila por ID aunque el marcador traiga el nombre vacío en algunas filas
        por_campana = x.groupby("campana_id").agg(
            campana=("campana", "first"), llamadas=("Contacto__c", "size"), clientes=("Contacto__c", "nunique"),
            tipificadas=("tipificada", "sum"), cliente_contactado=("contactado", "sum")).reset_index()
        por_campana["campana"] = por_campana["campana"].fillna("")
        por_campana["sin_tipificar"] = por_campana["llamadas"] - por_campana["tipificadas"]
        por_campana["pct_sin_tipificar"] = (100 * por_campana["sin_tipificar"] / por_campana["llamadas"]).round(1)
        por_campana = por_campana.sort_values("llamadas", ascending=False)
    return {"llamadas": ll.drop(columns=["tipificada"]), "tipificacion": tipificacion, "por_detalle": por_detalle,
            "resultados": resultados, "por_campana": por_campana, "total": total,
            "tipificadas": int(ll["tipificada"].sum()), "clientes": int(ll["Contacto__c"].nunique()),
            "segundos": int(ll["tiempo_hablado_seg"].sum() or 0), "con_tiempo": int(ll["tiempo_hablado_seg"].count()),
            "registros": int(resultados["registros"].sum()) if len(resultados) else 0}


TITULOS_COMPLETO = {
    "fecha": "Fecha", "hora_llamada": "Hora llamada", "campana_id": "ID campaña", "campana": "Campaña",
    "telefono_marcado": "Número marcado",
    "agente": "Agente (marcador)", "tiempo_hablado_seg": "Tiempo hablado (seg)", "resultado": "Tipificación",
    "detalle": "Detalle", "estado": "Estado del contacto", "hora_gestion": "Hora gestión",
    "asesor": "Asesor que tipificó", "canal": "Canal de la gestión",
    "observacion": "Observación del asesor (tercero)", "con_quien": "Con quién habló (tercero)",
    "llamadas": "Llamadas", "clientes": "Clientes",
    "campanas": "Campañas", "pct_llamadas": "% de las llamadas", "promedio_seg": "Promedio (seg)",
    "grupo": "Grupo", "registros": "Registros", "pct_registros": "% de los registros", "tipificadas": "Tipificadas",
    "sin_tipificar": "Sin tipificar", "pct_sin_tipificar": "% sin tipificar", "cliente_contactado": "Cliente contactado",
}


def excel_completo(datos: dict, alcance: Alcance, desde: date, hasta: date) -> bytes:
    """Excel con todas las tipificaciones: Resumen, Tipificación (resultado × estado, como la
    ventana), Por detalle, Llamadas (una fila por llamada que pasó a asesor), Resultados del
    marcador y, con varias campañas, Por campaña. Llamadas trae el número al que se le marcó
    (30/11/2026) y la observación de las de tercero el que escribió el asesor; los que tienen tutela
    o están en lista negra, tapados. Es un informe: para cargar clientes, el Excel de cada
    tipificación (tel1/tel2)."""
    import pandas as pd
    t = tablas_completo(datos)
    total, tip = t["total"], t["tipificadas"]
    resumen = pd.DataFrame([
        ("Campañas", alcance.describir()), ("Periodo", _periodo(desde, hasta)),
        ("Registros del marcador", t["registros"]),
        ("Llamadas que pasaron a asesor", total), ("Clientes", t["clientes"]),
        ("Tipificadas", tip), ("Sin tipificar", total - tip),
        ("% sin tipificar", round(100 * (total - tip) / total, 1) if total else None),
        ("Tiempo hablado total (min)", round(t["segundos"] / 60)),
        ("Llamadas sin tiempo hablado en el marcador", total - t["con_tiempo"]),
        ("Números tapados en la observación (tutela o lista negra)", datos.get("tapados_observacion", 0)),
        ("", ""),
        ("Regla", "Llamadas que pasaron a asesor (\"Predictivo - Contesto Agente\"). " + REGLA_GESTION),
        ("Hora llamada", "FechaMod del marcador (inicio de la llamada). El tiempo hablado viene vacío en algunas llamadas."),
        ("Resultados del marcador", "Filas de Campanas_Marcador sin las repetidas, todos los resultados (no solo los de asesor)."),
        ("Observación (tercero)", "En las tipificaciones de tercero (MENSAJE CON TERCERO, CONTACTO CON TERCERO…) la hoja "
                                  "Llamadas trae lo que escribió el asesor (el número al que llamó y el mensaje que dejó, "
                                  "o el número que le dio el tercero) y con quién habló. Los teléfonos con tutela o en "
                                  f"lista negra salen como {TAPADO}."),
        ("Números marcados con tutela o lista negra (tapados)", datos.get("tapados_marcado", 0)),
        ("Número marcado", "El número al que se le marcó en cada llamada (sale del nombre del audio de la llamada; puede no "
                           f"ser el Telefono 1 del registro). Los que tienen tutela o están en lista negra salen como {TAPADO}. "
                           "Para cargar clientes de una tipificación usa «Excel» de esa fila en la ventana de Tipificación "
                           "(tel1 = el número marcado, sin tutela ni lista negra)."),
    ], columns=["Dato", "Valor"])
    hojas = [("Resumen", resumen), ("Tipificación", t["tipificacion"]), ("Por detalle", t["por_detalle"]),
             ("Llamadas", t["llamadas"]), ("Resultados del marcador", t["resultados"])]
    if t["por_campana"] is not None:
        hojas.append(("Por campaña", t["por_campana"]))
    bio = io.BytesIO()
    with pd.ExcelWriter(bio, engine="openpyxl") as writer:
        for nombre, df in hojas:
            df = df.rename(columns=TITULOS_COMPLETO)
            df.to_excel(writer, sheet_name=nombre, index=False)
            hoja = writer.sheets[nombre]
            hoja.freeze_panes = "A2"
            for i, col in enumerate(df.columns, start=1):
                muestra = [len(str(col))] + [len(str(v)) for v in df[col].head(300).tolist()]
                ancho = 110 if (nombre == "Resumen" and i == 2) else min(max(10, max(muestra) + 2), 60)
                hoja.column_dimensions[hoja.cell(row=1, column=i).column_letter].width = ancho
    return bio.getvalue()
