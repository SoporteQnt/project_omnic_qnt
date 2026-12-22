"""Seguimiento diario QNT por correo (bcrodriguez 21/12/2026, para Johana Carolina Bernal).

Correo a las 7:30 (lunes a sábado hábiles) con dos cuadros, el mismo Excel que se armaba a mano
(Descargas/Seguimiento_diario_mejorado.xlsx):
- Gacs y Programa (# y valor acumulado del mes), con las reglas de recaudo_rebancarizacion.py
  (Gacs = pagos con GACS y su valor con IVA; Programa = cuotas de la membresía pagadas y su valor).
- Localizados (nuevos), Contacto, Venta mes, Ventas día, Recaudo día y Recaudo acumulado, con las
  reglas del Inicio de Omnic (contacto.inicio_comite, agregado_mes).

Corte = último día hábil CERRADO antes de hoy (el lunes trae el sábado). Cada mes se compara con los
MISMOS días hábiles faltantes para el cierre (validado con la usuaria 21/12/2026: a las 7:30 el día de
hoy aún no tiene datos; «como hoy» de Omnic solo sirve al final del día). Columnas: mes del corte,
mes anterior y mejor mes = el de mayor recaudo de los 6 meses cerrados anteriores.
«Ventas día» / «Recaudo día» = lo del día de corte (en otro mes, el día hábil equivalente).

Límite conocido: el Inicio solo trae el año en curso. Un mes de otro año (en enero, diciembre como
mes anterior; o el corte del 31/12 enviado en enero) sale «sin dato».

Job seguimiento_diario en app.py: revisa cada 10 min y envía una vez al día desde hora:minuto hasta
hora_limite, máx. 3 intentos (estado en cache/seguimiento_diario/estado.json). Solo donde config.json
tiene "seguimiento_diario" con activo = true; nunca en la copia de prueba.

CLI (no importa backend ni arranca el scheduler):
  python seguimiento_diario.py excel  [--hoy AAAA-MM-DD] [--salida archivo.xlsx]
  python seguimiento_diario.py enviar [--hoy AAAA-MM-DD] [--prueba]
--hoy = el día del envío (el corte es el día hábil anterior); --prueba = solo al remitente, «(PRUEBA)».
"""
import json
import os
from datetime import date, datetime, timedelta
from html import escape
from io import BytesIO

import pytz

RAIZ = os.path.dirname(os.path.abspath(__file__))
ESTADO = os.path.join(RAIZ, "cache", "seguimiento_diario", "estado.json")
TZ = pytz.timezone("America/Bogota")
MESES_CORTO = ("Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic")
MESES_LARGO = ("Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre",
               "Octubre", "Noviembre", "Diciembre")
VENTANA_MEJOR = 6   # meses cerrados entre los que se busca el mejor (por recaudo)
INDICADORES = (("localizados", "Localizados"), ("contacto", "Contacto"), ("venta_mes", "Venta Mes"),
               ("venta_dia", "Ventas día"), ("recaudo_dia", "Recaudo día"), ("recaudo_acum", "Recaudo Acum."))
EN_PESOS = {"venta_mes", "venta_dia", "recaudo_dia", "recaudo_acum"}


# ─── Reglas (puras) ─────────────────────────────────────────────────────────

def _mes_de(d: date) -> str:
    return d.strftime("%Y-%m")


def _mes_menos(mes: str, n: int) -> str:
    a, m = int(mes[:4]), int(mes[5:])
    t = a * 12 + (m - 1) - n
    return f"{t // 12}-{t % 12 + 1:02d}"


def es_habil(d: date, habiles_de) -> bool:
    return d in habiles_de(_mes_de(d))


def corte_de(hoy: date, habiles_de) -> date:
    """Último día hábil antes de hoy (lunes → sábado; tras un festivo, el hábil anterior)."""
    d = hoy - timedelta(days=1)
    for _ in range(15):
        if es_habil(d, habiles_de):
            return d
        d -= timedelta(days=1)
    raise ValueError(f"No hay día hábil en los 15 días antes de {hoy}")


def punto_equivalente(habiles_mes: list, restantes: int):
    """(k, fecha): día hábil k del mes al que le faltan `restantes` días hábiles para cerrar."""
    k = len(habiles_mes) - restantes
    if k < 1:
        return None, None
    return k, habiles_mes[k - 1]


def mejor_mes(mes: str, cierres: dict, ventana: int = VENTANA_MEJOR):
    """Mes cerrado de mayor valor entre los `ventana` anteriores a `mes` que tengan dato."""
    candidatos = [m for m in (_mes_menos(mes, i) for i in range(1, ventana + 1)) if cierres.get(m)]
    return max(candidatos, key=lambda m: cierres[m]) if candidatos else None


def millones(v) -> str:
    return "—" if v is None else f"{round(v / 1e6)}M"


def miles(v) -> str:
    return "—" if v is None else f"{int(round(v)):,}".replace(",", ".")


def valor_celda(clave: str, v) -> str:
    return millones(v) if clave in EN_PESOS else miles(v)


def nombre_mes(mes: str, corto=True, anio_de=None) -> str:
    n = (MESES_CORTO if corto else MESES_LARGO)[int(mes[5:]) - 1]
    return n + (f" {mes[:4]}" if anio_de and mes[:4] != anio_de[:4] else "")


# ─── Datos ──────────────────────────────────────────────────────────────────

def _en(serie: list, i: int):
    """Valor acumulado en la posición i (0 = día 1); sin dato aún, el último que hay."""
    if not serie or i < 0:
        return 0
    return serie[i] if i < len(serie) else serie[-1]


def _gacs_programa(client, desde: date, hasta: date) -> dict:
    import recaudo_rebancarizacion as rr
    t = dict.fromkeys(rr.CAMPOS, 0)
    for v in rr.consultar(client, desde, hasta).values():
        for k in rr.CAMPOS:
            t[k] += v.get(k) or 0
    return {"gacs_n": t["pagos_gacs"], "gacs_v": t["gacs"] + t["iva"],
            "programa_n": t["cuotas"], "programa_v": t["membresia"]}


def calcular(client, hoy: date) -> dict:
    import contacto as ct
    corte = corte_de(hoy, ct.dias_habiles)
    mes = _mes_de(corte)
    hab = ct.dias_habiles(mes)
    k_act = ct.posicion_habil(hab, corte)
    restantes = len(hab) - k_act
    comite = ct.inicio_comite(client, hoy, False)
    anio = int(mes[:4])
    largos = {f"{anio}-{m:02d}": len(ct.dias_habiles(f"{anio}-{m:02d}")) for m in range(1, int(mes[5:]) + 1)}
    val = ct.serie_grafica(ct.a_dia_habil_valor(comite["acuerdos"]), mes, largos, dia_actual=k_act)["series"]
    rec = ct.serie_grafica(ct.a_dia_habil(comite["recaudo"]), mes, largos, dia_actual=k_act)["series"]
    cierres = {m: s[-1] for m, s in rec.items() if m < mes and s}
    anterior = _mes_menos(mes, 1)
    mejor = mejor_mes(mes, cierres)

    columnas = []
    for clave, m in (("actual", mes), ("anterior", anterior), ("mejor", mejor)):
        col = {"clave": clave, "mes": m, "k": None, "fecha": None, "datos": {}}
        columnas.append(col)
        if m is None or m not in val or m not in rec:
            continue   # sin dato (mes de otro año o sin mejor mes)
        k, fecha = (k_act, corte) if m == mes else punto_equivalente(ct.dias_habiles(m), restantes)
        if k is None:
            continue
        col.update(k=k, fecha=fecha)
        d = {"localizados": ct.nuevos_hasta(ct.agregado_mes(client, m, hoy), fecha.isoformat()),
             "contacto": ct.acumulado_hasta(comite["contactos"], m, k),
             "venta_mes": _en(val[m], k - 1), "venta_dia": _en(val[m], k - 1) - _en(val[m], k - 2),
             "recaudo_acum": _en(rec[m], k - 1), "recaudo_dia": _en(rec[m], k - 1) - _en(rec[m], k - 2)}
        d.update(_gacs_programa(client, date(fecha.year, fecha.month, 1), fecha))
        col["datos"] = d

    # Avisos de rezago: el día de corte del mes actual sin dato en alguna fuente.
    avisos = []
    ultimo_contacto = ct.ultimo_dia_con_dato(comite["contactos"], mes)
    if ultimo_contacto < k_act:
        avisos.append(f"Contacto con datos solo hasta el día hábil {ultimo_contacto} (el corte es el {k_act}).")
    act = columnas[0]["datos"]
    if act and not act.get("recaudo_dia"):
        avisos.append("El recaudo del día de corte sale en 0: puede que aún no haya cargado.")
    if act and not act.get("venta_dia"):
        avisos.append("La venta del día de corte sale en 0: puede que aún no haya cargado.")
    return {"hoy": hoy, "corte": corte, "mes": mes, "restantes": restantes, "columnas": columnas,
            "avisos": avisos, "corte_fuentes": comite.get("corte") or {},
            "generado": datetime.now(TZ).strftime("%Y-%m-%d %H:%M")}


# ─── Presentación ───────────────────────────────────────────────────────────

def titulos(r: dict) -> dict:
    """Encabezados como los del Excel manual."""
    a, p, b = r["columnas"]
    mejor = nombre_mes(b["mes"], anio_de=r["mes"]) if b["mes"] else "sin dato"
    ant = nombre_mes(p["mes"], anio_de=r["mes"])
    return {"c1": (nombre_mes(a["mes"], corto=False), f"Mes Anterior {ant}", f"Mejor mes, {mejor}"),
            "c2": (nombre_mes(a["mes"]), f"Mes Ant ({ant})", f"Mejor Mes, {mejor}")}


def _fecha_corta(d) -> str:
    return d.strftime("%d/%m") if d else "sin dato"


def linea_corte(r: dict) -> str:
    a, p, b = r["columnas"]
    return (f"Corte: {_fecha_corta(a['fecha'])}/{r['corte'].year}, faltan {r['restantes']} días hábiles para el cierre. "
            f"Cada mes se compara con los mismos días faltantes: {nombre_mes(a['mes'])} al {_fecha_corta(a['fecha'])}, "
            f"{nombre_mes(p['mes'])} al {_fecha_corta(p['fecha'])}"
            + (f", {nombre_mes(b['mes'])} al {_fecha_corta(b['fecha'])}." if b["mes"] else "."))


def cuadro1(r: dict) -> list:
    """[(concepto, [n, v, n, v, n, v])] de Gacs y Programa."""
    filas = []
    for concepto, n, v in (("Gacs", "gacs_n", "gacs_v"), ("Programa", "programa_n", "programa_v")):
        celdas = []
        for c in r["columnas"]:
            d = c["datos"]
            celdas += [miles(d.get(n)) if d else "—", (millones(d.get(v)) + "*") if d else "—"]
        filas.append((concepto, celdas))
    return filas


def cuadro2(r: dict) -> list:
    return [(nombre, [valor_celda(clave, c["datos"].get(clave)) if c["datos"] else "—" for c in r["columnas"]])
            for clave, nombre in INDICADORES]


def asunto(r: dict) -> str:
    a = r["columnas"][0]["datos"]
    return (f"Seguimiento diario QNT {r['corte'].strftime('%d/%m/%Y')}: recaudo {millones(a.get('recaudo_acum'))}"
            f" · venta {millones(a.get('venta_mes'))}")


def nombre_excel(r: dict) -> str:
    return f"Seguimiento_diario_{r['corte'].isoformat()}.xlsx"


def texto(r: dict) -> str:
    t = titulos(r)
    lineas = ["Seguimiento diario QNT", linea_corte(r), "", "Concepto | " + " | ".join(t["c1"])]
    for concepto, celdas in cuadro1(r):
        lineas.append(f"{concepto}: " + " | ".join(f"{celdas[i]} clientes {celdas[i + 1]}" for i in (0, 2, 4)))
    lineas += ["", "Indicador | " + " | ".join(t["c2"])]
    lineas += [f"{n}: " + " | ".join(c) for n, c in cuadro2(r)]
    lineas += ["", "* Valor acumulado mes"] + r["avisos"] + ["", f"Adjunto: {nombre_excel(r)}"]
    return "\n".join(lineas)


AZUL, AZUL2, CELESTE, TINTA, LINEA = "1F4E79", "5B7FA3", "EAF2FA", "1D2433", "D5DCE4"


def documento_html(r: dict) -> str:
    t = titulos(r)
    td = f"padding:6px 14px;border-bottom:1px solid #{LINEA};text-align:right"
    th = "padding:7px 14px;color:#fff;font-weight:700;text-align:center"

    def cab(texto_, color, extra=""):
        return f"<th style='{th};background:#{color}{extra}'>{escape(texto_)}</th>"
    c1 = (f"<tr>{cab('Concepto', AZUL, ';text-align:left')}"
          f"<th colspan='2' style='{th};background:#{AZUL}'>{escape(t['c1'][0])}</th>"
          f"<th colspan='2' style='{th};background:#{AZUL2}'>{escape(t['c1'][1])}</th>"
          f"<th colspan='2' style='{th};background:#{AZUL2}'>{escape(t['c1'][2])}</th></tr><tr>"
          + cab("", AZUL) + "".join(cab(x, AZUL if i < 2 else AZUL2) for i, x in enumerate(["# Clientes", "Valor"] * 3))
          + "</tr>")
    for concepto, celdas in cuadro1(r):
        c1 += (f"<tr><td style='{td};text-align:left;font-weight:700'>{concepto}</td>"
               + "".join(f"<td style='{td};font-weight:700;background:#{CELESTE}'>{x}</td>" for x in celdas) + "</tr>")
    c2 = (f"<tr>{cab('Indicador', AZUL, ';text-align:left')}{cab(t['c2'][0], AZUL)}"
          f"{cab(t['c2'][1], AZUL2)}{cab(t['c2'][2], AZUL2)}</tr>")
    for nombre, celdas in cuadro2(r):
        c2 += (f"<tr><td style='{td};text-align:left;font-weight:700'>{escape(nombre)}</td>"
               f"<td style='{td};font-weight:700;background:#{CELESTE}'>{celdas[0]}</td>"
               + "".join(f"<td style='{td}'>{x}</td>" for x in celdas[1:]) + "</tr>")
    tabla = "<table style='border-collapse:collapse;font-size:13px;margin:8px 0 18px'>{}</table>"
    avisos = "".join(f"<div style='color:#a15c00'>⚠ {escape(a)}</div>" for a in r["avisos"])
    return f"""<!DOCTYPE html><html><body style="font-family:Segoe UI,Arial,sans-serif;color:#{TINTA};font-size:13px">
<div style="font-size:20px;font-weight:700;color:#{AZUL}">Seguimiento diario QNT</div>
<div style="margin:4px 0 6px;color:#5b6577">{escape(linea_corte(r))}</div>{avisos}
{tabla.format(c1)}{tabla.format(c2)}
<div style="color:#5b6577;font-size:11px">* Valor acumulado mes. Gacs = pagos con GACS y su valor con IVA; Programa = cuotas
de la membresía de Rebancarización pagadas y su valor. Localizados = nuevos localizados; Contacto, venta y recaudo con las
reglas del comité (Inicio de Omnic). Mejor mes = el de mayor recaudo de los últimos {VENTANA_MEJOR} meses cerrados.
Adjunto: {escape(nombre_excel(r))}. Generado por Omnic el {escape(r['generado'])}.</div>
</body></html>"""


def armar_excel(r: dict) -> bytes:
    """Mismo diseño que Seguimiento_diario_mejorado.xlsx (cuadros desde la columna D)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    wb = Workbook()
    ws = wb.active
    ws.title = "Seguimiento"
    ws.sheet_view.showGridLines = False
    relleno = {c: PatternFill("solid", fgColor=c) for c in (AZUL, AZUL2, CELESTE)}
    blanca = Font(name="Segoe UI", size=10, bold=True, color="FFFFFF")
    fina, fuerte = Side("thin", color=LINEA), Side("medium", color=AZUL)
    t = titulos(r)

    def cab(celda, valor, color, izq=False):
        x = ws[celda]
        x.value, x.fill, x.font = valor, relleno[color], blanca
        x.alignment = Alignment(horizontal="left" if izq else "center", vertical="center", indent=1 if izq else 0)
        x.border = Border(left=Side("thin", color="FFFFFF"), right=Side("thin", color="FFFFFF"))

    def dato(celda, valor, negrita, celeste, ultima, izq=False):
        x = ws[celda]
        x.value = valor
        x.font = Font(name="Segoe UI", size=10, bold=negrita, color=TINTA)
        x.alignment = Alignment(horizontal="left" if izq else "right", vertical="center", indent=1)
        x.border = Border(bottom=fuerte if ultima else fina)
        if celeste:
            x.fill = relleno[CELESTE]

    ws["D1"] = "Seguimiento diario QNT"
    ws["D1"].font = Font(name="Segoe UI", size=16, bold=True, color=AZUL)
    ws["D2"] = linea_corte(r)
    ws["D2"].font = Font(name="Segoe UI", size=9, italic=True, color="5B6577")
    cab("D3", "Concepto", AZUL, izq=True)
    cab("D4", None, AZUL)
    ws.merge_cells("D3:D4")
    for (ini, fin), titulo, color in zip((("E", "F"), ("G", "H"), ("I", "J")), t["c1"], (AZUL, AZUL2, AZUL2)):
        cab(f"{ini}3", titulo, color)
        cab(f"{fin}3", None, color)
        ws.merge_cells(f"{ini}3:{fin}3")
        cab(f"{ini}4", "# Clientes", color)
        cab(f"{fin}4", "Valor", color)
    for i, (concepto, celdas) in enumerate(cuadro1(r)):
        f = 5 + i
        dato(f"D{f}", concepto, True, False, i == 1, izq=True)
        for col, v in zip("EFGHIJ", celdas):
            dato(f"{col}{f}", v, True, True, i == 1)
    cab("D8", "Indicador", AZUL, izq=True)
    for col, titulo, color in zip("EFG", t["c2"], (AZUL, AZUL2, AZUL2)):
        cab(f"{col}8", titulo, color)
    for i, (nombre, celdas) in enumerate(cuadro2(r)):
        f = 9 + i
        ultima = i == len(INDICADORES) - 1
        dato(f"D{f}", nombre, True, False, ultima, izq=True)
        for j, (col, v) in enumerate(zip("EFG", celdas)):
            dato(f"{col}{f}", v, j == 0, j == 0, ultima)
    notas = ["* Valor acumulado mes"] + r["avisos"]
    for i, n in enumerate(notas):
        ws[f"D{17 + i}"] = n
        ws[f"D{17 + i}"].font = Font(name="Segoe UI", size=9, bold=i == 0, color=TINTA if i == 0 else "A15C00")
    for col, ancho in zip("ABCDEFGHIJ", (2, 2, 2, 20, 17, 15, 17, 13, 18, 13)):
        ws.column_dimensions[col].width = ancho
    for fila, alto in ((1, 30), (3, 22), (4, 20), (5, 22), (6, 22), (8, 24)):
        ws.row_dimensions[fila].height = alto
    for fila in range(9, 15):
        ws.row_dimensions[fila].height = 22
    salida = BytesIO()
    wb.save(salida)
    return salida.getvalue()


# ─── Configuración, envío y job ─────────────────────────────────────────────

def leer_config(config: dict) -> dict:
    """Sección "seguimiento_diario": activo, para, cc, dias (0 = lunes; por defecto lunes a sábado),
    hora (7), minuto (30), hora_limite (12), usuario y clave_app (si faltan, los de
    "recaudo_rebancarizacion", "reporte_acuerdos" y luego "gmail")."""
    r = dict((config or {}).get("seguimiento_diario") or {})
    otros = [(config or {}).get(k) or {} for k in ("recaudo_rebancarizacion", "reporte_acuerdos", "gmail")]
    r["activo"] = bool(r.get("activo"))
    r["para"] = [x.strip() for x in r.get("para") or [] if str(x).strip()]
    r["cc"] = [x.strip() for x in r.get("cc") or [] if str(x).strip()]
    r["dias"] = r.get("dias") if r.get("dias") is not None else [0, 1, 2, 3, 4, 5]
    r["hora"] = int(r.get("hora") if r.get("hora") is not None else 7)
    r["minuto"] = int(r.get("minuto") if r.get("minuto") is not None else 30)
    r["hora_limite"] = int(r.get("hora_limite") if r.get("hora_limite") is not None else 12)
    r["usuario"] = (r.get("usuario") or next((o.get("usuario") for o in otros if o.get("usuario")), "") or "").strip()
    r["clave_app"] = (r.get("clave_app") or next((o.get("clave_app") for o in otros if o.get("clave_app")), "")
                      or "").replace(" ", "")
    return r


def enviar(client, cfg: dict, hoy: date, sufijo_asunto: str = "", para: list = None) -> dict:
    import informe_marcador as im
    destino = para if para is not None else cfg["para"] + cfg["cc"]
    if not cfg["usuario"] or not cfg["clave_app"]:
        raise ValueError("Falta usuario/clave_app de Gmail en config.json")
    if not destino:
        raise ValueError("Sin destinatarios (seguimiento_diario.para en config.json)")
    r = calcular(client, hoy)
    im._enviar(cfg, destino, asunto(r), sufijo_asunto, texto(r), documento_html(r), armar_excel(r), nombre_excel(r))
    a = r["columnas"][0]["datos"]
    return {"corte": r["corte"].isoformat(), "recaudo_acum": a.get("recaudo_acum"), "destinatarios": len(destino)}


def corrida_programada(obtener_cliente, config: dict, ahora: datetime, ruta_estado: str = ESTADO):
    """None si no toca; si toca, envía y devuelve el texto para el log. No sale en festivos.
    Cuenta el intento ANTES de enviar: si Omnic se cae a mitad, no se repite sin límite."""
    import contacto as ct
    import recaudo_rebancarizacion as rr
    cfg = leer_config(config)
    estado = rr.leer_estado(ruta_estado)
    if not rr.toca_ahora(cfg, ahora, estado) or not es_habil(ahora.date(), ct.dias_habiles):
        return None
    hoy = ahora.date().isoformat()
    if estado.get("dia") != hoy:
        estado = {"dia": hoy, "enviado": False, "intentos": 0}
    estado["intentos"] = int(estado.get("intentos") or 0) + 1
    rr.guardar_estado(estado, ruta_estado)
    try:
        hecho = enviar(obtener_cliente(), cfg, ahora.date())
    except Exception as e:
        estado["ultimo_error"] = str(e)[:300]
        rr.guardar_estado(estado, ruta_estado)
        raise
    estado.update(enviado=True, hora=ahora.strftime("%H:%M:%S"), ultimo_error=None, **hecho)
    rr.guardar_estado(estado, ruta_estado)
    return (f"📧 Seguimiento diario QNT (corte {hecho['corte']}): recaudo {millones(hecho['recaudo_acum'])}, "
            f"a {hecho['destinatarios']} destinatario(s)")


def _main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(description="Seguimiento diario QNT")
    p.add_argument("accion", choices=("excel", "enviar"))
    p.add_argument("--hoy", help="día del envío AAAA-MM-DD (por defecto hoy; el corte es el hábil anterior)")
    p.add_argument("--salida", help="ruta del Excel (accion excel)")
    p.add_argument("--prueba", action="store_true", help="enviar solo al remitente, con (PRUEBA)")
    a = p.parse_args(argv)
    hoy = datetime.strptime(a.hoy, "%Y-%m-%d").date() if a.hoy else datetime.now(TZ).date()
    from conexion_bigquery import get_bigquery_client
    client = get_bigquery_client()
    if a.accion == "excel":
        r = calcular(client, hoy)
        salida = a.salida or os.path.join(os.path.expanduser("~"), "Downloads", nombre_excel(r))
        with open(salida, "wb") as f:
            f.write(armar_excel(r))
        print(texto(r))
        print(f"\nExcel: {salida}")
        return 0
    with open(os.path.join(RAIZ, "config.json"), encoding="utf-8") as f:
        cfg = leer_config(json.load(f))
    hecho = enviar(client, cfg, hoy, "(PRUEBA)", para=[cfg["usuario"]]) if a.prueba else enviar(client, cfg, hoy)
    print(f"Enviado: {hecho}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
