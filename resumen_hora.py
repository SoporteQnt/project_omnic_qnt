"""Resumen de cada hora para una persona (hesanchez 27/11/2026): un cuadro por operador con
contactos, nuevos localizados, ventas (número y valor, los del comité) y recaudo, de hoy y
del mes, que llega por correo y/o como aviso de Windows en el PC donde corre Omnic.

Va a las :55 (job resumen_hora en app.py): el intradía se recalcula a las :45 de cada hora.
Se configura en la sección "resumen_hora" de config.json (leer_config): sin ella no corre.
Es un informe interno de solo lectura: no toca Wolkvox, EstaQ ni clientes.

Fuentes (las mismas reglas de Performance e Inicio):
- Contactos hoy: clientes del intradía con Fecha_Ultimo_contacto hoy, sin prohibidos ni
  rebancarización (contacto.agregado_mes, regla de hesanchez 26/11/2026; el intradía va unas
  horas atrás de Salesforce y el cuadro dice hasta qué hora trae contactos).
- Contactos del mes: Contactos_Dias_Habiles sin prohibidos (la tarjeta «Contactos del mes» del
  Diario y la meta del comité).
- Nuevos localizados: Fecha_Primer_contacto del intradía, cualquier operador
  (contacto.nuevos_primer_contacto).
- Ventas y recaudo: los del comité, leídos de SU tabla (Tablas_Reporteria.resumen_embudo_historico_Total:
  Cierres, Vr_Cierres = cuota 1, Recaudo por fecha × operador, se rehace cada hora). hesanchez
  27/11/2026: «no puedo llegar con ese dato a comité» — el cuadro decía 77 M de venta con el valor
  total del acuerdo (Vr_Total_Acuerdo__c) más los acuerdos de MySql que Salesforce aún no trae, y el
  comité 47,2 M (46 cierres; = Salesforce con las reglas de contacto.sql_acuerdos_comite y la cuota 1,
  verificado al peso). Lo que la réplica MySql ya trae y el comité verá en su próxima carga
  (contacto.inicio_comite menos la tabla) va aparte, como «en camino», nunca sumado.
- Al final, los TOP_ASESORES asesores con menos ventas y contactos del día (hesanchez 27/11/2026),
  ordenados por operación: los de Performance › Agentes de Hoy (agentes.datos: contactos =
  gestiones contactadas de MySql.qnt_GestionOportunidad, casi en vivo; ventas con las reglas del
  comité), sin usuarios automáticos, ocasionales (líderes con 1–2 gestiones) ni SAC/TDR."""
import base64
import logging
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from html import escape

import pytz

import contacto as ct

logger = logging.getLogger(__name__)
P = ct.P
TTL_VENTAS = 180   # como el Inicio: 3 minutos
TOP_ASESORES = 10


# ─── Configuración ──────────────────────────────────────────────────────────

def leer_config(config: dict) -> dict:
    """Sección "resumen_hora" de config.json: activo, para (correos), correo y aviso_pc
    (True/False), dias (0 = lunes), horas y horas_sabado (hora del envío), usuario y
    clave_app (Gmail; si faltan, los de la sección "gmail")."""
    r = dict((config or {}).get("resumen_hora") or {})
    g = (config or {}).get("gmail") or {}
    r["activo"] = bool(r.get("activo"))
    r["para"] = [x.strip() for x in r.get("para") or [] if str(x).strip()]
    r["correo"] = r.get("correo", True) is not False
    r["aviso_pc"] = r.get("aviso_pc", True) is not False
    r["dias"] = r.get("dias") if r.get("dias") is not None else [0, 1, 2, 3, 4, 5]
    r["horas"] = r.get("horas") if r.get("horas") is not None else list(range(8, 20))
    r["horas_sabado"] = r.get("horas_sabado") if r.get("horas_sabado") is not None else list(range(8, 16))
    r["usuario"] = (r.get("usuario") or g.get("usuario") or "").strip()
    r["clave_app"] = (r.get("clave_app") or g.get("clave_app") or "").replace(" ", "")
    return r


def toca_ahora(cfg: dict, ahora: datetime) -> bool:
    if not cfg["activo"] or ahora.weekday() not in cfg["dias"]:
        return False
    return ahora.hour in (cfg["horas_sabado"] if ahora.weekday() == 5 else cfg["horas"])


# ─── Datos ──────────────────────────────────────────────────────────────────

TABLA_COMITE = f"{P}.Tablas_Reporteria.resumen_embudo_historico_Total"


def sql_comite_operador(mes: str) -> str:
    """Cierres, valor (cuota 1) y recaudo del comité del mes por fecha × operador → f, o, g, n, vr, rec."""
    return f"""
SELECT Fecha f, IFNULL(operado_por__c, '') o, {ct.sql_grupo('operado_por__c')} g,
       SUM(IFNULL(Cierres, 0)) n, ROUND(SUM(IFNULL(Vr_Cierres, 0))) vr, ROUND(SUM(IFNULL(Recaudo, 0))) rec
FROM `{TABLA_COMITE}`
WHERE SUBSTR(Fecha, 1, 7) = '{mes}'
GROUP BY 1, 2, 3"""


def comite_operador(client, mes: str, refrescar=False) -> list:
    return ct._guardado(("resumen_hora_comite", mes), TTL_VENTAS,
                        lambda: ct._filas(client, sql_comite_operador(mes)), refrescar)


def _corte_contactos(client, hoy: date) -> str:
    """Hora del último contacto de hoy que trae el intradía (HH:MM, hora Colombia: la columna
    guarda la hora Colombia, ver contacto._rango_intradia)."""
    sql = f"""SELECT FORMAT_DATETIME('%H:%M', MAX(DATETIME(Fecha_Ultimo_contacto))) h
FROM `{P}.Campanas.Campanas_intradia` WHERE DATE(Fecha_Ultimo_contacto) = DATE '{hoy.isoformat()}'"""
    filas = ct._filas(client, sql)
    return (filas[0].get("h") if filas else None) or ""


def asesores_bajos(client, ahora: datetime, n: int = TOP_ASESORES) -> dict:
    """Los n asesores con menos ventas (y a igual venta, menos contactos) de hoy, ordenados por
    operación (la de Agentes: equipo de EstaQ o, sin él, la de sus gestiones). Cuenta también a
    los logueados en EstaQ que aún no tienen gestiones. → {"filas": [...], "frescura": {...}}."""
    import agentes as ag
    hoy = ahora.date()
    d = ag.datos(client, hoy, hoy, ahora)
    cand = [a for a in d["agentes"] if not a.get("automatico") and not a.get("ocasional")
            and (a.get("grupo") or "") not in ag.GRUPOS_SIN_CARTERA]
    cand.sort(key=lambda a: (a.get("ventas") or 0, a.get("contactos") or 0, -(a.get("gestiones") or 0), a["nombre"]))
    orden = {g: i for i, g in enumerate(ct.GRUPOS)}
    filas = [{"op": a.get("equipo") or a.get("grupo") or "", "g": a.get("grupo") or "", "nombre": a["nombre"],
              "gestiones": a.get("gestiones") or 0, "contactos": a.get("contactos") or 0,
              "ventas": a.get("ventas") or 0, "vr": a.get("vr") or 0, "horas": a.get("horas") or 0,
              "ultima": (a.get("ultima") or "")[11:16], "activo": bool(a.get("activo_ahora")),
              "sin_gestion": bool(a.get("sin_gestion_aun"))} for a in cand[:n]]
    filas.sort(key=lambda r: (orden.get(r["g"], 99), r["op"], r["ventas"], r["contactos"], r["nombre"]))
    return {"filas": filas, "frescura": d.get("frescura") or {}, "de": len(cand)}


def calcular(client, ahora: datetime, refrescar=False) -> dict:
    """Totales y filas por operador de hoy y del mes."""
    hoy, mes = ahora.date(), ct.mes_de(ahora.date())
    intradia = ct.tablas_del_mes(client, mes, hoy)[0]
    carga = ct._hora_tabla(client, intradia)
    # Si lo guardado se calculó con una carga anterior del intradía, se recalcula.
    nuevo = refrescar or ct.hora_intradia(mes, hoy) != carga
    with ThreadPoolExecutor(max_workers=6) as ex:
        f_agg = ex.submit(ct.agregado_mes, client, mes, hoy, nuevo)
        f_nue = ex.submit(ct.nuevos_primer_contacto, client, mes, hoy, nuevo)
        f_com = ex.submit(ct.inicio_comite, client, hoy)
        f_ser = ex.submit(ct.series_graficas, client, hoy)
        f_cmt = ex.submit(comite_operador, client, mes, refrescar)
        f_hcm = ex.submit(ct._hora_tabla, client, TABLA_COMITE)
        f_cor = ex.submit(_corte_contactos, client, hoy)
        f_ase = ex.submit(asesores_bajos, client, ahora)
        agg, nuevos, com = f_agg.result(), f_nue.result(), f_com.result()
        cdh, comite, corte = f_ser.result()["contactos"], f_cmt.result(), f_cor.result()
        carga_comite = f_hcm.result()
        try:   # si Agentes falla, el resto del cuadro sale igual
            asesores = f_ase.result()
        except Exception as e:
            logger.warning("Resumen de la hora: no se pudieron leer los asesores (%s)", e)
            asesores = {"filas": [], "frescura": {}, "de": 0, "error": str(e)}
    hoy_s = hoy.isoformat()

    ops, grupo = {}, {}

    def fila(o, g):
        o = o or ""
        grupo.setdefault(o, g or "OTROS")
        return ops.setdefault(o, {k: 0 for k in ("c_hoy", "c_mes", "n_hoy", "n_mes", "v_hoy", "vr_hoy",
                                                 "v_mes", "vr_mes", "r_hoy", "r_mes")})

    for f in agg:
        if f["f"] == hoy_s:
            fila(f["o"], f["g"])["c_hoy"] += f["n"] or 0
    for f in cdh:
        if f["m"] == mes:
            fila(f["o"], f["g"])["c_mes"] += f["v"] or 0
    for f in nuevos:
        x = fila(f["o"], f["g"])
        x["n_mes"] += f["n"] or 0
        if f["f"] == hoy_s:
            x["n_hoy"] += f["n"] or 0
    for f in comite:
        if not f["f"] or f["f"] > hoy_s or not (f["n"] or f["vr"] or f["rec"]):
            continue
        x = fila(f["o"], f["g"])
        x["v_mes"] += f["n"] or 0
        x["vr_mes"] += f["vr"] or 0
        x["r_mes"] += f["rec"] or 0
        if f["f"] == hoy_s:
            x["v_hoy"] += f["n"] or 0
            x["vr_hoy"] += f["vr"] or 0
            x["r_hoy"] += f["rec"] or 0

    filas = [{"o": o or "(sin operador)", "g": grupo[o], **v} for o, v in ops.items() if any(v.values())]
    orden = {g: i for i, g in enumerate(ct.GRUPOS)}
    filas.sort(key=lambda r: (orden.get(r["g"], 99), -r["c_hoy"], -r["c_mes"], r["o"]))
    claves = [k for k in filas[0] if k not in ("o", "g")] if filas else []
    total = {k: sum(r[k] for r in filas) for k in claves}
    grupos = []
    for g in ct.GRUPOS:
        del_g = [r for r in filas if r["g"] == g]
        if del_g:
            grupos.append({"g": g, "total": {k: sum(r[k] for r in del_g) for k in claves}, "filas": del_g})

    # En camino: lo que la réplica MySql ya trae de hoy (Inicio, casi en vivo) y el comité aún no.
    vivo_ac = [f for f in com["acuerdos"].get(mes, []) if f["f"] == hoy_s]
    vivo_rec = sum(f["n"] or 0 for f in com["recaudo"].get(mes, []) if f["f"] == hoy_s)
    en_camino = {"ventas": max(0, sum(f["n"] for f in vivo_ac) - total.get("v_hoy", 0)),
                 "vr": max(0, sum(f["valor"] or 0 for f in vivo_ac) - total.get("vr_hoy", 0)),
                 "rec": max(0, vivo_rec - total.get("r_hoy", 0))}

    hora = ct.hora_corte(agg, hoy, ahora.hour)
    prom = ct.hoy_vs_promedio(agg, hoy, hora, ct.dias_habiles(mes))
    return {"generado": ahora.strftime("%Y-%m-%d %H:%M"), "dia": hoy_s, "carga_intradia": carga,
            "carga_comite": carga_comite, "en_camino": en_camino,
            "corte_contactos": corte, "total": total, "grupos": grupos,
            "vs_promedio": prom and prom["total"], "hora_comparada": hora, "asesores": asesores}


# ─── Formato ────────────────────────────────────────────────────────────────

def _n(v) -> str:
    return f"{round(v or 0):,}".replace(",", ".")


def _plata(v) -> str:
    """Pesos cortos: $ 12,3 M / $ 850 mil / –."""
    v = v or 0
    if not v:
        return "–"
    if abs(v) >= 1e6:
        return "$ " + f"{v / 1e6:,.1f}".replace(",", "X").replace(".", ",").replace("X", ".") + " M"
    return f"$ {round(v / 1e3)} mil"


def _var(p) -> str:
    if not p or p.get("var") is None:
        return ""
    s = round(p["var"] * 100)
    return f" ({'+' if s >= 0 else ''}{s} % vs el promedio del mes a esa hora)"


def bullets(d: dict) -> list:
    t = d["total"]
    corte = f" hasta las {d['corte_contactos']}" if d["corte_contactos"] else ""
    return [
        f"Contactos hoy {_n(t['c_hoy'])}{corte}{_var(d['vs_promedio'])} · mes {_n(t['c_mes'])}",
        f"Nuevos localizados hoy {_n(t['n_hoy'])} · mes {_n(t['n_mes'])}",
        f"Ventas (comité) hoy {_n(t['v_hoy'])} por {_plata(t['vr_hoy'])} · mes {_n(t['v_mes'])} por {_plata(t['vr_mes'])}",
        f"Recaudo (comité) hoy {_plata(t['r_hoy'])} · mes {_plata(t['r_mes'])}",
    ]


def texto_en_camino(d: dict) -> str:
    """Lo que la réplica MySql ya trae y el comité verá en su próxima carga (no está sumado)."""
    e = d.get("en_camino") or {}
    partes = []
    if e.get("ventas"):
        partes.append(f"{_n(e['ventas'])} ventas por {_plata(e['vr'])}")
    if e.get("rec"):
        partes.append(f"{_plata(e['rec'])} de recaudo")
    if not partes:
        return ""
    return (f"En camino (no sumado): {' y '.join(partes)} que ya están en la réplica y el comité verá en su "
            f"próxima carga")


def bullet_asesores(d: dict) -> str:
    """Una línea para el aviso: los tres más bajos (el cuadro trae los TOP_ASESORES)."""
    f = d["asesores"]["filas"]
    if not f:
        return ""
    peores = sorted(f, key=lambda r: (r["ventas"], r["contactos"], -r["gestiones"]))[:3]
    return (f"Más bajos hoy: " + "; ".join(f"{r['nombre'].split()[0]} {r['nombre'].split()[-1]} ({r['op']}) "
                                            f"{r['ventas']} v · {r['contactos']} c" for r in peores))


def asunto(d: dict) -> str:
    t = d["total"]
    return (f"Omnic {d['generado'][11:]} · contactos hoy {_n(t['c_hoy'])} · ventas {_n(t['v_hoy'])} "
            f"({_plata(t['vr_hoy'])}) · recaudo {_plata(t['r_hoy'])}")


def texto(d: dict) -> str:
    lineas = ([asunto(d), f"Intradía al {d['carga_intradia']} · comité al {d.get('carga_comite') or '?'}", ""]
              + [f"• {b}" for b in bullets(d)] + ([texto_en_camino(d)] if texto_en_camino(d) else []) + [""])
    for g in d["grupos"]:
        for r in [{"o": g["g"], **g["total"]}] + g["filas"]:
            lineas.append(f"{r['o']}: contactos {_n(r['c_hoy'])}/{_n(r['c_mes'])} · nuevos {_n(r['n_hoy'])}/"
                          f"{_n(r['n_mes'])} · ventas {_n(r['v_hoy'])} {_plata(r['vr_hoy'])} / {_n(r['v_mes'])} "
                          f"{_plata(r['vr_mes'])} · recaudo {_plata(r['r_hoy'])} / {_plata(r['r_mes'])}")
    a = d["asesores"]
    if a["filas"]:
        lineas += ["", f"{len(a['filas'])} asesores con menos ventas y contactos hoy (por operación):"]
        lineas += [f"{r['op']} · {r['nombre']}: {r['ventas']} ventas, {r['contactos']} contactos, "
                   f"{r['gestiones']} gestiones, {r['horas']:.1f} h activas" for r in a["filas"]]
    return "\n".join(lineas)


_TD = "padding:3px 7px;border-bottom:1px solid #e3e7ee;text-align:right;white-space:nowrap"
_TH = "padding:4px 7px;background:#1f3a5f;color:#fff;font-weight:600;text-align:center;white-space:nowrap"


def _celdas(r: dict) -> str:
    vals = [_n(r["c_hoy"]), _n(r["c_mes"]), _n(r["n_hoy"]), _n(r["n_mes"]),
            _n(r["v_hoy"]), _plata(r["vr_hoy"]), _n(r["v_mes"]), _plata(r["vr_mes"]),
            _plata(r["r_hoy"]), _plata(r["r_mes"])]
    hoy = {0, 2, 4, 5, 8}
    return "".join(f"<td style='{_TD}{';background:#f4f8ff' if i in hoy else ''}'>{escape(v)}</td>"
                   for i, v in enumerate(vals))


def _html_asesores(d: dict) -> str:
    a = d["asesores"]
    if a.get("error"):
        return f"<div style='margin-top:12px;color:#a33'>No se pudieron leer los asesores: {escape(a['error'][:200])}</div>"
    if not a["filas"]:
        return ""
    fres = a.get("frescura") or {}
    corte = f" · gestiones al {escape(fres['gestiones'][11:])}" if fres.get("gestiones") else ""
    cab = "".join(f"<th style='{_TH}'>{x}</th>" for x in
                  ("Operación", "Asesor", "Ventas", "Contactos", "Gestiones", "Horas activas", "Última"))
    filas = []
    for r in a["filas"]:
        nota = " · logueado sin gestiones" if r["sin_gestion"] else ("" if r["activo"] else " · sin actividad ahora")
        celdas = [r["op"], r["nombre"] + nota, _n(r["ventas"]), _n(r["contactos"]),
                  _n(r["gestiones"]), f"{r['horas']:.1f}".replace(".", ","), r["ultima"] or "–"]
        filas.append("<tr>" + "".join(
            f"<td style='{_TD}{';text-align:left' if i < 2 else ''}{';color:#a33;font-weight:700' if i == 2 and not r['ventas'] else ''}'>"
            f"{escape(str(v))}</td>" for i, v in enumerate(celdas)) + "</tr>")
    return (f"<div style='font-size:14px;font-weight:700;margin:14px 0 4px'>{len(a['filas'])} asesores con menos ventas "
            f"y contactos hoy</div><div style='color:#5b6577;margin:0 0 6px'>Ordenados por operación · de {a['de']} "
            f"asesores que trabajan hoy{corte}</div>"
            f"<table style='border-collapse:collapse;font-size:12px'><tr>{cab}</tr>{''.join(filas)}</table>")


def documento_html(d: dict) -> str:
    """Correo: bullets con los totales y el cuadro por grupo y operador (estilos en línea)."""
    corte = f" · contactos de hoy hasta las {escape(d['corte_contactos'])}" if d["corte_contactos"] else ""
    li = "".join(f"<li style='margin:2px 0'>{escape(b)}</li>" for b in bullets(d))
    cab = (f"<tr><th style='{_TH};text-align:left' rowspan='2'>Operador</th>"
           f"<th style='{_TH}' colspan='2'>Contactos</th><th style='{_TH}' colspan='2'>Nuevos localizados</th>"
           f"<th style='{_TH}' colspan='2'>Ventas hoy</th><th style='{_TH}' colspan='2'>Ventas mes</th>"
           f"<th style='{_TH}' colspan='2'>Recaudo</th></tr><tr>"
           + "".join(f"<th style='{_TH};font-weight:400'>{x}</th>"
                     for x in ("Hoy", "Mes", "Hoy", "Mes", "#", "Valor", "#", "Valor", "Hoy", "Mes")) + "</tr>")
    cuerpo = [f"<tr style='font-weight:700;background:#e8eef7'><td style='{_TD};text-align:left'>TOTAL</td>"
              f"{_celdas(d['total'])}</tr>"]
    for g in d["grupos"]:
        cuerpo.append(f"<tr style='font-weight:700;background:#f0f2f5'><td style='{_TD};text-align:left'>"
                      f"{escape(g['g'])}</td>{_celdas(g['total'])}</tr>")
        cuerpo += [f"<tr><td style='{_TD};text-align:left;padding-left:16px'>{escape(r['o'])}</td>{_celdas(r)}</tr>"
                   for r in g["filas"]]
    return f"""<!doctype html><html><head><meta charset="utf-8"></head>
<body style="margin:0;padding:12px;font-family:Segoe UI,Arial,sans-serif;font-size:13px;color:#1d2433;background:#fff">
<div style="font-size:16px;font-weight:700">Cómo vas · {escape(d['generado'][8:10])}/{escape(d['generado'][5:7])} {escape(d['generado'][11:])}</div>
<div style="color:#5b6577;margin:2px 0 8px">Intradía al {escape(d['carga_intradia'])}{corte} · ventas y recaudo del comité al {escape(d.get('carga_comite') or '?')}</div>
<ul style="margin:0 0 10px 18px;padding:0">{li}</ul>
{f"<div style='color:#5b6577;margin:-4px 0 10px'>{escape(texto_en_camino(d))}.</div>" if texto_en_camino(d) else ""}
<table style="border-collapse:collapse;font-size:12px">{cab}{''.join(cuerpo)}</table>
{_html_asesores(d)}
<div style="color:#5b6577;font-size:11px;margin-top:8px">Contactos hoy = clientes del intradía con último contacto hoy
(sin prohibidos ni rebancarización); mes = Contactos_Dias_Habiles. Nuevos = primer contacto del intradía (todo operador).
Ventas y recaudo = la tabla del comité (resumen_embudo_historico_Total: Cierres, Vr_Cierres = cuota 1, Recaudo), la misma
cifra del Reporte Gerencial. Asesores = Performance › Agentes de hoy (ventas y contactos casi en vivo; sin automáticos,
líderes ni SAC/TDR).</div>
</body></html>"""


# ─── Envío ──────────────────────────────────────────────────────────────────

def enviar_correo(d: dict, cfg: dict, sufijo_asunto: str = "") -> None:
    import informe_marcador as im
    im._enviar(cfg, cfg["para"], asunto(d), sufijo_asunto, texto(d), documento_html(d), None, None)


def _xml(s: str) -> str:
    return escape(s, quote=True)


def avisar_pc(d: dict, url: str) -> None:
    """Aviso de Windows (notificación) con los bullets y un botón que abre el cuadro en Omnic.
    Sale en el escritorio del usuario que corre Omnic. Solo en Windows."""
    if os.name != "nt":
        return
    b = bullets(d)
    if bullet_asesores(d):
        b.append(bullet_asesores(d))
    titulo = f"Omnic {d['generado'][11:]} · intradía al {d['carga_intradia'][11:]}"
    xml = (f"<toast activationType='protocol' launch='{_xml(url)}'><visual><binding template='ToastGeneric'>"
           f"<text>{_xml(titulo)}</text><text>{_xml(chr(10).join('• ' + x for x in b[:2]))}</text>"
           f"<text>{_xml(chr(10).join('• ' + x for x in b[2:]))}</text></binding></visual>"
           f"<actions><action content='Ver cuadro' activationType='protocol' arguments='{_xml(url)}'/></actions></toast>")
    xml_b64 = base64.b64encode(xml.encode("utf-8")).decode("ascii")
    ps = f"""
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$null = [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
$x = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{xml_b64}'))
$d = New-Object Windows.Data.Xml.Dom.XmlDocument; $d.LoadXml($x)
$t = [Windows.UI.Notifications.ToastNotification]::new($d)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}}\\WindowsPowerShell\\v1.0\\powershell.exe').Show($t)
"""
    cmd = base64.b64encode(ps.encode("utf-16-le")).decode("ascii")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", cmd],
                       capture_output=True, text=True, timeout=60,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "").strip()[:300] or f"PowerShell salió con {r.returncode}")


def enviar(client, cfg: dict, ahora: datetime, url: str, sufijo_asunto: str = "") -> dict:
    """Calcula y entrega por los medios activos → {"correo": ok/motivo, "aviso_pc": ok/motivo}."""
    d = calcular(client, ahora)
    hecho = {}
    if cfg["correo"]:
        if not cfg["para"]:
            hecho["correo"] = "sin destinatario (resumen_hora.para)"
        elif not cfg["usuario"] or not cfg["clave_app"]:
            hecho["correo"] = "falta usuario/clave_app de Gmail en config.json"
        else:
            try:
                enviar_correo(d, cfg, sufijo_asunto)
                hecho["correo"] = "ok"
            except Exception as e:
                logger.warning("Resumen de la hora: no salió el correo (%s)", e)
                hecho["correo"] = f"error: {e}"
    if cfg["aviso_pc"]:
        try:
            avisar_pc(d, url)
            hecho["aviso_pc"] = "ok"
        except Exception as e:
            logger.warning("Resumen de la hora: no salió el aviso del PC (%s)", e)
            hecho["aviso_pc"] = f"error: {e}"
    hecho["totales"] = d["total"]
    return hecho
