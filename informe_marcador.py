"""
informe_marcador.py — Informe gerencial por campaña del marcador (EstaQ).

Para los directores, cada hora: qué campañas mover, revisar o reforzar.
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
Las campañas sin llamadas en la última MINUTOS_ACTIVA van aparte (ya no se
pueden mover).

El HTML usa estilos en línea y tablas (lo que leen Gmail y Outlook) y sirve
igual para la vista previa y para el correo. Sin Flask: el cliente de
BigQuery llega como parámetro.
"""

import io
from datetime import date, datetime, timedelta
from html import escape

import dashboard_marcador as dm
import contacto as ct

# Una campaña está activa si su última llamada fue hace menos de esto (el
# marcador tarda hasta ~30 min en subir a BigQuery).
MINUTOS_ACTIVA = 60

ORDEN = ["Mover ya", "Revisar", "Reforzar", "Mantener", "Esperar"]
COLOR = {"Mover ya": "#b42318", "Revisar": "#b54708", "Reforzar": "#067647", "Mantener": "#475467",
         "Esperar": "#475467", "Sin llamadas": "#98a2b3"}
FONDO = {"Mover ya": "#fef3f2", "Revisar": "#fffaeb", "Reforzar": "#ecfdf3", "Mantener": "#f9fafb",
         "Esperar": "#f9fafb", "Sin llamadas": "#f9fafb"}
TITULO = {"Mover ya": "Mover ya: no contestan y no contactan",
          "Revisar": "Revisar: falla la contestación o el contacto",
          "Reforzar": "Reforzar: contactan por encima de su tipo",
          "Mantener": "Mantener", "Esperar": "Muy pronto para calificar",
          "Sin llamadas": f"Sin llamadas en la última hora (ya terminaron o están detenidas)"}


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


def armar_informe(tareas: list, medidas: dict, contestacion: dict, ahora: datetime) -> dict:
    """Filas por campaña con las dos miradas y la acción, más totales.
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
        if rec["accion"] == "Revisar" and c.get("marcados"):
            causa = dm.causa_principal(c)
            que_hacer += f" En el marcador falla {causa['nombre'].lower()} ({dm._p(causa['pct'])}): {causa['accion']}."
        base = dm._base_campana(c) if c else t["registros"]
        filas.append({
            "campana": t["campana"], "nombre": t["nombre"], "tipo": t["grupo"], "operador": t["operador"],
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
    filas.sort(key=lambda f: (ORDEN.index(f["accion"]), -f["registros"]))
    tot = {k: sum(f[k] for f in filas) for k in ("marcados", "efectivos", "acuerdos", "registros")}
    contestados = sum((contestacion.get(f["campana"]) or {}).get("contestados") or 0 for f in filas)
    tot.update({"campanas": len(filas), "activas": sum(f["activa"] for f in filas),
                "pct_contestacion": dm._pct(contestados, tot["marcados"]),
                "contactabilidad": ct._pct(tot["efectivos"], tot["registros"])})
    cuenta = {s: sum(1 for f in filas if f["seccion"] == s) for s in ORDEN + ["Sin llamadas"]}
    return {"filas": filas, "totales": tot, "cuenta": cuenta, "dia": ahora.date().isoformat(),
            "generado": ahora.strftime("%d/%m/%Y %H:%M")}


def obtener_informe(client, dia: date, ahora: datetime, refrescar: bool = False) -> dict:
    """Lee BigQuery (con la misma caché de Seguimiento tareas) y arma el informe."""
    tareas, medidas = ct._guardado(("seguimiento_marcador", dia.isoformat()), 180,
                                   lambda: ct.medir_marcador(client, dia, ahora), refrescar)
    contestacion = ct._guardado(("informe_contestacion", dia.isoformat()), 180,
                                lambda: leer_contestacion(client, dia), refrescar)
    datos = armar_informe(tareas, medidas, contestacion, ahora)
    datos["dia"] = dia.isoformat()
    return datos


# ─── Correo (HTML con estilos en línea) ──────────────────────────────────

def _n(v) -> str:
    return dm._num(v)


def _pc(v, dec=1) -> str:
    """Porcentaje que ya viene en 0-100."""
    return "–" if v is None else f"{v:.{dec}f}%".replace(".", ",")


def _fr(v, dec=2) -> str:
    """Porcentaje que viene como fracción (0-1)."""
    return "–" if v is None else _pc(v * 100, dec)


_TD = "padding:6px 8px;border-bottom:1px solid #eaecf0;font-size:13px;vertical-align:top;"
_TH = ("padding:6px 8px;border-bottom:2px solid #d0d5dd;font-size:12px;color:#475467;text-align:left;"
       "background:#f9fafb;white-space:nowrap;")


def _tabla(filas: list, completa: bool = True) -> str:
    cab = ["Campaña", "Horario", "Avance", "% Contestación<br><span style='font-weight:400'>(su tipo)</span>",
           "Contactos efectivos", "% Contactabilidad<br><span style='font-weight:400'>(su tipo)</span>", "Acuerdos"]
    if completa:
        cab.append("Qué hacer")
    h = ["<table cellpadding='0' cellspacing='0' style='border-collapse:collapse;width:100%;'><tr>"]
    h += [f"<th style='{_TH}'>{c}</th>" for c in cab]
    h.append("</tr>")
    for f in filas:
        sub = " · ".join(x for x in (f["tipo"], f["operador"], f"campaña {f['campana']}") if x)
        h.append("<tr>")
        h.append(f"<td style='{_TD}'><b>{escape(f['nombre'])}</b><br><span style='color:#667085;font-size:12px'>"
                 f"{escape(sub)}</span></td>")
        h.append(f"<td style='{_TD}white-space:nowrap'>{f['desde']} – {f['ultima'] or '…'}</td>")
        h.append(f"<td style='{_TD}white-space:nowrap'>{_pc(f['avance'], 0)}<br><span style='color:#667085;"
                 f"font-size:12px'>{_n(f['marcados'])} de {_n(f['base'])}</span></td>")
        h.append(f"<td style='{_TD}white-space:nowrap'><b>{_pc(f['pct_contestacion'])}</b> "
                 f"<span style='color:#667085'>({_pc(f['pct_contestacion_tipo'])})</span><br>"
                 f"<span style='color:#667085;font-size:12px'>máquina {_pc(f['pct_maquina'], 0)} · "
                 f"no contesta {_pc(f['pct_no_contesta'], 0)}</span></td>")
        h.append(f"<td style='{_TD}'>{_n(f['efectivos'])}<br><span style='color:#667085;font-size:12px'>"
                 f"de {_n(f['registros'])}</span></td>")
        h.append(f"<td style='{_TD}white-space:nowrap'><b>{_fr(f['contactabilidad'])}</b> "
                 f"<span style='color:#667085'>({_fr(f['referencia'])})</span></td>")
        h.append(f"<td style='{_TD}'>{_n(f['acuerdos'])}</td>")
        if completa:
            h.append(f"<td style='{_TD}min-width:220px'>{escape(f['que_hacer'])}</td>")
        h.append("</tr>")
    h.append("</table>")
    return "".join(h)


def _tarjeta(lbl, val, pie="") -> str:
    return (f"<td style='padding:10px 12px;border:1px solid #eaecf0;border-radius:6px;background:#fff;'>"
            f"<div style='font-size:12px;color:#475467'>{lbl}</div>"
            f"<div style='font-size:22px;font-weight:700;color:#101828'>{val}</div>"
            f"<div style='font-size:12px;color:#667085'>{pie}</div></td>")


def html_informe(d: dict) -> str:
    """Cuerpo del correo (también la vista previa)."""
    T, C = d["totales"], d["cuenta"]
    h = ["<div style='font-family:Segoe UI,Arial,sans-serif;color:#101828;max-width:1100px;'>",
         f"<h2 style='margin:0 0 4px;font-size:20px'>Campañas del marcador · {d['generado']}</h2>",
         "<p style='margin:0 0 12px;color:#475467;font-size:13px'>Qué campañas mover. Cada campaña se compara con "
         "las de su tipo (Predictivo, Audio, ColaOpcion…). <b>% contestación</b> = contestados ÷ marcados en el "
         "marcador; <b>% contactabilidad</b> = clientes con gestión \"Cliente contactado\" ÷ registros de la campaña "
         "desde que empezó a marcar hoy.</p>",
         "<table cellpadding='0' cellspacing='8' style='margin:0 -8px 8px'><tr>",
         _tarjeta("Campañas activas", f"{_n(T['activas'])} de {_n(T['campanas'])}", "con llamadas en la última hora"),
         _tarjeta("Mover ya", _n(C["Mover ya"]), f"{_n(C['Revisar'])} para revisar"),
         _tarjeta("Reforzar", _n(C["Reforzar"]), "contactan por encima de su tipo"),
         _tarjeta("% Contestación", _pc(T["pct_contestacion"]), f"{_n(T['marcados'])} marcados"),
         _tarjeta("% Contactabilidad", _fr(T["contactabilidad"]), f"{_n(T['efectivos'])} contactos efectivos"),
         _tarjeta("Acuerdos", _n(T["acuerdos"]), "desde el día de carga"),
         "</tr></table>"]
    for s in ORDEN + ["Sin llamadas"]:
        filas = [f for f in d["filas"] if f["seccion"] == s]
        if not filas:
            continue
        h.append(f"<h3 style='margin:18px 0 6px;font-size:15px;color:{COLOR[s]};background:{FONDO[s]};"
                 f"padding:6px 10px;border-left:4px solid {COLOR[s]}'>{TITULO[s]} ({len(filas)})</h3>")
        h.append(_tabla(filas, completa=s != "Sin llamadas"))
    h.append("<p style='margin:16px 0 0;color:#98a2b3;font-size:12px'>Generado por la app de QNT (Performance · "
             f"Seguimiento tareas). El marcador tarda hasta 30 minutos en subir datos a BigQuery. Detalle en el Excel "
             f"adjunto.</p></div>")
    return "".join(h)


def excel_informe(d: dict) -> bytes:
    import pandas as pd
    cols = {"accion": "Acción", "seccion": "Sección", "campana": "Campaña", "nombre": "Nombre", "tipo": "Tipo",
            "operador": "Operador", "desde": "Desde", "ultima": "Última llamada", "base": "Base",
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
