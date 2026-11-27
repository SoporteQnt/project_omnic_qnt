"""
informe_marcador.py — Informe gerencial por campaña del marcador (EstaQ).

Para los directores, cada hora: qué campañas mover, revisar o reforzar. Un
bloque por operación (DIGITAL, SATELITES, MANTENIMIENTO, RBK, JURIDICO,
RECAUDO: cada director encuentra todo lo suyo junto; la operación de una
campaña es la de la mayoría de sus clientes en el intradía) y dentro, una
tabla por tipo. Cada campaña se compara con las de su tipo de TODAS las
operaciones (contacto.grupo_marcador: el predictivo se parte en Contacto y
Localización según localizado_historico de sus clientes).

Cada tipo se mide distinto:
  - Predictivo (pasa la llamada a un agente): por CONTACTO en SalesForce
    (contacto.medir_marcador: contactos efectivos ÷ registros, acuerdos) con
    el veredicto de contacto.veredicto. La contestación y los transferidos
    se muestran como contexto.
      menos de la mitad de su tipo → Mover ya · menos del 85% → Revisar ·
      115% o más → Reforzar · lo demás → Mantener · muy pronto → Esperar
  - IVR doble/triple vía (ColaOpcion): como el predictivo, por CONTACTO.
  - IVR Audio y Cola: por CONTESTACIÓN del marcador
    (dashboard_marcador: contestados ÷ marcados) con las reglas de
    recomendar_campana: ≥ UMBRAL_PUNTOS sobre su tipo → Reforzar; ≥
    UMBRAL_PUNTOS debajo → Revisar; además menos de FRACCION_SUSPENDER de su
    tipo → Mover ya (pausar); lo demás → Mantener. Positivos IVR como contexto.
Las campañas sin llamadas en la última MINUTOS_ACTIVA van en una línea al
final de su operación (ya no se pueden mover; el detalle está en el Excel).

Gmail recorta los correos de más de ~102 KB: el HTML usa tablas, una hoja de
estilos en el <head> y clases cortas. Envío por Gmail (SMTP con contraseña de
aplicación) con la sección "gmail" de config.json. Sin Flask: el cliente de
BigQuery y la configuración llegan como parámetro.
"""

import io
import smtplib
import time
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from html import escape

import dashboard_marcador as dm
import contacto as ct

# Una campaña está activa si su última llamada fue hace menos de esto (el
# marcador tarda hasta ~30 min en subir a BigQuery).
MINUTOS_ACTIVA = 60

# Espera antes del único reintento de un correo que no salió por la red (_enviar).
REINTENTO_ENVIO_SEG = 120

ACCIONES = ["Mover ya", "Revisar", "Reforzar", "Mantener", "Esperar", "Sin llamadas"]

# Grupos de comparación (contacto.grupo_marcador): el predictivo se parte en
# Contacto y Localización según localizado_historico de sus clientes.
PRED_CONTACTO, PRED_LOCALIZACION = "Predictivo · Contacto", "Predictivo · Localización"
TIPOS = [PRED_CONTACTO, PRED_LOCALIZACION, "Audio", "ColaOpcion", "Cola"]
NOMBRE_TIPO = {PRED_CONTACTO: "Predictivo · Contacto", PRED_LOCALIZACION: "Predictivo · Localización",
               "Audio": "IVR · Audio", "ColaOpcion": "IVR · Doble/triple vía", "Cola": "IVR · Cola"}
COLOR_TIPO = {PRED_CONTACTO: "#175cd3", PRED_LOCALIZACION: "#0086c9", "Audio": "#6941c6", "ColaOpcion": "#0e9384",
              "Cola": "#c4320a"}

# Operación por Operado_Por__c (el dominante de la campaña).
OPERACIONES = ["DIGITAL", "SATELITES", "MANTENIMIENTO", "RBK", "JURIDICO", "RECAUDO", "OTROS"]
COLOR_OPERACION = {"DIGITAL": "#1570ef", "SATELITES": "#6938ef", "MANTENIMIENTO": "#039855", "RBK": "#dc6803",
                   "JURIDICO": "#3e4784", "RECAUDO": "#c11574", "OTROS": "#667085"}
SATELITES = set(ct.OPERADORES_EXTERNOS) | {"MAPNOVA", "ESTA_BIEN_GROUP"}
JURIDICO = {"QNT_JUD", "QNT_PERSONA_JURIDICA"}


def operacion(operador: str) -> str:
    o = (operador or "").strip().upper()
    if o.startswith("DIGITAL"):
        return "DIGITAL"
    if o in SATELITES:  # MORACERO* va a OTROS en todo Omnic (jcdelgadillo 12/11/2026)
        return "SATELITES"
    if "MANT" in o:
        return "MANTENIMIENTO"
    if o.startswith("QNT_RBK"):
        return "RBK"
    if o in JURIDICO:
        return "JURIDICO"
    if o == "QNT_RECAUDO":
        return "RECAUDO"
    return "OTROS"


def es_predictivo(tipo: str) -> bool:
    return (tipo or "").startswith("Predictivo")


# El IVR doble y triple vía (ColaOpcion: el cliente marca 1 y pasa a un asesor)
# se mide por contacto como el predictivo; Audio y Cola, por contestación.
POR_CONTACTO_IVR = {"ColaOpcion"}


# Campañas cargadas sin Contacto__c en Info 1 (por fuera del aplicativo): sin
# cliente no hay gestiones ni acuerdos que cruzar, así que se miden por
# contestación aunque sean predictivo o doble vía, en un grupo aparte.
SIN_CLIENTE = " · sin Contacto__c"


def por_contacto(tipo: str) -> bool:
    """Si el tipo se mide por contactabilidad (si no, por contestación). En las
    filas y tipos del informe la clave "predictivo" guarda este valor."""
    if (tipo or "").endswith(SIN_CLIENTE):
        return False
    return es_predictivo(tipo) or tipo in POR_CONTACTO_IVR


def tareas_sin_cliente(tareas: list, contestacion: dict, ahora: datetime) -> list:
    """Tareas (forma de contacto.medir_marcador) de las campañas con llamadas del
    día que no tienen ningún Contacto__c en Info 1: sin esto no salían en el
    informe ni en En vivo ("Sin datos"). Audio y Cola quedan en su tipo (igual se
    miden por contestación); el resto en "<tipo> · sin Contacto__c"."""
    ya = {str(t["campana"]) for t in tareas}
    hoy = ahora.date()
    salida = []
    for cid, c in contestacion.items():
        if str(cid) in ya or not c.get("primera"):
            continue
        tipo = c.get("tipo") or "Marcador"
        desde = datetime.strptime(c["primera"], "%Y-%m-%d %H:%M")
        hasta = datetime.strptime(c["ultima"], "%Y-%m-%d %H:%M") if c.get("ultima") else desde
        salida.append({"id": f"m{cid}", "nombre": c.get("nombre") or f"Campaña {cid}", "operador": "",
                       "objetivo": tipo, "estrategia": f"Marcador · {tipo} · campaña {cid} · sin Contacto__c",
                       "desde": desde, "hasta": None if desde.date() == hoy else hasta,
                       "registros": dm._base_campana(c), "contactos": [], "origen": "marcador",
                       "grupo": tipo if tipo in ("Audio", "Cola") else tipo + SIN_CLIENTE, "campana": cid,
                       "ultima": c.get("ultima") or "", "sin_cliente": True})
    return salida


def _orden_tipo(tipo: str) -> int:
    return TIPOS.index(tipo) if tipo in TIPOS else len(TIPOS)


def leer_contestacion(client, dia: date) -> dict:
    """{CodCampanna: fila de dashboard_marcador con porcentajes (0-100)} del día."""
    params = dm._parametros_filtro(dia, dia, "", "", "", [], [], False)
    filas = [dm._con_porcentajes(f) for f in dm._ejecutar(client, dm.CONSULTAS["campanas"], params)]
    return {f["campana_id"]: f for f in filas}


def accion_predictivo(t: dict, c: dict, promedio: float) -> tuple:
    """(acción, qué hacer) de un predictivo: solo por contacto contra su tipo.
    Misma escala que el IVR: menos de FRACCION_SUSPENDER del tipo → Mover ya;
    menos de SEG_MALA → Revisar; SEG_BUENA o más → Reforzar. Antes de
    SEG_MIN_MINUTOS no se califica (contacto.veredicto)."""
    v = t["veredicto"]
    if v["estado"] == "espera":
        return "Esperar", v["accion"]
    r = t["contactabilidad"] / t["referencia"] if t["contactabilidad"] is not None and t["referencia"] else 0
    marcador = ""
    if c.get("marcados") and (c.get("pct_contacto") or 0) <= promedio - dm.UMBRAL_PUNTOS:
        causa = dm.causa_principal(c)
        marcador = f" Además el marcador contesta poco: falla {causa['nombre'].lower()} ({dm._p(causa['pct'])})."
    if r < dm.FRACCION_SUSPENDER:
        return "Mover ya", ("Contacta menos de la mitad que su tipo: cambiarla (otra base, franja u operador)."
                            + marcador)
    if r < ct.SEG_MALA:
        return "Revisar", ("Contacta por debajo de su tipo: revisar la base o la franja; si en 30 min sigue igual, "
                           "cambiarla." + marcador)
    if r >= ct.SEG_BUENA:
        return "Reforzar", v["accion"]
    return "Mantener", "Contacta como su tipo: mantenerla."


def accion_ivr(c: dict, promedio: float) -> tuple:
    """(acción, qué hacer) de un IVR: solo por contestación contra su tipo
    (mismas reglas de dashboard_marcador.recomendar_campana)."""
    marcados = c.get("marcados") or 0
    if not marcados:
        return "Esperar", "Aún no tiene registros marcados: revisar que esté activa y con base."
    pct = c.get("pct_contacto") or 0.0
    dif = pct - promedio
    causa = dm.causa_principal(c)
    falla = f"falla {causa['nombre'].lower()} ({dm._p(causa['pct'])})"
    aviso = f" Preliminar: solo {dm._num(marcados)} marcados." if marcados < dm.MIN_MARCADOS_DECISION else ""
    if pct < promedio * dm.FRACCION_SUSPENDER and dif <= -dm.UMBRAL_PUNTOS:
        return "Mover ya", f"Contesta menos de la mitad que su tipo; {falla}. Pausarla y revisar la base.{aviso}"
    if dif <= -dm.UMBRAL_PUNTOS:
        return "Revisar", f"Contesta {dm._pts(abs(dif))} puntos menos que su tipo; {falla}: {causa['accion']}.{aviso}"
    if dif >= dm.UMBRAL_PUNTOS:
        pos = c.get("positivos_ivr") or 0
        extra = f" {dm._num(pos)} positivos IVR para gestionar con asesor." if pos else ""
        return "Reforzar", f"Contesta {dm._pts(dif)} puntos más que su tipo: darle más volumen.{extra}{aviso}"
    return "Mantener", f"Contesta como su tipo: seguir igual.{aviso}"


def _resumir(filas: list, contestacion: dict) -> dict:
    tot = {k: sum(f[k] or 0 for f in filas) for k in ("marcados", "efectivos", "acuerdos", "registros", "positivos_ivr",
                                                       "transferidos", "filas_ivr", "nuevos", "contactos",
                                                       "valor_acuerdos")}
    contestados = sum((contestacion.get(f["campana"]) or {}).get("contestados") or 0 for f in filas)
    tot.update({"campanas": len(filas), "activas": sum(f["activa"] for f in filas),
                "pct_contestacion": dm._pct(contestados, tot["marcados"]),
                "pct_positivos": dm._pct(tot["positivos_ivr"], tot["filas_ivr"]),
                "contactabilidad": ct._pct(tot["efectivos"], tot["registros"])})
    tot["cuenta"] = {s: sum(1 for f in filas if f["seccion"] == s) for s in ACCIONES}
    return tot


# Semáforo de avisos: cuántas veces en el día el correo programado avisó "Mover
# ya" de una campaña (tabla avisos_informe_marcador en app.db, la guarda app.py
# solo al enviar). Al llegar a MAX_AVISOS la campaña queda resaltada el resto
# del día, aunque después cambie de estado o deje de marcar.
MAX_AVISOS = 4


def aplicar_avisos(d: dict, previos: dict) -> list:
    """Pone en cada fila 'avisos' (los del día + este informe si es Mover ya y
    está activa) y 'resaltada'. previos: {CodCampanna: veces ya avisadas}.
    Devuelve las campañas que este informe avisa (para guardarlas al enviar)."""
    nuevos = []
    for f in d["filas"]:
        nuevo = f["activa"] and f["seccion"] == "Mover ya"
        if nuevo:
            nuevos.append(f)
        f["avisos"] = previos.get(f["campana"], 0) + (1 if nuevo else 0)
        f["resaltada"] = f["avisos"] >= MAX_AVISOS
    d["resaltadas"] = [f for f in d["filas"] if f["resaltada"]]
    return nuevos


# "Lo que está funcionando": las mejores campañas del día de cada tipo en todas
# las operaciones (activas o ya terminadas), para que cada director vea qué
# replicar. Solo entran con volumen suficiente y por encima de su tipo.
MAX_FUNCIONANDO = 3
MIN_REGISTROS_FUNCIONANDO = 300   # predictivo: registros de la campaña


def lo_que_funciona(filas: list, tipos: list) -> list:
    """[{tipo, predictivo, referencia, campanas: [fila + 'veces']}] por tipo.
    Predictivo: contactabilidad ≥ SEG_BUENA de su tipo, ≥ MIN_REGISTROS y ≥
    SEG_MIN_MINUTOS marcando; IVR: contestación ≥ UMBRAL_PUNTOS sobre su tipo
    con ≥ MIN_MARCADOS_DECISION marcados. Orden: veces su tipo."""
    salida = []
    for tp in tipos:
        pred = tp["predictivo"]
        ref = tp["contactabilidad"] if pred else tp["pct_contestacion"]
        if not ref:
            continue
        mejores = []
        for f in filas:
            if f["tipo"] != tp["tipo"]:
                continue
            if pred:
                ok = (f["registros"] >= MIN_REGISTROS_FUNCIONANDO and f["minutos"] >= ct.SEG_MIN_MINUTOS
                      and f["contactabilidad"] is not None and f["contactabilidad"] >= ref * ct.SEG_BUENA)
                valor = f["contactabilidad"]
            else:
                ok = (f["marcados"] >= dm.MIN_MARCADOS_DECISION and f["pct_contestacion"] is not None
                      and f["pct_contestacion"] - ref >= dm.UMBRAL_PUNTOS)
                valor = f["pct_contestacion"]
            if ok:
                mejores.append({**f, "veces": valor / ref})
        mejores.sort(key=lambda f: -f["veces"])
        if mejores:
            salida.append({"tipo": tp["tipo"], "predictivo": pred, "referencia": ref,
                           "campanas": mejores[:MAX_FUNCIONANDO]})
    return salida


def con_resultados(medidas: dict, resultados) -> dict:
    """Medidas con los contactos y acuerdos de resultados_marcador (las mismas fuentes y
    reglas de Performance › Diario y el Inicio, cliente por cliente; jcdelgadillo
    26/11/2026): efectivos = todos los clientes contactados del día que generó la
    campaña (nuevos localizados + contacto del mes + recontactos) y acuerdos = los del
    comité que generó. Sin resultados (None) quedan las de medir_marcador. No toca la
    caché: devuelve una copia."""
    if resultados is None:
        return medidas
    salida = {}
    for clave, m in medidas.items():
        r = resultados.get(clave[1:] if clave.startswith("m") else clave) or {}
        salida[clave] = {**m, "efectivos": (r.get("contactos") or 0) + (r.get("recontactos") or 0),
                         "acuerdos": r.get("acuerdos") or 0}
    return salida


def armar_informe(tareas: list, medidas: dict, contestacion: dict, ahora: datetime, resultados=None) -> dict:
    """Filas por campaña con su acción, totales y la estructura tipo → operación.
    tareas/medidas: de contacto.medir_marcador; contestacion: de leer_contestacion;
    resultados: por_campana de resultados_marcador ({CodCampanna: contactos, recontactos,
    nuevos, acuerdos, valor_acuerdos}) o None si no se pudo leer.
    Cada contacto suma a su métrica sin importar el grupo de la campaña: el de un
    cliente que nunca había sido contactado es un nuevo localizado (Localización); los
    demás, de clientes LOCALIZADO o PERDIDO, son contactos (Contacto)."""
    ahora = ahora.replace(tzinfo=None)
    tareas = tareas + tareas_sin_cliente(tareas, contestacion, ahora)
    medidas = con_resultados(medidas, resultados)
    seg = ct.seguimiento_tareas(tareas, medidas, ahora)["tareas"]
    marc = [contestacion[t["campana"]] for t in seg if t["campana"] in contestacion]
    _, por_tipo = dm.armar_resumen(marc)
    limite = (ahora - timedelta(minutes=MINUTOS_ACTIVA)).strftime("%Y-%m-%d %H:%M")
    filas = []
    for t in seg:
        c = contestacion.get(t["campana"]) or {}
        # Contestación promedio del tipo del marcador (Predictivo, Audio…): en
        # el predictivo es solo contexto.
        prom = (por_tipo.get(t["objetivo"]) or {}).get("pct_contacto") or 0.0
        if por_contacto(t["grupo"]):
            accion, que_hacer = accion_predictivo(t, c, prom)
        else:
            accion, que_hacer = accion_ivr(c, prom)
        activa = bool(t.get("ultima")) and t["ultima"] >= limite
        base = dm._base_campana(c) if c else t["registros"]
        r = (resultados or {}).get(str(t["campana"])) or {}
        nuevos = (r.get("nuevos") or 0) if resultados is not None else None
        filas.append({
            "campana": t["campana"], "nombre": t["nombre"], "tipo": t["grupo"], "operador": t["operador"],
            "operacion": operacion(t["operador"]),
            "mide": "Contacto" if por_contacto(t["grupo"]) else "Contestación",
            "desde": t["desde"][11:16], "ultima": (t.get("ultima") or "")[11:16], "activa": activa,
            "seccion": accion if activa else "Sin llamadas", "accion": accion,
            "base": base, "marcados": c.get("marcados") or 0,
            "avance": dm._pct(base - (c.get("pendientes") or 0), base) if c else None,
            "pct_contestacion": c.get("pct_contacto"), "pct_contestacion_tipo": prom,
            "pct_maquina": c.get("pct_maquina"), "pct_no_contesta": c.get("pct_no_contesta"),
            "pct_desconectado": c.get("pct_desconectado"), "positivos_ivr": c.get("positivos_ivr") or 0,
            "escucho": c.get("escucho") or 0, "interactuo": c.get("interactuo") or 0, "filas_ivr": c.get("filas_ivr") or 0,
            "pct_positivos": dm._pct(c.get("positivos_ivr") or 0, c.get("filas_ivr") or 0),
            "transferidos": c.get("al_agente") or 0,
            "llamadas": c.get("llamadas") or 0,
            "registros": t["registros"], "gestionados": t["gestionados"], "efectivos": t["efectivos"],
            "nuevos": nuevos, "contactos": t["efectivos"] - (nuevos or 0),
            "valor_acuerdos": r.get("valor_acuerdos") or 0,
            "acuerdos": t["acuerdos"], "contactabilidad": t["contactabilidad"], "referencia": t["referencia"],
            "que_hacer": que_hacer, "minutos": t["minutos"], "sin_cliente": bool(t.get("sin_cliente")),
        })
    filas.sort(key=lambda f: (OPERACIONES.index(f["operacion"]), _orden_tipo(f["tipo"]), f["tipo"],
                              ACCIONES.index(f["seccion"]), -f["registros"]))
    orden_tipos = sorted({f["tipo"] for f in filas}, key=lambda x: (_orden_tipo(x), x))
    # Totales de cada tipo (todas las operaciones): son la referencia.
    tipos = [{"tipo": tp, "predictivo": por_contacto(tp),
              **_resumir([f for f in filas if f["tipo"] == tp], contestacion)} for tp in orden_tipos]
    # Bloque por operación, con sus tipos dentro.
    operaciones = []
    for o in OPERACIONES:
        de_op = [f for f in filas if f["operacion"] == o]
        if not de_op:
            continue
        sub = [{"tipo": tp, "predictivo": por_contacto(tp),
                **_resumir([f for f in de_op if f["tipo"] == tp], contestacion)}
               for tp in orden_tipos if any(f["tipo"] == tp for f in de_op)]
        operaciones.append({"operacion": o, **_resumir(de_op, contestacion), "tipos": sub})
    ivr = [f for f in filas if not por_contacto(f["tipo"])]
    return {"filas": filas, "totales": _resumir(filas, contestacion), "tipos": tipos, "operaciones": operaciones,
            "funcionando": lo_que_funciona(filas, tipos),
            "pred_contacto": _resumir([f for f in filas if f["tipo"] == PRED_CONTACTO], contestacion),
            "pred_localizacion": _resumir([f for f in filas if f["tipo"] == PRED_LOCALIZACION], contestacion),
            "ivr": _resumir(ivr, contestacion), "con_resultados": resultados is not None,
            "dia": ahora.date().isoformat(), "generado": ahora.strftime("%d/%m/%Y %H:%M")}


def obtener_informe(client, dia: date, ahora: datetime, refrescar: bool = False) -> dict:
    """Lee BigQuery (con la misma caché de Seguimiento tareas) y arma el informe."""
    tareas, medidas = ct._guardado(("seguimiento_marcador", dia.isoformat()), 180,
                                   lambda: ct.medir_marcador(client, dia, ahora), refrescar)
    contestacion = ct._guardado(("informe_contestacion", dia.isoformat()), 180,
                                lambda: leer_contestacion(client, dia), refrescar)
    res = leer_resultados(client, dia, ahora, refrescar)
    datos = armar_informe(tareas, medidas, contestacion, ahora, res["por_campana"] if res else None)
    # Total de la empresa del día (mismas reglas del Inicio y Diario) para decir qué parte generó el marcador.
    e = (res or {}).get("empresa") or {}
    datos["empresa"] = {k: e.get(k) for k in ("nuevos", "acuerdos", "valor_acuerdos")} if res else None
    datos["dia"] = dia.isoformat()
    return datos


def _parte_empresa(d: dict) -> str:
    """'el marcador generó 10 de los 18 nuevos localizados de hoy · 8 de los 30 acuerdos ($4,1 M de $30,8 M)'."""
    e, T = d.get("empresa"), d["totales"]
    if not e or e.get("acuerdos") is None:
        return ""
    partes = []
    if e.get("nuevos") is not None:
        partes.append(f"{_n(T['nuevos'])} de los {_n(e['nuevos'])} nuevos localizados")
    partes.append(f"{_n(T['acuerdos'])} de los {_n(e['acuerdos'])} acuerdos ({_plata(T['valor_acuerdos'])} de "
                  f"{_plata(e.get('valor_acuerdos'))})")
    return "El marcador generó " + " · ".join(partes) + " de toda la empresa en el día (el resto, inbound, WhatsApp y otros canales)."


def leer_resultados(client, dia: date, ahora: datetime, refrescar: bool = False):
    """Contactos, nuevos localizados y acuerdos del comité por campaña del día
    (resultados_marcador, con su caché compartida con En vivo y el Tablero). None si
    falla: el informe sale igual con las medidas de medir_marcador."""
    import logging
    import resultados_marcador as rm
    try:
        return rm.obtener_resultados(client, dia, dia, ahora.date(), refrescar=refrescar)
    except Exception:
        logging.getLogger(__name__).exception("Informe del marcador: no se pudieron leer los resultados")
        return None


# ─── Correo (HTML con tablas y una hoja de estilos en el <head>) ─────────

CSS = """
.w{font-family:'Segoe UI',Roboto,Arial,sans-serif;color:#101828;background:#f2f4f7}
.t{border-collapse:collapse;width:100%}
.t th{padding:7px 8px;font-size:11px;color:#667085;text-align:left;text-transform:uppercase;letter-spacing:.3px;background:#f9fafb;border-bottom:1px solid #eaecf0;white-space:nowrap}
.t td{padding:8px;border-bottom:1px solid #eaecf0;font-size:13px;vertical-align:top}
.t tr.z td{background:#fcfcfd}
.t tr.th td{background:#f2f4f7;font-weight:700;font-size:12px;padding:6px 8px}
.s{color:#667085;font-size:11px}
.g{color:#667085}
.nw{white-space:nowrap}
.c{text-align:center}
.q{font-size:12px;min-width:220px}
.n{min-width:170px}
.p{display:inline-block;padding:2px 8px;border-radius:10px;font-size:11px;font-weight:700;white-space:nowrap}
.pm{background:#fee4e2;color:#b42318}
.pr{background:#fef0c7;color:#b54708}
.pf{background:#d1fadf;color:#067647}
.pk{background:#eaecf0;color:#344054}
.up{color:#067647}
.dn{color:#b42318}
.b{width:100%;margin-top:3px;border-collapse:collapse}
.b td{height:5px;font-size:0;line-height:0;padding:0;border:0}
.bv{background:#eaecf0}
.k{background:#fff;border:1px solid #eaecf0;border-radius:8px;width:100%}
.k td{padding:10px 12px}
.kl{font-size:11px;color:#667085;text-transform:uppercase;letter-spacing:.3px}
.kv{font-size:24px;font-weight:700;color:#101828;margin:2px 0}
.box{background:#fff;border:1px solid #eaecf0;border-radius:10px;width:100%}
.hd{padding:12px 14px;background:#fcfcfd;border-bottom:1px solid #eaecf0;border-radius:10px 10px 0 0}
.fin{padding:10px 14px;font-size:12px;color:#667085}
.sm{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:2px;background:#eaecf0}
.sm1{background:#d92d20}
.t tr.hl td{background:#fef3f2;border-bottom:1px solid #fecdca}.tp{border-radius:10px;padding:14px 18px;color:#fff}
.tp1{font-size:19px;font-weight:700}
.tp2{font-size:12px;color:#eaecf0}
"""
CLASE_ACCION = {"Mover ya": "pm", "Revisar": "pr", "Reforzar": "pf", "Mantener": "pk", "Esperar": "pk"}


def _n(v) -> str:
    return dm._num(v)


def _nn(v) -> str:
    """Número o "–" si no se pudo leer (nuevos localizados sin resultados)."""
    return "–" if v is None else _n(v)


def _plata(v) -> str:
    """Valor en pesos corto: $850 mil, $12,3 M."""
    v = v or 0
    if v >= 1_000_000:
        return f"${v / 1_000_000:.1f} M".replace(".", ",")
    return f"${round(v / 1000):,} mil".replace(",", ".") if v else "$0"


def _celda_acuerdos(f: dict) -> str:
    sub = f"<br><span class='s'>{_plata(f['valor_acuerdos'])}</span>" if f["acuerdos"] else ""
    return f"<td class='c nw'><b>{_n(f['acuerdos'])}</b>{sub}</td>"


def _celdas_metricas(f: dict) -> str:
    """Nuevos localizados (métrica de Localización) y contactos de clientes LOCALIZADO o
    PERDIDO (métrica de Contacto) de la campaña."""
    return (f"<td class='c'><b>{_nn(f['nuevos'])}</b></td>"
            f"<td class='c'><b>{_n(f['contactos'])}</b></td>")


def _pc(v, dec=1) -> str:
    """Porcentaje que ya viene en 0-100."""
    return "–" if v is None else f"{v:.{dec}f}%".replace(".", ",")


def _fr(v, dec=2) -> str:
    """Porcentaje que viene como fracción (0-1)."""
    return "–" if v is None else _pc(v * 100, dec)


def _etiqueta(accion: str, texto=None) -> str:
    return f"<span class='p {CLASE_ACCION.get(accion, 'pk')}'>{accion if texto is None else texto}</span>"


def _barra(valor, maximo, color) -> str:
    """Barra horizontal con tablas (Outlook no dibuja divs con ancho)."""
    p = max(2, min(100, round(100 * (valor or 0) / maximo))) if maximo else 2
    return (f"<table class='b' cellpadding='0' cellspacing='0'><tr><td width='{p}%' style='background:{color}'>"
            f"&nbsp;</td><td class='bv'>&nbsp;</td></tr></table>")


def _comparar(valor, ref) -> str:
    """Clase del valor contra el de su tipo: verde arriba, rojo abajo."""
    if valor is None or not ref:
        return ""
    r = valor / ref
    return "up" if r >= ct.SEG_BUENA else "dn" if r < ct.SEG_MALA else ""


def _comparar_puntos(valor, ref) -> str:
    """Contestación (IVR) contra su tipo con la misma regla de la acción: ±UMBRAL_PUNTOS."""
    if valor is None or ref is None:
        return ""
    return "up" if valor - ref >= dm.UMBRAL_PUNTOS else "dn" if ref - valor >= dm.UMBRAL_PUNTOS else ""


def _semaforo(avisos: int) -> str:
    """Cuadritos de avisos "Mover ya" del día (se llenan hasta MAX_AVISOS)."""
    if not avisos:
        return ""
    cuadros = "".join(f"<span class='sm{' sm1' if i < avisos else ''}'></span>" for i in range(MAX_AVISOS))
    texto = f"{avisos} avisos" if avisos != 1 else "1 aviso"
    return f"<div style='margin-top:5px;white-space:nowrap'>{cuadros} <span class='s'>{texto}</span></div>"


def _que_hacer(f: dict) -> str:
    if f["activa"]:
        return f["que_hacer"]
    return f"Sin llamadas desde las {f['ultima']}; avisada {f.get('avisos', 0)} veces para mover hoy."


def _clase_fila(f: dict, i: int) -> str:
    clases = (["hl"] if f.get("resaltada") else []) + (["z"] if i % 2 else [])
    return f" class='{' '.join(clases)}'" if clases else ""


def _celdas_comunes(f: dict, color: str) -> str:
    sub = " · ".join(x for x in (f["operador"], str(f["campana"])) if x)
    alerta = ""
    if f.get("resaltada"):
        # Queda resaltada todo el día; si después mejoró, se dice.
        alerta = (f"<div class='s dn' style='font-weight:700'>{MAX_AVISOS}+ avisos sin moverse</div>"
                  if f["accion"] == "Mover ya" else
                  f"<div class='s' style='font-weight:700'><span class='dn'>{MAX_AVISOS}+ avisos hoy</span> · "
                  f"<span class='up'>ya no está para mover</span></div>")
    borde = " style='border-left:4px solid #d92d20'" if f.get("resaltada") else ""
    return (f"<td{borde}>{_etiqueta(f['seccion'])}{_semaforo(f.get('avisos', 0))}</td>"
            f"<td class='n'><b>{escape(f['nombre'])}</b><br><span class='s'>{escape(sub)}</span>{alerta}</td>"
            f"<td class='nw'>{f['desde']} – {f['ultima'] or '…'}</td>"
            f"<td class='nw'>{_pc(f['avance'], 0)}<span class='s'> · {_n(f['marcados'])}/{_n(f['base'])}</span>"
            f"{_barra(f['avance'], 100, color)}</td>")


def _tabla_predictivo(filas: list, color: str) -> str:
    h = ["<table class='t' cellpadding='0' cellspacing='0'><tr><th>Acción</th><th>Campaña</th><th>Horario</th>"
         "<th>Avance</th><th>Contactabilidad<br><span style='text-transform:none'>(su tipo)</span></th>"
         "<th>Nuevos<br>localizados</th><th>Contactos</th><th>Acuerdos</th><th>Contestación<br>"
         "<span style='text-transform:none'>· transferidos</span></th><th>Qué hacer</th></tr>"]
    for i, f in enumerate(filas):
        h.append(
            f"<tr{_clase_fila(f, i)}>{_celdas_comunes(f, color)}"
            f"<td class='nw'><b class='{_comparar(f['contactabilidad'], f['referencia'])}' style='font-size:14px'>"
            f"{_fr(f['contactabilidad'])}</b> <span class='g'>({_fr(f['referencia'])})</span>"
            f"<br><span class='s'>{_n(f['efectivos'])} de {_n(f['registros'])}</span></td>"
            f"{_celdas_metricas(f)}{_celda_acuerdos(f)}"
            f"<td class='nw g'>{_pc(f['pct_contestacion'])}<br><span class='s'>{_n(f['transferidos'])} al agente"
            f"</span></td><td class='q'>{escape(_que_hacer(f))}</td></tr>")
    h.append("</table>")
    return "".join(h)


def _tabla_ivr(filas: list, color: str) -> str:
    h = ["<table class='t' cellpadding='0' cellspacing='0'><tr><th>Acción</th><th>Campaña</th><th>Horario</th>"
         "<th>Avance</th><th>Contestación<br><span style='text-transform:none'>(su tipo)</span></th>"
         "<th>Sin contacto</th><th>Positivos IVR</th><th>Nuevos<br>localizados</th><th>Contactos</th>"
         "<th>Acuerdos</th><th>Qué hacer</th></tr>"]
    for i, f in enumerate(filas):
        h.append(
            f"<tr{_clase_fila(f, i)}>{_celdas_comunes(f, color)}"
            f"<td class='nw'><b class='{_comparar_puntos(f['pct_contestacion'], f['pct_contestacion_tipo'])}' "
            f"style='font-size:14px'>{_pc(f['pct_contestacion'])}</b> "
            f"<span class='g'>({_pc(f['pct_contestacion_tipo'])})</span></td>"
            f"<td class='nw s'>máquina {_pc(f['pct_maquina'], 0)}<br>no contesta {_pc(f['pct_no_contesta'], 0)}"
            f"<br>desconectado {_pc(f['pct_desconectado'], 0)}</td>"
            f"<td class='nw'><b>{_n(f['positivos_ivr'])}</b><br><span class='s'>{_pc(f['pct_positivos'])} de lo "
            f"cargado<br>{_n(f['interactuo'])} interactuó · {_n(f['escucho'])} escuchó</span></td>"
            f"{_celdas_metricas(f)}{_celda_acuerdos(f)}<td class='q'>{escape(_que_hacer(f))}</td></tr>")
    h.append("</table>")
    return "".join(h)


def _tarjeta(lbl, val, pie, color) -> str:
    return (f"<td width='16%' style='padding:0 5px;vertical-align:top'><table class='k' cellpadding='0' "
            f"cellspacing='0' style='border-top:4px solid {color}'><tr><td><div class='kl'>{lbl}</div>"
            f"<div class='kv'>{val}</div><div class='s'>{pie}</div></td></tr></table></td>")


def _regla(pred: bool) -> str:
    if pred:
        return ("se mide por contacto (clientes con \"Cliente contactado\" ÷ registros): reforzar con "
                f"{round(ct.SEG_BUENA * 100)}% o más de su tipo, revisar por debajo del {round(ct.SEG_MALA * 100)}%, "
                "mover si contacta menos de la mitad")
    return (f"se mide por contestación (contestados ÷ marcados): reforzar con {dm._num(dm.UMBRAL_PUNTOS)} puntos o "
            f"más sobre su tipo, revisar con {dm._num(dm.UMBRAL_PUNTOS)} o más por debajo, mover (pausar) si contesta "
            "menos de la mitad")


def _cuentas(cu: dict) -> str:
    partes = [_etiqueta(s, f"{s} {cu[s]}") for s in ("Mover ya", "Revisar", "Reforzar") if cu[s]]
    return " ".join(partes) or "<span class='s'>sin alertas</span>"


def _resaltadas_op(d: dict, op: str) -> str:
    n = sum(1 for f in d.get("resaltadas", []) if f["operacion"] == op)
    return (f" <span class='p' style='background:#d92d20;color:#fff'>{n} con {MAX_AVISOS}+ avisos</span>"
            if n else "")


def _funcionando(d: dict) -> str:
    """Las mejores campañas de cada tipo en todas las operaciones."""
    if not d["funcionando"]:
        return ""
    h = ["<tr><td style='padding:14px 0 0'><div style='font-size:15px;font-weight:700;margin-bottom:2px'>"
         "Lo que está funcionando hoy</div><div class='s' style='margin-bottom:6px'>Las mejores campañas de cada tipo "
         "en todas las operaciones: estrategias para replicar.</div>"
         "<table class='t box' cellpadding='0' cellspacing='0'><tr><th>Campaña</th><th>Operación</th>"
         "<th>Resultado</th><th>Volumen</th><th>Acuerdos</th><th>Estado</th></tr>"]
    for g in d["funcionando"]:
        pred = g["predictivo"]
        ref = _fr(g["referencia"]) if pred else _pc(g["referencia"])
        h.append(f"<tr class='th'><td colspan='6' style='color:{COLOR_TIPO.get(g['tipo'], '#344054')}'>"
                 f"{NOMBRE_TIPO.get(g['tipo'], g['tipo'])} <span class='g' style='font-weight:400'>· su tipo "
                 f"{ref} de {'contactabilidad' if pred else 'contestación'}</span></td></tr>")
        for f in g["campanas"]:
            col = COLOR_OPERACION[f["operacion"]]
            if pred:
                res = _fr(f["contactabilidad"])
                vol = f"{_n(f['efectivos'])} contactos de {_n(f['registros'])}"
            else:
                res = _pc(f["pct_contestacion"])
                vol = f"{_n(f['positivos_ivr'])} positivos de {_n(f['filas_ivr'])} cargados"
            estado = "marcando" if f["activa"] else f"terminó {f['ultima']}"
            veces = f"{f['veces']:.1f}".replace(".", ",")
            h.append(f"<tr><td class='n'><b>{escape(f['nombre'])}</b><br><span class='s'>"
                     f"{escape(f['operador'])} · {f['campana']}</span></td>"
                     f"<td><span class='p' style='background:{col};color:#fff'>{f['operacion']}</span></td>"
                     f"<td class='nw'><b class='up' style='font-size:14px'>{res}</b> "
                     f"<span class='s'>{veces} veces su tipo</span></td>"
                     f"<td class='nw s'>{vol}</td><td class='c'><b>{_n(f['acuerdos'])}</b></td>"
                     f"<td class='nw s'>{estado}</td></tr>")
    h.append("</table></td></tr>")
    return "".join(h)


def _resumen(d: dict) -> str:
    """Una fila por operación (con lo que tiene que mover) y por tipo dentro."""
    h = ["<table class='t box' cellpadding='0' cellspacing='0'><tr>"]
    h += [f"<th>{c}</th>" for c in ("Operación · tipo", "Activas", "Mover ya", "Revisar", "Reforzar", "Resultado",
                                    "Su tipo", "Nuevos localizados", "Contactos", "Acuerdos")]
    h.append("</tr>")
    ref = {tp["tipo"]: tp for tp in d["tipos"]}
    nuevos = (lambda x: _n(x["nuevos"])) if d.get("con_resultados") else (lambda x: "–")
    for o in d["operaciones"]:
        cu = o["cuenta"]
        h.append(f"<tr class='th'><td style='color:{COLOR_OPERACION[o['operacion']]}'>{o['operacion']}</td>"
                 f"<td>{_n(o['activas'])} <span class='g' style='font-weight:400'>de {_n(o['campanas'])}</span></td>")
        for s in ("Mover ya", "Revisar", "Reforzar"):
            h.append(f"<td class='c'>{_etiqueta(s, cu[s]) if cu[s] else '–'}</td>")
        h.append(f"<td colspan='2'></td><td>{nuevos(o)}</td><td>{_n(o['contactos'])}</td>"
                 f"<td class='nw'>{_n(o['acuerdos'])} <span class='s'>{_plata(o['valor_acuerdos'])}</span></td></tr>")
        for tp in o["tipos"]:
            pred, cu = tp["predictivo"], tp["cuenta"]
            r = ref[tp["tipo"]]
            val, val_ref = ((_fr(tp["contactabilidad"]), _fr(r["contactabilidad"])) if pred
                            else (_pc(tp["pct_contestacion"]), _pc(r["pct_contestacion"])))
            h.append(f"<tr><td class='nw' style='padding-left:20px'>{NOMBRE_TIPO.get(tp['tipo'], tp['tipo'])}</td>"
                     f"<td>{_n(tp['activas'])} <span class='g'>de {_n(tp['campanas'])}</span></td>")
            for s in ("Mover ya", "Revisar", "Reforzar"):
                h.append(f"<td class='c'>{_etiqueta(s, cu[s]) if cu[s] else '–'}</td>")
            h.append(f"<td class='nw'><b>{val}</b> <span class='s'>{'contacto' if pred else 'contestación'}</span></td>"
                     f"<td class='g'>{val_ref}</td><td>{nuevos(tp)}</td><td>{_n(tp['contactos'])}</td>"
                     f"<td>{_n(tp['acuerdos'])}</td></tr>")
    h.append("</table>")
    return "".join(h)


def html_informe(d: dict) -> str:
    """Cuerpo del correo (también la vista previa); los estilos van en CSS.
    Un bloque por operación con todo lo suyo; dentro, una tabla por tipo."""
    T, PC, PL, I = d["totales"], d["pred_contacto"], d["pred_localizacion"], d["ivr"]
    C = T["cuenta"]
    ref = {tp["tipo"]: tp for tp in d["tipos"]}
    h = ["<table class='w' cellpadding='0' cellspacing='0' width='100%'><tr><td style='padding:16px'>"
         "<table cellpadding='0' cellspacing='0' width='100%' style='max-width:1200px;margin:0 auto'>",
         "<tr><td style='background:#101828;background-image:linear-gradient(135deg,#101828,#1d2939 60%,#175cd3);"
         "border-radius:10px;padding:18px 22px;color:#fff'>"
         "<div style='font-size:12px;letter-spacing:1px;text-transform:uppercase;color:#b2ddff'>QNT · Performance</div>"
         f"<div style='font-size:22px;font-weight:700;margin:2px 0'>Campañas del marcador · {d['generado']}</div>"
         "<div style='font-size:13px;color:#d0d5dd'>Un bloque por operación con todas sus campañas. El predictivo se "
         "mide por contacto (separado en contacto y localización), igual que el IVR doble/triple vía; IVR Audio y Cola "
         "por contestación. Cada campaña se compara "
         "con las de su tipo en todas las operaciones.</div></td></tr>",
         "<tr><td style='padding:12px 0 4px'><table cellpadding='0' cellspacing='0' width='100%' "
         "style='margin:0 -5px'><tr>",
         _tarjeta("Campañas activas", f"{_n(T['activas'])}<span style='font-size:14px;color:#667085'> / "
                  f"{_n(T['campanas'])}</span>", "con llamadas en la última hora", "#344054"),
         _tarjeta("Mover ya", _n(C["Mover ya"]), f"revisar {_n(C['Revisar'])} · reforzar {_n(C['Reforzar'])}",
                  "#d92d20"),
         _tarjeta("Localización", _n(T["nuevos"]) if d.get("con_resultados") else "–",
                  f"nuevos localizados · {_fr(PL['contactabilidad'])} en sus campañas",
                  COLOR_TIPO[PRED_LOCALIZACION]),
         _tarjeta("Contacto", _n(T["contactos"]),
                  f"localizados y perdidos · {_fr(PC['contactabilidad'])} en sus campañas", COLOR_TIPO[PRED_CONTACTO]),
         _tarjeta("IVR Audio y Cola", _pc(I["pct_contestacion"]),
                  f"{_n(I['marcados'])} marcados · {_n(I['positivos_ivr'])} positivos", COLOR_TIPO["Audio"]),
         _tarjeta("Acuerdos", _n(T["acuerdos"]), f"{_plata(T['valor_acuerdos'])} · los que generó cada campaña",
                  "#12b76a"),
         "</tr></table></td></tr>",
         (f"<tr><td style='padding:8px 4px 0;font-size:13px;color:#344054'>{escape(_parte_empresa(d))}</td></tr>"
          if _parte_empresa(d) else ""),
         _funcionando(d),
         "<tr><td style='padding:14px 0 0'><div style='font-size:15px;font-weight:700;margin-bottom:6px'>"
         "Resumen por operación</div>", _resumen(d), "</td></tr>"]
    for o in d["operaciones"]:
        op, col = o["operacion"], COLOR_OPERACION[o["operacion"]]
        h.append(f"<tr><td style='padding:28px 0 0'><table cellpadding='0' cellspacing='0' width='100%'><tr>"
                 f"<td class='tp' style='background:{col}'><div class='tp1'>{op} "
                 f"<span style='font-weight:400;font-size:14px'>· {_n(o['activas'])} activas de "
                 f"{_n(o['campanas'])} · {_nn(o['nuevos'] if d.get('con_resultados') else None)} nuevos localizados · "
                 f"{_n(o['contactos'])} contactos · {_n(o['acuerdos'])} acuerdos ({_plata(o['valor_acuerdos'])})"
                 f"</span></div>"
                 f"<div style='margin-top:6px'>{_cuentas(o['cuenta'])}{_resaltadas_op(d, op)}</div>"
                 f"</td></tr></table></td></tr>")
        for tp in o["tipos"]:
            tipo, pred = tp["tipo"], tp["predictivo"]
            r = ref[tipo]
            del_tp = [f for f in d["filas"] if f["operacion"] == op and f["tipo"] == tipo]
            # Las resaltadas (MAX_AVISOS o más) siguen en la tabla aunque dejen de marcar.
            activas = [f for f in del_tp if f["activa"] or f.get("resaltada")]
            quietas = [f for f in del_tp if not (f["activa"] or f.get("resaltada"))]
            val = (f"contactabilidad {_fr(tp['contactabilidad'])} (su tipo {_fr(r['contactabilidad'])})" if pred
                   else f"contestación {_pc(tp['pct_contestacion'])} (su tipo {_pc(r['pct_contestacion'])})")
            h.append(f"<tr><td style='padding:10px 0 0'><table class='box' cellpadding='0' cellspacing='0'>"
                     f"<tr><td class='hd' style='border-left:6px solid {COLOR_TIPO.get(tipo, '#344054')}'>"
                     f"<span style='font-size:15px;font-weight:700;color:{COLOR_TIPO.get(tipo, '#344054')}'>"
                     f"{NOMBRE_TIPO.get(tipo, tipo)}</span><span class='s'> &nbsp;·&nbsp; {_n(tp['activas'])} activas "
                     f"de {_n(tp['campanas'])} · {val} · {_n(tp['acuerdos'])} acuerdos</span>"
                     f"<div class='s' style='margin-top:2px'>{_regla(pred)[0].upper() + _regla(pred)[1:]}.</div>"
                     f"</td></tr>")
            if activas:
                tabla = _tabla_predictivo if pred else _tabla_ivr
                h.append(f"<tr><td>{tabla(activas, col)}</td></tr>")
            if quietas:
                valor = (lambda f: _fr(f["contactabilidad"])) if pred else (lambda f: _pc(f["pct_contestacion"]))
                nombres = ", ".join(f"{escape(f['nombre'])} ({valor(f)})" for f in quietas)
                h.append(f"<tr><td class='fin'><b>Sin llamadas en la última hora ({len(quietas)}):</b> {nombres}"
                         f"</td></tr>")
            h.append("</table></td></tr>")
    h.append("<tr><td style='padding:16px 4px 0;color:#98a2b3;font-size:11px'>"
             "Entre paréntesis, el valor de las campañas del mismo tipo en todas las operaciones (contacto en "
             f"verde con {round(ct.SEG_BUENA * 100)}% o más de ese valor y en rojo con menos del "
             f"{round(ct.SEG_MALA * 100)}%; contestación en verde o rojo con {dm._num(dm.UMBRAL_PUNTOS)} puntos "
             "o más de diferencia). "
             "Predictivo · Localización = más de la mitad de sus clientes está NO_LOCALIZADO en el intradía (su "
             "contacto es un nuevo localizado); Contacto = el resto (LOCALIZADO y PERDIDO). Ese grupo solo sirve "
             "para comparar campañas: cada contacto suma a su métrica sin importar la campaña. Nuevos localizados = "
             "clientes contactados por primera vez (Localización); Contactos = los demás contactados, LOCALIZADO o "
             "PERDIDO (Contacto); acuerdos del comité con su valor (cuota 1). Cada contacto y acuerdo va a la "
             "campaña que lo generó, con las mismas fuentes y reglas de Performance › Diario y el Inicio. Positivos IVR = interactuó (marcó 1, pidió WhatsApp o pasó a un asesor) o escuchó el audio completo (\"Efectiva Audio 1\"), sobre los registros cargados. La "
             "operación es la de la mayoría de los clientes de la campaña. El marcador tarda hasta 30 minutos en "
             "subir datos. Detalle de todas las campañas en el Excel adjunto. Generado por la app de QNT."
             "</td></tr></table></td></tr></table>")
    return "".join(h)


def documento_html(d: dict, antes: str = "") -> str:
    """Página completa con la hoja de estilos en el <head> (correo y vista previa)."""
    return (f"<!doctype html><html lang='es'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width, initial-scale=1'>"
            f"<title>Informe del marcador</title><style>{CSS}</style></head>"
            f"<body style='margin:0;background:#f2f4f7'>{antes}{html_informe(d)}</body></html>")


def texto_informe(d: dict) -> str:
    """Versión en texto plano (para clientes de correo sin HTML)."""
    T = d["totales"]
    lineas = [f"Campañas del marcador · {d['generado']}",
              f"Activas {T['activas']} de {T['campanas']} · Mover ya {T['cuenta']['Mover ya']} · "
              f"Revisar {T['cuenta']['Revisar']} · Reforzar {T['cuenta']['Reforzar']}",
              f"Nuevos localizados {_nn(T['nuevos'] if d.get('con_resultados') else None)} · "
              f"Contactos {_n(T['contactos'])} · Acuerdos {_n(T['acuerdos'])} ({_plata(T['valor_acuerdos'])})",
              _parte_empresa(d), ""]
    lineas.append("LO QUE ESTÁ FUNCIONANDO")
    for g in d["funcionando"]:
        for f in g["campanas"]:
            veces = f"{f['veces']:.1f}".replace(".", ",")
            lineas.append(f"  {NOMBRE_TIPO.get(g['tipo'], g['tipo'])} · {f['operacion']} · {f['nombre']} "
                          f"({veces} veces su tipo)")
    lineas.append("")
    for o in d["operaciones"]:
        lineas.append(o["operacion"])
        for f in d["filas"]:
            if f["operacion"] == o["operacion"] and f["activa"] and f["seccion"] in ("Mover ya", "Revisar", "Reforzar"):
                avisos = f" ({f['avisos']} avisos hoy)" if f.get("avisos", 0) >= MAX_AVISOS else ""
                lineas.append(f"  [{f['seccion']}{avisos}] {NOMBRE_TIPO.get(f['tipo'], f['tipo'])} · {f['nombre']} — "
                              f"{f['que_hacer']}")
        lineas.append("")
    return "\n".join(lineas)


# ─── Cierre del día (correo de las 7 a. m. con el día anterior) ──────────
# Sin tarjetas, total ni "lo que está funcionando": un capítulo por operación
# y dentro una tabla por tipo con TODAS las campañas del día y cómo terminaron
# (la acción del informe horario, leída al cierre, pasa a ser un resultado).

RESULTADO = {"Reforzar": ("Buena", "pf"), "Mantener": ("Normal", "pk"), "Revisar": ("Floja", "pr"),
             "Mover ya": ("Mala", "pm"), "Esperar": ("Sin calificar", "pk")}
ORDEN_RESULTADO = ["Buena", "Normal", "Floja", "Mala", "Sin calificar"]


def resultado(f: dict) -> str:
    return RESULTADO.get(f["accion"], ("Sin calificar", "pk"))[0]


def dia_cierre(hoy: date) -> date:
    """Día que resume el correo de la mañana: ayer; el lunes, el sábado (el
    domingo no marca)."""
    ayer = hoy - timedelta(days=1)
    return ayer - timedelta(days=1) if ayer.weekday() == 6 else ayer


def _cuentas_resultado(filas: list) -> str:
    partes = []
    for r in ORDEN_RESULTADO[:4]:
        n = sum(1 for f in filas if resultado(f) == r)
        if n:
            clase = next(c for t, c in RESULTADO.values() if t == r)
            partes.append(f"<span class='p {clase}'>{r} {n}</span>")
    return " ".join(partes)


def _tabla_cierre(filas: list, pred: bool, color: str) -> str:
    h = ["<table class='t' cellpadding='0' cellspacing='0'><tr><th>Terminó</th><th>Campaña</th><th>Horario</th>"
         "<th>Avance</th>",
         ("<th>Contactabilidad<br><span style='text-transform:none'>(su tipo)</span></th>"
          if pred else
          "<th>Contestación<br><span style='text-transform:none'>(su tipo)</span></th><th>Positivos IVR</th>"),
         "<th>Nuevos<br>localizados</th><th>Contactos</th><th>Acuerdos</th></tr>"]
    filas = sorted(filas, key=lambda f: (ORDEN_RESULTADO.index(resultado(f)), -f["registros"]))
    for i, f in enumerate(filas):
        texto, clase = RESULTADO.get(f["accion"], ("Sin calificar", "pk"))
        sub = " · ".join(x for x in (f["operador"], str(f["campana"])) if x)
        avisos = f.get("avisos", 0)
        aviso = (f"<div class='s dn'>avisada {avisos} {'vez' if avisos == 1 else 'veces'} para mover</div>"
                 if avisos else "")
        if pred:
            medida = (f"<td class='nw'><b class='{_comparar(f['contactabilidad'], f['referencia'])}'>"
                      f"{_fr(f['contactabilidad'])}</b> <span class='g'>({_fr(f['referencia'])})</span>"
                      f"<br><span class='s'>{_n(f['efectivos'])} de {_n(f['registros'])}</span></td>")
        else:
            medida = (f"<td class='nw'><b class='{_comparar_puntos(f['pct_contestacion'], f['pct_contestacion_tipo'])}'>"
                      f"{_pc(f['pct_contestacion'])}</b> <span class='g'>({_pc(f['pct_contestacion_tipo'])})</span></td>"
                      f"<td class='nw'><b>{_n(f['positivos_ivr'])}</b><span class='s'> de {_n(f['filas_ivr'])} cargados</span>"
                      f"</td>")
        h.append(f"<tr{' class=z' if i % 2 else ''}><td><span class='p {clase}'>{texto}</span></td>"
                 f"<td class='n'><b>{escape(f['nombre'])}</b><br><span class='s'>{escape(sub)}</span>{aviso}</td>"
                 f"<td class='nw'>{f['desde']} – {f['ultima'] or '…'}</td>"
                 f"<td class='nw'>{_pc(f['avance'], 0)}<span class='s'> · {_n(f['marcados'])}/{_n(f['base'])}</span>"
                 f"{_barra(f['avance'], 100, color)}</td>{medida}{_celdas_metricas(f)}{_celda_acuerdos(f)}</tr>")
    h.append("</table>")
    return "".join(h)


def _medidas_operacion(filas: list) -> str:
    """Cada tipo con su medida: contactos del predictivo y contestación del IVR
    (los contactos en SalesForce de un IVR no son su medida)."""
    pred = [f for f in filas if por_contacto(f["tipo"])]
    ivr = [f for f in filas if not por_contacto(f["tipo"])]
    partes = []
    if pred:
        partes.append(f"por contacto {_n(sum(f['efectivos'] for f in pred))} contactos de "
                      f"{_n(sum(f['registros'] for f in pred))}")
    if ivr:
        marcados = sum(f["marcados"] for f in ivr)
        contestados = sum((f["pct_contestacion"] or 0) * f["marcados"] / 100 for f in ivr)
        partes.append(f"IVR Audio y Cola contestación {_pc(dm._pct(contestados, marcados))} de {_n(marcados)} marcados")
    return " · ".join(partes)


def excel_cierre(d: dict) -> bytes:
    """Excel del cierre: una sola medida por campaña según su tipo (contacto en
    el predictivo, contestación en el IVR) y cómo terminó."""
    import pandas as pd
    filas = []
    for f in d["filas"]:
        pred = por_contacto(f["tipo"])
        filas.append({
            "Operación": f["operacion"], "Tipo": NOMBRE_TIPO.get(f["tipo"], f["tipo"]),
            "Se mide por": f["mide"], "Terminó": resultado(f), "Campaña": f["campana"], "Nombre": f["nombre"],
            "Operador": f["operador"], "Desde": f["desde"], "Última llamada": f["ultima"], "Base": f["base"],
            "Marcados": f["marcados"], "% Avance": f["avance"],
            "% Resultado": round(f["contactabilidad"] * 100, 2) if pred and f["contactabilidad"] is not None
            else None if pred else f["pct_contestacion"],
            "% Resultado del tipo": round(f["referencia"] * 100, 2) if pred and f["referencia"] is not None
            else None if pred else f["pct_contestacion_tipo"],
            "Contactos efectivos": f["efectivos"] if pred else None, "Registros": f["registros"] if pred else None,
            "Positivos IVR": None if pred else f["positivos_ivr"],
            "Interactuó": None if pred else f["interactuo"], "Escuchó": None if pred else f["escucho"],
            "% Máquina": None if pred else f["pct_maquina"], "% No contesta": None if pred else f["pct_no_contesta"],
            "% Desconectado": None if pred else f["pct_desconectado"],
            "Nuevos localizados": f["nuevos"], "Contactos (localizados y perdidos)": f["contactos"],
            "Acuerdos": f["acuerdos"], "Valor acuerdos": f["valor_acuerdos"], "Avisos Mover ya": f.get("avisos", 0)})
    buf = io.BytesIO()
    pd.DataFrame(filas).to_excel(buf, index=False, sheet_name="Cierre")
    return buf.getvalue()


def _fecha_larga(dia: str) -> str:
    dias = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
    d = date.fromisoformat(dia)
    return f"{dias[d.weekday()]} {d.strftime('%d/%m/%Y')}"


def html_cierre(d: dict) -> str:
    """Cuerpo del correo de cierre: un capítulo por operación, una tabla por tipo."""
    ref = {tp["tipo"]: tp for tp in d["tipos"]}
    h = ["<table class='w' cellpadding='0' cellspacing='0' width='100%'><tr><td style='padding:16px'>"
         "<table cellpadding='0' cellspacing='0' width='100%' style='max-width:1100px;margin:0 auto'>",
         "<tr><td style='background:#101828;background-image:linear-gradient(135deg,#101828,#1d2939 60%,#175cd3);"
         "border-radius:10px;padding:18px 22px;color:#fff'>"
         "<div style='font-size:12px;letter-spacing:1px;text-transform:uppercase;color:#b2ddff'>QNT · Performance</div>"
         f"<div style='font-size:22px;font-weight:700;margin:2px 0'>Cierre del marcador · {_fecha_larga(d['dia'])}</div>"
         "<div style='font-size:13px;color:#d0d5dd'>Todas las campañas del día y cómo terminaron, por operación y "
         "tipo. El predictivo y el IVR doble/triple vía se miden por contacto; IVR Audio y Cola por contestación. "
         "Cada campaña contra las de su tipo "
         "en todas las operaciones.</div></td></tr>"]
    for o in d["operaciones"]:
        op, col = o["operacion"], COLOR_OPERACION[o["operacion"]]
        de_op = [f for f in d["filas"] if f["operacion"] == op]
        h.append(f"<tr><td style='padding:24px 0 0'><table cellpadding='0' cellspacing='0' width='100%'><tr>"
                 f"<td class='tp' style='background:{col}'><div class='tp1'>{op} "
                 f"<span style='font-weight:400;font-size:14px'>· {_n(o['campanas'])} campañas · "
                 f"{_medidas_operacion(de_op)} · {_nn(o['nuevos'] if d.get('con_resultados') else None)} nuevos "
                 f"localizados · {_n(o['contactos'])} contactos · {_n(o['acuerdos'])} acuerdos "
                 f"({_plata(o['valor_acuerdos'])})</span></div>"
                 f"<div style='margin-top:6px'>{_cuentas_resultado(de_op)}</div></td></tr></table></td></tr>")
        for tp in o["tipos"]:
            tipo, pred = tp["tipo"], tp["predictivo"]
            r, color_tp = ref[tipo], COLOR_TIPO.get(tipo, "#344054")
            del_tp = [f for f in de_op if f["tipo"] == tipo]
            val = (f"contactabilidad {_fr(tp['contactabilidad'])} (su tipo {_fr(r['contactabilidad'])})" if pred
                   else f"contestación {_pc(tp['pct_contestacion'])} (su tipo {_pc(r['pct_contestacion'])})")
            h.append(f"<tr><td style='padding:10px 0 0'><table class='box' cellpadding='0' cellspacing='0'>"
                     f"<tr><td class='hd' style='border-left:6px solid {color_tp}'>"
                     f"<span style='font-size:15px;font-weight:700;color:{color_tp}'>{NOMBRE_TIPO.get(tipo, tipo)}"
                     f"</span><span class='s'> &nbsp;·&nbsp; {_n(tp['campanas'])} campañas · {val} · "
                     f"{_n(tp['acuerdos'])} acuerdos</span></td></tr>"
                     f"<tr><td>{_tabla_cierre(del_tp, pred, col)}</td></tr></table></td></tr>")
    h.append("<tr><td style='padding:16px 4px 0;color:#98a2b3;font-size:11px'>"
             f"Terminó: Buena = contacta {round(ct.SEG_BUENA * 100)}% o más que su tipo (IVR: contesta "
             f"{dm._num(dm.UMBRAL_PUNTOS)} puntos o más); Floja = menos del {round(ct.SEG_MALA * 100)}% (IVR: "
             f"{dm._num(dm.UMBRAL_PUNTOS)} puntos o más por debajo); Mala = menos de la mitad que su tipo; Normal = lo "
             "demás; Sin calificar = marcó muy poco. Entre paréntesis, el valor de las campañas del mismo tipo en "
             "todas las operaciones. \"Avisada para mover\" = veces que el correo de cada hora la marcó \"Mover ya\". "
             "Nuevos localizados = clientes contactados por primera vez (Localización); Contactos = los demás "
             "contactados, LOCALIZADO o PERDIDO (Contacto); acuerdos del comité con su valor (cuota 1); cada uno en "
             "la campaña que lo generó, con las reglas de Performance › Diario. "
             "Detalle en el Excel adjunto. Generado por la app de QNT."
             "</td></tr></table></td></tr></table>")
    return "".join(h)


def documento_cierre_html(d: dict, antes: str = "") -> str:
    return (f"<!doctype html><html lang='es'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width, initial-scale=1'>"
            f"<title>Cierre del marcador</title><style>{CSS}</style></head>"
            f"<body style='margin:0;background:#f2f4f7'>{antes}{html_cierre(d)}</body></html>")


def texto_cierre(d: dict) -> str:
    lineas = [f"Cierre del marcador · {_fecha_larga(d['dia'])}", ""]
    for o in d["operaciones"]:
        lineas.append(f"{o['operacion']} · {o['campanas']} campañas · {o['acuerdos']} acuerdos")
        for tp in o["tipos"]:
            lineas.append(f"  {NOMBRE_TIPO.get(tp['tipo'], tp['tipo'])}")
            del_tp = [f for f in d["filas"] if f["operacion"] == o["operacion"] and f["tipo"] == tp["tipo"]]
            for f in sorted(del_tp, key=lambda f: (ORDEN_RESULTADO.index(resultado(f)), -f["registros"])):
                valor = _fr(f["contactabilidad"]) if tp["predictivo"] else _pc(f["pct_contestacion"])
                lineas.append(f"    [{resultado(f)}] {f['nombre']} · {valor} · {f['acuerdos']} acuerdos")
        lineas.append("")
    return "\n".join(lineas)


def excel_informe(d: dict) -> bytes:
    import pandas as pd
    cols = {"tipo": "Tipo", "mide": "Se mide por", "operacion": "Operación", "seccion": "Acción",
            "campana": "Campaña", "nombre": "Nombre", "operador": "Operador", "desde": "Desde",
            "ultima": "Última llamada", "base": "Base", "marcados": "Marcados", "avance": "% Avance",
            "pct_contestacion": "% Contestación", "pct_contestacion_tipo": "% Contestación tipo",
            "pct_maquina": "% Máquina", "pct_no_contesta": "% No contesta", "pct_desconectado": "% Desconectado",
            "positivos_ivr": "Positivos IVR", "interactuo": "Interactuó", "escucho": "Escuchó",
            "pct_positivos": "% Positivos (de lo cargado)", "transferidos": "Transferidos",
            "registros": "Registros", "gestionados": "Gestionados", "efectivos": "Contactos efectivos",
            "contactabilidad": "% Contactabilidad", "referencia": "% Contactabilidad tipo",
            "nuevos": "Nuevos localizados", "contactos": "Contactos (localizados y perdidos)",
            "acuerdos": "Acuerdos", "valor_acuerdos": "Valor acuerdos", "avisos": "Avisos Mover ya hoy", "que_hacer": "Qué hacer"}
    df = pd.DataFrame(d["filas"], columns=list(cols)).rename(columns=cols)
    for c in ("% Contactabilidad", "% Contactabilidad tipo"):
        df[c] = (df[c] * 100).round(2)
    buf = io.BytesIO()
    df.to_excel(buf, index=False, sheet_name="Campañas")
    return buf.getvalue()


# ─── Envío por Gmail ─────────────────────────────────────────────────────

def leer_config_gmail(config: dict) -> dict:
    """Sección "gmail" de config.json: usuario, clave_app (contraseña de
    aplicación de Google), destinatarios, activo, dias (0 = lunes) y horas."""
    g = dict((config or {}).get("gmail") or {})
    g["usuario"] = (g.get("usuario") or "").strip()
    g["clave_app"] = (g.get("clave_app") or "").replace(" ", "")
    g["destinatarios"] = [x.strip() for x in g.get("destinatarios") or [] if str(x).strip()]
    g["activo"] = bool(g.get("activo"))
    g["dias"] = g.get("dias") if g.get("dias") is not None else [0, 1, 2, 3, 4, 5]
    g["horas"] = g.get("horas") if g.get("horas") is not None else list(range(8, 19))
    # Hora del cierre del día anterior (None o "" = no se envía).
    g["hora_cierre"] = g.get("hora_cierre", 7)
    return g


def enviar_informe(d: dict, cfg: dict, destinatarios: list, sufijo_asunto: str = "") -> None:
    """Envía el informe (HTML + texto + Excel) desde la cuenta de Gmail.
    sufijo_asunto: texto al final del asunto (p. ej. "(PRUEBA)")."""
    T = d["totales"]
    _enviar(cfg, destinatarios,
            f"Campañas del marcador {d['generado'][11:]} · Mover ya {T['cuenta']['Mover ya']} · "
            f"Revisar {T['cuenta']['Revisar']} · Reforzar {T['cuenta']['Reforzar']}",
            sufijo_asunto, texto_informe(d), documento_html(d), excel_informe(d),
            f"informe_marcador_{d['dia']}_{d['generado'][11:].replace(':', '')}.xlsx")


def enviar_cierre(d: dict, cfg: dict, destinatarios: list, sufijo_asunto: str = "") -> None:
    """Envía el cierre del día (HTML + texto + Excel) desde la cuenta de Gmail."""
    malas = sum(1 for f in d["filas"] if resultado(f) == "Mala")
    _enviar(cfg, destinatarios,
            f"Cierre del marcador {_fecha_larga(d['dia'])} · {len(d['filas'])} campañas · {malas} malas",
            sufijo_asunto, texto_cierre(d), documento_cierre_html(d), excel_cierre(d),
            f"cierre_marcador_{d['dia']}.xlsx")


def _enviar(cfg: dict, destinatarios: list, asunto: str, sufijo_asunto: str, texto: str, html: str,
            excel: bytes, nombre_excel: str, cco: list = None) -> None:
    if not cfg.get("usuario") or not cfg.get("clave_app"):
        raise ValueError('Falta la sección "gmail" (usuario y clave_app) en config.json')
    if not destinatarios:
        raise ValueError("No hay destinatarios")
    msg = EmailMessage()
    msg["Subject"] = asunto + (f" {sufijo_asunto}" if sufijo_asunto else "")
    msg["From"] = cfg.get("remitente") or cfg["usuario"]
    msg["To"] = ", ".join(destinatarios)
    if cco:
        msg["Bcc"] = ", ".join(cco)   # send_message lo envía y lo quita del encabezado
    msg.set_content(texto)
    msg.add_alternative(html, subtype="html")
    if excel:   # sin Excel: resumen_hora.py (solo el cuadro en el cuerpo)
        msg.add_attachment(excel, maintype="application",
                           subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename=nombre_excel)
    # Un reintento a los REINTENTO_ENVIO_SEG si la red se cae (26/11/2026: el de las 13:05 no salió
    # por WinError 10054). Nunca se reintenta si el mensaje ya se entregó (el error fue al cerrar la
    # conexión) ni si Gmail rechazó la clave (535: reintentar no sirve, hay que cambiarla).
    entregado = False
    for intento in (1, 2):
        try:
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
                s.login(cfg["usuario"], cfg["clave_app"])
                s.send_message(msg)
                entregado = True
            return
        except (smtplib.SMTPException, OSError) as e:
            if entregado:
                return
            if intento == 2 or isinstance(e, smtplib.SMTPAuthenticationError):
                raise
            import logging
            logging.getLogger(__name__).warning(
                f"Correo «{msg['Subject']}»: falló el envío ({e}); reintento en {REINTENTO_ENVIO_SEG} s")
            time.sleep(REINTENTO_ENVIO_SEG)
