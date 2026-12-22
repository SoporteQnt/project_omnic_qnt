"""
recaudo_esperado.py — Performance › Recaudo esperado (bcrodriguez 30/11/2026).

Lo que se debería recaudar cada día: las cuotas de los acuerdos que vencen ese día, si se pagaron
y, si no, qué pasó con ese cliente (lo gestionaron, contestó, qué dijo, se anuló el acuerdo…).

Fuentes (medidas el 30/11/2026):
  MySql.qnt_PlanPagos        plan de pagos: una fila por cuota (fecha, valor, estado PAGADA /
                             ABONADA / PENDIENTE PAGO, fecha en que pasó a pagada). Casi en vivo
                             (16:25 a las 16:30). Guarda varias versiones de cada fila: la última
                             por ID_PlanPago. pla_saldoPagado = lo que FALTA de esa cuota (PAGADA = 0,
                             PENDIENTE = el valor), así que lo pagado = valor − pla_saldoPagado.
                             Tipo GESTION (número −1) = cuota de gestión aparte del plan.
  MySql.qnt_AcuerdoPago      estado del acuerdo hoy (casi en vivo), fecha, canal y asesor.
  MySql.qnt_RegistroPago     pagos reales al acuerdo (para «pagó pero quedó en otra cuota» y el
                             último pago antes de la fecha).
  SalesForce.Gestion_Oportunidad__c  gestiones (partición por Fecha_Gestion__c, ~0,03 GB por mes de
                             columnas): también trae los NO CONTESTA del marcador automático y la
                             explicación que dio el cliente (Otras prioridades, Disminución de
                             ingresos, Confirma pago…). Llega cada hora (~:15). Tiene filas con
                             fecha futura (WhatsApp): se cortan en CURRENT_TIMESTAMP().
  Tablas_Reporteria.maestra_producto / Campanas.Campanas_intradia  operador del cliente.

Validado 30/11/2026 (noviembre, acuerdos abiertos): de 3.604 cuotas PENDIENTE PAGO solo 78 tenían
un pago registrado al acuerdo (el estado del plan es confiable); 2.298 de 2.702 PAGADA tienen la
fecha de paso a pagada igual al día del pago.

Reglas:
  - Cuenta una cuota de ≥ VALOR_MINIMO (las de 1, 180 o 965 pesos son ajustes del plan) cuyo
    acuerdo está abierto (ABIERTOS), o la cuota está pagada/abonada, o el acuerdo se anuló DESPUÉS
    de la fecha de la cuota (DATE(acu_FechaActualiza) > fecha). Un acuerdo anulado antes de la
    fecha no se esperaba. Las cuotas «… ANTERIOR ACUERDO» no cuentan.
  - Situación del acuerdo a la fecha de la cuota (separa muy bien la probabilidad de pago; nov-2026:
    primera cuota 58 %, al día 70 %, atrasado 0 %, sin pagos +6 meses 16 %):
      primera    no hay cuotas anteriores del plan (cuota inicial o primera cuota).
      sin_pagos  ningún pago (plan o registro) en los DIAS_SIN_PAGO días antes de la fecha: acuerdos
                 que Salesforce sigue llamando VIGENTE pero están muertos (desde mayo de 2026 dejó
                 de pasarlos a ANULADO_VENCIMIENTO, ver terminator.py). Por defecto fuera del
                 esperado (filtro «Acuerdos vivos»), siempre visibles en el cuadro de situaciones.
      atrasado   debe cuotas de los últimos DIAS_SIN_PAGO días. Ojo: el pago se aplica a la cuota
                 más vieja, por eso la cuota nueva de un atrasado casi nunca queda PAGADA aunque
                 pague: ese pago sale como «Pagó, pero quedó en otra cuota».
      al_dia     el resto.
  - Estado del pago: PAGADA → a tiempo (pasó a pagada hasta la fecha, o sin fecha) o después;
    ABONADA o algo pagado → parcial; sin pago → no pagó (fecha < hoy), vence hoy o por vencer.
  - Qué pasó (solo las que no pagaron nada), en este orden: anulado (el acuerdo se anuló después
    de la fecha) → pago_otra (el cliente pagó al acuerdo desde DIAS_ANTES días antes y la cuota
    sigue pendiente) → contactado (se habló con él entre DIAS_ANTES días antes y DIAS_DESPUES
    después; el detalle es la explicación de su último contacto) → sin_contacto (hubo gestiones,
    ninguna con el titular; detalle = resultado de la última) → sin_gestion.
  - «Gestionado antes» = gestiones de los DIAS_ANTES días antes de la fecha (con la fecha).
  - Operador: el del intradía de hoy; si es PAZ_SALVO o no está, el del producto de mayor capital
    del acuerdo en maestra_producto (después del acuerdo el cliente suele pasar a PAZ_SALVO).

Un mes cuesta ~0,5 GB de lectura; se guarda 10 min (mes en curso y siguiente) o 6 h (cerrados)
con contacto._guardado. El detalle de un cliente lee ~0,3 GB y se guarda 5 min.
"""

import csv
import io
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import pytz
from google.cloud import bigquery

import contacto as ct

P = ct.P
TZ = ct.TZ
TABLA_PLAN = f"{P}.MySql.qnt_PlanPagos"
TABLA_ACUERDOS = f"{P}.MySql.qnt_AcuerdoPago"
TABLA_PAGOS = f"{P}.MySql.qnt_RegistroPago"
TABLA_GESTIONES = f"{P}.SalesForce.Gestion_Oportunidad__c"
TABLA_USUARIOS = f"{P}.SalesForce.User_RBK__c"
TABLA_PRODUCTOS = f"{P}.Tablas_Reporteria.maestra_producto"
TABLA_INTRADIA = f"{P}.Campanas.Campanas_intradia"

PRIMER_MES = "2026-01"
DIAS_ANTES = 7         # gestiones y pagos desde 7 días antes de la fecha de la cuota
DIAS_DESPUES = 30      # gestiones hasta 30 días después (seguimiento del que no pagó)
DIAS_PROXIMOS = 7      # cuadro «Próximos 7 días»
DIAS_SIN_PAGO = 183    # ~6 meses sin ningún pago = acuerdo muerto
VALOR_MINIMO = 1000    # cuotas menores son ajustes del plan
LIMITE_CLIENTES = 500  # filas de la lista en pantalla (el CSV las trae todas); 1.000 pesaban ~1 MB por clic
TTL_VIVO, VENCIDO_VIVO, TTL_CERRADO = 600, 1800, 6 * 3600
TTL_CLIENTE = 300

ABIERTOS = ("VIGENTE", "PENDIENTE APROBACION", "GENERADO", "PAGADO PTE PYS", "PAGADO")
CONTACTADO = ("CLIENTE CONTACTADO", "CLIENTE_CONTACTADO")
WEB = ("PAGINA WEB", "FACEBOOK", "INSTAGRAM")   # como ciclo.WEB: nunca cuentan como contacto
SALIENTES = ("MARCADOR AUTOMATICO", "LLAMADA OUTBOUND", "WHATSAPP OUTBOUND")

SITUACIONES = [("primera", "Primera cuota"), ("al_dia", "Al día"),
               ("atrasado", "Atrasado (debe cuotas recientes)"), ("sin_pagos", "Sin pagos hace más de 6 meses")]
ESTADOS = [("a_tiempo", "Pagó a tiempo"), ("tarde", "Pagó después de la fecha"), ("parcial", "Pagó una parte"),
           ("no_pago", "No pagó"), ("vence_hoy", "Vence hoy, sin pago aún"), ("por_vencer", "Por vencer")]
MOTIVOS = [("anulado", "Se anuló el acuerdo"), ("pago_otra", "Pagó, pero quedó en otra cuota o sin aplicar"),
           ("contactado", "Se habló con el cliente y no pagó"), ("sin_contacto", "Se gestionó, no se logró hablar con él"),
           ("sin_gestion", "Nadie lo gestionó")]
ANTES = [("contactado", "Se habló con él en los 7 días antes"), ("gestionado", "Se gestionó antes, sin hablar con él"),
         ("sin_gestion", "Sin gestión en los 7 días antes")]
TIPOS = [("inicial", "Primera cuota del plan"), ("mensual", "Cuota mensual"), ("gestion", "Cuota de gestión")]
NOMBRE_SITUACION, NOMBRE_ESTADO, NOMBRE_MOTIVO = dict(SITUACIONES), dict(ESTADOS), dict(MOTIVOS)
NOMBRE_TIPO = dict(TIPOS)
PAGADOS = ("a_tiempo", "tarde")

log = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Reglas puras (fechas como 'AAAA-MM-DD', se comparan como texto)
# ─────────────────────────────────────────────────────────────────────────────

def _menos(f: str, dias: int) -> str:
    return (date.fromisoformat(f) - timedelta(days=dias)).isoformat()


def tipo_cuota(es_gestion, previas) -> str:
    if es_gestion:
        return "gestion"
    return "inicial" if not previas else "mensual"


def situacion(previas, previas_sin_pagar, ult_pago, f) -> str:
    """Cómo venía el acuerdo el día de la cuota."""
    if not previas:
        return "primera"
    if not ult_pago or ult_pago < _menos(f, DIAS_SIN_PAGO):
        return "sin_pagos"
    if previas_sin_pagar:
        return "atrasado"
    return "al_dia"


def estado_pago(f, hoy, est_cuota, valor, pagado, f_pago) -> str:
    if est_cuota == "PAGADA" or (valor and pagado >= valor - 1):
        return "tarde" if f_pago and f_pago > f else "a_tiempo"
    if pagado > 0:
        return "parcial"
    if f < hoy:
        return "no_pago"
    return "vence_hoy" if f == hoy else "por_vencer"


def anulado_despues(est_acu, f_act_acu, f) -> bool:
    return bool(est_acu) and est_acu not in ABIERTOS and bool(f_act_acu) and f_act_acu > f


def motivo(est_acu, f_act_acu, f, pagos_desde, contactos, gestiones) -> str:
    """Qué pasó con una cuota sin ningún pago (ver el orden en el encabezado)."""
    if anulado_despues(est_acu, f_act_acu, f):
        return "anulado"
    if pagos_desde > 0:
        return "pago_otra"
    if contactos:
        return "contactado"
    if gestiones:
        return "sin_contacto"
    return "sin_gestion"


def _limpio(txt) -> str:
    txt = " ".join(str(txt or "").split())
    return "" if txt.upper() in ("", "NO APLICA", "NONE", "NAN") else txt


def detalle_motivo(m, fila) -> str:
    """Grupo del porqué (se agrupa por este texto): la explicación del último contacto con su
    resultado («Acuerdo vigente: Confirma Pago»), el resultado de la última gestión…"""
    if m == "anulado":
        return (fila.get("est_acu") or "").capitalize()
    if m == "pago_otra":
        return ("Venía atrasado: el pago cubrió una cuota anterior" if fila.get("situacion") == "atrasado"
                else "Pago registrado que no quedó en esta cuota")
    if m == "contactado":
        ex = _limpio(fila.get("uc_ex")) or _limpio(fila.get("uc_rd"))
        if (fila.get("uc_canal") or "") == "LANDING PAGE":
            return "Entró a la landing" + (f" ({ex})" if ex else "")
        rp = _limpio(fila.get("uc_rp")).capitalize()
        return f"{rp}: {ex}" if rp and ex else (rp or ex or "Sin explicación")
    if m == "sin_contacto":
        return (_limpio(fila.get("ult_rp")) or _limpio(fila.get("ult_estado")) or "Sin resultado").capitalize()
    return ""


def gestion_antes(ges_antes, cont_antes) -> str:
    if cont_antes:
        return "contactado"
    return "gestionado" if ges_antes else "sin_gestion"


def clasificar(fila: dict, hoy: str) -> dict:
    """Agrega tipo, situación, estado, motivo, detalle y antes a una fila de sql_cuotas()."""
    f = fila["f"]
    fila["pagado"] = float(fila.get("pagado") or 0)
    fila["valor"] = float(fila.get("valor") or 0)
    fila["falta"] = max(0.0, fila["valor"] - fila["pagado"])
    fila["f_pago"] = fila.get("f_pagada") or (fila.get("primer_pago_desde") if fila.get("est_cuota") in ("PAGADA", "ABONADA") else None)
    fila["tipo"] = tipo_cuota(fila.get("es_gestion"), fila.get("previas"))
    fila["situacion"] = situacion(fila.get("previas"), fila.get("previas_sin_pagar"), fila.get("ult_pago"), f)
    fila["estado"] = estado_pago(f, hoy, fila.get("est_cuota"), fila["valor"], fila["pagado"], fila["f_pago"])
    contactos = (fila.get("cont_antes") or 0) + (fila.get("cont_despues") or 0)
    gestiones = (fila.get("ges_antes") or 0) + (fila.get("ges_despues") or 0)
    if fila["estado"] in PAGADOS or fila["estado"] == "parcial":
        fila["motivo"], fila["detalle"] = None, ""
    else:
        m = motivo(fila.get("est_acu"), fila.get("f_act_acu"), f, fila.get("pagos_desde") or 0, contactos, gestiones)
        fila["motivo"], fila["detalle"] = m, detalle_motivo(m, fila)
    fila["antes"] = gestion_antes(fila.get("ges_antes"), fila.get("cont_antes"))
    return fila


def pasa_situacion(fila, filtro) -> bool:
    if not filtro:
        return True
    if filtro == "vivos":
        return fila["situacion"] != "sin_pagos"
    return fila["situacion"] == filtro


def filtrar(filas, grupo="", operador="", situacion_f="vivos", tipo=""):
    return [x for x in filas
            if (not grupo or x.get("grupo") == grupo) and (not operador or x.get("operador") == operador)
            and (not tipo or x["tipo"] == tipo) and pasa_situacion(x, situacion_f)]


def _sumar(filas) -> dict:
    esp = sum(x["valor"] for x in filas)
    pag = sum(x["pagado"] for x in filas)
    return {"cuotas": len(filas), "clientes": len({x["cli"] for x in filas}), "esperado": round(esp),
            "pagado": round(pag), "falta": round(sum(x["falta"] for x in filas)),
            "pct": (pag / esp) if esp else None,
            "pagaron": sum(1 for x in filas if x["estado"] in PAGADOS)}


def _por(filas, clave, orden):
    """{id: [filas]} en el orden de la lista (id, nombre), solo los que tienen filas."""
    grupos = {}
    for x in filas:
        grupos.setdefault(x[clave], []).append(x)
    return [(k, n, grupos[k]) for k, n in orden if k in grupos]


def resumir(filas, hoy: str, mes: str, grupo="", operador="", situacion_f="vivos", tipo="",
            dia="", estado="", motivo_f="") -> dict:
    """Todo lo que pinta la página, de las filas clasificadas (todas las del mes + próximos días)."""
    en_mes = [x for x in filas if x["f"][:7] == mes]
    base = filtrar(en_mes, grupo, operador, "", tipo)            # todas las situaciones
    sel = [x for x in base if pasa_situacion(x, situacion_f)]
    hasta_hoy = [x for x in sel if x["f"] <= hoy]
    vencidas = [x for x in sel if x["f"] < hoy]
    de_hoy = [x for x in sel if x["f"] == hoy]
    fin_prox = (date.fromisoformat(hoy) + timedelta(days=DIAS_PROXIMOS)).isoformat()
    prox = [x for x in filtrar(filas, grupo, operador, situacion_f, tipo) if hoy < x["f"] <= fin_prox]
    resto = [x for x in sel if x["f"] > hoy]

    no_pago = [x for x in vencidas if x["estado"] == "no_pago"]
    otra = [x for x in no_pago if x["motivo"] == "pago_otra"]
    kpis = {
        "hasta_hoy": _sumar(hasta_hoy),
        "vencidas": _sumar(vencidas),
        "no_pago": {"cuotas": len(no_pago), "clientes": len({x["cli"] for x in no_pago}),
                    "valor": round(sum(x["valor"] for x in no_pago))},
        "parcial": _sumar([x for x in vencidas if x["estado"] == "parcial"]),
        "pago_otra": {"clientes": len({x["cli"] for x in otra}),
                      "valor": round(sum(min(x["valor"], x.get("pagos_desde") or 0) for x in otra))},
        "hoy": {**_sumar(de_hoy), "pendientes": sum(1 for x in de_hoy if x["estado"] == "vence_hoy")},
        "proximos": {**_sumar(prox), "hasta": fin_prox,
                     "sin_gestion": sum(1 for x in prox if not x.get("ges_antes")),
                     "sin_gestion_valor": round(sum(x["valor"] for x in prox if not x.get("ges_antes")))},
        "resto": _sumar(resto),
        "mes": _sumar(sel),
    }

    dias = []
    for f in sorted({x["f"] for x in sel}):
        d = [x for x in sel if x["f"] == f]
        s = _sumar(d)
        s.update({"fecha": f,
                  "v_a_tiempo": round(sum(x["valor"] for x in d if x["estado"] == "a_tiempo")),
                  "v_tarde": round(sum(x["valor"] for x in d if x["estado"] == "tarde")),
                  "v_parcial": round(sum(x["pagado"] for x in d if x["estado"] == "parcial")),
                  "v_falta": round(sum(x["falta"] for x in d if x["f"] < hoy)),
                  "v_pendiente": round(sum(x["falta"] for x in d if x["f"] >= hoy)),
                  "n": {e: sum(1 for x in d if x["estado"] == e) for e, _ in ESTADOS},
                  "m": {m: sum(1 for x in d if x["motivo"] == m and x["estado"] == "no_pago") for m, _ in MOTIVOS}})
        dias.append(s)

    # Qué pasó con los que no pagaron (del día elegido o de todo el mes) y si sirve gestionar antes.
    foco = [x for x in vencidas if not dia or x["f"] == dia]
    foco_np = [x for x in foco if x["estado"] == "no_pago"]
    motivos = []
    for m, nombre, xs in _por(foco_np, "motivo", MOTIVOS):
        subs = {}
        for x in xs:
            if x["detalle"]:
                s = subs.setdefault(x["detalle"], {"nombre": x["detalle"], "cuotas": 0, "valor": 0})
                s["cuotas"] += 1
                s["valor"] += x["valor"]
        subs = sorted(subs.values(), key=lambda s: -s["cuotas"])
        if len(subs) > 10:
            resto_s = subs[10:]
            subs = subs[:10] + [{"nombre": "Otros", "cuotas": sum(s["cuotas"] for s in resto_s),
                                 "valor": sum(s["valor"] for s in resto_s)}]
        motivos.append({"id": m, "nombre": nombre, "cuotas": len(xs), "clientes": len({x["cli"] for x in xs}),
                        "valor": round(sum(x["valor"] for x in xs)),
                        "subs": [{**s, "valor": round(s["valor"])} for s in subs]})
    antes = [{"id": k, "nombre": n, **_sumar(xs)} for k, n, xs in _por(foco, "antes", ANTES)]
    situaciones = []
    for k, n, xs in _por(base, "situacion", SITUACIONES):
        h = [x for x in xs if x["f"] <= hoy]
        situaciones.append({"id": k, "nombre": n, **_sumar(h), "resto": round(sum(x["valor"] for x in xs if x["f"] > hoy)),
                            "cuotas_mes": len(xs)})

    operaciones = []
    for g in ct.GRUPOS:
        xs = [x for x in hasta_hoy if x.get("grupo") == g]
        if not xs:
            continue
        ops = []
        for o in sorted({x["operador"] for x in xs}):
            ox = [x for x in xs if x["operador"] == o]
            ops.append({"operador": o, **_sumar(ox), **_conteo_motivos(ox, hoy)})
        operaciones.append({"grupo": g, **_sumar(xs), **_conteo_motivos(xs, hoy),
                            "operadores": sorted(ops, key=lambda o: -o["esperado"])})

    lista = elegir_clientes(filas, sel, hoy, dia, estado, motivo_f, fin_prox, prox)
    return {"kpis": kpis, "dias": dias, "motivos": motivos, "antes": antes, "situaciones": situaciones,
            "operaciones": operaciones, "clientes": [fila_cliente(x) for x in lista[:LIMITE_CLIENTES]],
            "clientes_total": len(lista),
            "operadores": sorted({(x.get("grupo") or "", x.get("operador") or "") for x in en_mes})}


def lista(filas, hoy: str, mes: str, grupo="", operador="", situacion_f="vivos", tipo="", dia="", estado="",
          motivo_f="", todo=False) -> list:
    """Las cuotas de la lista de la página (todas, sin el tope de pantalla) o, con todo, todas las
    del mes con los filtros de arriba. Para el CSV."""
    sel = filtrar([x for x in filas if x["f"][:7] == mes], grupo, operador, situacion_f, tipo)
    if todo:
        return sorted(sel, key=lambda x: (x["f"], -x["valor"]))
    fin_prox = (date.fromisoformat(hoy) + timedelta(days=DIAS_PROXIMOS)).isoformat()
    prox = [x for x in filtrar(filas, grupo, operador, situacion_f, tipo) if hoy < x["f"] <= fin_prox]
    return elegir_clientes(filas, sel, hoy, dia, estado, motivo_f, fin_prox, prox)


def _conteo_motivos(xs, hoy) -> dict:
    np_ = [x for x in xs if x["estado"] == "no_pago"]
    return {"no_pago_n": len(np_), "no_pago_v": round(sum(x["valor"] for x in np_)),
            **{f"m_{m}": sum(1 for x in np_ if x["motivo"] == m) for m, _ in MOTIVOS}}


def elegir_clientes(filas, sel, hoy, dia="", estado="", motivo_f="", fin_prox=None, prox=None):
    """Cuotas de la lista: del día elegido, de los próximos días o de todo el mes, con el estado y
    el motivo elegidos. Primero las que no pagaron y, dentro, las de más valor."""
    if dia == "proximos":
        xs = list(prox or [])
    elif dia:
        xs = [x for x in sel if x["f"] == dia]
    else:
        xs = list(sel)
    if estado:
        xs = [x for x in xs if x["estado"] == estado]
    if motivo_f:
        xs = [x for x in xs if x["motivo"] == motivo_f and x["estado"] == "no_pago"]
    orden = {e: i for i, (e, _) in enumerate(ESTADOS)}
    orden_lista = {"no_pago": 0, "parcial": 1, "vence_hoy": 2, "por_vencer": 3, "tarde": 4, "a_tiempo": 5}
    return sorted(xs, key=lambda x: (orden_lista.get(x["estado"], orden[x["estado"]]), -x["valor"], x["f"]))


CAMPOS_CLIENTE = ("cli", "acu", "f", "tipo", "num", "valor", "pagado", "falta", "f_pago", "estado", "motivo", "detalle",
                  "situacion", "antes", "operador", "grupo", "entidad", "est_acu", "fa", "canal_acu", "asesor_acu", "plazo",
                  "ges_antes", "cont_antes", "ges_despues", "cont_despues", "salientes", "pagos_desde",
                  "primer_pago_desde", "previas_sin_pagar",
                  "ult_pago", "ult_ts", "ult_canal", "ult_rp", "ult_ex", "ult_agente", "uc_ts", "uc_canal", "uc_rp", "uc_rd",
                  "uc_ex", "uc_agente")


def fila_cliente(x) -> dict:
    return {k: x.get(k) for k in CAMPOS_CLIENTE}


# ─────────────────────────────────────────────────────────────────────────────
# SQL
# ─────────────────────────────────────────────────────────────────────────────

def _lista(valores) -> str:
    return ct._lista(valores)


def sql_cuotas() -> str:
    """Una fila por cuota con fecha entre @ini y @fin (incluidas): valor, pagado, estado del
    acuerdo, situación previa (cuotas anteriores, último pago), pagos desde DIAS_ANTES días antes,
    gestiones alrededor de la fecha (antes / después, última y último contacto) y operador.
    Parámetros: @ini, @fin, @hoy (DATE), @g_desde, @g_hasta (TIMESTAMP)."""
    cont = f"estado IN ({_lista(CONTACTADO)}) AND canal NOT IN ({_lista(WEB)})"
    gstruct = "STRUCT(x.ts, x.canal, x.estado, x.rp, x.rd, x.ex, x.agente)"
    salida_g = lambda p: ", ".join(f"gs.{p}.{c} AS {p}_{c}" for c in ("canal", "estado", "rp", "rd", "ex", "agente"))
    return f"""
WITH plan AS (
  SELECT ID_PlanPago AS id_cuota, ID_AcuerdoPagoSalesforce AS acu, DATE(pla_fechaPagoCuota) AS f,
    DATE(pla_fechaPasoAPagada) AS f_pagada, UPPER(TRIM(IFNULL(pla_estado, ''))) AS est_cuota,
    UPPER(TRIM(IFNULL(pla_tipo, ''))) = 'GESTION' AS es_gestion, pla_numeroDeCuota AS num,
    CAST(IFNULL(pla_valorCuota, 0) AS FLOAT64) AS valor, CAST(IFNULL(pla_saldoPagado, 0) AS FLOAT64) AS saldo
  FROM `{TABLA_PLAN}`
  WHERE ID_AcuerdoPagoSalesforce IS NOT NULL AND pla_fechaPagoCuota IS NOT NULL
  QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_PlanPago ORDER BY pla_fechaActualiza DESC) = 1
),
mes AS (
  SELECT * FROM plan
  WHERE f BETWEEN @ini AND @fin AND valor >= {VALOR_MINIMO} AND est_cuota NOT LIKE '%ANTERIOR%'
),
acu AS (
  SELECT ID_AcuerdoSalesforce AS acu, ID_ContactoSalesforce AS cli, UPPER(TRIM(IFNULL(acu_Estado, ''))) AS est_acu,
    DATE(acu_FechaAcuerdoDePago) AS fa, DATE(acu_FechaActualiza) AS f_act_acu, acu_PlazoAceptado AS plazo,
    acu_CanalAcuerdo AS canal_acu,
    COALESCE(NULLIF(TRIM(acu_UserRbkName), ''), NULLIF(TRIM(acu_AgenteCall), '')) AS asesor_acu
  FROM `{TABLA_ACUERDOS}`
  WHERE ID_AcuerdoSalesforce IN (SELECT acu FROM mes)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_AcuerdoSalesforce ORDER BY acu_FechaActualiza DESC) = 1
),
pagos AS (
  SELECT acu, f, v FROM (
    SELECT ID_AcuerdoPagoSalesforce AS acu, DATE(reg_fechaRecaudo) AS f,
      CAST(IFNULL(reg_valorAplicado, reg_valorPago) AS FLOAT64) AS v, UPPER(IFNULL(reg_estado, '')) AS est
    FROM `{TABLA_PAGOS}`
    WHERE ID_AcuerdoPagoSalesforce IN (SELECT acu FROM mes)
    QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_RegistroPago ORDER BY reg_fechaActualiza DESC) = 1)
  WHERE v > 0 AND f IS NOT NULL AND est NOT LIKE '%ANULAD%'
),
prev AS (
  SELECT m.id_cuota,
    COUNTIF(NOT p.es_gestion AND p.valor >= {VALOR_MINIMO} AND p.f < m.f AND p.est_cuota NOT LIKE '%ANTERIOR%') AS previas,
    COUNTIF(NOT p.es_gestion AND p.valor >= {VALOR_MINIMO} AND p.f < m.f AND p.est_cuota = 'PENDIENTE PAGO'
            AND p.f >= DATE_SUB(m.f, INTERVAL {DIAS_SIN_PAGO} DAY)) AS previas_sin_pagar,
    MAX(IF(p.f_pagada < m.f, p.f_pagada, NULL)) AS ult_pagada
  FROM mes m JOIN plan p ON p.acu = m.acu
  GROUP BY 1
),
pag AS (
  SELECT m.id_cuota, MAX(IF(r.f < m.f, r.f, NULL)) AS ult_pago_reg,
    SUM(IF(r.f BETWEEN DATE_SUB(m.f, INTERVAL {DIAS_ANTES} DAY) AND @hoy, r.v, 0)) AS pagos_desde,
    MIN(IF(r.f BETWEEN DATE_SUB(m.f, INTERVAL {DIAS_ANTES} DAY) AND @hoy, r.f, NULL)) AS primer_pago_desde
  FROM mes m JOIN pagos r ON r.acu = m.acu
  GROUP BY 1
),
clis AS (SELECT DISTINCT cli FROM acu WHERE cli IS NOT NULL),
usr AS (
  SELECT Id, Name FROM `{TABLA_USUARIOS}` WHERE Id IS NOT NULL
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC) = 1
),
g AS (
  SELECT g.Contacto__c AS cli, g.Fecha_Gestion__c AS ts, DATE(g.Fecha_Gestion__c, '{TZ}') AS d,
    UPPER(TRIM(IFNULL(g.Canal__c, ''))) AS canal, UPPER(TRIM(IFNULL(g.Estado_Contacto__c, ''))) AS estado,
    g.Resultado_Principal__c AS rp, g.Resultado_Detalle__c AS rd, g.Explicacion__c AS ex,
    COALESCE(NULLIF(TRIM(u.Name), ''), NULLIF(TRIM(g.Agente__c), '')) AS agente
  FROM `{TABLA_GESTIONES}` g LEFT JOIN usr u ON u.Id = g.User_RBK__c
  WHERE g.Fecha_Gestion__c >= @g_desde AND g.Fecha_Gestion__c < @g_hasta AND g.Fecha_Gestion__c <= CURRENT_TIMESTAMP()
    AND NOT IFNULL(g.IsDeleted, FALSE) AND g.Contacto__c IN (SELECT cli FROM clis)
  QUALIFY ROW_NUMBER() OVER (PARTITION BY g.Id ORDER BY g.SystemModstamp DESC) = 1
),
gc AS (SELECT *, {cont} AS cont, canal IN ({_lista(SALIENTES)}) AS sal FROM g),
ges AS (
  SELECT m.id_cuota,
    COUNTIF(x.d <= m.f) AS ges_antes, COUNTIF(x.cont AND x.d <= m.f) AS cont_antes,
    COUNTIF(x.d > m.f) AS ges_despues, COUNTIF(x.cont AND x.d > m.f) AS cont_despues,
    COUNTIF(x.sal) AS salientes,
    ARRAY_AGG({gstruct} ORDER BY x.ts DESC LIMIT 1)[SAFE_OFFSET(0)] AS ult,
    ARRAY_AGG(IF(x.cont, {gstruct}, NULL) IGNORE NULLS ORDER BY x.ts DESC LIMIT 1)[SAFE_OFFSET(0)] AS uc
  FROM mes m JOIN acu a ON a.acu = m.acu
  JOIN gc x ON x.cli = a.cli AND x.d BETWEEN DATE_SUB(m.f, INTERVAL {DIAS_ANTES} DAY) AND DATE_ADD(m.f, INTERVAL {DIAS_DESPUES} DAY)
  GROUP BY 1
),
mp AS (
  SELECT Id_Acuerdo_Pago AS acu,
    ARRAY_AGG(STRUCT(NULLIF(TRIM(Operado_Por__c), '') AS op, NULLIF(TRIM(Entidad__c), '') AS ent)
              ORDER BY IFNULL(Valor_Capital__c, 0) DESC LIMIT 1)[SAFE_OFFSET(0)] AS m
  FROM `{TABLA_PRODUCTOS}` WHERE Id_Acuerdo_Pago IN (SELECT acu FROM mes)
  GROUP BY 1
),
mc AS (
  SELECT Contacto__c AS cli,
    ARRAY_AGG(NULLIF(TRIM(Operado_Por__c), '') IGNORE NULLS ORDER BY IFNULL(Valor_Capital__c, 0) DESC LIMIT 1)[SAFE_OFFSET(0)] AS op
  FROM `{TABLA_PRODUCTOS}`
  WHERE Contacto__c IN (SELECT cli FROM clis) AND UPPER(IFNULL(Operado_Por__c, '')) != 'PAZ_SALVO'
  GROUP BY 1
),
i AS (
  SELECT Contacto__c AS cli, ANY_VALUE(NULLIF(TRIM(Operado_Por__c), '')) AS op
  FROM `{TABLA_INTRADIA}` WHERE Contacto__c IN (SELECT cli FROM clis) GROUP BY 1
),
fin AS (
  SELECT m.id_cuota, m.acu, a.cli, m.f, m.num, m.es_gestion, m.valor,
    IF(m.est_cuota = 'PAGADA', m.valor, GREATEST(0, LEAST(m.valor, m.valor - m.saldo))) AS pagado,
    m.est_cuota, m.f_pagada, a.est_acu, a.fa, a.f_act_acu, a.plazo, a.canal_acu, a.asesor_acu,
    COALESCE(NULLIF(i.op, 'PAZ_SALVO'), NULLIF(mp.m.op, 'PAZ_SALVO'), mc.op, i.op, mp.m.op, 'SIN OPERADOR') AS operador,
    mp.m.ent AS entidad,
    IFNULL(pv.previas, 0) AS previas, IFNULL(pv.previas_sin_pagar, 0) AS previas_sin_pagar,
    NULLIF(GREATEST(IFNULL(pv.ult_pagada, DATE '1900-01-01'), IFNULL(pg.ult_pago_reg, DATE '1900-01-01')),
           DATE '1900-01-01') AS ult_pago,
    IFNULL(pg.pagos_desde, 0) AS pagos_desde, pg.primer_pago_desde,
    IFNULL(gs.ges_antes, 0) AS ges_antes, IFNULL(gs.cont_antes, 0) AS cont_antes,
    IFNULL(gs.ges_despues, 0) AS ges_despues, IFNULL(gs.cont_despues, 0) AS cont_despues,
    IFNULL(gs.salientes, 0) AS salientes,
    DATETIME(gs.ult.ts, '{TZ}') AS ult_ts, {salida_g("ult")},
    DATETIME(gs.uc.ts, '{TZ}') AS uc_ts, {salida_g("uc")}
  FROM mes m
  JOIN acu a ON a.acu = m.acu
  LEFT JOIN prev pv ON pv.id_cuota = m.id_cuota
  LEFT JOIN pag pg ON pg.id_cuota = m.id_cuota
  LEFT JOIN ges gs ON gs.id_cuota = m.id_cuota
  LEFT JOIN mp ON mp.acu = m.acu
  LEFT JOIN mc ON mc.cli = a.cli
  LEFT JOIN i ON i.cli = a.cli
  WHERE a.est_acu IN ({_lista(ABIERTOS)}) OR m.est_cuota IN ('PAGADA', 'ABONADA') OR a.f_act_acu > m.f
)
SELECT *, {ct.sql_grupo('operador')} AS grupo FROM fin"""


def sql_cortes() -> str:
    """Hora de lo último que trae cada fuente (plan de pagos y gestiones de hoy). Parámetro @hoy."""
    return f"""
SELECT (SELECT MAX(pla_fechaActualiza) FROM `{TABLA_PLAN}`) AS plan,
  (SELECT DATETIME(MAX(Fecha_Gestion__c), '{TZ}') FROM `{TABLA_GESTIONES}`
   WHERE Fecha_Gestion__c >= TIMESTAMP(@hoy, '{TZ}') AND Fecha_Gestion__c <= CURRENT_TIMESTAMP()) AS gestiones"""


# ─────────────────────────────────────────────────────────────────────────────
# Lectura
# ─────────────────────────────────────────────────────────────────────────────

def meses_disponibles(hoy: date) -> list:
    """De PRIMER_MES al mes siguiente (lo que viene) — el más reciente primero."""
    sig = ct.mes_de(ct.fin_mes(ct.mes_de(hoy)) + timedelta(days=1))
    meses, m = [], sig
    while m >= PRIMER_MES:
        meses.append(m)
        m = ct.mes_anterior(m)
    return meses


def rango(mes: str, hoy: date) -> tuple:
    """(ini, fin) de las cuotas que se leen: el mes y, si el mes incluye hoy o es el siguiente,
    también los próximos DIAS_PROXIMOS días (aunque caigan en el otro mes)."""
    ini, fin = ct.inicio_mes(mes), ct.fin_mes(mes)
    if fin >= hoy:
        fin = max(fin, hoy + timedelta(days=DIAS_PROXIMOS))
    return ini, fin


def _ts(d: date):
    return pytz.timezone(TZ).localize(datetime(d.year, d.month, d.day))


def leer(client, mes: str, hoy: date, refrescar=False) -> dict:
    """{filas: clasificadas, cortes} del mes (guardado con contacto._guardado)."""
    ini, fin = rango(mes, hoy)
    vivo = fin >= hoy

    def calcular():
        g_desde = ini - timedelta(days=DIAS_ANTES)
        g_hasta = min(fin + timedelta(days=DIAS_DESPUES), hoy) + timedelta(days=1)
        params = [bigquery.ScalarQueryParameter("ini", "DATE", ini), bigquery.ScalarQueryParameter("fin", "DATE", fin),
                  bigquery.ScalarQueryParameter("hoy", "DATE", hoy),
                  bigquery.ScalarQueryParameter("g_desde", "TIMESTAMP", _ts(g_desde)),
                  bigquery.ScalarQueryParameter("g_hasta", "TIMESTAMP", _ts(g_hasta))]
        cfg = bigquery.QueryJobConfig(query_parameters=params)
        with ThreadPoolExecutor(max_workers=2) as ex:
            fut_c = ex.submit(lambda: list(client.query(sql_cortes(), job_config=bigquery.QueryJobConfig(
                query_parameters=[params[2]])).result()))
            job = client.query(sql_cuotas(), job_config=cfg)
            filas = _a_dicts(job.result())
            cortes = fut_c.result()
        c = cortes[0] if cortes else None
        hoy_s = hoy.isoformat()
        for x in filas:
            clasificar(x, hoy_s)
        log.info("Recaudo esperado %s: %d cuotas, %.2f GB", mes, len(filas), (job.total_bytes_processed or 0) / 1e9)
        return {"filas": filas, "hoy": hoy_s,
                "corte_plan": c["plan"].strftime("%d/%m/%Y %H:%M") if c and c["plan"] else None,
                "corte_gestiones": c["gestiones"].strftime("%d/%m/%Y %H:%M") if c and c["gestiones"] else None}

    if vivo:
        return ct._guardado(("recaudo_esperado", mes, hoy), TTL_VIVO, calcular, refrescar, vencido_max=VENCIDO_VIVO)
    return ct._guardado(("recaudo_esperado", mes, hoy), TTL_CERRADO, calcular, refrescar)


def _a_dicts(resultado) -> list:
    """Filas como dicts: fechas en texto ISO, números en float, booleanos e int como vienen."""
    salida = []
    for fila in resultado:
        d = {}
        for k, v in fila.items():
            if v is None or isinstance(v, (str, bool, int)):
                d[k] = v
            elif isinstance(v, (date, datetime)):
                d[k] = v.isoformat()
            else:
                d[k] = float(v)
        salida.append(d)
    return salida


# ─────────────────────────────────────────────────────────────────────────────
# Detalle de un cliente
# ─────────────────────────────────────────────────────────────────────────────

def cli_valido(cli: str) -> bool:
    return isinstance(cli, str) and len(cli) in (15, 18) and cli.isalnum()


def detalle_cliente(client, cli: str, hoy: date, refrescar=False) -> dict:
    """Acuerdos, plan de pagos, pagos registrados y gestiones de los últimos 120 días de un cliente
    (sin observaciones ni teléfonos)."""
    def calcular():
        p_cli = [bigquery.ScalarQueryParameter("cli", "STRING", cli)]
        desde = hoy - timedelta(days=120)
        q_acu = f"""
SELECT ID_AcuerdoSalesforce AS acu, UPPER(TRIM(IFNULL(acu_Estado, ''))) AS est_acu, DATE(acu_FechaAcuerdoDePago) AS fa,
  DATE(acu_FechaActualiza) AS f_act_acu, acu_PlazoAceptado AS plazo, acu_CanalAcuerdo AS canal_acu,
  COALESCE(NULLIF(TRIM(acu_UserRbkName), ''), NULLIF(TRIM(acu_AgenteCall), '')) AS asesor_acu,
  CAST(acu_VrTotalAcuerdo AS FLOAT64) AS vr_total, CAST(acu_VrCuotaMensual AS FLOAT64) AS vr_cuota,
  acu_DiaPagoCuotaMensual AS dia_pago, acu_FrecuenciaPago AS frecuencia
FROM `{TABLA_ACUERDOS}` WHERE ID_ContactoSalesforce = @cli
QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_AcuerdoSalesforce ORDER BY acu_FechaActualiza DESC) = 1
ORDER BY fa DESC LIMIT 12"""
        q_plan = f"""
SELECT ID_AcuerdoPagoSalesforce AS acu, pla_numeroDeCuota AS num, UPPER(TRIM(IFNULL(pla_tipo, ''))) AS tipo_plan,
  DATE(pla_fechaPagoCuota) AS f, CAST(pla_valorCuota AS FLOAT64) AS valor, CAST(pla_saldoPagado AS FLOAT64) AS saldo,
  UPPER(TRIM(IFNULL(pla_estado, ''))) AS est_cuota, DATE(pla_fechaPasoAPagada) AS f_pagada
FROM `{TABLA_PLAN}`
WHERE ID_AcuerdoPagoSalesforce IN (SELECT ID_AcuerdoSalesforce FROM `{TABLA_ACUERDOS}` WHERE ID_ContactoSalesforce = @cli)
QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_PlanPago ORDER BY pla_fechaActualiza DESC) = 1
ORDER BY acu, f, num"""
        q_pagos = f"""
SELECT ID_AcuerdoPagoSalesforce AS acu, DATE(reg_fechaRecaudo) AS f,
  CAST(IFNULL(reg_valorAplicado, reg_valorPago) AS FLOAT64) AS valor, reg_canal AS canal, reg_estado AS estado
FROM `{TABLA_PAGOS}` WHERE ID_ContactoSalesforce = @cli
QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_RegistroPago ORDER BY reg_fechaActualiza DESC) = 1
ORDER BY f DESC LIMIT 60"""
        q_ges = f"""
WITH usr AS (SELECT Id, Name FROM `{TABLA_USUARIOS}` WHERE Id IS NOT NULL
             QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC) = 1)
SELECT DATETIME(g.Fecha_Gestion__c, '{TZ}') AS ts, g.Canal__c AS canal, g.Estado_Contacto__c AS estado,
  g.Resultado_Principal__c AS rp, g.Resultado_Detalle__c AS rd, g.Explicacion__c AS ex,
  COALESCE(NULLIF(TRIM(u.Name), ''), NULLIF(TRIM(g.Agente__c), '')) AS agente
FROM `{TABLA_GESTIONES}` g LEFT JOIN usr u ON u.Id = g.User_RBK__c
WHERE g.Fecha_Gestion__c >= TIMESTAMP(@desde, '{TZ}') AND g.Fecha_Gestion__c <= CURRENT_TIMESTAMP()
  AND g.Contacto__c = @cli AND NOT IFNULL(g.IsDeleted, FALSE)
QUALIFY ROW_NUMBER() OVER (PARTITION BY g.Id ORDER BY g.SystemModstamp DESC) = 1
ORDER BY ts DESC LIMIT 300"""
        q_op = f"""SELECT ANY_VALUE(Operado_Por__c) AS op, ANY_VALUE(localizado_historico) AS loc,
  ANY_VALUE(DATETIME(Fecha_Ultimo_contacto)) AS fuc, ANY_VALUE(Num_Barridos_mes) AS barridos
FROM `{TABLA_INTRADIA}` WHERE Contacto__c = @cli"""

        def correr(sql, extra=()):
            cfg = bigquery.QueryJobConfig(query_parameters=p_cli + list(extra))
            return _a_dicts(client.query(sql, job_config=cfg).result())

        with ThreadPoolExecutor(max_workers=5) as ex:
            f_acu, f_plan, f_pagos = ex.submit(correr, q_acu), ex.submit(correr, q_plan), ex.submit(correr, q_pagos)
            f_ges = ex.submit(correr, q_ges, [bigquery.ScalarQueryParameter("desde", "DATE", desde)])
            f_op = ex.submit(correr, q_op)
            acuerdos, plan, pagos, gestiones, op = f_acu.result(), f_plan.result(), f_pagos.result(), f_ges.result(), f_op.result()
        for c in plan:
            v, s = c.get("valor") or 0, c.get("saldo") or 0
            c["pagado"] = v if c["est_cuota"] == "PAGADA" else max(0, min(v, v - s))
        return {"cli": cli, "acuerdos": acuerdos, "plan": plan, "pagos": pagos, "gestiones": gestiones,
                "intradia": op[0] if op else {}, "desde_gestiones": desde.isoformat()}

    return ct._guardado(("recaudo_esperado_cliente", cli, hoy), TTL_CLIENTE, calcular, refrescar)


# ─────────────────────────────────────────────────────────────────────────────
# CSV
# ─────────────────────────────────────────────────────────────────────────────

COLUMNAS_CSV = [
    ("f", "Fecha cuota"), ("cli", "Contacto__c"), ("acu", "Acuerdo"), ("operador", "Operador"), ("grupo", "Operación"),
    ("entidad", "Entidad"), ("tipo", "Tipo de cuota"), ("num", "Número de cuota"), ("valor", "Valor cuota"),
    ("pagado", "Pagado"), ("falta", "Falta"), ("f_pago", "Fecha de pago"), ("estado", "Estado del pago"),
    ("motivo", "Qué pasó"), ("detalle", "Detalle"), ("situacion", "Situación del acuerdo"),
    ("est_acu", "Estado del acuerdo"), ("fa", "Fecha del acuerdo"), ("canal_acu", "Canal del acuerdo"),
    ("asesor_acu", "Asesor del acuerdo"), ("plazo", "Plazo"), ("previas_sin_pagar", "Cuotas atrasadas (6 meses)"),
    ("ult_pago", "Último pago antes de la fecha"), ("pagos_desde", "Pagos al acuerdo desde 7 días antes"),
    ("ges_antes", "Gestiones 7 días antes"), ("cont_antes", "Contactos 7 días antes"),
    ("ges_despues", "Gestiones después (30 días)"), ("cont_despues", "Contactos después (30 días)"),
    ("salientes", "Intentos salientes"), ("ult_ts", "Última gestión"), ("ult_canal", "Canal última gestión"),
    ("ult_rp", "Resultado última gestión"), ("ult_agente", "Agente última gestión"),
    ("uc_ts", "Último contacto"), ("uc_rp", "Resultado último contacto"), ("uc_ex", "Explicación último contacto"),
    ("uc_agente", "Agente último contacto"),
]
NOMBRES_CSV = {"tipo": NOMBRE_TIPO, "estado": NOMBRE_ESTADO, "motivo": NOMBRE_MOTIVO, "situacion": NOMBRE_SITUACION}


def csv_texto(filas) -> str:
    """CSV con ; y BOM (Excel en español)."""
    def celda(k, v):
        if v is None:
            return ""
        if k in NOMBRES_CSV:
            v = NOMBRES_CSV[k].get(v, v)
        elif isinstance(v, float):
            v = str(round(v)) if v == v else ""
        v = str(v).replace("T", " ") if k in ("ult_ts", "uc_ts") else str(v)
        return " ".join(v.split())
    salida = io.StringIO()
    w = csv.writer(salida, delimiter=";", lineterminator="\r\n")
    w.writerow([n for _, n in COLUMNAS_CSV])
    for x in filas:
        w.writerow([celda(k, x.get(k)) for k, _ in COLUMNAS_CSV])
    return "﻿" + salida.getvalue()
