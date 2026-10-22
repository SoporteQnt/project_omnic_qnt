"""
informe_caida_whatsapp.py — Informe PDF: impacto de la caída de WhatsApp del 25/09/2026.

El 25/09/2026 se cayeron las líneas de TeleAmigo y se apagó el bot; WhatsApp siguió
en 3 líneas para pocas operaciones y por NOX (los asesores mandan medios de pago; se
tipifica como WHATSAPP OUTBOUND). El informe estima cuánto contacto, nuevos localizados,
ventas (acuerdos) y recaudo se dejó de lograr por eso.

Datos: whatsapp_tablero.sql_diario (gestiones de qnt_GestionOportunidad, intradía,
Acuerdo_Pago__c, Registro_Pago__c), por día hábil. Antes = los 31 días antes del corte;
después = del corte a ayer. Dos estimaciones por indicador:
  - Máximo: todo lo que WhatsApp traía antes y ya no trae (lo con apoyo de WhatsApp,
    antes menos después, por día hábil, por los días hábiles desde la caída).
  - Central: lo que WhatsApp debió traer si mantenía su peso con la baja general de la
    empresa (peso antes − peso después) × total después.
Contacto usa los clientes contactados SOLO por WhatsApp ese día (sin otro contacto).

Uso: python informe_caida_whatsapp.py [salida.pdf]   (por defecto Downloads)
Las funciones de cálculo no usan red ni BigQuery: reciben las filas.
"""

import os
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta

import whatsapp_tablero as wt

DIAS_ANTES = 31
# clave, nombre, total de la empresa, parte con WhatsApp, es dinero
INDICADORES = [
    ("contacto", "Contacto", "ck", "kwo", False),
    ("localizados", "Nuevos localizados", "nl", "nlw", False),
    ("ventas", "Ventas (acuerdos)", "ta", "ap", False),
    ("valor", "Valor de las ventas", "va", "vap", True),
    ("recaudo", "Recaudo", "vp", "vpw", True),
]


# ---------------------------------------------------------------- cálculo (puro)

def ventanas(habiles, corte: date, hasta: date):
    a0 = (corte - timedelta(days=DIAS_ANTES)).isoformat()
    antes = [f for f in habiles if a0 <= f < corte.isoformat()]
    despues = [f for f in habiles if corte.isoformat() <= f <= hasta.isoformat()]
    return antes, despues


def _suma(filas, dias, campos):
    dias = set(dias)
    t = dict.fromkeys(campos, 0.0)
    for r in filas:
        if r["f"] in dias:
            for k in campos:
                t[k] += r[k]
    return t


def calcular(filas, habiles, corte: date, hasta: date) -> dict:
    campos = wt.CAMPOS_DIARIO
    antes, despues = ventanas(habiles, corte, hasta)
    na, nd = len(antes), len(despues)
    A, D = _suma(filas, antes, campos), _suma(filas, despues, campos)
    ind = []
    for clave, nombre, tot, wa, dinero in INDICADORES:
        ta, td, wa_a, wa_d = A[tot] / na, D[tot] / nd, A[wa] / na, D[wa] / nd
        pa, pd = (wa_a / ta if ta else 0), (wa_d / td if td else 0)
        maximo = max(0.0, wa_a - wa_d) * nd
        central = max(0.0, (pa - pd) * td) * nd
        ind.append({
            "clave": clave, "nombre": nombre, "dinero": dinero,
            "total_antes": ta, "total_despues": td, "wa_antes": wa_a, "wa_despues": wa_d,
            "peso_antes": pa, "peso_despues": pd, "caida_total": (ta - td) * nd,
            "maximo": maximo, "central": central,
        })
    return {"antes": antes, "despues": despues, "na": na, "nd": nd, "A": A, "D": D,
            "indicadores": ind}


def semanal(filas, habiles, desde: date, hasta: date):
    """Por semana (lunes): peso de WhatsApp en contacto, ventas y recaudo, y contacto por día hábil."""
    hab = [f for f in habiles if desde.isoformat() <= f <= hasta.isoformat()]
    lunes = lambda f: (date.fromisoformat(f) - timedelta(days=date.fromisoformat(f).weekday())).isoformat()
    sem = defaultdict(lambda: defaultdict(float))
    dias = defaultdict(int)
    hs = set(hab)
    for f in hab:
        dias[lunes(f)] += 1
    for r in filas:
        if r["f"] in hs:
            s = sem[lunes(r["f"])]
            for k in ("ck", "kw", "kwo", "ta", "ap", "vp", "vpw", "nl", "nlw"):
                s[k] += r[k]
    out = []
    for s in sorted(sem):
        v, n = sem[s], dias[s]
        out.append({"s": s, "n": n, "p_ck": v["kw"] / v["ck"] if v["ck"] else 0, "p_ta": v["ap"] / v["ta"] if v["ta"] else 0,
                    "p_vp": v["vpw"] / v["vp"] if v["vp"] else 0, "kw": v["kw"] / n, "ck": v["ck"] / n, "ap": v["ap"] / n})
    return out


def mensual(filas, habiles, meses):
    hs = set(habiles)
    m = defaultdict(lambda: defaultdict(float))
    dias = defaultdict(set)
    for r in filas:
        if r["f"] in hs and r["f"][:7] in meses:
            for k in wt.CAMPOS_DIARIO:
                m[r["f"][:7]][k] += r[k]
            dias[r["f"][:7]].add(r["f"])
    return [{"m": k, "n": len(dias[k]), **{c: m[k][c] / len(dias[k]) for c in wt.CAMPOS_DIARIO}} for k in meses if dias[k]]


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
    if abs(v) >= 1e6:
        return f"${nf(v / 1e6, 0 if abs(v) >= 1e8 else 1)} M"
    return f"${nf(v)}"


def pct(v, d=0):
    return "–" if v is None else f"{nf(v * 100, d)} %"


def signo(v, d=0):
    return "–" if v is None else f"{'+' if v > 0 else ''}{nf(v * 100, d)} %"


def valor(i, v):
    return money(v) if i["dinero"] else nf(v)


MESES = ["", "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


def fecha_larga(f):
    d = date.fromisoformat(f) if isinstance(f, str) else f
    return f"{d.day} de {MESES[d.month]}"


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
    GRIS = HexColor("#98A3AF")

    W, H = letter
    M = 18 * mm
    c = canvas.Canvas(salida, pagesize=letter)
    c.setTitle("Impacto de la caída de WhatsApp")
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
        c.drawString(M, 10 * mm, f"Impacto de la caída de WhatsApp · datos al {fecha_larga(hasta)} de {hasta.year} · generado {generado:%d/%m/%Y %H:%M}")
        c.drawRightString(W - M, 10 * mm, f"{pagina[0]}")
        return H - 30 * mm

    def titulo_seccion(texto, y):
        c.setFont("SegB", 12)
        c.setFillColor(TINTA)
        c.drawString(M, y, texto)
        return y - 6 * mm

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

    def color_cambio(v, bueno_sube=True):
        if v is None or abs(v) < 0.005:
            return TINTA3
        return VERDE if (v > 0) == bueno_sube else ROJO

    ind = {i["clave"]: i for i in res["indicadores"]}
    na, nd = res["na"], res["nd"]
    antes, despues = res["antes"], res["despues"]

    # ============ Página 1: resumen ============
    y = encabezado("Impacto de la caída de WhatsApp", f"Desde el {fecha_larga(corte)} de {corte.year} hasta el {fecha_larga(hasta)} · {nd} días hábiles")
    y = parrafo(f"El <b>{fecha_larga(corte)}</b> se cayeron las líneas de WhatsApp de TeleAmigo y se apagó el bot. WhatsApp siguió solo en "
                f"3 líneas, para pocas operaciones, y por NOX, que los asesores usan sobre todo para mandar los medios de pago. "
                f"Este informe estima cuánto <b>contacto, nuevos localizados, ventas y recaudo</b> se dejó de lograr por eso, "
                f"comparando los {nd} días hábiles desde la caída con los {na} días hábiles anteriores.", M, y, W - 2 * M)
    y -= 6 * mm
    tarjetas = [("contacto", "Contacto", "contactos solo por WhatsApp", AZUL),
                ("localizados", "Nuevos localizados", "localizados por primera vez", VERDE),
                ("ventas", "Ventas", "acuerdos de pago", AMBAR),
                ("recaudo", "Recaudo", "pagos con apoyo de WhatsApp", HexColor("#7A5AF8"))]
    tw, th, gap = (W - 2 * M - 3 * 4 * mm) / 4, 62 * mm, 4 * mm
    for n, (k, titulo, desc, col) in enumerate(tarjetas):
        i = ind[k]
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
        c.drawString(x + 4 * mm, y - 12 * mm, "pérdida estimada (central)")
        c.setFillColor(TINTA)
        central = i["central"]
        cifra = ("−" + valor(i, central)) if central >= 0.5 else "0"
        tam = 21
        while tam > 12 and c.stringWidth(cifra, "SegB", tam) > tw - 8 * mm:
            tam -= 1
        c.setFont("SegB", tam)
        c.drawString(x + 4 * mm, y - 22 * mm, cifra)
        c.setFont("Seg", 7.6)
        c.setFillColor(TINTA2)
        c.drawString(x + 4 * mm, y - 27 * mm, desc if central >= 0.5 else "sin pérdida estimada")
        c.setStrokeColor(LINEA)
        c.line(x + 4 * mm, y - 31 * mm, x + tw - 4 * mm, y - 31 * mm)
        filas_t = [("Máximo", "−" + valor(i, i["maximo"]) if i["maximo"] >= 0.5 else "0"),
                   ("Peso WA", f"{pct(i['peso_antes'], 1)} → {pct(i['peso_despues'], 1)}"),
                   ("Empresa / día", signo(i["total_despues"] / i["total_antes"] - 1 if i["total_antes"] else None)),
                   ("De la caída", pct(min(1, i["central"] / i["caida_total"]) if i["caida_total"] > 0 else None))]
        yy = y - 36 * mm
        for et, v in filas_t:
            c.setFont("Seg", 7.2)
            c.setFillColor(TINTA3)
            c.drawString(x + 4 * mm, yy, et)
            c.setFont("SegSB", 7.8)
            c.setFillColor(TINTA)
            c.drawRightString(x + tw - 4 * mm, yy, v)
            yy -= 6 * mm
    y -= th + 3 * mm
    y = parrafo("Pérdida estimada (central) = acumulado de los días hábiles desde la caída. Máximo = el peor caso (página 3). "
                "Peso WA = parte del total de la empresa con WhatsApp, antes → después. Empresa / día = cambio del total de la empresa por día hábil. "
                "De la caída = qué parte de la baja de la empresa se explica por WhatsApp.", M, y, W - 2 * M, est_peq)
    y -= 6 * mm

    y = titulo_seccion("Lo que dicen los datos", y)
    ic, ia, ir, il, iv = ind["contacto"], ind["ventas"], ind["recaudo"], ind["localizados"], ind["valor"]
    puntos = [
        f"<b>La caída de la empresa no es por WhatsApp.</b> El contacto total cambió {signo(ic['total_despues'] / ic['total_antes'] - 1)} por día hábil "
        f"y las ventas {signo(ia['total_despues'] / ia['total_antes'] - 1)}; WhatsApp explica cerca de "
        f"{pct(ic['central'] / ic['caida_total'] if ic['caida_total'] > 0 else None)} de la baja del contacto y "
        f"{pct(ia['central'] / ia['caida_total'] if ia['caida_total'] > 0 else None)} de la de ventas.",
        f"<b>Lo que sí se perdió:</b> unos <b>{nf(ic['central'])}</b> contactos que solo se lograban por WhatsApp, "
        f"<b>{nf(ia['central'])}</b> acuerdos ({money(iv['central'])}) y <b>{money(ir['central'])}</b> de recaudo en {nd} días hábiles "
        f"(estimación central). En el peor caso: {nf(ic['maximo'])} contactos, {nf(ia['maximo'])} acuerdos y {money(ir['maximo'])}.",
        f"<b>Nuevos localizados casi no cambian por WhatsApp:</b> los localizados con contacto por WhatsApp pasaron de "
        f"{nf(il['wa_antes'], 1)} a {nf(il['wa_despues'], 1)} por día; su peso incluso subió ({pct(il['peso_antes'], 0)} → {pct(il['peso_despues'], 0)}).",
f"<b>NOX sostiene parte del canal.</b> Los contactos por WhatsApp (incluye NOX) bajaron de {nf(res['A']['kw'] / na)} a "
        f"{nf(res['D']['kw'] / nd)} por día hábil ({signo(res['D']['kw'] / nd / (res['A']['kw'] / na) - 1)}): no desaparecieron. Lo que más cayó son "
        f"los clientes que escriben por su cuenta ({signo(res['D']['wi'] / nd / (res['A']['wi'] / na) - 1)}), que necesitan una línea viva.",
        "<b>WhatsApp sigue siendo un canal de cierre:</b> antes de la caída, uno de cada cinco acuerdos y cerca del 40 % del recaudo "
        "tenían un contacto por WhatsApp en los 7 días previos (envío de medios de pago, seguimiento). Hoy eso lo sostiene NOX.",
    ]
    for t in puntos:
        c.setFillColor(VERDE)
        c.circle(M + 1.3 * mm, y - 2 * mm, 0.9 * mm, stroke=0, fill=1)
        y = parrafo(t, M + 5 * mm, y + 0.5 * mm, W - 2 * M - 5 * mm) - 2.6 * mm
    c.showPage()

    # ============ Página 2: qué pasó y qué datos se usaron ============
    y = encabezado("Qué pasó el 25 de septiembre", "Qué cambió en el canal y qué se mide en este informe")
    y = titulo_seccion("Qué pasó", y)
    hitos = [
        ("Hasta el 24/09", "WhatsApp funcionaba completo: 9 líneas de atención, un bot que recibía al cliente y lo asignaba a un asesor, y los asesores atendiendo."),
        ("25/09", "Se cayeron las líneas con más movimiento y se apagó el bot. Los clientes que escribían a esas líneas dejaron de ser atendidos."),
        ("Desde entonces", "Siguen 3 líneas, solo para algunas operaciones. Los asesores siguen escribiendo a los clientes por NOX, sobre todo para mandar los medios de pago durante la negociación."),
    ]
    for f, t in hitos:
        c.setFont("SegB", 9)
        c.setFillColor(TINTA)
        c.drawString(M, y - 3.4 * mm, f)
        y = parrafo(t, M + 32 * mm, y, W - 2 * M - 32 * mm) - 3 * mm
    y -= 5 * mm
    y = titulo_seccion("Qué se mide", y)
    defs = [
        ("Contacto", "Clientes con los que se habló de forma efectiva. Para la pérdida se cuentan los clientes que ese día solo se contactaron por WhatsApp: sin WhatsApp, ese contacto no se habría dado."),
        ("Nuevos localizados", "Clientes contactados por primera vez. Se cuentan con WhatsApp los que ese mismo día tuvieron contacto por WhatsApp."),
        ("Ventas", "Acuerdos de pago. Tienen apoyo de WhatsApp cuando el cliente habló con QNT por WhatsApp en la semana anterior al acuerdo."),
        ("Recaudo", "Pagos de los clientes. Tienen apoyo de WhatsApp cuando el cliente habló por WhatsApp en la semana anterior al pago (por ejemplo, para recibir el medio de pago)."),
        ("Periodo", f"Se compara el promedio por día hábil (lunes a sábado sin festivos) de los {na} días hábiles antes de la caída "
                    f"({fecha_larga(antes[0])} a {fecha_larga(antes[-1])}) con los {nd} días hábiles después ({fecha_larga(despues[0])} a {fecha_larga(despues[-1])}). "
                    "Los dos periodos incluyen un cierre de mes."),
        ("WhatsApp incluye NOX", "Lo que los asesores hacen por NOX cuenta como WhatsApp: la pérdida que se estima es la que no se alcanzó a cubrir."),
    ]
    for t, d in defs:
        c.setFont("SegSB", 9)
        c.setFillColor(TINTA)
        c.drawString(M, y - 3.4 * mm, t)
        y = parrafo(d, M + 40 * mm, y, W - 2 * M - 40 * mm) - 3 * mm
    c.showPage()

    # ============ Página 3: cómo se estimó ============
    y = encabezado("Cómo se estimó la pérdida", "Dos formas de contar: el peor caso y la estimación central")
    metodos = [
        ("Máximo", ROJO, "Todo lo que WhatsApp traía antes y ya no trae. Si antes había 12 acuerdos con apoyo de WhatsApp por día y ahora hay 8, "
                        "se perdieron 4 por día. Supone que ninguno de esos clientes habría llegado por otro canal: es el techo."),
        ("Central", AZUL, "Lo que WhatsApp habría traído si mantenía su peso. Como toda la empresa bajó en octubre (menos contacto, menos ventas), "
                         "no todo lo que bajó WhatsApp es por la caída. Se calcula con el peso de WhatsApp antes menos el peso después, por el "
                         "total de después. Es la cifra que va en las tarjetas."),
    ]
    for t, col, d in metodos:
        c.setFillColor(col)
        c.roundRect(M, y - 6 * mm, 24 * mm, 6 * mm, 1.5 * mm, stroke=0, fill=1)
        c.setFillColor(white)
        c.setFont("SegB", 9)
        c.drawCentredString(M + 12 * mm, y - 4.2 * mm, t)
        y = parrafo(d, M + 30 * mm, y + 0.3 * mm, W - 2 * M - 30 * mm) - 5 * mm
    y -= 2 * mm
    y = titulo_seccion("Resultado por indicador", y)
    cols = ["Indicador", "Día antes", "Día después", "Peso antes", "Peso después", "Máximo", "Central"]
    anchos = [40 * mm, 21 * mm, 22 * mm, 22 * mm, 24 * mm, 25 * mm]
    anchos.append(W - 2 * M - sum(anchos))
    filas_t = []
    for i in res["indicadores"]:
        filas_t.append([i["nombre"], valor(i, i["total_antes"]), valor(i, i["total_despues"]), pct(i["peso_antes"], 1), pct(i["peso_despues"], 1),
                        valor(i, i["maximo"]), (valor(i, i["central"]), AZUL)])
    y = tabla(M, y, cols, filas_t, anchos)
    y -= 3 * mm
    y = parrafo(f"Máximo y central son el acumulado de los {nd} días hábiles desde la caída. Día antes / después = total de la empresa por día hábil. "
                f"Peso WA = parte del total con WhatsApp (contacto: contactados solo por WhatsApp; acuerdos y recaudo: con contacto por WhatsApp en "
                f"los 7 días antes).", M, y, W - 2 * M, est_peq)
    y -= 8 * mm
    y = titulo_seccion("Cómo leer la cifra central", y)
    ej = ind["ventas"]
    parrafo(f"Ejemplo con las ventas: antes de la caída la empresa hacía {nf(ej['total_antes'])} acuerdos por día hábil y el "
            f"{pct(ej['peso_antes'], 1)} tenía apoyo de WhatsApp. Después hace {nf(ej['total_despues'])} y el peso de WhatsApp bajó a "
            f"{pct(ej['peso_despues'], 1)}. Si WhatsApp hubiera mantenido su peso, habría {nf(ej['peso_antes'] * ej['total_despues'], 1)} acuerdos con "
            f"apoyo por día y hay {nf(ej['wa_despues'], 1)}: la diferencia, por {nd} días hábiles, da {nf(ej['central'])} acuerdos. El resto de la "
            f"baja de ventas ({nf(ej['caida_total'] - ej['central'])} acuerdos) pasó también en los clientes sin WhatsApp: no es por la caída del canal.",
            M, y, W - 2 * M)
    c.showPage()

    # ============ Página 4: semana a semana ============
    y = encabezado("Semana a semana", "Peso de WhatsApp en contacto, ventas y recaudo")

    def lineas(x, y, w, h, series, etiquetas, marca, maxv):
        c.setStrokeColor(LINEA)
        c.setLineWidth(0.5)
        paso = 0.1 if maxv <= 0.6 else 0.2
        v = 0.0
        while v <= maxv + 1e-9:
            yy = y - h + h * v / maxv
            c.line(x, yy, x + w, yy)
            c.setFont("Seg", 7)
            c.setFillColor(TINTA3)
            c.drawRightString(x - 1.5 * mm, yy - 2, f"{nf(v * 100)} %")
            v += paso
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

    etiquetas = [f"{s['s'][8:10]}/{s['s'][5:7]}" for s in sem]
    marca = next((j for j, s in enumerate(sem) if s["s"] > corte.isoformat()), len(sem)) - 1
    series = [("Recaudo con apoyo de WhatsApp", HexColor("#7A5AF8"), [s["p_vp"] for s in sem]),
              ("Acuerdos con apoyo de WhatsApp", AMBAR, [s["p_ta"] for s in sem]),
              ("Contacto por WhatsApp", AZUL, [s["p_ck"] for s in sem])]
    maxv = max(0.6, max(max(v) for _, _, v in series) * 1.1)
    maxv = round(maxv + 0.049, 1)
    lineas(M + 10 * mm, y - 2 * mm, W - 2 * M - 12 * mm, 70 * mm, series, etiquetas, marca, maxv)
    y -= 92 * mm
    y = parrafo("Cada punto es una semana (lunes a sábado). El peso es la parte del total de la empresa que tuvo un contacto por WhatsApp: "
                "en contacto, el mismo día; en acuerdos y recaudo, en los 7 días antes. La última semana está incompleta.", M, y, W - 2 * M, est_peq)
    y -= 6 * mm
    y = titulo_seccion("Mes a mes (promedio por día hábil)", y)
    cols = ["Mes", "Contacto", "Con WA", "Peso", "Acuerdos", "Con WA", "Peso", "Recaudo", "Con WA", "Peso"]
    anchos = [22 * mm, 19 * mm, 17 * mm, 15 * mm, 18 * mm, 16 * mm, 14 * mm, 20 * mm, 20 * mm]
    anchos.append(W - 2 * M - sum(anchos))
    filas_t = [[MESES[int(r["m"][5:])].capitalize() + (" *" if r["m"] == hasta.strftime("%Y-%m") else ""), nf(r["ck"]), nf(r["kw"]), pct(r["kw"] / r["ck"] if r["ck"] else None, 1),
                nf(r["ta"]), nf(r["ap"], 1), pct(r["ap"] / r["ta"] if r["ta"] else None, 0), money(r["vp"]), money(r["vpw"]), pct(r["vpw"] / r["vp"] if r["vp"] else None, 0)]
               for r in mes]
    y = tabla(M, y, cols, filas_t, anchos, resaltar=lambda j: mes[j]["m"] >= corte.strftime("%Y-%m"))
    y -= 3 * mm
    parrafo("Contacto = clientes contactados por cualquier canal; Con WA = con contacto por WhatsApp (acuerdos y recaudo: en los 7 días antes). "
            "* Mes en curso, sin su cierre de mes: el recaudo por día sube mucho los últimos días de cada mes. Septiembre (resaltado) mezcla 24 días "
            "con el canal completo y 6 después de la caída.", M, y, W - 2 * M, est_peq)
    c.showPage()

    # ============ Página 5: conclusiones ============
    y = encabezado("Conclusiones y próximos pasos")
    y = titulo_seccion("Conclusiones", y)
    concl = [
        f"La caída de WhatsApp costó, en la estimación central, <b>{nf(ic['central'])} contactos, {nf(ia['central'])} acuerdos "
        f"({money(iv['central'])}) y {money(ir['central'])} de recaudo</b> en {nd} días hábiles. Es una parte pequeña de la baja de octubre: "
        f"el contacto de toda la empresa bajó {signo(ic['total_despues'] / ic['total_antes'] - 1)} por razones que no son WhatsApp.",
        "El impacto está en el <b>cierre</b> (acuerdos y recaudo), no en la <b>localización</b>: WhatsApp casi no trae clientes nuevos, "
        "sirve para mantener la conversación y mandar los medios de pago.",
"NOX y las 3 líneas que quedan sostienen parte del trabajo: el contacto por WhatsApp bajó "
        f"{nf(100 * (1 - res['D']['kw'] / nd / (res['A']['kw'] / na)))} % pero no desapareció. Lo que no se recupera son los clientes que escriben "
        f"por su cuenta (gestiones de entrada −{nf(100 * (1 - res['D']['wi'] / nd / (res['A']['wi'] / na)))} %) y el bot.",
        "La rentabilidad de reintegrar WhatsApp depende del costo de las líneas y del bot frente a estas cifras. Con la estimación central, "
        f"cada día hábil sin WhatsApp deja de entrar cerca de {money(ir['central'] / nd)} de recaudo con apoyo del canal.",
    ]
    for t in concl:
        c.setFillColor(VERDE)
        c.circle(M + 1.3 * mm, y - 2 * mm, 0.9 * mm, stroke=0, fill=1)
        y = parrafo(t, M + 5 * mm, y + 0.5 * mm, W - 2 * M - 5 * mm) - 3 * mm
    y -= 3 * mm
    y = titulo_seccion("Próximos pasos", y)
    pasos = [
        "Seguir el canal día a día en Omnic › WhatsApp › Tablero, pestaña <b>Diario</b>.",
        "Conseguir el costo mensual de las líneas, el bot y la integración con TeleAmigo para cerrar el cálculo de rentabilidad.",
        "Si se reintegra: priorizar las operaciones que más usan WhatsApp para cerrar y volver a prender el bot de bienvenida.",
        "Pedir a TeleAmigo el reporte de mensajes de las líneas activas, para medir de nuevo conversaciones y tiempos de respuesta.",
    ]
    for t in pasos:
        c.setFillColor(AZUL)
        c.circle(M + 1.3 * mm, y - 2 * mm, 0.9 * mm, stroke=0, fill=1)
        y = parrafo(t, M + 5 * mm, y + 0.5 * mm, W - 2 * M - 5 * mm) - 2.6 * mm
    y -= 4 * mm
    y = titulo_seccion("Límites de la estimación", y)
    parrafo("Las cifras son estimaciones. \"Con apoyo de WhatsApp\" quiere decir que hubo un contacto por WhatsApp en los 7 días antes, no que WhatsApp "
            "cerró la venta. Octubre todavía no tiene su cierre de mes, cuando se concentra buena parte del recaudo.", M, y, W - 2 * M, est_peq)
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


def main():
    from conexion_bigquery import get_bigquery_client
    salida = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.expanduser("~"), "Downloads", "Impacto_caida_WhatsApp.pdf")
    ahora = datetime.now()
    hoy = ahora.date()
    hasta = hoy - timedelta(days=1)
    client = get_bigquery_client()
    intra = wt._intradias(client, wt.DESDE, hoy)
    filas = [dict(r) for r in client.query(wt.sql_diario(intra, wt.DESDE, hoy)).result()]
    filas = [dict(zip(["f", "g", "o"] + wt.CAMPOS_DIARIO, r)) for r in wt.agregar_diario(filas)["r"]]
    habiles = wt.dias_habiles(wt.DESDE, hasta)
    res = calcular(filas, habiles, wt.CORTE, hasta)
    sem = semanal(filas, habiles, date(2026, 7, 6), hasta)
    meses = [f"{hasta.year}-{m:02d}" for m in range(6, hasta.month + 1)]
    mes = mensual(filas, habiles, meses)
    construir_pdf(res, sem, mes, salida, wt.CORTE, hasta, ahora)
    poner_logo(salida, os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "omnic", "logos", "omnic-color.svg"))
    for i in res["indicadores"]:
        print(f"{i['nombre']}: máximo {i['maximo']:,.0f} · central {i['central']:,.0f}")
    print("PDF:", salida)


if __name__ == "__main__":
    main()
