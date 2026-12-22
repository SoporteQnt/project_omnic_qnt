"""
Remarcar en la misma campaña de EstaQ (Marcador › Campañas EstaQ, bcrodriguez 17/12/2026: «hay
campañas que quedan con mucho Contestada sin Procesar, la idea es remarcarlo» y «remarcar todo lo
que pasó a agente y tenga menos de 10 s»).

Dos acciones, las dos a mano y desde el botón de la campaña:

1. Reciclar por estado: Solati_MarcadorReciclar (services/estaq_api.reciclar) devuelve a «No Marcado»
   todos los registros de la campaña en ese estado. Solo los estados de ESTADOS_RECICLAR: nunca
   «Predictivo - Contesto Agente» (91) entero, porque volvería a marcar a quien ya habló y quizá cerró
   un acuerdo, ni Desconectado (telefonos_estado: un desconectado no se marca).

2. Transferidos cortos: «Predictivo - Contesto Agente» con Tiempo_Hablado ≤ SEGUNDOS_CORTO en
   SalesForce.Campanas_Marcador (casi siempre silencio: en la 176847 de 1.335 transferencias solo 100
   fueron contacto). El reciclado de EstaQ no filtra por duración, así que esos registros se agregan
   de nuevo a la MISMA campaña con Solati_MarcadorAdd, con un código nuevo (EstaQ ignora un código
   que ya está en la campaña) y los mismos teléfonos e Info del registro original. Cada registro es
   una tarea real: se quitan los del filtro de cartera, los que tienen acuerdo este mes o contacto
   efectivo hoy, los teléfonos en tutela, y los que ya se remarcaron hoy en esa campaña
   (RemarcadoCorto en app.db). Un registro sin Tiempo_Hablado (EstaQ lo deja vacío en ~1/3) no entra.

Reglas puras: sin Flask, base de datos ni red (BigQuery llega como parámetro).
Pruebas: tests/test_remarcar_marcador.py.
"""
import hashlib
import re
from datetime import date

P = "capable-arbor-209819"
TABLA_MARCADOR = f"{P}.SalesForce.Campanas_Marcador"
TABLA_INTRADIA = f"{P}.Campanas.Campanas_intradia"

SEGUNDOS_CORTO = 10
ESTADO_AGENTE = 91
# Código EstaQ → texto de «Ver Teléfonos» (services/estaq_api.ESTADOS_TELEFONO).
ESTADOS_RECICLAR = {
    1: "Contestada sin Procesar",
    11: "Marcado, no contestado",
    80: "Maquina Contestadora",
    17: "Ocupado",
    94: "Ingreso Cola",
    2: "No Efectiva",
    4: "Otro Horario",
}
# Campañas en que lo reciclado o agregado no se marcaría.
ESTADOS_CAMPANA_CERRADA = ("Terminada", "Terminada por fecha")
OBLIG_REMARCADO = "OMNIC_REMARCADO_10S"


def _norma(texto) -> str:
    import unicodedata
    t = "".join(c for c in unicodedata.normalize("NFD", str(texto or "")) if unicodedata.category(c) != "Mn")
    return " ".join(t.lower().replace(",", " ").split())


def codigo_de_estado(texto):
    """'Contestada sin Procesar' (como lo escribe EstaQ en el desglose) → 1; None si no se recicla."""
    n = _norma(texto)
    return next((k for k, v in ESTADOS_RECICLAR.items() if _norma(v) == n), None)


def motivo_no_reciclar(estado, estado_campana: str = ""):
    """Motivo para no reciclar ese estado en esa campaña, o None."""
    try:
        estado = int(estado)
    except (TypeError, ValueError):
        return "Estado no válido."
    if estado == ESTADO_AGENTE:
        return ("«Contestó agente» no se recicla entero: volvería a marcar a quien ya habló. "
                f"Usa «Transferidos de {SEGUNDOS_CORTO} s o menos».")
    if estado not in ESTADOS_RECICLAR:
        return "Ese estado no se recicla (desconectados y no marcados nunca)."
    return motivo_campana_cerrada(estado_campana)


def motivo_campana_cerrada(estado_campana: str):
    if (estado_campana or "") in ESTADOS_CAMPANA_CERRADA:
        return f"La campaña está «{estado_campana}»: EstaQ no marcaría lo que se le devuelva."
    return None


SQL_CORTOS = f"""
-- Transferidos al asesor con poco tiempo hablado en una campaña, hoy (último estado de cada registro).
WITH m AS (
  SELECT TRIM(Info1) AS contacto, REGEXP_REPLACE(CAST(Telefono1 AS STRING), r'\\D', '') AS telefono,
         MAX(SAFE_CAST(Tiempo_Hablado AS INT64)) AS seg
  FROM `{TABLA_MARCADOR}`
  WHERE Fecha = @fecha AND TRIM(CAST(CodCampanna AS STRING)) = @campana
    AND resultado = 'Predictivo - Contesto Agente'
    AND IFNULL(TRIM(Info1), '') NOT IN ('', 'SENUELO')
  GROUP BY 1, 2
),
-- Contacto efectivo hoy (Fecha_Ultimo_contacto trae hora Colombia marcada UTC: DATE(col)).
c AS (
  SELECT DISTINCT TRIM(Contacto__c) AS contacto
  FROM `{TABLA_INTRADIA}`
  WHERE TRIM(Contacto__c) IN (SELECT contacto FROM m)
    AND DATE(Fecha_Ultimo_contacto) = @fecha
)
SELECT m.contacto, m.telefono, m.seg, c.contacto IS NOT NULL AS contacto_hoy
FROM m LEFT JOIN c USING (contacto)
"""


def leer_cortos(client, campana_id: str, fecha: date) -> list:
    """Filas de SQL_CORTOS: {contacto, telefono, seg (o None), contacto_hoy}."""
    from google.cloud import bigquery
    config = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("fecha", "DATE", fecha),
        bigquery.ScalarQueryParameter("campana", "STRING", str(campana_id)),
    ])
    return [dict(f) for f in client.query(SQL_CORTOS, job_config=config).result()]


def _digitos(valor) -> str:
    return "".join(ch for ch in str(valor or "") if ch.isdigit())


def clave(campana_id, contacto, telefono) -> str:
    """Hash de campaña + cliente + teléfono para RemarcadoCorto (nunca el dato en app.db)."""
    base = f"{campana_id}|{str(contacto or '').strip()}|{_digitos(telefono)[-10:]}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()[:32]


def seleccionar(registros, cortos, campana_id, *, cartera=None, acuerdos=None, bloqueado=None,
                ya=None, segundos: int = SEGUNDOS_CORTO) -> dict:
    """
    registros: los de la campaña en estado 91 por la API (estaq_api.telefonos, claves de «Ver Teléfonos»).
    cortos: leer_cortos. cartera: {Contacto__c: motivo} (filtro_cartera.cargar_excluidos).
    acuerdos: set de Contacto__c con acuerdo este mes. bloqueado(tel) -> bool (tutelas).
    ya: set de claves ya remarcadas hoy.
    Devuelve {"registros": [registro EstaQ, ...], "quitados": {motivo: n}, "transferidos": n,
    "sin_tiempo": n}. Un cliente sale una vez (su primer registro corto).
    """
    cartera, acuerdos, ya = cartera or {}, acuerdos or set(), ya or set()
    bloqueado = bloqueado or (lambda _t: False)
    por_clave = {}
    for f in cortos or []:
        k = (str(f.get("contacto") or "").strip(), _digitos(f.get("telefono"))[-10:])
        por_clave[k] = f
    salida, quitados, vistos = [], {}, set()
    sin_tiempo = 0

    def quitar(motivo):
        quitados[motivo] = quitados.get(motivo, 0) + 1

    transferidos = 0
    for r in registros or []:
        contacto = str(r.get("Info 1") or "").strip()
        if not contacto or contacto.upper() == "SENUELO":
            continue
        transferidos += 1
        tel = _digitos(r.get("Teléfono"))[-10:]
        f = por_clave.get((contacto, tel))
        if f is None or f.get("seg") is None:
            sin_tiempo += 1
            continue
        if int(f["seg"]) > segundos:
            continue
        if contacto in vistos:
            quitar("cliente repetido")
        elif clave(campana_id, contacto, tel) in ya:
            quitar("ya remarcado hoy")
        elif f.get("contacto_hoy"):
            quitar("contacto efectivo hoy")
        elif contacto in acuerdos:
            quitar("acuerdo este mes")
        elif contacto in cartera:
            quitar(f"filtro de cartera: {cartera[contacto]}")
        elif len(tel) < 10 or bloqueado(tel):
            quitar("teléfono en tutela o inválido")
        else:
            salida.append(r)
        vistos.add(contacto)
    return {"registros": salida, "quitados": quitados, "transferidos": transferidos, "sin_tiempo": sin_tiempo}


def armar_data(registros, consecutivo_inicial: int, bloqueado=None) -> list:
    """
    «data» de Solati_MarcadorAdd con los mismos teléfonos e Info del registro original (las claves
    de services/estaq_api.agregar_registros: nombre = Info 1 = Contacto__c, consdirec = Info 2,
    oblig = Info 3, identidad = Info 4, token_url_adminfo = Adminfo) y un código nuevo. Un teléfono
    2–4 en tutela (bloqueado) o sin 10 dígitos se deja fuera.
    """
    bloqueado = bloqueado or (lambda _t: False)
    data = []
    for i, r in enumerate(registros):
        fila = {"id": str(consecutivo_inicial + i), "telefono1": _digitos(r.get("Teléfono"))[-10:],
                "nombre": str(r.get("Info 1") or "").strip(),
                "consdirec": str(r.get("Info 2") or ""), "oblig": str(r.get("Info 3") or OBLIG_REMARCADO),
                "identidad": str(r.get("Info 4") or ""),
                "token_url_adminfo": str(r.get("Adminfo") or r.get("Info 1") or "").strip()}
        for n in (2, 3, 4):
            t = _digitos(r.get(f"Telefono {n}"))[-10:]
            if len(t) == 10 and not bloqueado(t):
                fila[f"telefono{n}"] = t
        data.append(fila)
    return data


def texto_quitados(quitados: dict) -> str:
    return ", ".join(f"{n} {m}" for m, n in sorted(quitados.items(), key=lambda x: -x[1])) or "ninguno"


# ─── Reciclaje automático de cobro (bcrodriguez 21/12/2026) ───────────────────────────────────
# «reciclar el contestado y el efectivo, un job cada 10 min en todo lo que esté prendido de cobro».
# Cada MINUTOS_AUTO, en cada campaña En ejecución con COBRO/COBR en el nombre que empezó hoy, recicla
# Contestada sin Procesar e Ingreso Cola, solo los registros con menos de NRO_VECES_AUTO marcaciones
# (sin tope, un registro que siempre cae ahí se reciclaría todo el día). Solo campañas de hoy: sus
# registros pasaron el filtro de cartera y las tutelas al cargarse hoy.
ESTADOS_AUTO = (1, 94)
NRO_VECES_AUTO = 5
MINUTOS_AUTO = 10
PATRON_COBRO = re.compile(r"COBR", re.IGNORECASE)


def campanas_auto(listado, hoy_iso: str) -> list:
    """Campañas de estaq_api.listado que recicla el job: En ejecución, de cobro por nombre, de hoy
    (inicio = hoy_iso, AAAA-MM-DD) y que no son logueos de agentes."""
    return [c for c in listado or []
            if c.get("estado") == "En ejecución"
            and str(c.get("tipo") or "").strip().lower() != "agente"
            and PATRON_COBRO.search(str(c.get("nombre") or ""))
            and str(c.get("inicio") or "")[:10] == hoy_iso]
