"""Resumen de cada hora para una persona (hesanchez 27/11/2026): un cuadro por operador con
contactos, nuevos localizados, ventas (número y valor total del acuerdo) y recaudo, de hoy y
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
- Ventas: acuerdos del comité (contacto.sql_acuerdos_comite: válidos, última versión, Salesforce
  + MySql casi en vivo, solo operadores con meta ese día) con su valor total
  (Vr_Total_Acuerdo__c, como Performance › Agentes), no la cuota 1.
- Recaudo: el del comité (contacto.inicio_comite: reporteMes + pagos de MySql)."""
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

def sql_ventas_operador(desde: date) -> str:
    """Acuerdos del comité desde `desde` por fecha y operador con su valor total → f, o, g, n, vr.
    Mismas filas que contacto.sql_acuerdos_comite (uno por cliente × día × cuota 1, operador del
    intradía de hoy, solo días con meta del operador); vr = Vr_Total_Acuerdo__c
    (MySql: acu_VrTotalAcuerdo), el mayor si el DISTINCT del comité junta dos versiones."""
    d = desde.isoformat()
    return f"""
SELECT v.f, IFNULL(b.Operado_Por__c, '') o, {ct.sql_grupo('b.Operado_Por__c')} g,
       COUNT(*) n, ROUND(SUM(v.vr)) vr
FROM (
  SELECT Contacto__c, f, cuota, MAX(IFNULL(vr, 0)) vr FROM (
    SELECT a.Contacto__c, a.Vr_Total_Acuerdo__c vr,
           IF(a.Vr_Cuota_1__c <= 0, a.Vr_Cuota_Mensual__c, a.Vr_Cuota_1__c) cuota,
           SUBSTR(CAST(a.Fecha_Acuerdo_de_Pago__c AS STRING), 1, 10) f,
           ROW_NUMBER() OVER (PARTITION BY a.Id, a.Contacto__c ORDER BY a.LastModifiedDate DESC) rw
    FROM `{P}.SalesForce.Acuerdo_Pago__c` a
    WHERE {ct._sql_acuerdo_valido('a', desde)}
    UNION ALL
    SELECT m.ID_ContactoSalesforce, CAST(m.acu_VrTotalAcuerdo AS FLOAT64),
           CAST(IF(m.acu_VrCuota1 <= 0, m.acu_VrCuotaMensual, m.acu_VrCuota1) AS FLOAT64),
           SUBSTR(CAST(m.acu_FechaAcuerdoDePago AS STRING), 1, 10), 1
    FROM `{P}.MySql.qnt_AcuerdoPago` m
    WHERE {ct._sql_acuerdo_valido_mysql('m', desde)}
      AND m.ID_AcuerdoSalesforce NOT IN (SELECT Id FROM `{P}.SalesForce.Acuerdo_Pago__c`
                                         WHERE Fecha_Acuerdo_de_Pago >= '{d}'))
  WHERE rw = 1 AND Contacto__c IS NOT NULL
  GROUP BY 1, 2, 3) v
LEFT JOIN `{P}.Campanas.Campanas_intradia` b ON b.Contacto__c = v.Contacto__c
WHERE {ct._sql_con_meta_dia('v.f', 'b.Operado_Por__c')}
GROUP BY 1, 2, 3"""


def ventas_operador(client, hoy: date, refrescar=False) -> list:
    return ct._guardado(("resumen_hora_ventas", hoy), TTL_VENTAS,
                        lambda: ct._filas(client, sql_ventas_operador(ct.inicio_mes(ct.mes_de(hoy)))), refrescar)


def _corte_contactos(client, hoy: date) -> str:
    """Hora del último contacto de hoy que trae el intradía (HH:MM, hora Colombia: la columna
    guarda la hora Colombia, ver contacto._rango_intradia)."""
    sql = f"""SELECT FORMAT_DATETIME('%H:%M', MAX(DATETIME(Fecha_Ultimo_contacto))) h
FROM `{P}.Campanas.Campanas_intradia` WHERE DATE(Fecha_Ultimo_contacto) = DATE '{hoy.isoformat()}'"""
    filas = ct._filas(client, sql)
    return (filas[0].get("h") if filas else None) or ""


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
        f_ven = ex.submit(ventas_operador, client, hoy, refrescar)
        f_cor = ex.submit(_corte_contactos, client, hoy)
        agg, nuevos, com = f_agg.result(), f_nue.result(), f_com.result()
        cdh, ventas, corte = f_ser.result()["contactos"], f_ven.result(), f_cor.result()
    hoy_s = hoy.isoformat()
    recaudo = com["recaudo"].get(mes, [])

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
    for f in ventas:
        if f["f"] and f["f"][:7] == mes and f["f"] <= hoy_s:
            x = fila(f["o"], f["g"])
            x["v_mes"] += f["n"] or 0
            x["vr_mes"] += f["vr"] or 0
            if f["f"] == hoy_s:
                x["v_hoy"] += f["n"] or 0
                x["vr_hoy"] += f["vr"] or 0
    for f in recaudo:
        x = fila(f["o"], f["g"])
        x["r_mes"] += f["n"] or 0
        if f["f"] == hoy_s:
            x["r_hoy"] += f["n"] or 0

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

    hora = ct.hora_corte(agg, hoy, ahora.hour)
    prom = ct.hoy_vs_promedio(agg, hoy, hora, ct.dias_habiles(mes))
    return {"generado": ahora.strftime("%Y-%m-%d %H:%M"), "dia": hoy_s, "carga_intradia": carga,
            "corte_contactos": corte, "total": total, "grupos": grupos,
            "vs_promedio": prom and prom["total"], "hora_comparada": hora}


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
        f"Ventas hoy {_n(t['v_hoy'])} por {_plata(t['vr_hoy'])} · mes {_n(t['v_mes'])} por {_plata(t['vr_mes'])}",
        f"Recaudo hoy {_plata(t['r_hoy'])} · mes {_plata(t['r_mes'])}",
    ]


def asunto(d: dict) -> str:
    t = d["total"]
    return (f"Omnic {d['generado'][11:]} · contactos hoy {_n(t['c_hoy'])} · ventas {_n(t['v_hoy'])} "
            f"({_plata(t['vr_hoy'])}) · recaudo {_plata(t['r_hoy'])}")


def texto(d: dict) -> str:
    lineas = [asunto(d), f"Intradía al {d['carga_intradia']}", ""] + [f"• {b}" for b in bullets(d)] + [""]
    for g in d["grupos"]:
        for r in [{"o": g["g"], **g["total"]}] + g["filas"]:
            lineas.append(f"{r['o']}: contactos {_n(r['c_hoy'])}/{_n(r['c_mes'])} · nuevos {_n(r['n_hoy'])}/"
                          f"{_n(r['n_mes'])} · ventas {_n(r['v_hoy'])} {_plata(r['vr_hoy'])} / {_n(r['v_mes'])} "
                          f"{_plata(r['vr_mes'])} · recaudo {_plata(r['r_hoy'])} / {_plata(r['r_mes'])}")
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
<div style="color:#5b6577;margin:2px 0 8px">Intradía al {escape(d['carga_intradia'])}{corte} · ventas y recaudo casi en vivo (réplica MySql)</div>
<ul style="margin:0 0 10px 18px;padding:0">{li}</ul>
<table style="border-collapse:collapse;font-size:12px">{cab}{''.join(cuerpo)}</table>
<div style="color:#5b6577;font-size:11px;margin-top:8px">Contactos hoy = clientes del intradía con último contacto hoy
(sin prohibidos ni rebancarización); mes = Contactos_Dias_Habiles. Nuevos = primer contacto del intradía (todo operador).
Ventas = acuerdos del comité con su valor total. Recaudo = el del comité.</div>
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
