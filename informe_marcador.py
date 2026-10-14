"""
informe_marcador.py — Informe gerencial por campaña del marcador (EstaQ).

Para los directores, cada hora: qué campañas mover, revisar o reforzar,
separadas por operación (DIGITAL, SATELITES, MANTENIMIENTO, RBK, JURIDICO,
RECAUDO; la operación de una campaña es la de la mayoría de sus clientes en
el intradía, ver contacto.medir_marcador).
Junta por campaña (CodCampanna) del día:
  - Contestación del marcador (dashboard_marcador: % contestados sobre lo
    marcado, máquina, no contesta, desconectado), comparada con las campañas
    de su tipo → Escalar / Mantener / Revisar (recomendar_campana).
  - Contacto en SalesForce (contacto.medir_marcador: contactos efectivos,
    % contactabilidad, acuerdos) comparado con las de su tipo → veredicto
    buena / regular / mala (contacto.veredicto).

Acción final:
  - Mover ya:  contacto mala y contestación para revisar (las dos fallan).
  - Revisar:   una de las dos falla.
  - Reforzar:  contacto buena.
  - Mantener:  lo demás; Esperar: muy pronto para calificar.
Las campañas sin llamadas en la última MINUTOS_ACTIVA van al final de su
operación (ya no se pueden mover).

El HTML usa tablas y estilos en línea (lo que leen Gmail y Outlook) y sirve
igual para la vista previa y para el correo. Envío por Gmail (SMTP con
contraseña de aplicación) con la sección "gmail" de config.json. Sin Flask:
el cliente de BigQuery y la configuración llegan como parámetro.
"""

import io
import smtplib
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from html import escape

import dashboard_marcador as dm
import contacto as ct

# Una campaña está activa si su última llamada fue hace menos de esto (el
# marcador tarda hasta ~30 min en subir a BigQuery).
MINUTOS_ACTIVA = 60

ACCIONES = ["Mover ya", "Revisar", "Reforzar", "Mantener", "Esperar", "Sin llamadas"]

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
    if o in SATELITES or o.startswith("MORACERO"):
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


def leer_contestacion(client, dia: date) -> dict:
    """{CodCampanna: fila de dashboard_marcador con porcentajes (0-100)} del día."""
    params = dm._parametros_filtro(dia, dia, "", "", "", [], [], False)
    filas = [dm._con_porcentajes(f) for f in dm._ejecutar(client, dm.CONSULTAS["campanas"], params)]
    return {f["campana_id"]: f for f in filas}


def accion_final(contacto_estado: str, contestacion: str) -> str:
    if contacto_estado == "espera":
        return "Esperar"
    if contacto_estado == "mala" and contestacion == "Revisar":
        return "Mover ya"
    if contacto_estado == "mala" or contestacion == "Revisar":
        return "Revisar"
    if contacto_estado == "buena":
        return "Reforzar"
    return "Mantener"


def _resumir(filas: list, contestacion: dict) -> dict:
    tot = {k: sum(f[k] for f in filas) for k in ("marcados", "efectivos", "acuerdos", "registros")}
    contestados = sum((contestacion.get(f["campana"]) or {}).get("contestados") or 0 for f in filas)
    tot.update({"campanas": len(filas), "activas": sum(f["activa"] for f in filas),
                "pct_contestacion": dm._pct(contestados, tot["marcados"]),
                "contactabilidad": ct._pct(tot["efectivos"], tot["registros"])})
    tot["cuenta"] = {s: sum(1 for f in filas if f["seccion"] == s) for s in ACCIONES}
    return tot


def armar_informe(tareas: list, medidas: dict, contestacion: dict, ahora: datetime) -> dict:
    """Filas por campaña con las dos miradas y la acción, totales y por operación.
    tareas/medidas: de contacto.medir_marcador; contestacion: de leer_contestacion."""
    ahora = ahora.replace(tzinfo=None)
    seg = ct.seguimiento_tareas(tareas, medidas, ahora)["tareas"]
    marc = [contestacion[t["campana"]] for t in seg if t["campana"] in contestacion]
    _, por_tipo = dm.armar_resumen(marc)
    limite = (ahora - timedelta(minutes=MINUTOS_ACTIVA)).strftime("%Y-%m-%d %H:%M")
    filas = []
    for t in seg:
        c = contestacion.get(t["campana"]) or {}
        prom = (por_tipo.get(t["grupo"]) or {}).get("pct_contacto") or 0.0
        rec = dm.recomendar_campana(c, prom) if c else {"accion": "Revisar", "justificacion": "Sin datos del marcador."}
        accion = accion_final(t["veredicto"]["estado"], rec["accion"])
        activa = bool(t.get("ultima")) and t["ultima"] >= limite
        que_hacer = t["veredicto"]["accion"]
        if accion == "Revisar" and t["veredicto"]["estado"] == "mala":
            que_hacer = ("El marcador contesta como su tipo, pero casi no hay contactos efectivos: revisar la base "
                         "(teléfonos, segmento) o el guion antes de seguir.")
        elif accion == "Revisar":
            que_hacer = "Contacta bien, pero el marcador contesta poco."
        if rec["accion"] == "Revisar" and c.get("marcados"):
            causa = dm.causa_principal(c)
            que_hacer += f" En el marcador falla {causa['nombre'].lower()} ({dm._p(causa['pct'])}): {causa['accion']}."
        base = dm._base_campana(c) if c else t["registros"]
        filas.append({
            "campana": t["campana"], "nombre": t["nombre"], "tipo": t["grupo"], "operador": t["operador"],
            "operacion": operacion(t["operador"]),
            "desde": t["desde"][11:16], "ultima": (t.get("ultima") or "")[11:16], "activa": activa,
            "seccion": accion if activa else "Sin llamadas", "accion": accion,
            "base": base, "marcados": c.get("marcados") or 0,
            "avance": dm._pct(base - (c.get("pendientes") or 0), base) if c else None,
            "pct_contestacion": c.get("pct_contacto"), "pct_contestacion_tipo": prom,
            "pct_maquina": c.get("pct_maquina"), "pct_no_contesta": c.get("pct_no_contesta"),
            "pct_desconectado": c.get("pct_desconectado"), "positivos_ivr": c.get("positivos_ivr") or 0,
            "transferidos": c.get("transferidos") or 0, "contestacion": rec["accion"],
            "registros": t["registros"], "gestionados": t["gestionados"], "efectivos": t["efectivos"],
            "acuerdos": t["acuerdos"], "contactabilidad": t["contactabilidad"], "referencia": t["referencia"],
            "contacto": t["veredicto"]["titulo"], "que_hacer": que_hacer,
        })
    filas.sort(key=lambda f: (OPERACIONES.index(f["operacion"]), ACCIONES.index(f["seccion"]), -f["registros"]))
    por_operacion = [{"operacion": o, **_resumir([f for f in filas if f["operacion"] == o], contestacion)}
                     for o in OPERACIONES if any(f["operacion"] == o for f in filas)]
    return {"filas": filas, "totales": _resumir(filas, contestacion), "por_operacion": por_operacion,
            "dia": ahora.date().isoformat(), "generado": ahora.strftime("%d/%m/%Y %H:%M")}


def obtener_informe(client, dia: date, ahora: datetime, refrescar: bool = False) -> dict:
    """Lee BigQuery (con la misma caché de Seguimiento tareas) y arma el informe."""
    tareas, medidas = ct._guardado(("seguimiento_marcador", dia.isoformat()), 180,
                                   lambda: ct.medir_marcador(client, dia, ahora), refrescar)
    contestacion = ct._guardado(("informe_contestacion", dia.isoformat()), 180,
                                lambda: leer_contestacion(client, dia), refrescar)
    datos = armar_informe(tareas, medidas, contestacion, ahora)
    datos["dia"] = dia.isoformat()
    return datos


# ─── Correo (HTML con tablas y una hoja de estilos en el <head>) ─────────
# Gmail recorta los correos de más de ~102 KB: los estilos van una sola vez
# en <style> (Gmail y Outlook lo leen en el <head>) con clases cortas, y las
# campañas sin llamadas en la última hora van en una línea por operación
# (su detalle queda en el Excel).

GRIS = "#667085"

CSS = """
.w{font-family:'Segoe UI',Roboto,Arial,sans-serif;color:#101828;background:#f2f4f7}
.t{border-collapse:collapse;width:100%}
.t th{padding:7px 8px;font-size:11px;color:#667085;text-align:left;text-transform:uppercase;letter-spacing:.3px;background:#f9fafb;border-bottom:1px solid #eaecf0;white-space:nowrap}
.t td{padding:8px;border-bottom:1px solid #eaecf0;font-size:13px;vertical-align:top}
.t tr.z td{background:#fcfcfd}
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
"""
CLASE_ACCION = {"Mover ya": "pm", "Revisar": "pr", "Reforzar": "pf", "Mantener": "pk", "Esperar": "pk"}


def _n(v) -> str:
    return dm._num(v)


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


def _tabla(filas: list, color: str) -> str:
    h = ["<table class='t' cellpadding='0' cellspacing='0'><tr><th>Acción</th><th>Campaña</th><th>Horario</th>"
         "<th>Avance</th><th>Contestación<br><span style='text-transform:none'>(su tipo)</span></th><th>Contactos</th>"
         "<th>Contactabilidad<br><span style='text-transform:none'>(su tipo)</span></th><th>Acuerdos</th>"
         "<th>Qué hacer</th></tr>"]
    for i, f in enumerate(filas):
        sub = " · ".join(x for x in (f["tipo"], f["operador"], str(f["campana"])) if x)
        h.append(
            f"<tr{' class=z' if i % 2 else ''}><td>{_etiqueta(f['seccion'])}</td>"
            f"<td class='n'><b>{escape(f['nombre'])}</b><br><span class='s'>{escape(sub)}</span></td>"
            f"<td class='nw'>{f['desde']} – {f['ultima'] or '…'}</td>"
            f"<td class='nw'>{_pc(f['avance'], 0)}<span class='s'> · {_n(f['marcados'])}/{_n(f['base'])}</span>"
            f"{_barra(f['avance'], 100, color)}</td>"
            f"<td class='nw'><b class='{_comparar(f['pct_contestacion'], f['pct_contestacion_tipo'])}'>"
            f"{_pc(f['pct_contestacion'])}</b> <span class='g'>({_pc(f['pct_contestacion_tipo'])})</span><br>"
            f"<span class='s'>máquina {_pc(f['pct_maquina'], 0)} · no contesta {_pc(f['pct_no_contesta'], 0)}</span></td>"
            f"<td><b>{_n(f['efectivos'])}</b><br><span class='s'>de {_n(f['registros'])}</span></td>"
            f"<td class='nw'><b class='{_comparar(f['contactabilidad'], f['referencia'])}'>{_fr(f['contactabilidad'])}"
            f"</b> <span class='g'>({_fr(f['referencia'])})</span></td>"
            f"<td class='c'><b>{_n(f['acuerdos'])}</b></td><td class='q'>{escape(f['que_hacer'])}</td></tr>")
    h.append("</table>")
    return "".join(h)


def _tarjeta(lbl, val, pie, color) -> str:
    return (f"<td width='16%' style='padding:0 5px;vertical-align:top'><table class='k' cellpadding='0' "
            f"cellspacing='0' style='border-top:4px solid {color}'><tr><td><div class='kl'>{lbl}</div>"
            f"<div class='kv'>{val}</div><div class='s'>{pie}</div></td></tr></table></td>")


def _resumen_operaciones(d: dict) -> str:
    h = ["<table class='t box' cellpadding='0' cellspacing='0'><tr>"]
    h += [f"<th>{c}</th>" for c in ("Operación", "Activas", "Mover ya", "Revisar", "Reforzar", "Contestación",
                                    "Contactabilidad", "Contactos", "Acuerdos")]
    h.append("</tr>")
    for o in d["por_operacion"]:
        cu = o["cuenta"]
        h.append(f"<tr><td class='nw'><span style='display:inline-block;width:10px;height:10px;border-radius:2px;"
                 f"background:{COLOR_OPERACION[o['operacion']]};margin-right:6px'></span><b>{o['operacion']}</b></td>"
                 f"<td>{_n(o['activas'])} <span class='g'>de {_n(o['campanas'])}</span></td>")
        for s in ("Mover ya", "Revisar", "Reforzar"):
            h.append(f"<td class='c'>{_etiqueta(s, cu[s]) if cu[s] else '–'}</td>")
        h.append(f"<td>{_pc(o['pct_contestacion'])}</td><td>{_fr(o['contactabilidad'])}</td>"
                 f"<td>{_n(o['efectivos'])}</td><td>{_n(o['acuerdos'])}</td></tr>")
    h.append("</table>")
    return "".join(h)


def html_informe(d: dict) -> str:
    """Cuerpo del correo (también la vista previa); los estilos van en CSS."""
    T = d["totales"]
    C = T["cuenta"]
    h = ["<table class='w' cellpadding='0' cellspacing='0' width='100%'><tr><td style='padding:16px'>"
         "<table cellpadding='0' cellspacing='0' width='100%' style='max-width:1200px;margin:0 auto'>",
         "<tr><td style='background:#101828;background-image:linear-gradient(135deg,#101828,#1d2939 60%,#175cd3);"
         "border-radius:10px;padding:18px 22px;color:#fff'>"
         "<div style='font-size:12px;letter-spacing:1px;text-transform:uppercase;color:#b2ddff'>QNT · Performance</div>"
         f"<div style='font-size:22px;font-weight:700;margin:2px 0'>Campañas del marcador · {d['generado']}</div>"
         "<div style='font-size:13px;color:#d0d5dd'>Qué campañas mover, por operación. Cada campaña se compara con "
         "las de su tipo (Predictivo, Audio, ColaOpcion…).</div></td></tr>",
         "<tr><td style='padding:12px 0 4px'><table cellpadding='0' cellspacing='0' width='100%' "
         "style='margin:0 -5px'><tr>",
         _tarjeta("Campañas activas", f"{_n(T['activas'])}<span style='font-size:14px;color:#667085'> / "
                  f"{_n(T['campanas'])}</span>", "con llamadas en la última hora", "#175cd3"),
         _tarjeta("Mover ya", _n(C["Mover ya"]), "no contestan y no contactan", "#d92d20"),
         _tarjeta("Revisar", _n(C["Revisar"]), "falla una de las dos", "#f79009"),
         _tarjeta("Reforzar", _n(C["Reforzar"]), "contactan sobre su tipo", "#12b76a"),
         _tarjeta("Contestación", _pc(T["pct_contestacion"]), f"{_n(T['marcados'])} marcados", "#7a5af8"),
         _tarjeta("Contactabilidad", _fr(T["contactabilidad"]),
                  f"{_n(T['efectivos'])} contactos · {_n(T['acuerdos'])} acuerdos", "#0ba5ec"),
         "</tr></table></td></tr>",
         "<tr><td style='padding:14px 0 0'><div style='font-size:15px;font-weight:700;margin-bottom:6px'>"
         "Resumen por operación</div>", _resumen_operaciones(d), "</td></tr>"]
    for o in d["por_operacion"]:
        op, col = o["operacion"], COLOR_OPERACION[o["operacion"]]
        activas = [f for f in d["filas"] if f["operacion"] == op and f["activa"]]
        quietas = [f for f in d["filas"] if f["operacion"] == op and not f["activa"]]
        h.append(f"<tr><td style='padding:20px 0 0'><table class='box' cellpadding='0' cellspacing='0'>"
                 f"<tr><td class='hd' style='border-left:6px solid {col}'>"
                 f"<span style='font-size:17px;font-weight:700;color:{col}'>{op}</span>"
                 f"<span class='s'> &nbsp;·&nbsp; {_n(o['activas'])} activas de {_n(o['campanas'])} · contestación "
                 f"{_pc(o['pct_contestacion'])} · contactabilidad {_fr(o['contactabilidad'])} · "
                 f"{_n(o['efectivos'])} contactos · {_n(o['acuerdos'])} acuerdos</span></td></tr>")
        if activas:
            h.append(f"<tr><td>{_tabla(activas, col)}</td></tr>")
        if quietas:
            nombres = ", ".join(f"{escape(f['nombre'])} ({_fr(f['contactabilidad'])})" for f in quietas)
            h.append(f"<tr><td class='fin'><b>Sin llamadas en la última hora ({len(quietas)}):</b> {nombres}"
                     f"</td></tr>")
        h.append("</table></td></tr>")
    h.append("<tr><td style='padding:16px 4px 0;color:#98a2b3;font-size:11px'>"
             "<b>Contestación</b> = contestados ÷ marcados en el marcador. <b>Contactabilidad</b> = clientes con "
             "gestión \"Cliente contactado\" ÷ registros de la campaña desde que empezó a marcar hoy. Entre "
             f"paréntesis, el valor de las campañas del mismo tipo (verde: {round(ct.SEG_BUENA * 100)}% o más de "
             f"ese valor; rojo: menos del {round(ct.SEG_MALA * 100)}%). La operación es la de la mayoría de los "
             "clientes de la campaña. El marcador tarda hasta 30 minutos en subir datos. Detalle de todas las "
             "campañas en el Excel adjunto. Generado por la app de QNT.</td></tr></table></td></tr></table>")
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
              f"Revisar {T['cuenta']['Revisar']} · Reforzar {T['cuenta']['Reforzar']}", ""]
    for o in d["por_operacion"]:
        lineas.append(o["operacion"])
        for f in d["filas"]:
            if f["operacion"] == o["operacion"] and f["activa"] and f["seccion"] in ("Mover ya", "Revisar", "Reforzar"):
                lineas.append(f"  [{f['seccion']}] {f['nombre']} — {f['que_hacer']}")
        lineas.append("")
    return "\n".join(lineas)


def excel_informe(d: dict) -> bytes:
    import pandas as pd
    cols = {"operacion": "Operación", "seccion": "Acción", "campana": "Campaña", "nombre": "Nombre",
            "tipo": "Tipo", "operador": "Operador", "desde": "Desde", "ultima": "Última llamada", "base": "Base",
            "marcados": "Marcados", "avance": "% Avance", "pct_contestacion": "% Contestación",
            "pct_contestacion_tipo": "% Contestación tipo", "pct_maquina": "% Máquina",
            "pct_no_contesta": "% No contesta", "pct_desconectado": "% Desconectado",
            "positivos_ivr": "Positivos IVR", "transferidos": "Transferidos", "contestacion": "Contestación",
            "registros": "Registros", "gestionados": "Gestionados", "efectivos": "Contactos efectivos",
            "contactabilidad": "% Contactabilidad", "referencia": "% Contactabilidad tipo",
            "contacto": "Contacto", "acuerdos": "Acuerdos", "que_hacer": "Qué hacer"}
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
    return g


def enviar_informe(d: dict, cfg: dict, destinatarios: list) -> None:
    """Envía el informe (HTML + texto + Excel) desde la cuenta de Gmail."""
    if not cfg.get("usuario") or not cfg.get("clave_app"):
        raise ValueError('Falta la sección "gmail" (usuario y clave_app) en config.json')
    if not destinatarios:
        raise ValueError("No hay destinatarios")
    T = d["totales"]
    msg = EmailMessage()
    msg["Subject"] = (f"Campañas del marcador {d['generado'][11:]} · Mover ya {T['cuenta']['Mover ya']} · "
                      f"Revisar {T['cuenta']['Revisar']} · Reforzar {T['cuenta']['Reforzar']}")
    msg["From"] = cfg.get("remitente") or cfg["usuario"]
    msg["To"] = ", ".join(destinatarios)
    msg.set_content(texto_informe(d))
    msg.add_alternative(documento_html(d), subtype="html")
    msg.add_attachment(excel_informe(d), maintype="application",
                       subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       filename=f"informe_marcador_{d['dia']}_{d['generado'][11:].replace(':', '')}.xlsx")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
        s.login(cfg["usuario"], cfg["clave_app"])
        s.send_message(msg)
