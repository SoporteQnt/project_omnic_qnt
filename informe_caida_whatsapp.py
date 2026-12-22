"""
informe_caida_whatsapp.py — Informe PDF gerencial: impacto de la caída de TeleAmigo del 25/09/2026.

El 25/09/2026 se cayeron las líneas de WhatsApp de TeleAmigo y se apagó su bot; quedaron
3 líneas para pocas operaciones. Los asesores siguieron por NOX (líneas desechables, sin
registro propio: solo lo que tipifican). El informe mide, con las reglas del tablero
(whatsapp_tablero.py, frentes N / T / E), cuánto contacto, localizados, ventas y recaudo
dejó de traer TeleAmigo, cuánto recuperó NOX y el efecto neto, en total y por operación.

Antes = los 31 días hábiles antes del corte; después = del corte a ayer. Por indicador:
  - Perdido en TeleAmigo = (TeleAmigo por día después − antes) × días hábiles después.
  - Recuperado por NOX = lo mismo con NOX.
  - Efecto neto = la suma: lo que WhatsApp dejó de traer en total.
  - Parte de la caída = efecto neto ÷ caída de la empresa en el mismo periodo.

Uso: python informe_caida_whatsapp.py [salida.pdf]   (por defecto Downloads)
Las funciones de cálculo no usan red ni BigQuery: reciben las filas.
"""

import os
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta

import whatsapp_tablero as wt

DIAS_ANTES = 31
# clave, nombre, campo del frente, campo de la empresa, es dinero
INDICADORES = [
    ("contacto", "Contacto", "cm", "cme", False),
    ("localizados", "Localizados", "lz", "nl", False),
    ("ventas", "Ventas", "ap", "ta", False),
    ("valor", "Valor de las ventas", "vap", "va", True),
    ("recaudo", "Recaudo", "vpw", "vp", True),
]
# Operaciones que van en la página por operación (el resto es poco o no es cartera activa)
OPERACIONES = ["DIGITAL", "SATELITES", "RBK", "JURIDICO", "MANTENIMIENTO", "RECAUDO"]
CAMPOS = wt.CAMPOS_DIARIO


# ---------------------------------------------------------------- cálculo (puro)

def ventanas(habiles, corte: date, hasta: date):
    antes = [f for f in habiles if f < corte.isoformat()][-DIAS_ANTES:]
    despues = [f for f in habiles if corte.isoformat() <= f <= hasta.isoformat()]
    return antes, despues


def _por_dia(filas, dias, fr, grupo=None):
    """Promedio por día hábil de las filas de un frente (y una operación)."""
    ds = set(dias)
    t = dict.fromkeys(CAMPOS, 0.0)
    for r in filas:
        if r["f"] in ds and r["fr"] == fr and (grupo is None or r["g"] == grupo):
            for k in CAMPOS:
                t[k] += r[k]
    return {k: v / len(dias) for k, v in t.items()} if dias else t


def efecto(filas, antes, despues, grupo=None) -> dict:
    """Por indicador: TeleAmigo y NOX por día antes/después, perdido, recuperado, neto y caída de la empresa."""
    nd = len(despues)
    T = (_por_dia(filas, antes, "T", grupo), _por_dia(filas, despues, "T", grupo))
    N = (_por_dia(filas, antes, "N", grupo), _por_dia(filas, despues, "N", grupo))
    E = (_por_dia(filas, antes, "E", grupo), _por_dia(filas, despues, "E", grupo))
    out = {}
    for clave, nombre, k, ke, dinero in INDICADORES:
        perdido = (T[1][k] - T[0][k]) * nd
        nox = (N[1][k] - N[0][k]) * nd
        caida = (E[1][ke] - E[0][ke]) * nd
        neto = perdido + nox
        out[clave] = {
            "clave": clave, "nombre": nombre, "dinero": dinero,
            "ta_antes": T[0][k], "ta_despues": T[1][k], "nox_antes": N[0][k], "nox_despues": N[1][k],
            "emp_antes": E[0][ke], "emp_despues": E[1][ke],
            "perdido": perdido, "nox": nox, "neto": neto, "caida": caida,
            # Solo si la operación cayó de verdad (5 o más) y WhatsApp también: si no, el % no dice nada
            "parte": min(neto / caida, 1.0) if caida <= -5 and neto < 0 else None,
            "peso_antes": (T[0][k] + N[0][k]) / E[0][ke] if E[0][ke] else None,
            "peso_ta_antes": T[0][k] / E[0][ke] if E[0][ke] else None,
        }
    return out


def calcular(filas, habiles, corte: date, hasta: date) -> dict:
    antes, despues = ventanas(habiles, corte, hasta)
    return {"antes": antes, "despues": despues, "na": len(antes), "nd": len(despues),
            "total": efecto(filas, antes, despues),
            "operaciones": {g: efecto(filas, antes, despues, g) for g in OPERACIONES}}


def semanal(filas, habiles, desde: date, hasta: date):
    """Por semana (lunes): ventas y contacto por día hábil de TeleAmigo y de NOX."""
    hab = [f for f in habiles if desde.isoformat() <= f <= hasta.isoformat()]
    lunes = lambda f: (date.fromisoformat(f) - timedelta(days=date.fromisoformat(f).weekday())).isoformat()
    dias = defaultdict(int)
    for f in hab:
        dias[lunes(f)] += 1
    sem = defaultdict(lambda: defaultdict(float))
    hs = set(hab)
    for r in filas:
        if r["f"] in hs and r["fr"] in ("T", "N"):
            s = sem[lunes(r["f"])]
            s[r["fr"] + "ap"] += r["ap"]
            s[r["fr"] + "cm"] += r["cm"]
    return [{"s": s, "n": dias[s], **{k: v / dias[s] for k, v in sem[s].items()}} for s in sorted(dias) if dias[s]]


def mensual(filas, habiles, meses):
    """Por mes, promedio por día hábil de TeleAmigo, NOX y la empresa."""
    hs = set(habiles)
    m = defaultdict(lambda: defaultdict(float))
    dias = defaultdict(set)
    for r in filas:
        mes = r["f"][:7]
        if r["f"] in hs and mes in meses and r["fr"] in ("T", "N", "E"):
            for k in ("cm", "ap", "vpw", "cme", "ta", "vp"):
                m[mes][r["fr"] + k] += r[k]
            dias[mes].add(r["f"])
    return [{"m": k, "n": len(dias[k]), **{c: v / len(dias[k]) for c, v in m[k].items()}} for k in meses if dias[k]]


# ---------------------------------------------------------------- formato

def nf(v, d=0):
    if v is None:
        return "–"
    s = f"{v:,.{d}f}"
    return s.replace(",", "§").replace(".", ",").replace("§", ".")


def money(v):
    if v is None:
        return "–"
    if abs(v) >= 1e9:
        return f"${nf(v / 1e9, 2)} mil M"
    if abs(v) >= 1e5:
        return f"${nf(v / 1e6, 0 if abs(v) >= 1e8 else 1)} M"
    return f"${nf(v)}"


def pct(v, d=0):
    return "–" if v is None else f"{nf(v * 100, d)} %"


def signo(v, d=0):
    return "–" if v is None else f"{'+' if v > 0 else '−' if v < 0 else ''}{nf(abs(v) * 100, d)} %"


def con_signo(i, v):
    """Cifra con signo: −544, +140, −$13 M."""
    if v is None:
        return "–"
    if abs(v) < (0.05e6 if i["dinero"] else 0.5):
        return "0"
    t = money(abs(v)) if i["dinero"] else nf(abs(v))
    return ("+" if v > 0 else "−") + t


def cambio(a, b):
    return (b / a - 1) if a else None


MESES = ["", "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
NOMBRE_OP = {"DIGITAL": "Digital", "SATELITES": "Satélites", "RBK": "RBK", "JURIDICO": "Jurídico",
             "MANTENIMIENTO": "Mantenimiento", "RECAUDO": "Recaudo"}


def fecha_larga(f):
    d = date.fromisoformat(f) if isinstance(f, str) else f
    return f"{d.day} de {MESES[d.month]}"


def lectura_operacion(g, e) -> str:
    """Una frase por operación a partir de sus ventas."""
    v = e["ventas"]
    nombre = NOMBRE_OP.get(g, g)
    if v["ta_antes"] * 22 < 3 and abs(v["neto"]) < 3:
        return f"<b>{nombre}:</b> casi no usaba TeleAmigo para vender; la caída no la afectó."
    if g == "MANTENIMIENTO" or v["ta_despues"] >= 0.6 * v["ta_antes"]:
        return (f"<b>{nombre}:</b> conservó TeleAmigo (una de las 3 líneas que quedaron) y sus ventas por día "
                f"cambiaron {signo(cambio(v['emp_antes'], v['emp_despues']))}. Sirve de comparación: sin la caída, la operación se sostuvo.")
    if v["neto"] >= -1:
        return (f"<b>{nombre}:</b> perdió {nf(-v['perdido'])} ventas de TeleAmigo pero NOX recuperó {nf(v['nox'])}: "
                f"lo compensó. Su caída de ventas ({nf(-v['caida'])}) viene de otras causas.")
    parte = v["parte"]
    if v["nox"] < 0:
        return (f"<b>{nombre}:</b> perdió TeleAmigo ({con_signo(v, v['perdido'])} ventas) y además vendió menos por NOX "
                f"({con_signo(v, v['nox'])}). Neto {con_signo(v, v['neto'])}"
                + (f", {pct(parte)} de su caída de ventas." if parte else "."))
    return (f"<b>{nombre}:</b> perdió {nf(-v['perdido'])} ventas de TeleAmigo y NOX recuperó {nf(v['nox'])}. Neto "
            f"{con_signo(v, v['neto'])}" + (f": explica {pct(parte)} de su caída de ventas." if parte else "."))


# ---------------------------------------------------------------- PDF

def construir_pdf(res, sem, mes, salida, corte: date, hasta: date, generado: datetime):
    from reportlab.lib.colors import HexColor, white
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas
    from reportlab.platypus import Paragraph

    fuentes = r"C:\Windows\Fonts"
    pdfmetrics.registerFont(TTFont("Seg", os.path.join(fuentes, "segoeui.ttf")))
    pdfmetrics.registerFont(TTFont("SegB", os.path.join(fuentes, "segoeuib.ttf")))
    pdfmetrics.registerFont(TTFont("SegSB", os.path.join(fuentes, "seguisb.ttf")))
    pdfmetrics.registerFont(TTFont("SegI", os.path.join(fuentes, "segoeuii.ttf")))
    from reportlab.pdfbase.pdfmetrics import registerFontFamily
    registerFontFamily("Seg", normal="Seg", bold="SegB", italic="SegI", boldItalic="SegB")

    # Colores de tokens.css (Omnic)
    TINTA, TINTA2, TINTA3 = HexColor("#14181D"), HexColor("#4D5762"), HexColor("#6B7682")
    LINEA, FONDO, OSCURO = HexColor("#DFE4EA"), HexColor("#F6F8FA"), HexColor("#14181D")
    AZUL, VERDE, ROJO, AMBAR = HexColor("#007FBC"), HexColor("#0E9F6E"), HexColor("#E1352B"), HexColor("#B54708")
    NARANJA, VIOLETA = HexColor("#EB6834"), HexColor("#7A5AF8")
    C_TA, C_NOX = NARANJA, AZUL  # TeleAmigo y NOX en todas las gráficas

    W, H = letter
    M = 18 * mm
    c = canvas.Canvas(salida, pagesize=letter)
    c.setTitle("Impacto de la caída de TeleAmigo")
    c.setAuthor("Omnic · QNT")
    pagina = [0]
    est = ParagraphStyle("p", fontName="Seg", fontSize=10, leading=14.2, textColor=TINTA2)
    est_peq = ParagraphStyle("s", parent=est, fontSize=8.4, leading=11.4, textColor=TINTA3)

    def parrafo(texto, x, y, ancho, estilo=est):
        p = Paragraph(texto, estilo)
        _, h = p.wrap(ancho, 1000)
        p.drawOn(c, x, y - h)
        return y - h

    def encabezado(titulo, subtitulo=None):
        pagina[0] += 1
        c.setFillColor(OSCURO)
        c.rect(0, H - 22 * mm, W, 22 * mm, stroke=0, fill=1)
        c.setFillColor(VERDE)
        c.rect(0, H - 22 * mm, W, 1.2 * mm, stroke=0, fill=1)
        c.setFillColor(white)
        c.setFont("SegB", 15)
        c.drawString(M, H - 13 * mm, titulo)
        if subtitulo:
            c.setFont("Seg", 9)
            c.setFillColor(HexColor("#C6CED7"))
            c.drawString(M, H - 18.5 * mm, subtitulo)
        c.setFont("Seg", 7.5)
        c.setFillColor(TINTA3)
        c.drawString(M, 10 * mm, f"Impacto de la caída de TeleAmigo · datos al {fecha_larga(hasta)} de {hasta.year} · generado {generado:%d/%m/%Y %H:%M}")
        c.drawRightString(W - M, 10 * mm, f"{pagina[0]}")
        return H - 30 * mm

    def titulo_seccion(texto, y):
        c.setFont("SegB", 12)
        c.setFillColor(TINTA)
        c.drawString(M, y, texto)
        return y - 6 * mm

    def vineta(texto, y, color=VERDE):
        c.setFillColor(color)
        c.circle(M + 1.3 * mm, y - 2 * mm, 0.9 * mm, stroke=0, fill=1)
        return parrafo(texto, M + 5 * mm, y + 0.5 * mm, W - 2 * M - 5 * mm) - 2.8 * mm

    def tabla(x, y, cols, filas, anchos, alto=6.2 * mm, tam=8.6, resaltar=None):
        c.setFillColor(FONDO)
        c.rect(x, y - alto, sum(anchos), alto, stroke=0, fill=1)
        c.setFont("SegSB", tam - 0.4)
        c.setFillColor(TINTA2)
        cx = x
        for i, (t, a) in enumerate(zip(cols, anchos)):
            if i == 0:
                c.drawString(cx + 2 * mm, y - alto + 2 * mm, t)
            else:
                c.drawRightString(cx + a - 2 * mm, y - alto + 2 * mm, t)
            cx += a
        y -= alto
        for j, fila in enumerate(filas):
            if resaltar and resaltar(j):
                c.setFillColor(HexColor("#EAF5FB"))
                c.rect(x, y - alto, sum(anchos), alto, stroke=0, fill=1)
            cx = x
            for i, (t, a) in enumerate(zip(fila, anchos)):
                negrita = isinstance(t, tuple)
                txt, color = (t if negrita else (t, None))
                c.setFont("SegB" if negrita else "Seg", tam)
                c.setFillColor(color or (TINTA if i == 0 else TINTA2))
                if i == 0:
                    c.drawString(cx + 2 * mm, y - alto + 2 * mm, str(txt))
                else:
                    c.drawRightString(cx + a - 2 * mm, y - alto + 2 * mm, str(txt))
                cx += a
            c.setStrokeColor(LINEA)
            c.setLineWidth(0.5)
            c.line(x, y - alto, x + sum(anchos), y - alto)
            y -= alto
        return y

    def color_signo(v):
        if v is None or abs(v) < 0.5:
            return TINTA3
        return VERDE if v > 0 else ROJO

    tot = res["total"]
    na, nd = res["na"], res["nd"]
    antes, despues = res["antes"], res["despues"]
    iv, ic, il, ir, ival = tot["ventas"], tot["contacto"], tot["localizados"], tot["recaudo"], tot["valor"]

    # ============ Página 1: resumen ============
    y = encabezado("Impacto de la caída de TeleAmigo", f"Desde el {fecha_larga(corte)} de {corte.year} hasta el {fecha_larga(hasta)} · {nd} días hábiles")
    y = parrafo(f"El <b>{fecha_larga(corte)}</b> se cayeron las líneas de WhatsApp de <b>TeleAmigo</b> y se apagó su bot; quedaron 3 líneas para "
                f"pocas operaciones. Los asesores siguieron escribiendo por <b>NOX</b>, sus propias líneas de WhatsApp. Este informe mide cuánto "
                f"<b>contacto, localizados, ventas y recaudo</b> dejó de traer TeleAmigo, cuánto recuperó NOX y qué se perdió de verdad, "
                f"comparando los {nd} días hábiles desde la caída con los {na} anteriores.", M, y, W - 2 * M)
    y -= 6 * mm
    tarjetas = [("contacto", "Contacto", AZUL), ("localizados", "Localizados", VERDE),
                ("ventas", "Ventas", AMBAR), ("recaudo", "Recaudo", VIOLETA)]
    tw, th, gap = (W - 2 * M - 3 * 4 * mm) / 4, 60 * mm, 4 * mm
    for n, (k, titulo, col) in enumerate(tarjetas):
        i = tot[k]
        x = M + n * (tw + gap)
        c.setFillColor(white)
        c.roundRect(x, y - th, tw, th, 2.5 * mm, stroke=0, fill=1)
        c.saveState()
        borde = c.beginPath()
        borde.roundRect(x, y - th, tw, th, 2.5 * mm)
        c.clipPath(borde, stroke=0, fill=0)
        c.setFillColor(col)
        c.rect(x, y - 1.8 * mm, tw, 1.8 * mm, stroke=0, fill=1)
        c.restoreState()
        c.setStrokeColor(LINEA)
        c.setLineWidth(0.6)
        c.roundRect(x, y - th, tw, th, 2.5 * mm, stroke=1, fill=0)
        c.setFillColor(TINTA2)
        c.setFont("SegSB", 9.5)
        c.drawString(x + 4 * mm, y - 8 * mm, titulo)
        c.setFont("Seg", 7.4)
        c.setFillColor(TINTA3)
        c.drawString(x + 4 * mm, y - 12 * mm, "efecto neto en WhatsApp")
        c.setFillColor(TINTA)
        cifra = con_signo(i, i["neto"])
        tam = 21
        while tam > 12 and c.stringWidth(cifra, "SegB", tam) > tw - 8 * mm:
            tam -= 1
        c.setFont("SegB", tam)
        c.drawString(x + 4 * mm, y - 22 * mm, cifra)
        c.setStrokeColor(LINEA)
        c.line(x + 4 * mm, y - 26 * mm, x + tw - 4 * mm, y - 26 * mm)
        filas_t = [("TeleAmigo", con_signo(i, i["perdido"]), color_signo(i["perdido"])),
                   ("NOX", con_signo(i, i["nox"]), color_signo(i["nox"])),
                   ("Empresa / día", signo(cambio(i["emp_antes"], i["emp_despues"])), TINTA),
                   ("De la caída", pct(i["parte"]) if i["parte"] else "–", TINTA)]
        yy = y - 31 * mm
        for et, v, colv in filas_t:
            c.setFont("Seg", 7.2)
            c.setFillColor(TINTA3)
            c.drawString(x + 4 * mm, yy, et)
            c.setFont("SegSB", 7.8)
            c.setFillColor(colv)
            c.drawRightString(x + tw - 4 * mm, yy, v)
            yy -= 6 * mm
    y -= th + 3 * mm
    y = parrafo(f"Cifras acumuladas en los {nd} días hábiles desde la caída. TeleAmigo = lo que dejó de traer; NOX = lo que recuperó; "
                "efecto neto = la suma de los dos. "
                "Empresa / día = cambio del total de la empresa por día hábil, por todos los canales. De la caída = qué parte de la baja "
                "de la empresa se explica por WhatsApp.", M, y, W - 2 * M, est_peq)
    y -= 6 * mm
    y = titulo_seccion("Lo que dicen los datos", y)
    dig = res["operaciones"]["DIGITAL"]["ventas"]
    puntos = [
        f"<b>Lo que se cayó fue TeleAmigo, y NOX recuperó buena parte.</b> TeleAmigo dejó de traer {nf(-iv['perdido'])} ventas y "
        f"{money(-ir['perdido'])} de recaudo; al quedarse sin esas líneas, los asesores pasaron a NOX, que vendió {nf(iv['nox'])} más "
        f"y recaudó {money(ir['nox'])} más. Lo perdido de verdad son <b>{nf(-iv['neto'])} ventas y "
        f"{money(-ir['neto'])} de recaudo</b>. Las ventas que hizo NOX son de mayor valor, por eso el valor vendido casi no cambió "
        f"({con_signo(ival, ival['neto'])}).",
        f"<b>La baja de octubre no es por WhatsApp.</b> Las ventas de la empresa cayeron {signo(cambio(iv['emp_antes'], iv['emp_despues']))} "
        f"por día hábil; WhatsApp explica cerca de {pct(iv['parte'])} de esa baja, y {pct(ic['parte'])} de la del contacto.",
        f"<b>Localizar no se afectó:</b> NOX localizó casi todo lo que dejó de localizar TeleAmigo (neto {con_signo(il, il['neto'])} clientes).",
        f"<b>La más afectada es Digital:</b> perdió {nf(-dig['perdido'])} ventas de TeleAmigo y NOX recuperó {nf(dig['nox'])}; el neto "
        f"({con_signo(dig, dig['neto'])}) es cerca de {pct(dig['parte'])} de su caída de ventas. En las demás operaciones NOX absorbió el golpe (página 3).",
    ]
    for t in puntos:
        y = vineta(t, y)
    c.showPage()

    # ============ Página 2: qué pasó y qué se mide ============
    y = encabezado("Qué pasó el 25 de septiembre", "Los dos frentes de WhatsApp y qué se mide en este informe")
    y = titulo_seccion("Dos formas de usar WhatsApp", y)
    frentes = [
        ("TeleAmigo", C_TA, "WhatsApp Business: sale con una plantilla de Meta, el cliente responde y pasa a un asesor. Tenía un bot que "
                           "negociaba el acuerdo con el simulador. Es el frente que se cayó el 25/09: quedaron 3 líneas, para pocas operaciones."),
        ("NOX", C_NOX, "Líneas de WhatsApp a las que se conectan los asesores (hasta 3 por línea). Se usan sobre todo para mandar los medios "
                       "de pago durante la negociación. Siguió funcionando. No deja registro de la conversación: solo lo que el asesor registra."),
    ]
    for t, col, d in frentes:
        c.setFillColor(col)
        c.roundRect(M, y - 6 * mm, 24 * mm, 6 * mm, 1.5 * mm, stroke=0, fill=1)
        c.setFillColor(white)
        c.setFont("SegB", 9)
        c.drawCentredString(M + 12 * mm, y - 4.2 * mm, t)
        y = parrafo(d, M + 30 * mm, y + 0.3 * mm, W - 2 * M - 30 * mm) - 5 * mm
    y -= 2 * mm
    y = titulo_seccion("Qué pasó", y)
    hitos = [
        ("Hasta el 24/09", "TeleAmigo funcionaba completo: varias líneas, el bot y los asesores atendiendo. NOX se usaba en paralelo."),
        ("25/09", "Se cayeron las líneas de TeleAmigo con más movimiento y se apagó el bot."),
        ("Desde entonces", "Quedan 3 líneas de TeleAmigo, sobre todo para Mantenimiento. El resto de la gestión por WhatsApp pasó a NOX."),
    ]
    for f, t in hitos:
        c.setFont("SegB", 9)
        c.setFillColor(TINTA)
        c.drawString(M, y - 3.4 * mm, f)
        y = parrafo(t, M + 32 * mm, y, W - 2 * M - 32 * mm) - 3 * mm
    y -= 4 * mm
    y = titulo_seccion("Qué se mide", y)
    defs = [
        ("Contacto", "Clientes contactados por primera vez en el mes, cuando ese primer contacto fue por WhatsApp."),
        ("Localizados", "De esos, los clientes que estaban ilocalizados: no habían tenido contacto en los 6 meses anteriores."),
        ("Ventas", "Acuerdos de pago cuya gestión (la última conversación con el cliente antes del acuerdo) fue por WhatsApp."),
        ("Recaudo", "Pagos del mes de los clientes con una venta por WhatsApp, desde el día de la venta."),
        ("Frente", "Una gestión es de TeleAmigo si ese día el cliente tuvo conversación en TeleAmigo; si no, es de NOX."),
        ("Periodo", f"Promedio por día hábil (lunes a sábado sin festivos) de los {na} días hábiles antes de la caída "
                    f"({fecha_larga(antes[0])} a {fecha_larga(antes[-1])}) contra los {nd} días hábiles después "
                    f"({fecha_larga(despues[0])} a {fecha_larga(despues[-1])}), llevado al total de los {nd} días."),
    ]
    for t, d in defs:
        c.setFont("SegSB", 9)
        c.setFillColor(TINTA)
        c.drawString(M, y - 3.4 * mm, t)
        y = parrafo(d, M + 32 * mm, y, W - 2 * M - 32 * mm) - 3 * mm
    y -= 4 * mm
    y = titulo_seccion("Cómo se calcula el efecto", y)
    parrafo(f"Ejemplo con las ventas: antes de la caída TeleAmigo traía {nf(iv['ta_antes'], 1)} ventas por día hábil y después "
            f"{nf(iv['ta_despues'], 1)}; en {nd} días hábiles son {nf(-iv['perdido'])} ventas menos. NOX pasó de {nf(iv['nox_antes'], 1)} a "
            f"{nf(iv['nox_despues'], 1)} por día: {nf(iv['nox'])} ventas más. El efecto neto es la suma: <b>{con_signo(iv, iv['neto'])} ventas</b>. "
            f"En el mismo periodo la empresa vendió {nf(-iv['caida'])} acuerdos menos por todos los canales.", M, y, W - 2 * M)
    c.showPage()

    # ============ Página 3: por operación ============
    y = encabezado("Por operación", "Qué perdió cada operación con la caída de TeleAmigo y cuánto recuperó por NOX")
    cols = ["Operación", "TeleAmigo", "NOX", "Neto", "Caída de la operación", "Parte de la caída"]
    anchos = [38 * mm, 24 * mm, 22 * mm, 22 * mm, 36 * mm]
    anchos.append(W - 2 * M - sum(anchos))
    ops = res["operaciones"]
    orden = sorted(OPERACIONES, key=lambda g: ops[g]["ventas"]["neto"])
    y = titulo_seccion("Ventas", y)
    filas_t = []
    for g in orden:
        v = ops[g]["ventas"]
        filas_t.append([NOMBRE_OP[g], (con_signo(v, v["perdido"]), color_signo(v["perdido"])), (con_signo(v, v["nox"]), color_signo(v["nox"])),
                        (con_signo(v, v["neto"]), TINTA), con_signo(v, v["caida"]), pct(v["parte"]) if v["parte"] else "–"])
    y = tabla(M, y, cols, filas_t, anchos, resaltar=lambda j: orden[j] == "DIGITAL")
    y -= 6 * mm
    y = titulo_seccion("Contacto y localizados", y)
    cols2 = ["Operación", "Contacto: TeleAmigo", "NOX", "Neto", "Localizados: TeleAmigo", "NOX", "Neto"]
    anchos2 = [30 * mm, 30 * mm, 18 * mm, 18 * mm, 34 * mm, 18 * mm]
    anchos2.append(W - 2 * M - sum(anchos2))
    filas2 = []
    for g in orden:
        a, l = ops[g]["contacto"], ops[g]["localizados"]
        filas2.append([NOMBRE_OP[g], con_signo(a, a["perdido"]), con_signo(a, a["nox"]), (con_signo(a, a["neto"]), TINTA),
                       con_signo(l, l["perdido"]), con_signo(l, l["nox"]), (con_signo(l, l["neto"]), TINTA)])
    y = tabla(M, y, cols2, filas2, anchos2, resaltar=lambda j: orden[j] == "DIGITAL")
    y -= 3 * mm
    y = parrafo(f"Acumulado de los {nd} días hábiles desde la caída. Neto = TeleAmigo + NOX. Caída de la operación = cambio de sus ventas "
                "por todos los canales. El recaudo no se muestra por operación: depende de pocos pagos grandes y cambia mucho de una semana a otra.",
                M, y, W - 2 * M, est_peq)
    y -= 6 * mm
    y = titulo_seccion("Lectura", y)
    for g in orden:
        y = vineta(lectura_operacion(g, ops[g]), y, C_NOX)
    c.showPage()

    # ============ Página 4: semana a semana ============
    y = encabezado("Semana a semana", "Ventas y contacto por día hábil de TeleAmigo y de NOX")

    def lineas(x, y, w, h, series, etiquetas, marca, maxv, fmt):
        paso = maxv / 4
        c.setStrokeColor(LINEA)
        c.setLineWidth(0.5)
        for j in range(5):
            v = paso * j
            yy = y - h + h * v / maxv
            c.line(x, yy, x + w, yy)
            c.setFont("Seg", 7)
            c.setFillColor(TINTA3)
            c.drawRightString(x - 1.5 * mm, yy - 2, fmt(v))
        n = len(etiquetas)
        px = lambda j: x + w * (j / (n - 1) if n > 1 else 0.5)
        for j, e in enumerate(etiquetas):
            if j % 2 == 0 or n <= 10:
                c.setFont("Seg", 6.8)
                c.drawCentredString(px(j), y - h - 4 * mm, e)
        if marca is not None:
            c.setStrokeColor(ROJO)
            c.setLineWidth(1)
            c.line(px(marca), y - h, px(marca), y)
            c.setFont("SegSB", 7)
            c.setFillColor(ROJO)
            c.drawString(px(marca) + 1.2 * mm, y - 3 * mm, "caída 25/09")
        for nombre, col, vals in series:
            c.setStrokeColor(col)
            c.setLineWidth(1.8)
            pth = c.beginPath()
            for j, v in enumerate(vals):
                (pth.moveTo if j == 0 else pth.lineTo)(px(j), y - h + h * v / maxv)
            c.drawPath(pth, stroke=1, fill=0)
            c.setFillColor(col)
            for j, v in enumerate(vals):
                c.circle(px(j), y - h + h * v / maxv, 0.9 * mm, stroke=0, fill=1)
        lx = x
        for nombre, col, _ in series:
            c.setFillColor(col)
            c.rect(lx, y - h - 10 * mm, 3 * mm, 3 * mm, stroke=0, fill=1)
            c.setFillColor(TINTA2)
            c.setFont("Seg", 8)
            c.drawString(lx + 4.5 * mm, y - h - 9.6 * mm, nombre)
            lx += c.stringWidth(nombre, "Seg", 8) + 12 * mm

    def tope(vals):
        """Máximo del eje en 4 pasos redondos (1, 2, 2,5 o 5 por potencia de 10)."""
        import math
        m = max(vals + [1]) * 1.05
        base = 10 ** math.floor(math.log10(m / 4))
        paso = next(k * base for k in (1, 2, 2.5, 3, 4, 5, 10) if k * base * 4 >= m)
        return paso * 4

    etiquetas = [f"{s['s'][8:10]}/{s['s'][5:7]}" for s in sem]
    marca = next((j for j, s in enumerate(sem) if s["s"] > corte.isoformat()), len(sem)) - 1
    gw, gh = W - 2 * M - 12 * mm, 50 * mm
    y = titulo_seccion("Ventas por día hábil", y)
    sv = [("TeleAmigo", C_TA, [s.get("Tap", 0) for s in sem]), ("NOX", C_NOX, [s.get("Nap", 0) for s in sem])]
    lineas(M + 10 * mm, y - 2 * mm, gw, gh, sv, etiquetas, marca, tope([v for _, _, vs in sv for v in vs]), lambda v: nf(v, 1))
    y -= gh + 18 * mm
    y = titulo_seccion("Contacto por día hábil", y)
    sc = [("TeleAmigo", C_TA, [s.get("Tcm", 0) for s in sem]), ("NOX", C_NOX, [s.get("Ncm", 0) for s in sem])]
    lineas(M + 10 * mm, y - 2 * mm, gw, gh, sc, etiquetas, marca, tope([v for _, _, vs in sc for v in vs]), lambda v: nf(v))
    y -= gh + 16 * mm
    y = parrafo("Cada punto es una semana (lunes a sábado). Contacto cuenta a cada cliente la primera vez que se le contacta en el mes, por eso "
                "sube al empezar cada mes. La última semana está incompleta.", M, y, W - 2 * M, est_peq)
    y -= 5 * mm
    y = titulo_seccion("Mes a mes (por día hábil)", y)
    cols = ["Mes", "Ventas TeleAmigo", "Ventas NOX", "Ventas empresa", "Peso", "Recaudo TeleAmigo", "Recaudo NOX", "Peso"]
    anchos = [21 * mm, 27 * mm, 20 * mm, 25 * mm, 14 * mm, 30 * mm, 23 * mm]
    anchos.append(W - 2 * M - sum(anchos))
    g = lambda r, k: r.get(k, 0)
    filas_t = [[MESES[int(r["m"][5:])].capitalize() + (" *" if r["m"] == hasta.strftime("%Y-%m") else ""),
                nf(g(r, "Tap"), 1), nf(g(r, "Nap"), 1), nf(g(r, "Eta"), 1),
                pct((g(r, "Tap") + g(r, "Nap")) / g(r, "Eta") if g(r, "Eta") else None),
                money(g(r, "Tvpw")), money(g(r, "Nvpw")),
                pct((g(r, "Tvpw") + g(r, "Nvpw")) / g(r, "Evp") if g(r, "Evp") else None)] for r in mes]
    y = tabla(M, y, cols, filas_t, anchos, resaltar=lambda j: mes[j]["m"] >= corte.strftime("%Y-%m"))
    y -= 3 * mm
    parrafo("Peso = TeleAmigo + NOX sobre el total de la empresa. * Mes en curso, sin su cierre: el recaudo se concentra en los últimos "
            "días de cada mes. Septiembre (resaltado) mezcla 24 días con TeleAmigo completo y 6 después de la caída.", M, y, W - 2 * M, est_peq)
    c.showPage()

    # ============ Página 5: conclusiones ============
    y = encabezado("Conclusiones y próximos pasos")
    y = titulo_seccion("Conclusiones", y)
    concl = [
        f"La caída de TeleAmigo costó, en neto, <b>{nf(-ic['neto'])} contactos, {nf(-iv['neto'])} ventas y "
        f"{money(-ir['neto'])} de recaudo</b> en {nd} días hábiles. Sin NOX habría sido {nf(-iv['perdido'])} ventas y {money(-ir['perdido'])}.",
        "<b>NOX funcionó como respaldo:</b> los asesores siguieron la conversación por sus propias líneas y recuperaron casi todo el "
        "recaudo y los localizados. Lo que NOX no reemplaza son los clientes que escriben por su cuenta a la línea de la empresa y el bot.",
        f"El golpe se concentra en <b>Digital</b> ({con_signo(dig, dig['neto'])} ventas netas). En Satélites y RBK, NOX compensó y su "
        "caída viene de otras causas. Mantenimiento, que conservó TeleAmigo, mantuvo sus ventas.",
        f"La baja de octubre de la empresa (ventas {signo(cambio(iv['emp_antes'], iv['emp_despues']))} y contacto "
        f"{signo(cambio(ic['emp_antes'], ic['emp_despues']))} por día) es mucho mayor que lo que explica WhatsApp: hay que buscar las otras causas.",
        f"Para decidir si se reintegra TeleAmigo: cada día hábil sin sus líneas deja de entrar, en neto, cerca de {money(-ir['neto'] / nd)} "
        f"de recaudo y {nf(-iv['neto'] / nd, 1)} ventas. Eso se compara con el costo de las líneas, el bot y la plataforma.",
    ]
    for t in concl:
        y = vineta(t, y)
    y -= 3 * mm
    y = titulo_seccion("Próximos pasos", y)
    pasos = [
        "Priorizar a <b>Digital</b> si se recuperan líneas de TeleAmigo: es la operación que más vendía por ese frente.",
        "Conseguir el costo mensual de TeleAmigo (líneas, bot, plataforma) y de NOX para cerrar el cálculo de rentabilidad de cada frente.",
        "Pedir a los asesores que tipifiquen todo lo que hacen por NOX: es la única forma de medirlo.",
        "Seguir los dos frentes día a día en Omnic › WhatsApp › Tablero (NOX · TeleAmigo · Global).",
    ]
    for t in pasos:
        y = vineta(t, y, AZUL)
    y -= 4 * mm
    y = titulo_seccion("Límites de la medición", y)
    parrafo("Son estimaciones: comparan días antes y después, y en ese tiempo también cambiaron otras cosas. Lo que los asesores hacen por NOX solo "
            "se ve si lo registran; si no lo registran, NOX recuperó más de lo que muestran las cifras. El recaudo del mes en curso todavía no "
            "tiene su cierre de mes.", M, y, W - 2 * M, est_peq)
    c.showPage()
    c.save()


def poner_logo(ruta_pdf, ruta_svg):
    """Logo oficial (SVG, en blanco sobre el encabezado oscuro) como vector en cada página."""
    import fitz
    svg = open(ruta_svg, encoding="utf-8").read().replace("#000000", "#FFFFFF").replace("#000", "#FFF")
    logo = fitz.open("svg", svg.encode("utf-8"))
    logo_pdf = fitz.open("pdf", logo.convert_to_pdf())
    doc = fitz.open(ruta_pdf)
    for pag in doc:
        w = pag.rect.width
        alto = 9
        ancho = alto * logo_pdf[0].rect.width / logo_pdf[0].rect.height
        pag.show_pdf_page(fitz.Rect(w - 51 - ancho, 22, w - 51, 22 + alto * 1.0), logo_pdf, 0)
    tmp = ruta_pdf + ".tmp"
    doc.save(tmp)
    doc.close()
    os.replace(tmp, ruta_pdf)


def leer_filas(client, hoy: date) -> list:
    """Filas del diario del tablero (día × operador × frente) con las reglas actuales."""
    intra = wt._intradias(client, wt.DESDE, hoy)
    t = wt.agregar_diario([dict(r) for r in client.query(wt.sql_diario(intra, wt.DESDE, hoy)).result()])
    return [dict(zip(t["c"], r)) for r in t["r"]]


def main():
    from conexion_bigquery import get_bigquery_client
    salida = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.expanduser("~"), "Downloads", "Impacto_caida_WhatsApp.pdf")
    ahora = datetime.now()
    hoy = ahora.date()
    hasta = hoy - timedelta(days=1)
    filas = leer_filas(get_bigquery_client(), hoy)
    habiles = wt.dias_habiles(wt.DESDE, hasta)
    res = calcular(filas, habiles, wt.CORTE, hasta)
    sem = semanal(filas, habiles, date(2026, 7, 6), hasta)
    meses = [f"{hasta.year}-{m:02d}" for m in range(6, hasta.month + 1)]
    mes = mensual(filas, habiles, meses)
    construir_pdf(res, sem, mes, salida, wt.CORTE, hasta, ahora)
    poner_logo(salida, os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "omnic", "logos", "omnic-color.svg"))
    for i in res["total"].values():
        print(f"{i['nombre']}: TeleAmigo {i['perdido']:,.0f} · NOX {i['nox']:,.0f} · neto {i['neto']:,.0f} · empresa {i['caida']:,.0f}")
    print("PDF:", salida)


if __name__ == "__main__":
    main()
