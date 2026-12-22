"""Recaudo diario del Programa de Rebancarización (membresía) y GACS (bcrodriguez 14/12/2026).

Correo diario a las 7:30 con el cierre de AYER: arriba el consolidado mensual del año (enero hasta
el mes de ayer) y abajo el día a día del mes de ayer. Adjunta el Excel con las dos tablas.

Reglas (validadas con desarrollo, John Faber Cárdenas y Juan Andrés Acero, dic-2026):
- Membresía = suma de pla_saldo de las cuotas «Programa de Rebancarizacion» en estado PAGADA de
  MySql.qnt_PlanPagos, por la fecha en que pasaron a pagadas (pla_fechaPasoAPagada).
- GACS = reg_valorGacs + reg_valorGacsIva de MySql.qnt_RegistroPago no anulados, por reg_fechaRecaudo.
- Membresía y GACS son excluyentes. No se usan qnt_PagosSinAcuerdo ni Tablas_Reporteria.Programa_Rebancarizacion.
- SIEMPRE la última versión de cada ID (las tablas de MySql guardan cada actualización como fila nueva;
  sin eso enero y febrero de 2026 salen casi al triple).
Cifras de referencia (03/12/2026): noviembre 479 cuotas $133.600.000; GACS con IVA $130.618.265.

Job recaudo_rebancarizacion en app.py: revisa cada 10 min y envía una vez al día desde hora:minuto
(7:30) hasta hora_limite, máx. INTENTOS_DIA intentos (estado en cache/recaudo_rebancarizacion/estado.json).
Solo donde config.json tiene "recaudo_rebancarizacion" con activo = true; nunca en la copia de prueba.

CLI (no importa backend ni arranca el scheduler):
  python recaudo_rebancarizacion.py excel  [--fecha AAAA-MM-DD] [--salida archivo.xlsx]
  python recaudo_rebancarizacion.py enviar [--fecha AAAA-MM-DD] [--prueba]
--fecha = el día de corte (por defecto ayer); --prueba = solo al remitente, «(PRUEBA)» en el asunto.
"""
import json
import os
from datetime import date, datetime, timedelta
from html import escape
from io import BytesIO

import pytz

from reporte_acuerdos import MESES, _fecha_larga, _num, _pesos

RAIZ = os.path.dirname(os.path.abspath(__file__))
ESTADO = os.path.join(RAIZ, "cache", "recaudo_rebancarizacion", "estado.json")
TZ = pytz.timezone("America/Bogota")
INTENTOS_DIA = 3

SQL_MEMBRESIA = """
SELECT DATE(pla_fechaPasoAPagada) AS dia, COUNT(*) AS cuotas, SUM(pla_saldo) AS membresia
FROM (SELECT ID_PlanPago, pla_nombreDePlanPagos, pla_estado, pla_fechaPasoAPagada, pla_saldo
      FROM `capable-arbor-209819.MySql.qnt_PlanPagos`
      QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_PlanPago ORDER BY pla_fechaActualiza DESC) = 1)
WHERE pla_nombreDePlanPagos = 'Programa de Rebancarizacion' AND pla_estado = 'PAGADA'
  AND DATE(pla_fechaPasoAPagada) >= @desde AND DATE(pla_fechaPasoAPagada) <= @hasta
GROUP BY 1"""

SQL_GACS = """
SELECT DATE(reg_fechaRecaudo) AS dia, COUNTIF(IFNULL(reg_valorGacs, 0) > 0) AS pagos_gacs,
       SUM(IFNULL(reg_valorGacs, 0)) AS gacs, SUM(IFNULL(reg_valorGacsIva, 0)) AS iva
FROM (SELECT ID_RegistroPago, reg_estado, reg_fechaRecaudo, reg_valorGacs, reg_valorGacsIva
      FROM `capable-arbor-209819.MySql.qnt_RegistroPago`
      QUALIFY ROW_NUMBER() OVER (PARTITION BY ID_RegistroPago ORDER BY reg_fechaActualiza DESC) = 1)
WHERE reg_estado IS DISTINCT FROM 'ANULADO'
  AND DATE(reg_fechaRecaudo) >= @desde AND DATE(reg_fechaRecaudo) <= @hasta
GROUP BY 1"""

CAMPOS = ("cuotas", "membresia", "pagos_gacs", "gacs", "iva")


# ─── Configuración y estado ─────────────────────────────────────────────────

def leer_config(config: dict) -> dict:
    """Sección "recaudo_rebancarizacion": activo, para, cc, dias (0 = lunes), hora (7), minuto (30),
    hora_limite (12), usuario y clave_app (si faltan, los de "reporte_acuerdos" y luego "gmail")."""
    r = dict((config or {}).get("recaudo_rebancarizacion") or {})
    ra = (config or {}).get("reporte_acuerdos") or {}
    g = (config or {}).get("gmail") or {}
    r["activo"] = bool(r.get("activo"))
    r["para"] = [x.strip() for x in r.get("para") or [] if str(x).strip()]
    r["cc"] = [x.strip() for x in r.get("cc") or [] if str(x).strip()]
    r["dias"] = r.get("dias") if r.get("dias") is not None else [0, 1, 2, 3, 4, 5, 6]
    r["hora"] = int(r.get("hora") if r.get("hora") is not None else 7)
    r["minuto"] = int(r.get("minuto") if r.get("minuto") is not None else 30)
    r["hora_limite"] = int(r.get("hora_limite") if r.get("hora_limite") is not None else 12)
    r["usuario"] = (r.get("usuario") or ra.get("usuario") or g.get("usuario") or "").strip()
    r["clave_app"] = (r.get("clave_app") or ra.get("clave_app") or g.get("clave_app") or "").replace(" ", "")
    return r


def leer_estado(ruta: str = ESTADO) -> dict:
    try:
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def guardar_estado(estado: dict, ruta: str = ESTADO) -> None:
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(estado, f, ensure_ascii=False, indent=1)


def toca_ahora(cfg: dict, ahora: datetime, estado: dict) -> bool:
    """Activo, día permitido, ya pasó hora:minuto y antes de hora_limite, y hoy aún no salió ni se
    agotaron los intentos."""
    if not cfg["activo"] or ahora.weekday() not in cfg["dias"]:
        return False
    if (ahora.hour, ahora.minute) < (cfg["hora"], cfg["minuto"]) or ahora.hour >= cfg["hora_limite"]:
        return False
    if estado.get("dia") == ahora.date().isoformat():
        return not estado.get("enviado") and int(estado.get("intentos") or 0) < INTENTOS_DIA
    return True


# ─── Datos ──────────────────────────────────────────────────────────────────

def consultar(client, desde: date, hasta: date) -> dict:
    """{fecha: {cuotas, membresia, pagos_gacs, gacs, iva}} de desde a hasta (incluidos)."""
    from google.cloud import bigquery
    cfg = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("desde", "DATE", desde),
        bigquery.ScalarQueryParameter("hasta", "DATE", hasta)])
    dias = {}
    for sql in (SQL_MEMBRESIA, SQL_GACS):
        for fila in client.query(sql, job_config=cfg).result():
            d = dias.setdefault(fila["dia"], dict.fromkeys(CAMPOS, 0))
            for k in fila.keys():
                if k != "dia":
                    d[k] = float(fila[k] or 0)
    return dias


def _fila(etiqueta, valores: dict) -> dict:
    f = {"etiqueta": etiqueta, **{k: valores.get(k, 0) for k in CAMPOS}}
    f["gacs_iva"] = f["gacs"] + f["iva"]
    f["total"] = f["membresia"] + f["gacs_iva"]
    return f


def _sumar(filas: list, etiqueta: str) -> dict:
    return _fila(etiqueta, {k: sum(f[k] for f in filas) for k in CAMPOS})


def _total_dia(datos: dict, anio: int, mes: int, dia: int):
    """Total (membresía + GACS con IVA) de ese día; None si el mes no tiene ese día."""
    try:
        d = date(anio, mes, dia)
    except ValueError:
        return None
    return _fila(None, datos.get(d, {}))["total"]


def _comparaciones(datos: dict, corte: date, dias: list, total_mes: dict) -> list:
    """Columnas del día a día: el mes pasado y el mejor mes cerrado (por total) en el mismo día.
    El Total mes de cada columna suma solo hasta el día de corte (mes a la fecha)."""
    pasado = (corte.year, corte.month - 1) if corte.month > 1 else (corte.year - 1, 12)
    totales = {}
    for k, v in datos.items():
        if (k.year, k.month) != (corte.year, corte.month):
            totales[(k.year, k.month)] = totales.get((k.year, k.month), 0) + _fila(None, v)["total"]
    candidatos = [(anio, mes) for anio, mes in totales if anio == corte.year] or list(totales)
    mejor = max(candidatos, key=lambda am: totales[am]) if candidatos else None
    columnas = []
    for clave, (am, nota) in (("pasado", (pasado, "mes pasado")), ("mejor", (mejor, "mejor mes"))):
        if am is None:
            continue
        valores = [_total_dia(datos, am[0], am[1], f["etiqueta"].day) for f in dias]
        nombre = MESES[am[1] - 1].capitalize() + (f" {am[0]}" if am[0] != corte.year else "")
        columnas.append({"clave": clave, "titulo": f"{nombre} ({nota})", "valores": valores,
                         "total": sum(x for x in valores if x is not None)})
    return columnas


def calcular(client, corte: date) -> dict:
    """Meses del año de `corte` (enero → mes de corte, el último parcial) y días del mes de corte."""
    # Desde diciembre del año anterior: en enero el mes pasado es ese diciembre.
    datos = consultar(client, date(corte.year - 1, 12, 1), corte)
    meses = []
    for m in range(1, corte.month + 1):
        del_mes = [_fila(None, v) for k, v in datos.items() if (k.year, k.month) == (corte.year, m)]
        meses.append(_sumar(del_mes, MESES[m - 1].capitalize() + (" (parcial)" if m == corte.month else "")))
    dias = []
    d = date(corte.year, corte.month, 1)
    while d <= corte:
        dias.append(_fila(d, datos.get(d, {})))
        d += timedelta(days=1)
    total_mes = _sumar(dias, "Total mes")
    comparar = _comparaciones(datos, corte, dias, total_mes)
    return {"corte": corte, "meses": meses, "total_anio": _sumar(meses, f"Total {corte.year}"),
            "dias": dias, "total_mes": total_mes, "ayer": dias[-1], "comparar": comparar,
            "generado": datetime.now(TZ).strftime("%Y-%m-%d %H:%M")}


# ─── Excel ──────────────────────────────────────────────────────────────────

ENCABEZADOS = ("Cuotas pagadas", "Membresía", "Pagos con GACS", "GACS", "IVA del GACS",
               "GACS con IVA", "Total (membresía + GACS con IVA)")
LLAVES = ("cuotas", "membresia", "pagos_gacs", "gacs", "iva", "gacs_iva", "total")


def _etiqueta_dia(d) -> str:
    return d.strftime("%d/%m/%Y") if isinstance(d, date) else d


def armar_excel(r: dict) -> bytes:
    """Una hoja: arriba el consolidado mensual del año, abajo el día a día del mes."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "Recaudo"
    azul, azul2 = PatternFill("solid", fgColor="1F4E78"), PatternFill("solid", fgColor="2E6299")
    gris = PatternFill("solid", fgColor="EEF2F7")
    blanca = Font(bold=True, color="FFFFFF")

    def bloque(fila0, titulo, primera, filas, total, comparar=()):
        ws.cell(fila0, 1, titulo).font = Font(bold=True, size=13)
        f = fila0 + 1
        ws.cell(f, 2, "MEMBRESÍA PROGRAMA DE REBANCARIZACIÓN").fill = azul
        ws.cell(f, 4, "GACS").fill = azul
        ultima = 8 + len(comparar)
        if comparar:
            ws.cell(f, 9, "MISMO DÍA EN")
        for c in range(1, ultima + 1):
            ws.cell(f, c).fill, ws.cell(f, c).font = azul, blanca
        f += 1
        for c, t in enumerate((primera,) + ENCABEZADOS + tuple(x["titulo"] for x in comparar), start=1):
            x = ws.cell(f, c, t)
            x.fill, x.font = azul2, blanca
            x.alignment = Alignment(wrap_text=True, horizontal="center")
        for fila in filas + [total]:
            f += 1
            ws.cell(f, 1, _etiqueta_dia(fila["etiqueta"]))
            for c, k in enumerate(LLAVES, start=2):
                ws.cell(f, c, round(fila[k])).number_format = "#,##0" if k in ("cuotas", "pagos_gacs") else '"$"#,##0'
            for c, x in enumerate(comparar, start=9):
                v = x["total"] if fila is total else x["valores"][filas.index(fila)]
                if v is not None:
                    ws.cell(f, c, round(v)).number_format = '"$"#,##0'
        for c in range(1, ultima + 1):
            ws.cell(f, c).font, ws.cell(f, c).fill = Font(bold=True), gris
        return f

    fin = bloque(1, f"Consolidado mensual {r['corte'].year} (corte {r['corte'].strftime('%d/%m/%Y')})",
                 "Mes", r["meses"], r["total_anio"])
    fin = bloque(fin + 3, f"Día a día — {MESES[r['corte'].month - 1]} {r['corte'].year}",
                 "Día", r["dias"], r["total_mes"], r.get("comparar", ()))
    notas = ["Membresía = pla_saldo de las cuotas «Programa de Rebancarizacion» en PAGADA (MySql.qnt_PlanPagos), "
             "por pla_fechaPasoAPagada.",
             "GACS = reg_valorGacs y su IVA reg_valorGacsIva de MySql.qnt_RegistroPago no anulados, por reg_fechaRecaudo.",
             "Última versión de cada ID. Cuotas pagadas y pagos con GACS son conteos distintos: no se suman.",
             "El mes recién cerrado aún se mueve unos días (pagos tardíos o anulados).",
             "Columnas «mismo día en»: total (membresía + GACS con IVA) de ese día en el mes pasado y en el mejor "
             "mes cerrado del año; su Total mes suma solo hasta el día de corte."]
    for i, n in enumerate(notas, start=fin + 2):
        ws.cell(i, 1, n).font = Font(italic=True, color="5B6577")
    ws.column_dimensions["A"].width = 20
    for col in "BCDEFGHIJ":
        ws.column_dimensions[col].width = 18
    salida = BytesIO()
    wb.save(salida)
    return salida.getvalue()


# ─── Correo ─────────────────────────────────────────────────────────────────

def nombre_excel(r: dict) -> str:
    return f"Recaudo_Rebancarizacion_GACS_{r['corte'].isoformat()}.xlsx"


def asunto(r: dict) -> str:
    a, m = r["ayer"], r["total_mes"]
    return (f"Recaudo membresía y GACS {r['corte'].strftime('%d/%m/%Y')}: día {_pesos(a['total'])} · "
            f"{MESES[r['corte'].month - 1]} {_pesos(m['total'])}")


def _lineas(r: dict) -> list:
    a, m = r["ayer"], r["total_mes"]
    mes = MESES[r["corte"].month - 1]
    return [f"El {_fecha_larga(r['corte'])}: membresía {_pesos(a['membresia'])} ({_num(int(a['cuotas']))} cuotas) · "
            f"GACS con IVA {_pesos(a['gacs_iva'])} ({_num(int(a['pagos_gacs']))} pagos) · total {_pesos(a['total'])}.",
            f"En {mes} hasta ese día: membresía {_pesos(m['membresia'])} · GACS con IVA {_pesos(m['gacs_iva'])} · "
            f"total {_pesos(m['total'])}."]


def texto(r: dict) -> str:
    lineas = _lineas(r) + ["", "Consolidado mensual:"]
    for f in r["meses"] + [r["total_anio"]]:
        lineas.append(f"- {f['etiqueta']}: membresía {_pesos(f['membresia'])} | GACS con IVA {_pesos(f['gacs_iva'])} | "
                      f"total {_pesos(f['total'])}")
    lineas += ["", f"Adjunto: {nombre_excel(r)} con el consolidado mensual y el día a día."]
    return "\n".join(lineas)


def _tabla_html(titulo: str, primera: str, filas: list, total: dict, comparar=()) -> str:
    td = "padding:4px 10px;border-bottom:1px solid #e3e7ee;text-align:right"
    th = "padding:6px 10px;text-align:right"
    sep = "border-left:2px solid #c9d3e0"

    def celdas(f, estilo):
        return (f"<td style='{estilo};text-align:left'>{escape(_etiqueta_dia(f['etiqueta']))}</td>"
                f"<td style='{estilo}'>{_num(int(f['cuotas']))}</td><td style='{estilo}'>{_pesos(f['membresia'])}</td>"
                f"<td style='{estilo};{sep}'>{_num(int(f['pagos_gacs']))}</td><td style='{estilo}'>{_pesos(f['gacs'])}</td>"
                f"<td style='{estilo}'>{_pesos(f['iva'])}</td><td style='{estilo}'>{_pesos(f['gacs_iva'])}</td>"
                f"<td style='{estilo};{sep};font-weight:700'>{_pesos(f['total'])}</td>")

    def extra(i, estilo):
        out = ""
        for n, x in enumerate(comparar):
            v = x["total"] if i is None else x["valores"][i]
            out += (f"<td style='{estilo}{';' + sep if n == 0 else ''};color:#5b6577'>"
                    f"{'' if v is None else _pesos(v)}</td>")
        return out
    cuerpo = "".join(f"<tr>{celdas(f, td)}{extra(i, td)}</tr>" for i, f in enumerate(filas))
    cab1 = (f"<th colspan='{len(comparar)}' style='padding:6px 10px;text-align:center;{sep}'>Mismo día en</th>"
            if comparar else "")
    cab2 = "".join(f"<th style='{th}{';' + sep if n == 0 else ''}'>{escape(x['titulo'])}</th>"
                   for n, x in enumerate(comparar))
    return (f"<div style='font-size:15px;font-weight:700;margin:16px 0 6px'>{escape(titulo)}</div>"
            "<table style='border-collapse:collapse;font-size:13px'>"
            "<tr style='background:#1f4e78;color:#fff'><th></th>"
            "<th colspan='2' style='padding:6px 10px;text-align:center'>Membresía Rebancarización</th>"
            f"<th colspan='4' style='padding:6px 10px;text-align:center;{sep}'>GACS</th>"
            f"<th style='{sep}'></th>{cab1}</tr>"
            f"<tr style='background:#2e6299;color:#fff'><th style='padding:6px 10px;text-align:left'>{primera}</th>"
            f"<th style='{th}'>Cuotas</th><th style='{th}'>Valor</th><th style='{th};{sep}'>Pagos</th>"
            f"<th style='{th}'>GACS</th><th style='{th}'>IVA</th><th style='{th}'>Con IVA</th>"
            f"<th style='{th};{sep}'>Total</th>{cab2}</tr>{cuerpo}"
            f"<tr style='background:#eef2f7;font-weight:700'>{celdas(total, 'padding:6px 10px;text-align:right')}"
            f"{extra(None, 'padding:6px 10px;text-align:right')}</tr></table>")


def documento_html(r: dict) -> str:
    corte = r["corte"]
    resumen = "".join(f"<div>{escape(x)}</div>" for x in _lineas(r))
    return f"""<!DOCTYPE html><html><body style="font-family:Segoe UI,Arial,sans-serif;color:#1d2433;font-size:13px">
<div style="font-size:16px;font-weight:700">Recaudo Programa de Rebancarización (membresía) y GACS</div>
<div style="margin:4px 0 8px">{resumen}</div>
{_tabla_html(f"Consolidado mensual {corte.year}", "Mes", r["meses"], r["total_anio"])}
{_tabla_html(f"Día a día — {MESES[corte.month - 1]} {corte.year}", "Día", r["dias"], r["total_mes"], r.get("comparar", ()))}
<div style="color:#5b6577;font-size:11px;margin-top:10px">Membresía = cuotas «Programa de Rebancarizacion» pagadas
(MySql.qnt_PlanPagos, por fecha de paso a pagada). GACS = reg_valorGacs + IVA de los pagos no anulados
(MySql.qnt_RegistroPago, por fecha de recaudo). Última versión de cada registro. Cuotas y pagos son conteos
distintos. El mes recién cerrado aún se mueve unos días. «Mismo día en» = total de ese día en el mes pasado y en
el mejor mes cerrado del año; su Total mes suma solo hasta el día de corte. Adjunto: {escape(nombre_excel(r))}. Generado por Omnic el
{escape(r['generado'])}.</div>
</body></html>"""


def enviar(client, cfg: dict, corte: date, sufijo_asunto: str = "", para: list = None) -> dict:
    import informe_marcador as im
    destino = para if para is not None else cfg["para"] + cfg["cc"]
    if not cfg["usuario"] or not cfg["clave_app"]:
        raise ValueError("Falta usuario/clave_app de Gmail en config.json")
    if not destino:
        raise ValueError("Sin destinatarios (recaudo_rebancarizacion.para en config.json)")
    r = calcular(client, corte)
    im._enviar(cfg, destino, asunto(r), sufijo_asunto, texto(r), documento_html(r), armar_excel(r), nombre_excel(r))
    return {"dia": corte.isoformat(), "total_dia": r["ayer"]["total"], "total_mes": r["total_mes"]["total"],
            "destinatarios": len(destino)}


def corrida_programada(obtener_cliente, config: dict, ahora: datetime, ruta_estado: str = ESTADO):
    """None si no toca; si toca, envía el cierre de ayer y devuelve el texto para el log.
    Cuenta el intento ANTES de enviar: si Omnic se cae a mitad, no se repite sin límite."""
    cfg = leer_config(config)
    estado = leer_estado(ruta_estado)
    if not toca_ahora(cfg, ahora, estado):
        return None
    hoy = ahora.date().isoformat()
    if estado.get("dia") != hoy:
        estado = {"dia": hoy, "enviado": False, "intentos": 0}
    estado["intentos"] = int(estado.get("intentos") or 0) + 1
    guardar_estado(estado, ruta_estado)
    try:
        hecho = enviar(obtener_cliente(), cfg, ahora.date() - timedelta(days=1))
    except Exception as e:
        estado["ultimo_error"] = str(e)[:300]
        guardar_estado(estado, ruta_estado)
        raise
    # «dia» del estado es el día de la corrida; el de `hecho` es el corte (ayer): no debe pisarlo,
    # o la próxima revisión cree que hoy no ha salido y lo reenvía cada 10 min.
    estado.update(enviado=True, hora=ahora.strftime("%H:%M:%S"), ultimo_error=None,
                  **{("corte" if k == "dia" else k): v for k, v in hecho.items()})
    guardar_estado(estado, ruta_estado)
    return (f"📧 Recaudo membresía y GACS del {hecho['dia']}: día {_pesos(hecho['total_dia'])}, "
            f"mes {_pesos(hecho['total_mes'])}, a {hecho['destinatarios']} destinatario(s)")


# ─── CLI ────────────────────────────────────────────────────────────────────

def _main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(description="Recaudo membresía (Rebancarización) y GACS")
    p.add_argument("accion", choices=("excel", "enviar"))
    p.add_argument("--fecha", help="día de corte AAAA-MM-DD (por defecto ayer)")
    p.add_argument("--salida", help="ruta del Excel (accion excel)")
    p.add_argument("--prueba", action="store_true", help="enviar solo al remitente, con (PRUEBA)")
    a = p.parse_args(argv)
    corte = (datetime.strptime(a.fecha, "%Y-%m-%d").date() if a.fecha
             else datetime.now(TZ).date() - timedelta(days=1))
    from conexion_bigquery import get_bigquery_client
    client = get_bigquery_client()
    if a.accion == "excel":
        r = calcular(client, corte)
        salida = a.salida or os.path.join(os.path.expanduser("~"), "Downloads", nombre_excel(r))
        with open(salida, "wb") as f:
            f.write(armar_excel(r))
        print(texto(r))
        print(f"\nExcel: {salida}")
        return 0
    with open(os.path.join(RAIZ, "config.json"), encoding="utf-8") as f:
        cfg = leer_config(json.load(f))
    hecho = enviar(client, cfg, corte, "(PRUEBA)", para=[cfg["usuario"]]) if a.prueba else enviar(client, cfg, corte)
    print(f"Enviado: {hecho}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
