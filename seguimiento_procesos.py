"""
seguimiento_procesos.py — Marcador › Seguimiento de procesos (jtortiz 03/12/2026): tres gráficas
hora a hora para seguir cómo van los procesos del día.

  1. SMS: clics por hora (Mensajeria.Omnic_SMS). La tabla NO trae la hora del clic: la hora es la
     del ENVÍO del SMS (Communication_Start_Date, 'dd/mm/aaaa hh:mm:ss'), así que se lee «clics de
     los SMS enviados a esa hora». COCOM llega a la tabla al día siguiente (Mensajeria_SMS se carga
     temprano con el día anterior): hoy casi solo hay Raptor. Raptor no trae clics salvo los SMS
     enviados desde Omnic (raptor_sms.actualizar_clics pone Clicks = 1). Los días sin COCOM en Omnic_SMS
     (el Colab dejó de cargarse el 04/12/2026) salen de Temporal.SmsInfobip (API de Infobip, sin clics) — ver SQL_SMS.
  2. IVR: «Efectiva Audio 1» (el cliente oyó el audio completo, dm.RESULTADOS_ESCUCHO) por fecha × hora
     de la llamada (FechaMod, la hora en que se marcó; Fecha_Llamada es el FIN y viene vacía en ~36 %),
     con los marcados de las campañas IVR (dm.TIPOS_IVR) para la tasa.
  3. Agentes: cada llamada que pasó a asesor («Predictivo - Contesto Agente») por agente × hora, con
     tres niveles (jtortiz 03/12/2026: «cierre es recaudo, acuerdos son acuerdos y contacto tipificado
     cliente contactado / titular contactado»):
       - contacto: la gestión que el asesor guardó en esa llamada (tipificacion_marcador, misma regla
         GESTION_DE_LA_LLAMADA) quedó «Cliente contactado» (titular), o la llamada generó un acuerdo;
       - acuerdo: un acuerdo del comité (contacto.sql_filas_acuerdo_comite, valor = cuota 1) creado
         desde TOLERANCIA_MIN antes de la llamada hasta ACUERDO_MIN después, sin pasar de la siguiente
         llamada con asesor del cliente; cada acuerdo va a UNA llamada (la última antes de crearse);
       - cierre: el cliente de ese acuerdo pagó (RegistroPagoProducto + MySql, mismos filtros de canal y
         entidad del Inicio) desde el día del acuerdo hasta PAGO_DIAS días después (o hoy).
     Los tres son anidados (cierre ⊂ acuerdo ⊂ contacto): la página los apila como tramos que no se
     repiten (solo contacto · acuerdo sin pago · cierre), así el largo de la barra = contactos.

Las campañas son las que En vivo lista con sus filtros (día, estado, tipo, calificación, creada por,
búsqueda): la página manda sus IDs (tipificacion_marcador.Alcance, máximo 400).

Costos: SMS ~100 MB por día del rango con Colab, ~250 MB por día sin Colab (lee el texto de la API de Infobip) (lee el texto para armar el mensaje de cada campaña); IVR ~5 MB por día; agentes ~1,5 GB por lectura (lee
MySql.qnt_GestionOportunidad, sin partición, como la tipificación): se lee solo cuando la persona
busca, nunca con temporizador. Caché 5 min con hoy, 1 h los periodos cerrados (contacto._guardado).

Sin Flask: el cliente de BigQuery llega como parámetro.
"""

import difflib
import re
from datetime import date, datetime, timedelta

import pytz
from google.cloud import bigquery

import contacto as ct
import dashboard_marcador as dm
import tipificacion_marcador as tm

TABLA_SMS = f"{ct.P}.Mensajeria.Omnic_SMS"
MAX_DIAS = 31
CACHE_HOY = 300
CACHE_CERRADO = 3600
ACUERDO_MIN = 90      # acuerdo creado hasta 90 min después de la llamada (como resultados_marcador.ACUERDO_GESTION_MIN)
PAGO_DIAS = 30        # pago hasta 30 días después del acuerdo (como resultados_marcador.VENTANA_PAGO)
DIAS_CLIC = 30        # SMS: días del Colab (el único con clics) para mejor hora y ranking
DIAS_RESULTADO = 3    # SMS: contacto / acuerdo / pago hasta 3 días después del SMS
MIN_ENVIADOS_RANKING = 2000
TOP_RANKING = 10
SIN_AGENTE = "(sin agente)"
DIAS_NOMBRE_AGENTE = 7   # dónde buscar el nombre de agente de un usuario cuando la llamada no lo trae
MAX_DETALLE_CELDA = 100  # contactos con su acuerdo/pago que trae cada celda agente × hora (clic en el número)
SIN_DATO = "(sin dato)"
EFECTIVA = dm.RESULTADOS_ESCUCHO[0]    # "Efectiva Audio 1"

REGLAS = {
    "sms": ("La hora es la del envío del SMS (la tabla no guarda la hora del clic). COCOM: si el día está en "
            "Omnic SMS (Colab), de ahí, con clics; si no, de la API de Infobip: todo lo de la cuenta QNT (portal y "
            "Omnic), un SMS por ID de mensaje, sin clics. Lo enviado con la cuenta Infobip de Valoro no se cuenta."),
    "sms_analisis": (f"Mejor hora y ranking: SMS entregados del Colab (el único con clics) en sus últimos {DIAS_CLIC} días hasta "
                     f"«Hasta»; la hora es la de inicio de la campaña, no la del envío de cada SMS. Ranking: campañas con "
                     f"{f'{MIN_ENVIADOS_RANKING:,}'.replace(',', '.')} SMS o más; «bajo la mediana» = menos clic que la mitad de las campañas. "
                     "Cansancio: teléfonos según cuántos SMS recibieron en los 7 días hasta «Hasta» (API de Infobip, un SMS "
                     "por ID de mensaje) y, del Colab, el % de clic por SMS según cuántos recibió el cliente esa semana."),
    "sms_resultado": (f"Clientes con SMS entregado en el periodo (Colab, Raptor y, los días sin Colab, la API de Infobip con el "
                      f"cliente buscado por teléfono en la intradía de hoy). Contacto, acuerdo (comité, cuota 1) y pago (mismos "
                      f"filtros del Inicio) desde el día del primer SMS de esa campaña hasta {DIAS_RESULTADO} días después. Un "
                      "cliente que recibió dos campañas cuenta en las dos; el total lo cuenta una vez. Que haya clic y pago "
                      "juntos no prueba que el SMS causó el pago."),
    "ivr": (f"«{EFECTIVA}» = el cliente oyó el audio completo. Hora = cuando se marcó (FechaMod). "
            "Las llamadas llegan a BigQuery con ~30 min de retraso."),
    "agentes": (f"Contacto = la gestión que el asesor guardó en la llamada quedó «Cliente contactado» (titular). "
                f"Acuerdo = acuerdo del comité creado hasta {ACUERDO_MIN} min después de la llamada (antes de la "
                f"siguiente llamada con asesor del cliente). Cierre = el cliente pagó desde el día del acuerdo hasta "
                f"{PAGO_DIAS} días después. Asesor con usuario (p. ej. Ana.Ardila) = EstaQ no trajo su nombre "
                f"de agente en la llamada; se muestra el usuario con que la atendió. " + tm.REGLA_GESTION),
}


def validar_periodo(desde: date, hasta: date, hoy: date) -> None:
    if hasta < desde:
        raise ValueError("La fecha final es anterior a la inicial.")
    if desde > hoy:
        raise ValueError("El periodo no puede empezar después de hoy.")
    if (hasta - desde).days + 1 > MAX_DIAS:
        raise ValueError(f"Máximo {MAX_DIAS} días a la vez.")


def _ttl(hasta: date, hoy: date) -> int:
    return CACHE_HOY if hasta >= hoy else CACHE_CERRADO


def _leer(client, sql, params):
    job = client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params))
    return [dict(r) for r in job.result()]


def _ahora() -> str:
    return datetime.now(pytz.timezone(ct.TZ)).strftime("%H:%M")


# ─── 1. SMS: clics por hora ────────────────────────────────────────────────
# Una fila por hora × plataforma × estado × quién envió: pocas filas, y la página filtra plataforma,
# estado y quién envió sin volver a BigQuery. La búsqueda (nombre o Id de la campaña) sí va en la consulta.
#
# COCOM sin Colab (jtortiz 15/12/2026: «mi compañera renunció, toca solo por la API; que funcione de los
# dos, del Colab o de la API»). Mensajeria_SMS (Colab) quedó en el 04/12/2026. Por cada día:
#   - si Omnic_SMS tiene COCOM de ese día (Colab) → Omnic_SMS, con sus clics;
#   - si no → Temporal.SmsInfobip (API de Infobip, cuenta QNT, sms_infobip_sync cada 5 min): TODO lo de la
#     cuenta, del portal de COCOM y de Omnic. Cada SMS una sola vez por message_id (la tabla trae algunas
#     filas repetidas del mismo message_id). Validado el 15/12/2026: del 24/11 al 04/12 los message_id
#     distintos de cada día son exactamente los SMS del Colab, y los estados cuadran uno a uno.
#     Campaña y usuario: los de SmsLog por message_id (lo enviado desde Omnic); lo del portal no trae
#     nombre: «Portal COCOM · lote <bulk_id>». Sin clics (los logs de Infobip no los traen).
#   El mismo teléfono puede recibir varios SMS a distintas horas: cuentan aparte (message_id distinto).
#   Solo QNT: SmsInfobip es la cuenta de QNT; lo de Valoro enviado desde Omnic no está ahí.
# Raptor: Omnic_SMS (cada hora); los días que Omnic_SMS aún no tiene Raptor, los de SmsLog (enviados
# desde Omnic, sin clics). SmsInfobip borra a los 90 días (DIAS_HISTORIA de infobip_sync).
TABLA_SMS_LOG = f"{ct.P}.Temporal.SmsLog"
TABLA_INFOBIP_QNT = f"{ct.P}.Temporal.SmsInfobip"
EN_VIVO = "en_vivo"
PORTAL_COCOM = "Portal COCOM"
_ES_RAPTOR = "REGEXP_CONTAINS(UPPER(IFNULL(Traffic_Source, '')), r'RAPTOR|RATOR')"
EN_COCOM_API = "('COCOM API', 'COCOM PORTAL')"   # = sms_cocom_api.EN_COCOM_API (COCOM copiado de la API a Omnic_SMS)

SQL_SMS = f"""
WITH dias_tabla AS (   -- 'COCOM' = días con Colab; lo cargado por sms_cocom_api ('COCOM API'/'PORTAL') no cuenta aquí
  SELECT DISTINCT Done_At AS dia,
         CASE WHEN {_ES_RAPTOR} THEN 'Raptor' WHEN Traffic_Source IN {EN_COCOM_API} THEN 'API' ELSE 'COCOM' END AS plataforma
  FROM `{TABLA_SMS}` WHERE Done_At BETWEEN @desde AND @hasta),
ya_api AS (   -- message_id que sms_cocom_api ya copió a Omnic_SMS (salen de ahí, no se repiten)
  SELECT DISTINCT Id_Mensaje_ AS message_id FROM `{TABLA_SMS}`
  WHERE Done_At BETWEEN @desde AND @hasta AND Traffic_Source IN {EN_COCOM_API} AND Id_Mensaje_ IS NOT NULL),
api AS (   -- COCOM por la API de Infobip: un SMS por message_id, solo días sin Colab y lo aún no copiado
  SELECT message_id, ANY_VALUE(bulk_id) AS bulk_id, MIN(sent_at) AS sent_at,
         ARRAY_AGG(estado ORDER BY fecha_actualizacion DESC LIMIT 1)[OFFSET(0)] AS estado, ANY_VALUE(texto) AS texto
  FROM `{TABLA_INFOBIP_QNT}`
  WHERE sent_at >= TIMESTAMP(@desde, '{ct.TZ}') AND sent_at < TIMESTAMP(DATE_ADD(@hasta, INTERVAL 1 DAY), '{ct.TZ}')
    AND DATE(sent_at, '{ct.TZ}') NOT IN (SELECT dia FROM dias_tabla WHERE plataforma = 'COCOM')
    AND message_id NOT IN (SELECT message_id FROM ya_api)
  GROUP BY 1),
log_api AS (   -- campaña y usuario de lo que salió desde Omnic
  SELECT message_id, ANY_VALUE(campana) AS campana, ANY_VALUE(usuario) AS usuario,
         ANY_VALUE(NULLIF(TRIM(plantilla), '')) AS plantilla
  FROM `{TABLA_SMS_LOG}`
  WHERE message_id IN (SELECT message_id FROM api)
  GROUP BY 1)
SELECT EXTRACT(HOUR FROM SAFE.PARSE_DATETIME('%d/%m/%Y %H:%M:%S', Communication_Start_Date)) AS hora,
       IF({_ES_RAPTOR}, 'Raptor', 'COCOM') AS plataforma,
       IFNULL(NULLIF(TRIM(Status), ''), '{SIN_DATO}') AS estado,
       IFNULL(NULLIF(TRIM(User_Name), ''), '{SIN_DATO}') AS usuario,
       IFNULL(NULLIF(TRIM(Communication_Name), ''), '{SIN_DATO}') AS campana,
       CAST(NULL AS DATE) AS dia_en_vivo,
       COUNT(*) AS enviados,
       COUNTIF(IFNULL(Clicks, 0) > 0) AS con_clic,
       CAST(IFNULL(SUM(Clicks), 0) AS INT64) AS clics,
       MIN(Text) AS texto_a, MAX(Text) AS texto_b
FROM `{TABLA_SMS}`
WHERE Done_At BETWEEN @desde AND @hasta
  AND (@buscar = '' OR STRPOS(UPPER(CONCAT(IFNULL(Communication_Name, ''), ' ', IFNULL(Id_campana, ''), ' ',
                                           IFNULL(Id_Mensaje_, ''))), @buscar) > 0)
GROUP BY 1, 2, 3, 4, 5, 6
UNION ALL
SELECT EXTRACT(HOUR FROM DATETIME(a.sent_at, '{ct.TZ}')) AS hora, 'COCOM' AS plataforma,
       IFNULL(INITCAP(NULLIF(TRIM(a.estado), '')), '{SIN_DATO}') AS estado,
       COALESCE(NULLIF(TRIM(l.usuario), ''), '{PORTAL_COCOM}') AS usuario,
       COALESCE(NULLIF(TRIM(l.campana), ''), CONCAT('{PORTAL_COCOM} · lote ', IFNULL(NULLIF(a.bulk_id, ''), '{SIN_DATO}'))) AS campana,
       DATE(a.sent_at, '{ct.TZ}') AS dia_en_vivo,
       COUNT(*) AS enviados, 0 AS con_clic, 0 AS clics,
       MIN(COALESCE(l.plantilla, a.texto)) AS texto_a, MAX(COALESCE(l.plantilla, a.texto)) AS texto_b
FROM api a LEFT JOIN log_api l USING (message_id)
WHERE @buscar = '' OR STRPOS(UPPER(CONCAT(IFNULL(l.campana, ''), ' ', IFNULL(a.bulk_id, ''))), @buscar) > 0
GROUP BY 1, 2, 3, 4, 5, 6
UNION ALL
SELECT EXTRACT(HOUR FROM DATETIME(fecha_envio, '{ct.TZ}')) AS hora, 'Raptor' AS plataforma,
       IFNULL(NULLIF(TRIM(resultado), ''), '{SIN_DATO}') AS estado,
       IFNULL(NULLIF(TRIM(usuario), ''), '{SIN_DATO}') AS usuario,
       IFNULL(NULLIF(TRIM(campana), ''), '{SIN_DATO}') AS campana,
       DATE(fecha_envio, '{ct.TZ}') AS dia_en_vivo,
       COUNT(*) AS enviados, 0 AS con_clic, 0 AS clics,
       MIN(COALESCE(NULLIF(TRIM(plantilla), ''), mensaje)) AS texto_a,
       MAX(COALESCE(NULLIF(TRIM(plantilla), ''), mensaje)) AS texto_b
FROM `{TABLA_SMS_LOG}`
WHERE DATE(fecha_envio, '{ct.TZ}') BETWEEN @desde AND @hasta
  AND (resultado = 'ENVIADO_RAPTOR' OR STARTS_WITH(IFNULL(bulk_id, ''), 'RAPTOR-'))
  AND DATE(fecha_envio, '{ct.TZ}') NOT IN (SELECT dia FROM dias_tabla WHERE plataforma = 'Raptor')
  AND (@buscar = '' OR STRPOS(UPPER(IFNULL(campana, '')), @buscar) > 0)
GROUP BY 1, 2, 3, 4, 5, 6"""


# ─── Texto del mensaje de cada campaña (jtortiz 04/12/2026: «que salgan los mensajes que se enviaron
# y su hora; al pasar el mouse por la gráfica también debería estar el mensaje») ───────────────────
# Omnic_SMS guarda el SMS ya personalizado (nombre del cliente, link corto único). Para no mostrar el
# SMS de un cliente se arma la plantilla: se comparan varios textos de la campaña (MIN y MAX de cada
# grupo) palabra a palabra y lo que cambia queda como {dato} o {link}. SmsLog ya trae la plantilla.
MAX_MUESTRAS = 12
DATO, LINK = "{dato}", "{link}"
_TOKEN = re.compile(r"https?://\S+|www\.\S+|\w+|\s+|[^\w\s]")
_URL = re.compile(r"^(https?://|www\.)", re.I)
_NOMBRE_INICIO = re.compile(r"^([^:]{0,40}:\s*)([A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ]+)?)(?=\s*[,:])")


def _hueco(tramo: list) -> str:
    return LINK if any(t == LINK or _URL.match(t) for t in tramo) else DATO


def plantilla_de(textos, enviados: int = 2) -> str:
    """Varios SMS de una misma campaña → el texto común con {dato}/{link} donde cambian. Puro.
    Si todos los SMS dicen lo mismo, ese es el mensaje. Si la campaña tiene UN solo SMS no hay con qué
    comparar: se tapan los links, los números largos y el nombre al inicio («COBRO DIRECTO: Andre, …»)."""
    unicos = list(dict.fromkeys(str(t).strip() for t in textos if t and str(t).strip()))[:MAX_MUESTRAS]
    if not unicos:
        return ""
    if len(unicos) == 1 and enviados > 1:
        return unicos[0]
    if len(unicos) == 1:
        t = re.sub(r"https?://\S+|www\.\S+", LINK, unicos[0])
        t = re.sub(r"\d{4,}", DATO, t)
        return _NOMBRE_INICIO.sub(lambda m: m.group(1) + DATO, t, count=1)
    base = _TOKEN.findall(unicos[0])
    for otro in unicos[1:]:
        b = _TOKEN.findall(otro)
        nuevo = []
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=base, b=b, autojunk=False).get_opcodes():
            if op == "equal":
                nuevo.extend(base[i1:i2])
                continue
            tramo = base[i1:i2] + b[j1:j2]
            if all(t.isspace() for t in tramo):
                nuevo.append(" ")
                continue
            h = _hueco(tramo)
            if nuevo and nuevo[-1] in (DATO, LINK):
                nuevo[-1] = LINK if LINK in (h, nuevo[-1]) else DATO
            else:
                nuevo.append(h)
        base = nuevo
    return "".join(base).strip()


# Último día con SMS (de los últimos 15): para decir por qué hoy sale vacío. Lee solo Done_At (casi gratis).
SQL_SMS_ULTIMO = f"""
SELECT MAX(Done_At) AS ultimo FROM `{TABLA_SMS}`
WHERE Done_At BETWEEN DATE_SUB(@hoy, INTERVAL 15 DAY) AND @hoy"""


def armar_sms(filas: list) -> dict:
    """Filas de SQL_SMS → {filas, plataformas, estados, usuarios, dias_en_vivo, mensajes}. Puro.
    dias_en_vivo = días que salen de SmsLog (aún no están en Omnic_SMS: sin clics);
    mensajes = {campaña: plantilla del texto enviado}."""
    salida, en_vivo, muestras, por_campana = [], set(), {}, {}
    for f in filas:
        if f.get("hora") is None:
            continue
        dia = f.get("dia_en_vivo")
        if dia:
            en_vivo.add(dia.isoformat() if hasattr(dia, "isoformat") else str(dia))
        campana = f.get("campana") or SIN_DATO
        muestras.setdefault(campana, []).extend([f.get("texto_a"), f.get("texto_b")])
        por_campana[campana] = por_campana.get(campana, 0) + int(f["enviados"] or 0)
        salida.append({"hora": int(f["hora"]), "plataforma": f["plataforma"], "estado": f["estado"],
                       "usuario": f["usuario"], "campana": campana, "enviados": int(f["enviados"] or 0),
                       "con_clic": int(f["con_clic"] or 0), "clics": int(f["clics"] or 0),
                       "fuente": EN_VIVO if dia else "tabla"})

    def opciones(campo):
        cuenta = {}
        for f in salida:
            cuenta[f[campo]] = cuenta.get(f[campo], 0) + f["enviados"]
        return [{"valor": k, "enviados": v} for k, v in sorted(cuenta.items(), key=lambda x: (-x[1], x[0]))]

    return {"filas": salida, "plataformas": opciones("plataforma"), "estados": opciones("estado"),
            "usuarios": opciones("usuario"), "dias_en_vivo": sorted(en_vivo),
            "mensajes": {c: plantilla_de(m, por_campana.get(c, 0)) for c, m in muestras.items()},
            "sin_hora": sum(int(f["enviados"] or 0) for f in filas if f.get("hora") is None)}


def obtener_sms(client, desde: date, hasta: date, hoy: date, buscar: str = "", refrescar: bool = False) -> dict:
    buscar = (buscar or "").strip().upper()[:80]
    params = [bigquery.ScalarQueryParameter("desde", "DATE", desde),
              bigquery.ScalarQueryParameter("hasta", "DATE", hasta),
              bigquery.ScalarQueryParameter("buscar", "STRING", buscar),
              bigquery.ScalarQueryParameter("hoy", "DATE", hoy)]

    def calcular():
        datos = armar_sms(_leer(client, SQL_SMS, params))
        ultimo = _leer(client, SQL_SMS_ULTIMO, params)
        datos["ultimo_dia"] = ultimo[0]["ultimo"].isoformat() if ultimo and ultimo[0]["ultimo"] else None
        datos["leido"] = _ahora()
        return datos

    datos = ct._guardado(("seguimiento_sms", desde, hasta, buscar), _ttl(hasta, hoy), calcular, refrescar=refrescar)
    return {"desde": desde.isoformat(), "hasta": hasta.isoformat(), "regla": REGLAS["sms"], **datos}


# ─── 2. IVR: Efectiva Audio 1 por fecha × hora ─────────────────────────────
_HORA_LLAMADA = "SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod)"

# Una fila por fecha × hora × campaña: armar_ivr suma la celda y guarda de qué IVR salió cada efectiva
# (jtortiz 04/12/2026: «al pasar el mouse por la barra me debería decir de qué IVR fue»). Mismas columnas
# que antes (CodCampanna ya se leía), así que no lee más GB.
SQL_IVR = f"""
SELECT Fecha AS fecha, EXTRACT(HOUR FROM t) AS hora, CAST(CodCampanna AS STRING) AS campana,
       COUNTIF(resultado = @efectiva) AS efectiva,
       COUNTIF(categoria != 'pendiente') AS marcados
FROM (SELECT *, {dm._CATEGORIA_SQL} AS categoria, {_HORA_LLAMADA} AS t
      FROM {dm.MARCADOR_SIN_REPETIDOS}
      WHERE {tm.FILTRO_ALCANCE} AND Tipo IN UNNEST(@tipos_ivr))
WHERE t IS NOT NULL AND categoria != 'pendiente'
GROUP BY 1, 2, 3
ORDER BY 1, 2, 3"""


def armar_ivr(filas: list) -> dict:
    """Filas de SQL_IVR (fecha × hora × campaña) → {celdas, fechas, horas, total}. Cada celda (fecha × hora)
    trae `campanas`: [{id, efectiva, marcados}] de mayor a menor efectiva. Puro."""
    por_celda = {}
    for f in filas:
        if f.get("hora") is None:
            continue
        fecha = f["fecha"].isoformat() if hasattr(f["fecha"], "isoformat") else str(f["fecha"])
        c = por_celda.setdefault((fecha, int(f["hora"])),
                                 {"fecha": fecha, "hora": int(f["hora"]), "efectiva": 0, "marcados": 0, "campanas": []})
        efectiva, marcados = int(f.get("efectiva") or 0), int(f.get("marcados") or 0)
        c["efectiva"] += efectiva
        c["marcados"] += marcados
        c["campanas"].append({"id": str(f.get("campana") or "—"), "efectiva": efectiva, "marcados": marcados})
    celdas = sorted(por_celda.values(), key=lambda c: (c["fecha"], c["hora"]))
    for c in celdas:
        c["campanas"].sort(key=lambda x: (-x["efectiva"], -x["marcados"], x["id"]))
    fechas = sorted({c["fecha"] for c in celdas})
    horas = sorted({c["hora"] for c in celdas})
    total = {"efectiva": sum(c["efectiva"] for c in celdas), "marcados": sum(c["marcados"] for c in celdas)}
    return {"celdas": celdas, "fechas": fechas, "horas": horas, "total": total}


def obtener_ivr(client, alcance: "tm.Alcance", desde: date, hasta: date, hoy: date, refrescar: bool = False) -> dict:
    params = alcance.parametros(desde, hasta) + [bigquery.ScalarQueryParameter("efectiva", "STRING", EFECTIVA)]

    def calcular():
        datos = armar_ivr(_leer(client, SQL_IVR, params))
        datos["leido"] = _ahora()
        return datos

    datos = ct._guardado(("seguimiento_ivr", alcance.clave(), desde, hasta), _ttl(hasta, hoy), calcular,
                         refrescar=refrescar)
    return {"desde": desde.isoformat(), "hasta": hasta.isoformat(), "regla": REGLAS["ivr"], **datos}


# ─── 3. Agentes: contacto, acuerdo y cierre por agente × hora ──────────────
def sql_agentes(desde: date) -> str:
    """Las llamadas con asesor y su gestión (tipificacion_marcador: CTE llam / g / tip) + el acuerdo
    que generó cada una + el pago de ese acuerdo, sumado por agente × hora."""
    pago_desde = desde.isoformat()
    return tm._SQL_LLAMADAS_TIP + f""",
-- Nombre de agente de cada usuario de EstaQ (últimos {DIAS_NOMBRE_AGENTE} días, todas las campañas): a
-- algunos asesores EstaQ a veces sí y a veces no les trae el nombre; sin esto salían dos veces
-- («Erika Paola Patino Martinez» y «Erika.Patino»). Solo lee las columnas user y Agente.
nombre_usuario AS (
  SELECT TRIM(user) AS usuario, ARRAY_AGG(TRIM(Agente) ORDER BY Fecha DESC LIMIT 1)[OFFSET(0)] AS agente
  FROM `{dm.TABLA_MARCADOR}`
  WHERE Fecha BETWEEN DATE_SUB(@desde, INTERVAL {DIAS_NOMBRE_AGENTE} DAY) AND @hasta
    AND NULLIF(TRIM(user), '') IS NOT NULL AND NULLIF(TRIM(Agente), '') IS NOT NULL
  GROUP BY 1
),
acu AS (
  SELECT ROW_NUMBER() OVER (ORDER BY Contacto__c, Momento, Fecha, Vr_Cuota_1__c) AS n,   -- orden fijo, como llam.id
         Contacto__c AS c, SAFE_CAST(Fecha AS DATE) AS fecha,
         IFNULL(Vr_Cuota_1__c, 0) AS valor, Momento AS creado
  FROM ({ct.sql_filas_acuerdo_comite(date(desde.year, 1, 1), con_momento=True)})
  WHERE {ct._sql_con_meta_dia('Fecha', 'Operado_Por__c')}
    AND SAFE_CAST(Fecha AS DATE) BETWEEN @desde AND DATE_ADD(@hasta, INTERVAL 1 DAY)
    AND Contacto__c IN (SELECT cli FROM llam)
),
-- Cada acuerdo, a UNA llamada con asesor del cliente: la última que empezó antes de crearse (con
-- tolerancia), si el acuerdo se creó hasta {ACUERDO_MIN} min después y antes de la siguiente llamada.
acu_l AS (
  SELECT a.n, a.c, a.fecha, a.valor, a.creado, l.id
  FROM acu a
  JOIN llam l ON l.cli = a.c
    AND a.creado >= DATETIME_SUB(l.t, INTERVAL {tm.TOLERANCIA_MIN} MINUTE)
    AND a.creado < LEAST(l.fin, DATETIME_ADD(l.t, INTERVAL {ACUERDO_MIN} MINUTE))
  QUALIFY ROW_NUMBER() OVER (PARTITION BY a.n ORDER BY l.t DESC) = 1
),
llam_acu AS (
  SELECT id, ANY_VALUE(c) AS c, MIN(fecha) AS fa, COUNT(*) AS acuerdos, SUM(valor) AS valor, MIN(creado) AS creado
  FROM acu_l GROUP BY id
),
prod AS (
  SELECT Oportunidad_Producto__c FROM `{ct.P}.Tablas_Reporteria.reporteMes` WHERE Catalogo_Entidad > 0 GROUP BY 1
),
pag AS (
  SELECT a.Contacto__c AS c, SAFE_CAST(SUBSTR(a.Fecha_Pago__c, 1, 10) AS DATE) AS f,
         CAST(IFNULL(a.Valor_Pago_Producto, 0) AS FLOAT64) AS v
  FROM ({ct.sql_registro_pago_producto(pago_desde)}) a
  JOIN prod ON prod.Oportunidad_Producto__c = a.Oportunidad_Producto__c
  WHERE (LOWER(a.Canal__c) NOT IN (SELECT LOWER(Canal_Pago) FROM `{ct.P}.Produccion.Canal_Pagos_Excluir_Tableros`)
         OR a.Canal__c IS NULL)
    AND a.Contacto__c IN (SELECT c FROM llam_acu)
),
llam_pag AS (
  SELECT x.id, SUM(p.v) AS recaudo, COUNT(*) AS pagos, MIN(p.f) AS primer_pago
  FROM llam_acu x
  JOIN pag p ON p.c = x.c AND p.v > 0 AND p.f BETWEEN x.fa AND DATE_ADD(x.fa, INTERVAL {PAGO_DIAS} DAY)
  GROUP BY x.id
)
-- Sin nombre de agente en la llamada: el nombre de ese usuario en otras llamadas; si EstaQ nunca se lo
-- trae (no lo reporta como agente), su usuario de EstaQ.
SELECT COALESCE(t.agente, nu.agente, t.usuario, '{SIN_AGENTE}') AS agente, EXTRACT(HOUR FROM t.t) AS hora,
       DATE(t.t) AS fecha,   -- Tendencia por día (jtortiz 09/12/2026); armar_agentes junta los días en agente × hora
       COUNT(*) AS llamadas,
       COUNTIF({ct.sql_contactado('t.gestion.est')} OR a.id IS NOT NULL) AS contactos,
       COUNTIF(a.id IS NOT NULL) AS acuerdos,
       ROUND(IFNULL(SUM(a.valor), 0)) AS valor_acuerdos,
       COUNTIF(p.id IS NOT NULL) AS cierres,
       ROUND(IFNULL(SUM(p.recaudo), 0)) AS recaudo,
       COUNTIF(t.gestion IS NULL) AS sin_tipificar,
       -- Detalle de la celda (jtortiz 04/12/2026: «que me muestre de dónde viene ese acuerdo, de cuánto, de
       -- qué cliente» al hacer clic en el número): cada llamada que contó como contacto, con su acuerdo y
       -- su pago. Primero las que pagaron y las de acuerdo (por si se corta en {MAX_DETALLE_CELDA}).
       ARRAY_AGG(IF({ct.sql_contactado('t.gestion.est')} OR a.id IS NOT NULL, STRUCT(
           t.cli AS cliente, t.nombre AS nombre, CAST(t.camp AS STRING) AS campana,
           FORMAT_DATETIME('%Y-%m-%d %H:%M', t.t) AS llamada, t.seg AS segundos,
           t.gestion.res AS resultado, t.gestion.est AS estado,
           IFNULL(a.acuerdos, 0) AS acuerdos, ROUND(IFNULL(a.valor, 0)) AS valor_acuerdo,
           FORMAT_DATETIME('%Y-%m-%d %H:%M', a.creado) AS acuerdo_creado, CAST(a.fa AS STRING) AS acuerdo_fecha,
           IFNULL(p.pagos, 0) AS pagos, ROUND(IFNULL(p.recaudo, 0)) AS recaudo,
           CAST(p.primer_pago AS STRING) AS primer_pago,
           -- teléfonos de la llamada (reimpacto «Acuerdo sin pago»; ya los lee llam, no suma GB)
           t.tel_m AS tel_marcado, t.tel_a AS tel_registro, t.tel_b AS tel_otro), NULL) IGNORE NULLS
         ORDER BY IFNULL(p.pagos, 0) DESC, IFNULL(a.acuerdos, 0) DESC, t.t LIMIT {MAX_DETALLE_CELDA}) AS detalle
FROM tip t
LEFT JOIN llam_acu a ON a.id = t.id
LEFT JOIN llam_pag p ON p.id = t.id
LEFT JOIN nombre_usuario nu ON nu.usuario = t.usuario
GROUP BY 1, 2, 3"""


CAMPOS_AGENTE = ("llamadas", "contactos", "acuerdos", "valor_acuerdos", "cierres", "recaudo", "sin_tipificar")


def _detalle_llamada(d: dict) -> dict:
    """Un elemento de `detalle` de sql_agentes → dict con números enteros. Puro."""
    d = dict(d)
    for k in ("segundos", "acuerdos", "valor_acuerdo", "pagos", "recaudo"):
        d[k] = int(d.get(k) or 0)
    return d


def _orden_detalle(d: dict) -> tuple:
    """Mismo orden que el ARRAY_AGG de sql_agentes: primero los que pagaron y los de acuerdo."""
    return (-d["pagos"], -d["acuerdos"], d.get("llamada") or "")


def armar_agentes(filas: list) -> dict:
    """Filas de sql_agentes (agente × hora × fecha) → {celdas (agente × hora, los días juntos), agentes
    (ordenados por contactos), horas, total, por_dia}. Puro.
    Cada fila trae hasta MAX_DETALLE_CELDA llamadas de su día; al juntar los días se reordenan y se
    dejan las MAX_DETALLE_CELDA primeras: el mismo detalle que daba la consulta sin la fecha."""
    por_celda, por_agente, por_dia = {}, {}, {}
    for f in filas:
        if f.get("hora") is None:
            continue
        agente, h = f["agente"] or SIN_AGENTE, int(f["hora"])
        c = por_celda.setdefault((agente, h), {"agente": agente, "hora": h, **{k: 0 for k in CAMPOS_AGENTE}, "detalle": []})
        valores = {k: int(f.get(k) or 0) for k in CAMPOS_AGENTE}
        for k in CAMPOS_AGENTE:
            c[k] += valores[k]
        c["detalle"].extend(_detalle_llamada(d) for d in (f.get("detalle") or []))
        a = por_agente.setdefault(agente, {"agente": agente, **{k: 0 for k in CAMPOS_AGENTE}})
        for k in CAMPOS_AGENTE:
            a[k] += valores[k]
        fecha = f.get("fecha")
        if fecha is not None:
            fecha = fecha.isoformat() if hasattr(fecha, "isoformat") else str(fecha)
            d = por_dia.setdefault(fecha, {"fecha": fecha, **{k: 0 for k in CAMPOS_AGENTE}})
            for k in CAMPOS_AGENTE:
                d[k] += valores[k]
    celdas = list(por_celda.values())
    for c in celdas:
        c["detalle"] = sorted(c["detalle"], key=_orden_detalle)[:MAX_DETALLE_CELDA]
    # Los que más contactos tuvieron arriba; «(sin agente)» siempre al final.
    agentes = sorted(por_agente.values(),
                     key=lambda a: (a["agente"] == SIN_AGENTE, -a["contactos"], -a["llamadas"], a["agente"]))
    total = {k: sum(a[k] for a in agentes) for k in CAMPOS_AGENTE}
    return {"celdas": celdas, "agentes": agentes, "horas": sorted({c["hora"] for c in celdas}), "total": total,
            "por_dia": [por_dia[k] for k in sorted(por_dia)]}


def obtener_agentes(client, alcance: "tm.Alcance", desde: date, hasta: date, hoy: date,
                    refrescar: bool = False) -> dict:
    params = alcance.parametros(desde, hasta)

    def calcular():
        datos = armar_agentes(_leer(client, sql_agentes(desde), params))
        datos["leido"] = _ahora()
        return datos

    datos = ct._guardado(("seguimiento_agentes_v2", alcance.clave(), desde, hasta), _ttl(hasta, hoy), calcular,
                         refrescar=refrescar)
    return {"desde": desde.isoformat(), "hasta": hasta.isoformat(), "regla": REGLAS["agentes"], **datos}


# ─── 4. ¿El SMS está funcionando? (jtortiz 15/12/2026) ─────────────────────────────────────────
# Cuatro piezas para decidir sobre los envíos de SMS:
#   - hora: % de clic por hora (mejor hora para enviar);
#   - ranking: campañas y textos con más y menos clic (mediana para la alerta);
#   - cansancio: teléfonos según cuántos SMS recibieron en la semana (API de Infobip) y el clic por SMS de
#     cada grupo (Colab);
#   - resultado: qué consiguió cada campaña: de sus clientes, cuántos tuvieron contacto, acuerdo o pago en
#     los DIAS_RESULTADO días siguientes al SMS (también sin Colab: teléfono → cliente con la intradía).
# Los clics solo vienen del Colab (Mensajeria_SMS → Omnic_SMS), que quedó en el 04/12/2026: hora, ranking y
# el clic del cansancio usan los últimos DIAS_CLIC días que el Colab tenga hasta «Hasta», y lo dicen.
# En el Colab la hora es la de INICIO de la campaña (Communication_Start_Date), no la del envío de cada SMS.
_NO_COLAB = "('RAPTOR PORTAL', 'RAPTOR API', 'COCOM API', 'COCOM PORTAL')"   # = sms_omnic.NO_COLAB
_ES_COLAB = f"IFNULL(Traffic_Source, '') NOT IN {_NO_COLAB}"
TABLA_COLAB = f"{ct.P}.Mensajeria.Mensajeria_SMS"
_HORA_COLAB = "EXTRACT(HOUR FROM SAFE.PARSE_DATETIME('%d/%m/%Y %H:%M:%S', Communication_Start_Date))"
_GRUPO_N = ("CASE WHEN n = 1 THEN '1' WHEN n = 2 THEN '2' WHEN n = 3 THEN '3' WHEN n <= 5 THEN '4-5' "
            "WHEN n <= 9 THEN '6-9' ELSE '10+' END")
GRUPOS_N = ["1", "2", "3", "4-5", "6-9", "10+"]

# Último día del Colab hasta «Hasta»: metadatos de las particiones de Mensajeria_SMS (no lee la tabla).
SQL_ULTIMO_COLAB = f"""
SELECT MAX(PARSE_DATE('%Y%m%d', partition_id)) AS ultimo
FROM `{ct.P}.Mensajeria.INFORMATION_SCHEMA.PARTITIONS`
WHERE table_name = 'Mensajeria_SMS' AND REGEXP_CONTAINS(partition_id, r'^[0-9]{{8}}$') AND total_rows > 0
  AND PARSE_DATE('%Y%m%d', partition_id) <= @hasta"""

SQL_HORA_CLIC = f"""
SELECT {_HORA_COLAB} AS hora, COUNT(*) AS enviados, COUNTIF(IFNULL(Clicks, 0) > 0) AS con_clic
FROM `{TABLA_SMS}`
WHERE Done_At BETWEEN @d1 AND @d2 AND {_ES_COLAB} AND Status = 'Delivered'
GROUP BY 1 HAVING hora IS NOT NULL ORDER BY 1"""

SQL_RANKING = f"""
SELECT IFNULL(NULLIF(TRIM(Communication_Name), ''), '{SIN_DATO}') AS campana, COUNT(*) AS enviados,
       COUNTIF(IFNULL(Clicks, 0) > 0) AS con_clic, MIN(Done_At) AS primero, MAX(Done_At) AS ultimo,
       MIN(Text) AS texto_a, MAX(Text) AS texto_b
FROM `{TABLA_SMS}`
WHERE Done_At BETWEEN @d1 AND @d2 AND {_ES_COLAB} AND Status = 'Delivered'
GROUP BY 1 HAVING enviados >= @minimo"""

# Teléfonos según SMS recibidos en los 7 días hasta «Hasta» (API de Infobip: todo lo de la cuenta QNT).
SQL_FRECUENCIA = f"""
WITH s AS (
  SELECT destino, COUNT(DISTINCT message_id) AS n FROM `{TABLA_INFOBIP_QNT}`
  WHERE sent_at >= TIMESTAMP(DATE_SUB(@hasta, INTERVAL 6 DAY), '{ct.TZ}')
    AND sent_at < TIMESTAMP(DATE_ADD(@hasta, INTERVAL 1 DAY), '{ct.TZ}') AND destino IS NOT NULL
  GROUP BY 1)
SELECT {_GRUPO_N} AS grupo, COUNT(*) AS telefonos, SUM(n) AS sms FROM s GROUP BY 1"""

# Clic por SMS según cuántos SMS del Colab recibió el cliente en la semana que termina en @d2.
SQL_CANSANCIO_CLIC = f"""
WITH s AS (
  SELECT TRIM(Contacto__c) AS cli, COUNT(*) AS n, COUNTIF(IFNULL(Clicks, 0) > 0) AS clics
  FROM `{TABLA_SMS}`
  WHERE Done_At BETWEEN DATE_SUB(@d2, INTERVAL 6 DAY) AND @d2 AND {_ES_COLAB} AND Status = 'Delivered'
    AND IFNULL(TRIM(Contacto__c), '') != ''
  GROUP BY 1)
SELECT {_GRUPO_N} AS grupo, COUNT(*) AS clientes, SUM(n) AS sms, SUM(clics) AS con_clic,
       COUNTIF(clics > 0) AS clientes_con_clic
FROM s GROUP BY 1"""


def _mediana(valores):
    v = sorted(valores)
    if not v:
        return None
    m = len(v) // 2
    return v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2


def armar_ranking(filas: list) -> dict:
    """Filas de SQL_RANKING → {mejores, peores, mediana, campanas}. Cada campaña con su % de clic y la
    plantilla del texto. Puro."""
    lista = []
    for f in filas:
        env, clic = int(f["enviados"] or 0), int(f["con_clic"] or 0)
        if not env:
            continue
        lista.append({"campana": f["campana"], "enviados": env, "con_clic": clic,
                      "pct": round(100.0 * clic / env, 3),
                      "desde": f["primero"].isoformat() if hasattr(f.get("primero"), "isoformat") else f.get("primero"),
                      "hasta": f["ultimo"].isoformat() if hasattr(f.get("ultimo"), "isoformat") else f.get("ultimo"),
                      "mensaje": plantilla_de([f.get("texto_a"), f.get("texto_b")], env)})
    lista.sort(key=lambda x: (-x["pct"], -x["enviados"]))
    mediana = _mediana([x["pct"] for x in lista])
    for x in lista:
        x["bajo_mediana"] = mediana is not None and x["pct"] < mediana
    n = min(TOP_RANKING, len(lista) // 2) if len(lista) > TOP_RANKING else len(lista)
    mejores = lista[:n] if len(lista) > TOP_RANKING else lista
    peores = sorted(lista[-n:], key=lambda x: (x["pct"], -x["enviados"])) if len(lista) > TOP_RANKING else []
    return {"mejores": mejores, "peores": peores, "mediana": mediana, "campanas": len(lista),
            "enviados": sum(x["enviados"] for x in lista)}


def armar_cansancio(frecuencia: list, clic: list) -> list:
    """Una fila por grupo (1, 2, 3, 4-5, 6-9, 10+): teléfonos y SMS de la API, y clic por SMS del Colab. Puro."""
    fr = {f["grupo"]: f for f in frecuencia}
    cl = {f["grupo"]: f for f in clic}
    salida = []
    for g in GRUPOS_N:
        a, b = fr.get(g) or {}, cl.get(g) or {}
        if not a and not b:
            continue
        sms_c, clic_c = int(b.get("sms") or 0), int(b.get("con_clic") or 0)
        salida.append({"grupo": g, "telefonos": int(a.get("telefonos") or 0), "sms": int(a.get("sms") or 0),
                       "clientes_colab": int(b.get("clientes") or 0), "sms_colab": sms_c,
                       "pct_clic_sms": round(100.0 * clic_c / sms_c, 3) if sms_c else None,
                       "pct_clientes_clic": (round(100.0 * int(b.get("clientes_con_clic") or 0) / int(b["clientes"]), 2)
                                             if b.get("clientes") else None)})
    return salida


def obtener_sms_analisis(client, desde: date, hasta: date, hoy: date, refrescar: bool = False) -> dict:
    """Hora, ranking y cansancio. Hora y ranking: los DIAS_CLIC días del Colab que terminan en su último
    día hasta «Hasta». Cansancio: la semana que termina en «Hasta» (API) y su clic en la última semana del Colab."""
    def p(**kw):
        tipos = {date: "DATE", int: "INT64"}
        return [bigquery.ScalarQueryParameter(k, tipos[type(v)], v) for k, v in kw.items()]

    def calcular():
        r = _leer(client, SQL_ULTIMO_COLAB, p(hasta=hasta))
        ultimo = r[0]["ultimo"] if r else None
        datos = {"ventana_clic": None, "hora": [], "ranking": armar_ranking([]),
                 "frecuencia_hasta": hasta.isoformat()}
        clic_semana = []
        if ultimo:
            d1 = ultimo - timedelta(days=DIAS_CLIC - 1)
            datos["ventana_clic"] = {"desde": d1.isoformat(), "hasta": ultimo.isoformat()}
            datos["hora"] = [{"hora": int(f["hora"]), "enviados": int(f["enviados"]), "con_clic": int(f["con_clic"])}
                             for f in _leer(client, SQL_HORA_CLIC, p(d1=d1, d2=ultimo))]
            datos["ranking"] = armar_ranking(_leer(client, SQL_RANKING, p(d1=d1, d2=ultimo, minimo=MIN_ENVIADOS_RANKING)))
            clic_semana = _leer(client, SQL_CANSANCIO_CLIC, p(d2=ultimo))
            datos["semana_clic"] = {"desde": (ultimo - timedelta(days=6)).isoformat(), "hasta": ultimo.isoformat()}
        datos["cansancio"] = armar_cansancio(_leer(client, SQL_FRECUENCIA, p(hasta=hasta)), clic_semana)
        datos["leido"] = _ahora()
        return datos

    # 1 h también con hoy: hora y ranking solo cambian cuando llega un Colab y el conteo por teléfono no
    # necesita estar al minuto (~1 GB por lectura).
    datos = ct._guardado(("seguimiento_sms_analisis", hasta), CACHE_CERRADO, calcular, refrescar=refrescar)
    return {"desde": desde.isoformat(), "hasta": hasta.isoformat(), "regla": REGLAS["sms_analisis"], **datos}


def sql_resultado(desde: date) -> str:
    """Qué consiguió cada campaña de SMS del periodo: por campaña × grupo de clic (con clic / sin clic /
    sin dato de clic), clientes con contacto, acuerdo y pago en los DIAS_RESULTADO días siguientes al
    primer SMS de esa campaña. Más una fila por grupo con cada cliente una sola vez (campana NULL)."""
    import sms_raptor as sr
    cli_tel = sr._sql_cliente_por_telefono("SELECT tel FROM tels")
    return f"""
WITH dias_colab AS (
  SELECT DISTINCT Done_At AS dia FROM `{TABLA_SMS}` WHERE Done_At BETWEEN @desde AND @hasta AND {_ES_COLAB}),
ya_api AS (
  SELECT DISTINCT Id_Mensaje_ AS message_id FROM `{TABLA_SMS}`
  WHERE Done_At BETWEEN @desde AND @hasta AND Traffic_Source IN {EN_COCOM_API} AND Id_Mensaje_ IS NOT NULL),
omnic AS (   -- Colab (con clic), Raptor y lo ya copiado de la API: ya traen el cliente
  SELECT IFNULL(NULLIF(TRIM(Communication_Name), ''), '{SIN_DATO}') AS campana,
         IF({_ES_RAPTOR}, 'Raptor', 'COCOM') AS plataforma, TRIM(Contacto__c) AS cli, Done_At AS d,
         IFNULL(Clicks, 0) > 0 AS clic, {_ES_COLAB} AS hay_clic, CAST(NULL AS STRING) AS texto
  FROM `{TABLA_SMS}`
  WHERE Done_At BETWEEN @desde AND @hasta AND Status = 'Delivered' AND IFNULL(TRIM(Contacto__c), '') != ''),
api AS (     -- días sin Colab: API de Infobip, un SMS por message_id, solo entregados
  SELECT message_id, ANY_VALUE(bulk_id) AS bulk_id, ANY_VALUE(destino) AS destino, MIN(sent_at) AS sent_at,
         ARRAY_AGG(estado ORDER BY fecha_actualizacion DESC LIMIT 1)[OFFSET(0)] AS estado, ANY_VALUE(texto) AS texto
  FROM `{TABLA_INFOBIP_QNT}`
  WHERE sent_at >= TIMESTAMP(@desde, '{ct.TZ}') AND sent_at < TIMESTAMP(DATE_ADD(@hasta, INTERVAL 1 DAY), '{ct.TZ}')
    AND DATE(sent_at, '{ct.TZ}') NOT IN (SELECT dia FROM dias_colab)
    AND message_id NOT IN (SELECT message_id FROM ya_api)
  GROUP BY 1),
api_ok AS (
  SELECT a.*, l.campana FROM api a
  LEFT JOIN (SELECT message_id, ANY_VALUE(NULLIF(TRIM(campana), '')) AS campana FROM `{TABLA_SMS_LOG}`
             WHERE message_id IN (SELECT message_id FROM api) GROUP BY 1) l USING (message_id)
  WHERE a.estado = 'DELIVERED'),
tels AS (SELECT DISTINCT RIGHT(destino, 10) AS tel FROM api_ok WHERE destino IS NOT NULL),
cli_tel AS ({cli_tel}),
sms AS (
  SELECT campana, plataforma, cli, d, clic, hay_clic, texto FROM omnic
  UNION ALL
  SELECT COALESCE(a.campana, CONCAT('Portal COCOM · lote ', IFNULL(NULLIF(a.bulk_id, ''), 'sin lote'))), 'COCOM',
         c.cli, DATE(a.sent_at, '{ct.TZ}'), FALSE, FALSE, a.texto
  FROM api_ok a JOIN cli_tel c ON c.tel = RIGHT(a.destino, 10) WHERE c.cli IS NOT NULL),
pc AS (      -- una fila por campaña × cliente: su primer SMS de esa campaña
  SELECT campana, ANY_VALUE(plataforma) AS plataforma, cli, MIN(d) AS d, LOGICAL_OR(clic) AS clic,
         LOGICAL_OR(hay_clic) AS hay_clic, MIN(texto) AS texto
  FROM sms GROUP BY campana, cli),
pt AS (      -- total: cada cliente una sola vez (su primer SMS del periodo)
  SELECT CAST(NULL AS STRING) AS campana, CAST(NULL AS STRING) AS plataforma, cli, MIN(d) AS d,
         LOGICAL_OR(clic) AS clic, LOGICAL_OR(hay_clic) AS hay_clic, CAST(NULL AS STRING) AS texto
  FROM sms GROUP BY cli),
todo AS (SELECT * FROM pc UNION ALL SELECT * FROM pt),
con AS (
  SELECT DISTINCT ID_ContactoSalesforce AS cli, DATE(ges_fechaGestion) AS f FROM `{tm.TABLA_GESTIONES}`
  WHERE ges_fechaGestion >= DATETIME(@desde)
    AND ges_fechaGestion < DATETIME(DATE_ADD(@hasta, INTERVAL {DIAS_RESULTADO + 1} DAY))
    AND {ct.sql_contactado('ges_estadoContacto')}
    AND ID_ContactoSalesforce IN (SELECT cli FROM pt)),
acu AS (
  SELECT Contacto__c AS cli, SAFE_CAST(Fecha AS DATE) AS f, IFNULL(Vr_Cuota_1__c, 0) AS v
  FROM ({ct.sql_filas_acuerdo_comite(date(desde.year, 1, 1))})
  WHERE {ct._sql_con_meta_dia('Fecha', 'Operado_Por__c')}
    AND SAFE_CAST(Fecha AS DATE) BETWEEN @desde AND DATE_ADD(@hasta, INTERVAL {DIAS_RESULTADO} DAY)
    AND Contacto__c IN (SELECT cli FROM pt)),
prod AS (
  SELECT Oportunidad_Producto__c FROM `{ct.P}.Tablas_Reporteria.reporteMes` WHERE Catalogo_Entidad > 0 GROUP BY 1),
pag AS (
  SELECT a.Contacto__c AS cli, SAFE_CAST(SUBSTR(a.Fecha_Pago__c, 1, 10) AS DATE) AS f,
         CAST(IFNULL(a.Valor_Pago_Producto, 0) AS FLOAT64) AS v
  FROM ({ct.sql_registro_pago_producto(desde.isoformat())}) a
  JOIN prod ON prod.Oportunidad_Producto__c = a.Oportunidad_Producto__c
  WHERE (LOWER(a.Canal__c) NOT IN (SELECT LOWER(Canal_Pago) FROM `{ct.P}.Produccion.Canal_Pagos_Excluir_Tableros`)
         OR a.Canal__c IS NULL)
    AND IFNULL(a.Valor_Pago_Producto, 0) > 0
    AND a.Contacto__c IN (SELECT cli FROM pt)),
r AS (
  SELECT t.campana, t.plataforma, t.cli, t.clic, t.hay_clic, t.texto,
         EXISTS (SELECT 1 FROM con WHERE con.cli = t.cli AND con.f BETWEEN t.d AND DATE_ADD(t.d, INTERVAL {DIAS_RESULTADO} DAY)) AS contacto,
         (SELECT SUM(v) FROM acu WHERE acu.cli = t.cli AND acu.f BETWEEN t.d AND DATE_ADD(t.d, INTERVAL {DIAS_RESULTADO} DAY)) AS v_acu,
         (SELECT SUM(v) FROM pag WHERE pag.cli = t.cli AND pag.f BETWEEN t.d AND DATE_ADD(t.d, INTERVAL {DIAS_RESULTADO} DAY)) AS v_pag
  FROM todo t)
SELECT campana, ANY_VALUE(plataforma) AS plataforma,
       CASE WHEN NOT hay_clic THEN 'sin_dato' WHEN clic THEN 'con_clic' ELSE 'sin_clic' END AS grupo,
       COUNT(*) AS clientes, COUNTIF(contacto) AS contactos,
       COUNTIF(v_acu IS NOT NULL) AS acuerdos, ROUND(IFNULL(SUM(v_acu), 0)) AS valor_acuerdos,
       COUNTIF(v_pag IS NOT NULL) AS pagos, ROUND(IFNULL(SUM(v_pag), 0)) AS recaudo,
       MIN(texto) AS texto_a, MAX(texto) AS texto_b   -- plantilla de los lotes de la API (el Colab ya trae nombre)
FROM r GROUP BY campana, grupo"""


CAMPOS_RESULTADO = ("clientes", "contactos", "acuerdos", "valor_acuerdos", "pagos", "recaudo")


def armar_resultado(filas: list) -> dict:
    """Filas de sql_resultado → {campanas, total, por_clic}. campanas: una por campaña con sus totales y
    cuántos clientes hicieron clic (con_clic / con_dato_clic). total y por_clic: cada cliente una vez. Puro."""
    por_camp, total, por_clic = {}, {k: 0 for k in CAMPOS_RESULTADO}, {}
    for f in filas:
        valores = {k: int(f.get(k) or 0) for k in CAMPOS_RESULTADO}
        if f.get("campana") is None:
            for k in CAMPOS_RESULTADO:
                total[k] += valores[k]
            por_clic[f["grupo"]] = valores
            continue
        c = por_camp.setdefault(f["campana"], {"campana": f["campana"], "plataforma": f.get("plataforma"),
                                               **{k: 0 for k in CAMPOS_RESULTADO}, "con_clic": 0, "con_dato_clic": 0,
                                               "_textos": []})
        c["_textos"].extend([f.get("texto_a"), f.get("texto_b")])
        for k in CAMPOS_RESULTADO:
            c[k] += valores[k]
        if f["grupo"] != "sin_dato":
            c["con_dato_clic"] += valores["clientes"]
        if f["grupo"] == "con_clic":
            c["con_clic"] += valores["clientes"]
    for c in por_camp.values():
        c["mensaje"] = plantilla_de(c.pop("_textos"), c["clientes"])
    campanas = sorted(por_camp.values(), key=lambda c: (-c["acuerdos"], -c["pagos"], -c["contactos"], -c["clientes"]))
    return {"campanas": campanas, "total": total, "por_clic": por_clic}


def obtener_sms_resultado(client, desde: date, hasta: date, hoy: date, refrescar: bool = False) -> dict:
    params = [bigquery.ScalarQueryParameter("desde", "DATE", desde),
              bigquery.ScalarQueryParameter("hasta", "DATE", hasta)]

    def calcular():
        datos = armar_resultado(_leer(client, sql_resultado(desde), params))
        datos["leido"] = _ahora()
        return datos

    datos = ct._guardado(("seguimiento_sms_resultado", desde, hasta), _ttl(hasta, hoy), calcular, refrescar=refrescar)
    abierta = hasta + timedelta(days=DIAS_RESULTADO) > hoy
    return {"desde": desde.isoformat(), "hasta": hasta.isoformat(), "regla": REGLAS["sms_resultado"],
            "dias": DIAS_RESULTADO, "ventana_abierta": abierta, **datos}


# ─── Excel de agentes (jtortiz 09/12/2026) ─────────────────────────────────────────────────────
# Lo mismo que muestra Seguimiento › Agentes, para descargar: resumen por agente, agente × hora por
# métrica (como la tabla de la página, con totales) y el detalle de las llamadas con contacto.

METRICAS_HORA = (("contactos", "Contactos x hora"), ("acuerdos", "Acuerdos x hora"),
                 ("cierres", "Cierres x hora"), ("llamadas", "Llamadas x hora"))
COLUMNAS_DETALLE = (("agente", "Agente"), ("hora", "Hora"), ("cliente", "Contacto__c"), ("nombre", "Cliente"),
                    ("campana", "Campaña"), ("llamada", "Llamada"), ("segundos", "Segundos"),
                    ("estado", "Estado de contacto"), ("resultado", "Resultado"), ("acuerdos", "Acuerdos"),
                    ("valor_acuerdo", "Valor acuerdo"), ("acuerdo_creado", "Acuerdo creado"),
                    ("acuerdo_fecha", "Fecha del acuerdo"), ("pagos", "Pagos"), ("recaudo", "Recaudo"),
                    ("primer_pago", "Primer pago"))


def _pct(n, d):
    return round(n / d, 4) if d else 0


PARTES_EXCEL = ("agentes", "hora")


def excel_agentes(datos: dict, campanas: list = (), parte: str = "agentes", metrica: str = "contactos") -> bytes:
    """obtener_agentes → .xlsx (bytes), uno por parte de la página (jtortiz 09/12/2026: «un Excel individual»).
    parte="agentes" (Agentes: contacto, acuerdo y cierre): Por agente, Detalle y Notas.
    parte="hora" (Agente × hora): una hoja por métrica, primero la que se ve (metrica), y Notas. Puro salvo openpyxl."""
    if parte not in PARTES_EXCEL:
        raise ValueError(f"Parte de Excel no válida: {parte}")
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    cab = PatternFill("solid", fgColor="D9E5F7")
    negrita = Font(bold=True)
    dinero, porcentaje = '"$"#,##0', "0.0%"

    def hoja(titulo, encabezados, filas, formatos=None, total=None, anchos=None):
        ws = wb.create_sheet(titulo[:31])
        ws.append(list(encabezados))
        for c in ws[1]:
            c.font, c.fill = negrita, cab
        for f in filas:
            ws.append(list(f))
        if total:
            ws.append(list(total))
            for c in ws[ws.max_row]:
                c.font = negrita
        for col, fmt in (formatos or {}).items():
            for (celda,) in ws.iter_rows(min_row=2, min_col=col, max_col=col):
                celda.number_format = fmt
        for i, ancho in enumerate(anchos or [], start=1):
            ws.column_dimensions[get_column_letter(i)].width = ancho
        ws.freeze_panes = "B2"
        return ws

    agentes, total = datos.get("agentes") or [], datos.get("total") or {}

    def fila_agente(a):
        return [a["agente"], a["llamadas"], a["contactos"], _pct(a["contactos"], a["llamadas"]), a["acuerdos"],
                a["valor_acuerdos"], a["cierres"], a["recaudo"], _pct(a["cierres"], a["contactos"]), a["sin_tipificar"]]

    if parte == "agentes":
        hoja("Por agente", ["Agente", "Llamadas", "Contactos", "% contacto", "Acuerdos", "Valor acuerdos", "Cierres",
                            "Recaudo", "% cierre sobre contactos", "Sin tipificar"],
             [fila_agente(a) for a in agentes], {4: porcentaje, 6: dinero, 8: dinero, 9: porcentaje},
             fila_agente({"agente": "Total", **{k: total.get(k, 0) for k in CAMPOS_AGENTE}}) if agentes else None,
             [38, 11, 11, 12, 11, 16, 10, 16, 14, 12])

    horas = datos.get("horas") or []
    mapa = {(c["agente"], c["hora"]): c for c in datos.get("celdas") or []}
    orden = sorted(METRICAS_HORA, key=lambda x: x[0] != metrica)   # primero la métrica que se ve en la página
    for m, titulo in (orden if parte == "hora" else ()):
        filas = [[a["agente"]] + [(mapa.get((a["agente"], h)) or {}).get(m) or None for h in horas] + [a[m]]
                 for a in sorted(agentes, key=lambda a: (-a[m], a["agente"])) if a["llamadas"]]
        tot = ["Total"] + [sum((mapa.get((a["agente"], h)) or {}).get(m, 0) for a in agentes) for h in horas] + [total.get(m, 0)]
        hoja(titulo, ["Agente"] + [f"{h:02d}:00" for h in horas] + ["Total"], filas, total=tot if filas else None,
             anchos=[38] + [8] * len(horas) + [9])

    det = [] if parte != "agentes" else [[c["agente"], f'{c["hora"]:02d}:00'] + [d.get(k) for k, _ in COLUMNAS_DETALLE[2:]]
           for c in sorted(datos.get("celdas") or [], key=lambda c: (c["agente"], c["hora"])) for d in c.get("detalle") or []]
    if parte == "agentes":
        hoja("Detalle", [t for _, t in COLUMNAS_DETALLE], det, {11: dinero, 15: dinero},
             anchos=[38, 7, 20, 30, 10, 17, 9, 20, 30, 9, 14, 17, 14, 7, 14, 12])

    notas = wb.create_sheet("Notas")
    for fila in (["Periodo", f'{datos.get("desde", "")} a {datos.get("hasta", "")}'],
                 ["Campañas", ", ".join(str(c) for c in campanas) or "todas las de la lista"],
                 ["Leído", str(datos.get("leido") or "")],
                 ["Cómo se calcula", datos.get("regla") or ""],
                 ["Detalle", f"Cada celda agente × hora trae hasta {MAX_DETALLE_CELDA} llamadas con contacto "
                             "(primero las que pagaron y las de acuerdo)."]):
        notas.append(fila)
    notas.column_dimensions["A"].width, notas.column_dimensions["B"].width = 16, 120
    for (c,) in notas.iter_rows(min_col=1, max_col=1):
        c.font = negrita

    wb.remove(wb["Sheet"])
    salida = io.BytesIO()
    wb.save(salida)
    return salida.getvalue()


# ─── Reimpacto (jtortiz 09/12/2026: «crear las campañas sin necesidad de hacer todo el proceso») ───
# Tres bases que salen de lo que se ve en Seguimiento y van a Marcador › Enviar ya armadas (consulta
# con los valores escritos, tipo Predictivo y nombre; falta la skill y el horario):
#   - acuerdo_sin_pago: los contactos de Agentes con acuerdo y sin pago (el detalle de la lectura de
#     agentes, que ya trae el número marcado en la llamada: no vuelve a leer las llamadas);
#   - efectiva_sin_asesor: oyeron el audio completo («Efectiva Audio 1») en las campañas IVR de la
#     lista y no pasaron a asesor en ninguna campaña desde @desde hasta hoy;
#   - clic_sin_contacto: hicieron clic en un SMS del periodo (Omnic SMS; la búsqueda «Campaña» lo afina)
#     y no tienen gestión «Cliente contactado» desde @desde (sin página web, Facebook ni Instagram).
# Filtros de siempre sobre el intradía: fuera MANTENIMIENTO_DIGITAL y MANTENIMIENTO-QNT, paz y salvo /
# PYS, mora -99, saldo 0, recaudo del mes y etapas judiciales cerradas (concursal, desistimiento…, con
# IFNULL para no perder los NULL). Clic y efectiva: además sin acuerdo este mes y sin contacto hoy.
# Acuerdo sin pago NO quita a los contactados hoy (muchos firmaron hoy, como bases.py «acuerdos_hoy»).
# Cada cliente que sale lleva su motivo: la página muestra cuántos quedan y por qué salieron los demás.
# Enviar vuelve a pasar sus filtros (cartera, tutelas, lista negra, ya cargados hoy, skill).

OPERADORES_FUERA = ("MANTENIMIENTO_DIGITAL", "MANTENIMIENTO-QNT")
ETAPAS_FUERA = ("CONCURSAL", "DEMANDA RECHAZADA", "INEFICAZ", "LIQUIDACION PATRIMONIAL", "TERMINADA",
                "VENTA A TERCERO CESION", "VENTA A TERCEROS CESION", "VENTA DEUDU", "TERMINADO")
SUBETAPAS_FUERA = ("CONCURSAL", "DESISTIMIENTO TACITO", "GARANTIA", "FRACASO", "DESISTIMIENTO", "PAGO TOTAL")
CANALES_WEB = ("PAGINA WEB", "FACEBOOK", "INSTAGRAM")
TABLA_INTRADIA = f"{ct.P}.Campanas.Campanas_intradia"
TABLA_ACUERDOS_ULTIMA = f"{ct.P}.Temporal.Omnic_Acuerdos_Ultima"
CONTACTADO = "UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO')"

REIMPACTOS = {
    "acuerdo_sin_pago": {
        "titulo": "Acuerdo sin pago", "nombre": "REIMPACTO ACUERDO SIN PAGO",
        "explica": "Contactos de los agentes con acuerdo y sin pago todavía (tel1 = el número al que se le marcó "
                   "en esa llamada). No quita a los contactados hoy: muchos firmaron hoy.",
        "sin_acuerdo_mes": False, "quitar_contactados_hoy": False},
    "efectiva_sin_asesor": {
        "titulo": "Efectiva Audio 1 sin asesor", "nombre": "REIMPACTO EFECTIVA SIN ASESOR",
        "explica": f"Oyeron el audio completo («{EFECTIVA}») en las campañas IVR de la lista y no pasaron a asesor "
                   "en ninguna campaña desde el inicio del periodo hasta hoy (tel1/tel2 = los del registro del IVR).",
        "sin_acuerdo_mes": True, "quitar_contactados_hoy": True},
    "clic_sin_contacto": {
        "titulo": "Clic en SMS sin contacto", "nombre": "REIMPACTO CLIC SMS SIN CONTACTO",
        "explica": "Hicieron clic en un SMS del periodo (Omnic SMS; la búsqueda «Campaña» lo afina) y no tienen "
                   "gestión «Cliente contactado» desde el inicio del periodo (tel1 = el número al que llegó el SMS). "
                   "Omnic SMS recibe los clics al día siguiente o después: hoy todavía no hay.",
        "sin_acuerdo_mes": True, "quitar_contactados_hoy": True},
}

_SOLO_DIGITOS = "RIGHT(REGEXP_REPLACE(IFNULL({}, ''), r'\\D', ''), 10)"
_ID_CLIENTE = re.compile(r"^[A-Za-z0-9]{15,18}$")
_TELEFONO = re.compile(r"^\d{7,10}$")
_MARCA_BASE = "__BASE_LITERAL__"


def _lista_sql(valores) -> str:
    return "(" + ", ".join(f"'{v}'" for v in valores) + ")"


def _base_efectiva() -> str:
    return f"""
ef AS (
  SELECT TRIM(Info1) AS Contacto__c,
         ARRAY_AGG(STRUCT({_SOLO_DIGITOS.format('Telefono1')} AS t1, {_SOLO_DIGITOS.format('Telefono2')} AS t2)
                   ORDER BY FechaMod DESC LIMIT 1)[OFFSET(0)] AS t
  FROM `{dm.TABLA_MARCADOR}`
  WHERE Fecha BETWEEN @desde AND @hasta AND CAST(CodCampanna AS STRING) IN UNNEST(@campanas)
    AND Tipo IN UNNEST(@tipos_ivr) AND resultado = @efectiva
    AND IFNULL(TRIM(Info1), '') NOT IN ('', 'SENUELO')
  GROUP BY 1),
-- pasaron a asesor en cualquier campaña desde el inicio del periodo hasta hoy
ase AS (
  SELECT DISTINCT TRIM(Info1) AS cli FROM `{dm.TABLA_MARCADOR}`
  WHERE Fecha BETWEEN @desde AND @hoy AND resultado = @transferido
    AND TRIM(Info1) IN (SELECT Contacto__c FROM ef)),
base AS (
  SELECT ef.Contacto__c, NULLIF(ef.t.t1, '') AS tel1, NULLIF(IF(ef.t.t2 = ef.t.t1, '', ef.t.t2), '') AS tel2,
         ase.cli IS NOT NULL AS ya_gestionado
  FROM ef LEFT JOIN ase ON ase.cli = ef.Contacto__c)"""


def _base_clic() -> str:
    return f"""
cl AS (
  SELECT TRIM(Contacto__c) AS Contacto__c,
         ARRAY_AGG(RIGHT(CAST(`To` AS STRING), 10)
                   ORDER BY SAFE.PARSE_DATETIME('%d/%m/%Y %H:%M:%S', Communication_Start_Date) DESC LIMIT 1)[OFFSET(0)] AS tel1
  FROM `{TABLA_SMS}`
  WHERE Done_At BETWEEN @desde AND @hasta AND IFNULL(Clicks, 0) > 0 AND IFNULL(TRIM(Contacto__c), '') != ''
    AND (@buscar = '' OR STRPOS(UPPER(CONCAT(IFNULL(Communication_Name, ''), ' ', IFNULL(Id_campana, ''), ' ',
                                             IFNULL(Id_Mensaje_, ''))), @buscar) > 0)
  GROUP BY 1),
-- con gestión «Cliente contactado» desde el inicio del periodo (sin canales web)
con AS (
  SELECT DISTINCT ID_ContactoSalesforce AS cli FROM `{tm.TABLA_GESTIONES}`
  WHERE ges_fechaGestion >= DATETIME(@desde) AND {CONTACTADO}
    AND UPPER(IFNULL(ges_canal, '')) NOT IN {_lista_sql(CANALES_WEB)}
    AND ID_ContactoSalesforce IN (SELECT Contacto__c FROM cl)),
base AS (
  SELECT cl.Contacto__c, NULLIF(cl.tel1, '') AS tel1, CAST(NULL AS STRING) AS tel2, con.cli IS NOT NULL AS ya_gestionado
  FROM cl LEFT JOIN con ON con.cli = cl.Contacto__c)"""


def _base_acuerdos(filas: list) -> str:
    """CTE base con los clientes escritos (ya revisados: ID y teléfonos solo letras/números)."""
    valores = ",\n    ".join(
        f"('{f['cliente']}', " + ", ".join(f"'{f[k]}'" if f[k] else "NULL" for k in ("tel1", "tel2")) + ", FALSE)"
        for f in filas)
    return f"""
base AS (
  SELECT * FROM UNNEST(ARRAY<STRUCT<Contacto__c STRING, tel1 STRING, tel2 STRING, ya_gestionado BOOL>>[
    {valores}]))"""


def acuerdos_sin_pago(datos: dict) -> list:
    """Clientes con acuerdo y sin pago en el detalle de agentes (la llamada más reciente de cada uno),
    con tel1 = número marcado y tel2 = otro del registro. Quien pagó en otra llamada no sale. Puro."""
    pagaron, ultimo = set(), {}
    for c in datos.get("celdas") or []:
        for d in c.get("detalle") or []:
            cli = d.get("cliente") or ""
            if not _ID_CLIENTE.match(cli):
                continue
            if d.get("pagos"):
                pagaron.add(cli)
            elif d.get("acuerdos") and (cli not in ultimo or (d.get("llamada") or "") > (ultimo[cli].get("llamada") or "")):
                ultimo[cli] = d
    filas = []
    for cli, d in sorted(ultimo.items()):
        if cli in pagaron:
            continue
        tels = [t for t in (d.get("tel_marcado"), d.get("tel_registro"), d.get("tel_otro")) if t and _TELEFONO.match(t)]
        tels = list(dict.fromkeys(tels))
        filas.append({"cliente": cli, "tel1": tels[0] if tels else None, "tel2": tels[1] if len(tels) > 1 else None})
    return filas


def _sql_filtros(regla: dict) -> str:
    """Final común: cruza la base con el intradía y le pone a cada cliente su motivo de salida (NULL = queda)."""
    extra = ""
    if regla["sin_acuerdo_mes"]:
        extra += "\n       WHEN IFNULL(i.acuerdo_1, '') >= @inicio_mes THEN 'acuerdo este mes'"
    if regla["quitar_contactados_hoy"]:
        extra += (f"\n       WHEN hoy.cli IS NOT NULL OR (DATE(i.ult_contacto) = @hoy AND UPPER(IFNULL(i.canal_ult, '')) "
                  f"NOT IN {_lista_sql(CANALES_WEB)}) THEN 'contactado hoy'")
    return f""",
i AS (
  SELECT Contacto__c, ANY_VALUE(Operado_Por__c) AS op, ANY_VALUE(Altura_mora) AS mora,
         ANY_VALUE(Saldo_Capital_cliente) AS saldo, ANY_VALUE(Estado_Acuerdo_Pago_1) AS est_acuerdo,
         ANY_VALUE(Recaudo_Mes_Actual) AS recaudo, ANY_VALUE(Etapa_Judicial__c) AS etapa,
         ANY_VALUE(SubEtapa_Judicial__c) AS subetapa, ANY_VALUE(Fecha_Acuerdo_de_Pago__c_1) AS acuerdo_1,
         ANY_VALUE(Fecha_Ultimo_contacto) AS ult_contacto, ANY_VALUE(Canal_Ult_Contacto) AS canal_ult,
         ANY_VALUE(NombreCompleto) AS nombre
  FROM `{TABLA_INTRADIA}` WHERE Contacto__c IN (SELECT Contacto__c FROM base) GROUP BY 1),
pys AS (
  SELECT DISTINCT Contacto__c FROM `{TABLA_ACUERDOS_ULTIMA}`
  WHERE UPPER(IFNULL(Estado__c, '')) LIKE '%PYS%' AND Contacto__c IN (SELECT Contacto__c FROM base)),
hoy AS (
  SELECT DISTINCT ID_ContactoSalesforce AS cli FROM `{tm.TABLA_GESTIONES}`
  WHERE DATE(ges_fechaGestion) = @hoy AND {CONTACTADO} AND UPPER(IFNULL(ges_canal, '')) NOT IN {_lista_sql(CANALES_WEB)}
    AND ID_ContactoSalesforce IN (SELECT Contacto__c FROM base))
SELECT b.Contacto__c, b.tel1, b.tel2, i.saldo AS saldo_capital, i.op AS operador, i.nombre,
  CASE WHEN b.ya_gestionado THEN 'ya tuvo asesor o contacto en el periodo'
       WHEN i.Contacto__c IS NULL THEN 'no está en el intradía'
       WHEN UPPER(TRIM(IFNULL(i.op, ''))) IN {_lista_sql(OPERADORES_FUERA)} THEN 'MANTENIMIENTO DIGITAL / QNT'
       WHEN UPPER(TRIM(IFNULL(i.op, ''))) = 'PAZ_SALVO' OR pys.Contacto__c IS NOT NULL
            OR UPPER(IFNULL(i.est_acuerdo, '')) LIKE '%PYS%' THEN 'paz y salvo / PYS'
       WHEN IFNULL(i.mora, 0) = -99 THEN 'mora -99'
       WHEN IFNULL(i.saldo, 0) <= 0 THEN 'saldo 0'
       WHEN i.recaudo IS NOT NULL THEN 'pagó este mes'
       WHEN IFNULL(i.etapa, '') IN {_lista_sql(ETAPAS_FUERA)}
            OR IFNULL(i.subetapa, '') IN {_lista_sql(SUBETAPAS_FUERA)} THEN 'etapa judicial cerrada (concursal, desistimiento…)'{extra}
       WHEN b.tel1 IS NULL THEN 'sin teléfono'
  END AS motivo
FROM base b
LEFT JOIN i ON i.Contacto__c = b.Contacto__c
LEFT JOIN pys ON pys.Contacto__c = b.Contacto__c
LEFT JOIN hoy ON hoy.cli = b.Contacto__c"""


def _nombre_reimpacto(tipo: str, hasta: date) -> str:
    meses = ["ENE", "FEB", "MAR", "ABR", "MAY", "JUN", "JUL", "AGO", "SEP", "OCT", "NOV", "DIC"]
    return f"{REIMPACTOS[tipo]['nombre']} - {hasta.day} {meses[hasta.month - 1]}"


def sql_reimpacto(client, tipo: str, alcance: "tm.Alcance", desde: date, hasta: date, hoy: date,
                  buscar: str = "") -> str:
    """Consulta con los valores escritos: todos los clientes del reimpacto con su motivo (NULL = queda).
    Acuerdo sin pago usa la lectura de agentes (la guardada si ya se leyó)."""
    if tipo not in REIMPACTOS:
        raise ValueError(f"Reimpacto no válido: {tipo}")
    regla = REIMPACTOS[tipo]
    params = [bigquery.ScalarQueryParameter("desde", "DATE", desde),
              bigquery.ScalarQueryParameter("hasta", "DATE", hasta),
              bigquery.ScalarQueryParameter("hoy", "DATE", hoy),
              bigquery.ScalarQueryParameter("inicio_mes", "STRING", hoy.replace(day=1).isoformat())]
    if tipo == "acuerdo_sin_pago":
        filas = acuerdos_sin_pago(obtener_agentes(client, alcance, desde, hasta, hoy))
        if not filas:
            raise ValueError("No hay contactos con acuerdo y sin pago en estas campañas y este periodo.")
        base = _MARCA_BASE
    elif tipo == "efectiva_sin_asesor":
        if not alcance.campanas:
            raise ValueError("No hay campañas en la lista.")
        base = _base_efectiva()
        params += [bigquery.ArrayQueryParameter("campanas", "STRING", list(alcance.campanas)),
                   bigquery.ArrayQueryParameter("tipos_ivr", "STRING", dm.TIPOS_IVR),
                   bigquery.ScalarQueryParameter("efectiva", "STRING", EFECTIVA),
                   bigquery.ScalarQueryParameter("transferido", "STRING", dm.RESULTADO_TRANSFERIDO)]
    else:
        base = _base_clic()
        params.append(bigquery.ScalarQueryParameter("buscar", "STRING", (buscar or "").strip().upper()[:80]))
    cabeza = (f"-- Omnic › Seguimiento › Reimpacto «{regla['titulo']}» ({tm._periodo(desde, hasta)}).\n"
              f"-- {regla['explica']}\n"
              "-- motivo NULL = el cliente queda; si no, por qué sale (filtros de siempre sobre el intradía).\n")
    sql = cabeza + tm.con_literales("WITH" + base + _sql_filtros(regla), params)
    if tipo == "acuerdo_sin_pago":
        sql = sql.replace(_MARCA_BASE, _base_acuerdos(filas), 1)
    return sql


def sql_reimpacto_enviar(sql_motivos: str) -> str:
    """La consulta para Marcador › Enviar: solo los que quedan, con Contacto__c, tel1 y tel2."""
    return ("-- Para Enviar: solo los que quedan (motivo NULL), el de más saldo primero.\n"
            "SELECT Contacto__c, tel1, tel2 FROM (\n" + sql_motivos + "\n)\nWHERE motivo IS NULL\nORDER BY saldo_capital DESC")


def obtener_reimpacto(client, tipo: str, alcance: "tm.Alcance", desde: date, hasta: date, hoy: date,
                      buscar: str = "", refrescar: bool = False) -> dict:
    """Cuántos clientes quedan en el reimpacto y por qué salieron los demás (corre la consulta)."""
    leido = _filas_reimpacto(client, tipo, alcance, desde, hasta, hoy, buscar, refrescar)
    conteo = {}
    for f in leido["filas"]:
        conteo[f["motivo"]] = conteo.get(f["motivo"], 0) + 1
    motivos = sorted(({"motivo": m, "n": n} for m, n in conteo.items() if m), key=lambda m: -m["n"])
    regla = REIMPACTOS[tipo]
    return {"tipo": tipo, "titulo": regla["titulo"], "explica": regla["explica"],
            "nombre": _nombre_reimpacto(tipo, hasta), "quedan": conteo.get(None, 0),
            "base": len(leido["filas"]), "motivos": motivos, "leido": leido["leido"]}


def _filas_reimpacto(client, tipo: str, alcance: "tm.Alcance", desde: date, hasta: date, hoy: date,
                     buscar: str = "", refrescar: bool = False) -> dict:
    """Todos los clientes del reimpacto con su motivo, guardados: el conteo y el Excel usan la misma
    lectura (jtortiz 09/12/2026: el Excel no vuelve a leer BigQuery si ya se contó)."""
    sql = sql_reimpacto(client, tipo, alcance, desde, hasta, hoy, buscar)

    def calcular():
        filas = _leer(client, sql, [])
        for f in filas:
            f["saldo_capital"] = float(f["saldo_capital"]) if f.get("saldo_capital") is not None else None
        return {"filas": filas, "leido": _ahora()}

    return ct._guardado(("seguimiento_reimpacto_filas", tipo, sql), _ttl(hasta, hoy), calcular, refrescar=refrescar)


def excel_reimpacto(tipo: str, filas: list, periodo: str, leido: str = "") -> bytes:
    """Clientes del reimpacto → .xlsx (bytes) (jtortiz 09/12/2026: «el excel de esas personas con la
    operación a la que pertenecen»): Listos (los que van a la campaña), Por operación, Salieron (con su
    motivo) y Notas. Sin consultas (los Excel nunca llevan SQL). Puro salvo openpyxl."""
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    regla = REIMPACTOS[tipo]
    wb = Workbook()
    cab, negrita, dinero = PatternFill("solid", fgColor="D9E5F7"), Font(bold=True), '"$"#,##0'
    sin_op = "(no está en el intradía)"

    def ordenar(lista):
        return sorted(lista, key=lambda f: (-(f.get("saldo_capital") or 0), f.get("Contacto__c") or ""))

    def hoja(titulo, encabezados, filas_hoja, anchos, col_dinero=None):
        ws = wb.create_sheet(titulo)
        ws.append(encabezados)
        for c in ws[1]:
            c.font, c.fill = negrita, cab
        for f in filas_hoja:
            ws.append(f)
        if col_dinero:
            for (c,) in ws.iter_rows(min_row=2, min_col=col_dinero, max_col=col_dinero):
                c.number_format = dinero
        for i, a in enumerate(anchos):
            ws.column_dimensions[chr(65 + i)].width = a
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        return ws

    def cliente(f):
        return [f.get("Contacto__c"), f.get("nombre"), f.get("operador") or sin_op,
                f.get("tel1"), f.get("tel2"), f.get("saldo_capital")]

    listos = ordenar([f for f in filas if not f.get("motivo")])
    salieron = ordenar([f for f in filas if f.get("motivo")])
    columnas = ["Contacto__c", "Nombre", "Operación", "Teléfono 1", "Teléfono 2", "Saldo capital"]
    anchos = [22, 34, 34, 14, 14, 16]
    hoja("Listos", columnas, [cliente(f) for f in listos], anchos, col_dinero=6)

    ops = {}
    for f in filas:
        o = ops.setdefault(f.get("operador") or sin_op, [0, 0, 0.0])
        if f.get("motivo"):
            o[1] += 1
        else:
            o[0] += 1
            o[2] += f.get("saldo_capital") or 0
    resumen = [[op, v[0], v[1], v[0] + v[1], v[2]] for op, v in sorted(ops.items(), key=lambda x: (-x[1][0], x[0]))]
    resumen.append(["Total", len(listos), len(salieron), len(filas), sum(r[4] for r in resumen)])
    ws = hoja("Por operación", ["Operación", "Listos", "Salieron", "Total", "Saldo de los listos"],
              resumen, [34, 10, 10, 10, 20], col_dinero=5)
    for c in ws[ws.max_row]:
        c.font = negrita

    hoja("Salieron", columnas + ["Por qué salió"], [cliente(f) + [f.get("motivo")] for f in salieron],
         anchos + [44], col_dinero=6)

    notas = wb.create_sheet("Notas")
    for fila in (["Reimpacto", regla["titulo"]], ["Periodo", periodo], ["Leído", leido],
                 ["Qué es", regla["explica"]],
                 ["Listos", "Los que quedan después de los filtros de siempre: son los que van a la campaña "
                            "con «Crear campaña en Enviar» (Enviar vuelve a pasar tutelas, lista negra, "
                            "ya cargados hoy y skill)."],
                 ["Salieron", "Los que no van, con el motivo."],
                 ["Operación", "Operado_Por__c del intradía de hoy."]):
        notas.append(fila)
    notas.column_dimensions["A"].width, notas.column_dimensions["B"].width = 14, 120
    for (c,) in notas.iter_rows(min_col=1, max_col=1):
        c.font = negrita

    wb.remove(wb["Sheet"])
    salida = io.BytesIO()
    wb.save(salida)
    return salida.getvalue()
