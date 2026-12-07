"""
seguimiento_procesos.py — Marcador › Seguimiento de procesos (jtortiz 03/12/2026): tres gráficas
hora a hora para seguir cómo van los procesos del día.

  1. SMS: clics por hora (Mensajeria.Omnic_SMS). La tabla NO trae la hora del clic: la hora es la
     del ENVÍO del SMS (Communication_Start_Date, 'dd/mm/aaaa hh:mm:ss'), así que se lee «clics de
     los SMS enviados a esa hora». COCOM llega a la tabla al día siguiente (Mensajeria_SMS se carga
     temprano con el día anterior): hoy casi solo hay Raptor. Raptor no trae clics salvo los SMS
     enviados desde Omnic (raptor_sms.actualizar_clics pone Clicks = 1). Los días que aún no están en
     Omnic_SMS se completan con Temporal.SmsLog (lo enviado desde Omnic, sin clics) — ver SQL_SMS.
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

Costos: SMS ~100 MB por día del rango (lee el texto para armar el mensaje de cada campaña); IVR ~5 MB por día; agentes ~1,5 GB por lectura (lee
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
SIN_AGENTE = "(sin agente)"
DIAS_NOMBRE_AGENTE = 7   # dónde buscar el nombre de agente de un usuario cuando la llamada no lo trae
MAX_DETALLE_CELDA = 100  # contactos con su acuerdo/pago que trae cada celda agente × hora (clic en el número)
SIN_DATO = "(sin dato)"
EFECTIVA = dm.RESULTADOS_ESCUCHO[0]    # "Efectiva Audio 1"

REGLAS = {
    "sms": ("La hora es la del envío del SMS (la tabla no guarda la hora del clic). Omnic SMS recibe COCOM al "
            "día siguiente: mientras un día no llega, se muestran los SMS enviados desde Omnic (registro de "
            "envíos), sin clics todavía y sin los enviados desde el portal de COCOM. Solo SMS de la cuenta de "
            "QNT: lo enviado con la cuenta Infobip de Valoro no se cuenta."),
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
# En vivo (jtortiz 04/12/2026: «que salgan los mensajes que se enviaron»): los días que Omnic_SMS todavía
# no tiene (hoy, porque COCOM llega al día siguiente) se completan con Temporal.SmsLog, donde Omnic deja
# cada SMS al enviarlo (SMS › Enviar y programaciones, COCOM/Infobip y Raptor). SmsLog no trae clics
# (salen en 0 hasta que el día llega a Omnic_SMS) ni los SMS enviados desde el portal de COCOM. Solo
# se usa en días sin ninguna fila en Omnic_SMS, para no contar dos veces el mismo SMS. ~15 MB (sin partición).
#
# Solo QNT (jtortiz 04/12/2026: «me están trayendo datos de Valoro, debería ser QNT»): SmsLog también guarda
# lo que personas de QNT envían desde Omnic con la cuenta Infobip de Valoro (MOM6/MOM7 REGISTROS EXITOSOS…)
# y no tiene columna de cuenta. Regla validada el 12/11/2026: el lote es de QNT si su bulk_id está en
# Temporal.SmsInfobip (copia de la cuenta Infobip de QNT); ni el texto ni el nombre de la campaña sirven
# (hay lotes de Valoro llamados «… QNT DIA 0»). Se dejan Raptor y los que no llegaron a Infobip (sin
# bulk_id). Un lote de QNT recién enviado aparece cuando corre sms_infobip_sync (cada 5 min).
TABLA_SMS_LOG = f"{ct.P}.Temporal.SmsLog"
TABLA_INFOBIP_QNT = f"{ct.P}.Temporal.SmsInfobip"
EN_VIVO = "en_vivo"

SQL_SMS = f"""
WITH dias_tabla AS (
  SELECT DISTINCT Done_At AS dia FROM `{TABLA_SMS}` WHERE Done_At BETWEEN @desde AND @hasta),
lotes_qnt AS (
  SELECT DISTINCT bulk_id FROM `{TABLA_INFOBIP_QNT}`
  WHERE sent_at >= TIMESTAMP_SUB(TIMESTAMP(@desde, '{ct.TZ}'), INTERVAL 1 DAY) AND bulk_id IS NOT NULL)
SELECT EXTRACT(HOUR FROM SAFE.PARSE_DATETIME('%d/%m/%Y %H:%M:%S', Communication_Start_Date)) AS hora,
       IF(REGEXP_CONTAINS(UPPER(IFNULL(Traffic_Source, '')), r'RAPTOR|RATOR'), 'Raptor', 'COCOM') AS plataforma,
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
SELECT EXTRACT(HOUR FROM DATETIME(fecha_envio, '{ct.TZ}')) AS hora,
       IF(resultado = 'ENVIADO_RAPTOR' OR STARTS_WITH(IFNULL(bulk_id, ''), 'RAPTOR-'), 'Raptor', 'COCOM') AS plataforma,
       IFNULL(NULLIF(TRIM(resultado), ''), '{SIN_DATO}') AS estado,
       IFNULL(NULLIF(TRIM(usuario), ''), '{SIN_DATO}') AS usuario,
       IFNULL(NULLIF(TRIM(campana), ''), '{SIN_DATO}') AS campana,
       DATE(fecha_envio, '{ct.TZ}') AS dia_en_vivo,
       COUNT(*) AS enviados, 0 AS con_clic, 0 AS clics,
       MIN(COALESCE(NULLIF(TRIM(plantilla), ''), mensaje)) AS texto_a,
       MAX(COALESCE(NULLIF(TRIM(plantilla), ''), mensaje)) AS texto_b
FROM `{TABLA_SMS_LOG}`
WHERE DATE(fecha_envio, '{ct.TZ}') BETWEEN @desde AND @hasta
  AND DATE(fecha_envio, '{ct.TZ}') NOT IN (SELECT dia FROM dias_tabla)
  AND (IFNULL(bulk_id, '') = '' OR STARTS_WITH(bulk_id, 'RAPTOR')
       OR bulk_id IN (SELECT bulk_id FROM lotes_qnt))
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
           CAST(p.primer_pago AS STRING) AS primer_pago), NULL) IGNORE NULLS
         ORDER BY IFNULL(p.pagos, 0) DESC, IFNULL(a.acuerdos, 0) DESC, t.t LIMIT {MAX_DETALLE_CELDA}) AS detalle
FROM tip t
LEFT JOIN llam_acu a ON a.id = t.id
LEFT JOIN llam_pag p ON p.id = t.id
LEFT JOIN nombre_usuario nu ON nu.usuario = t.usuario
GROUP BY 1, 2"""


CAMPOS_AGENTE = ("llamadas", "contactos", "acuerdos", "valor_acuerdos", "cierres", "recaudo", "sin_tipificar")


def _detalle_llamada(d: dict) -> dict:
    """Un elemento de `detalle` de sql_agentes → dict con números enteros. Puro."""
    d = dict(d)
    for k in ("segundos", "acuerdos", "valor_acuerdo", "pagos", "recaudo"):
        d[k] = int(d.get(k) or 0)
    return d


def armar_agentes(filas: list) -> dict:
    """Filas de sql_agentes → {celdas, agentes (ordenados por contactos), horas, total}. Puro."""
    celdas, por_agente = [], {}
    for f in filas:
        if f.get("hora") is None:
            continue
        c = {"agente": f["agente"] or SIN_AGENTE, "hora": int(f["hora"])}
        c.update({k: int(f.get(k) or 0) for k in CAMPOS_AGENTE})
        c["detalle"] = [_detalle_llamada(d) for d in (f.get("detalle") or [])]
        celdas.append(c)
        a = por_agente.setdefault(c["agente"], {"agente": c["agente"], **{k: 0 for k in CAMPOS_AGENTE}})
        for k in CAMPOS_AGENTE:
            a[k] += c[k]
    # Los que más contactos tuvieron arriba; «(sin agente)» siempre al final.
    agentes = sorted(por_agente.values(),
                     key=lambda a: (a["agente"] == SIN_AGENTE, -a["contactos"], -a["llamadas"], a["agente"]))
    total = {k: sum(a[k] for a in agentes) for k in CAMPOS_AGENTE}
    return {"celdas": celdas, "agentes": agentes, "horas": sorted({c["hora"] for c in celdas}), "total": total}


def obtener_agentes(client, alcance: "tm.Alcance", desde: date, hasta: date, hoy: date,
                    refrescar: bool = False) -> dict:
    params = alcance.parametros(desde, hasta)

    def calcular():
        datos = armar_agentes(_leer(client, sql_agentes(desde), params))
        datos["leido"] = _ahora()
        return datos

    datos = ct._guardado(("seguimiento_agentes", alcance.clave(), desde, hasta), _ttl(hasta, hoy), calcular,
                         refrescar=refrescar)
    return {"desde": desde.isoformat(), "hasta": hasta.isoformat(), "regla": REGLAS["agentes"], **datos}
