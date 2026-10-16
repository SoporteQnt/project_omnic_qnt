"""
gastos_ivr.py — Control de gastos del IVR (troncal de EstaQ).

No hay API ni usuario para ver el consumo de la troncal: la persona que tiene
acceso al portal del proveedor copia cada día el reporte del día anterior
("Customer Service Bill") en una hoja de Google Sheets, compartida como lector
con la cuenta de servicio de config/google_key.json. La app la lee todos los
días (corte: hasta ayer) y la guarda en ConsumoTroncalDia.

Columnas de la hoja (fila 1 = encabezados; se reconocen por palabras clave,
sin importar el orden, mayúsculas ni tildes):

  Fecha                       (obligatoria) Billing Date
  Costo total                 (obligatoria) Total Cost
  Duración total (segundos)   Total Time, el número entre paréntesis
  Saldo                       Account Balance
  Costo celular / Duración celular (segundos)   Area 573 Colombia Mobile
  Costo fijo / Duración fijo (segundos)         Area 5760 Colombia Fixed
  Llamadas                    Number(Times)

Valores: '530.793,300', '530793.3', '$ 530.793' o el número de Sheets;
duraciones en segundos o '421:56:38' / '421:56:38 (1518998)'; fechas
'2026-10-15', '15/10/2026', '15/10/26' o fecha de Sheets.

Tarifas de la factura del 15/10/2026: celular $21/min y fijo $20/min, por
segundo. Se probó estimar el costo con SalesForce.Campanas_Marcador
(intentos y tiempo hablado) contra 12 días de octubre de 2026: error medio
11-21 %, peor día 45-90 %. Por eso aquí solo va el costo real de la hoja.

Sin Flask ni base local: la sesión HTTP de Google llega como parámetro.
"""

import calendar
import re
import unicodedata
from datetime import date, timedelta

SHEETS_URL = "https://sheets.googleapis.com/v4/spreadsheets/{id}/values/{rango}"
SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"
MESES_HISTORIA = 12
DIAS_RITMO = 7          # días cargados que da el promedio diario para "alcanza para"

# Campo -> palabras que debe tener el encabezado (todas). El primero que coincide gana.
COLUMNAS = [
    ("seg_celular", ("duracion", "celular")),
    ("seg_fijo", ("duracion", "fijo")),
    ("costo_celular", ("celular",)),
    ("costo_fijo", ("fijo",)),
    ("segundos", ("duracion",)),
    ("costo", ("costo",)),
    ("saldo", ("saldo",)),
    ("llamadas", ("llamadas",)),
    ("fecha", ("fecha",)),
]
OBLIGATORIAS = ("fecha", "costo")
NUMERICAS = ("costo", "saldo", "costo_celular", "costo_fijo")
DURACIONES = ("segundos", "seg_celular", "seg_fijo")


# Consumo diario de la troncal del PDF "Consumo Octubre Troncal Principal" (impreso el
# 16/10/2026) y, para el 15/10, la factura del día (saldo, celular/fijo y llamadas).
# Se cargan al arrancar los días que falten (fila = None); la hoja, si se conecta,
# reemplaza los días que traiga.
CONSUMO_PDF = [
    {"fecha": "2026-10-01", "costo": 447297.75, "segundos": 1279785},
    {"fecha": "2026-10-02", "costo": 356228.85, "segundos": 1019071},
    {"fecha": "2026-10-03", "costo": 202932.45, "segundos": 581227},
    {"fecha": "2026-10-05", "costo": 408447.50, "segundos": 1168670},
    {"fecha": "2026-10-06", "costo": 534275.55, "segundos": 1528793},
    {"fecha": "2026-10-07", "costo": 372674.95, "segundos": 1066677},
    {"fecha": "2026-10-08", "costo": 502176.05, "segundos": 1437403},
    {"fecha": "2026-10-09", "costo": 576780.30, "segundos": 1650318},
    {"fecha": "2026-10-10", "costo": 188323.60, "segundos": 538696},
    {"fecha": "2026-10-13", "costo": 375506.90, "segundos": 1074774},
    {"fecha": "2026-10-14", "costo": 503258.80, "segundos": 1440308},
    {"fecha": "2026-10-15", "costo": 530793.30, "segundos": 1518998, "saldo": 5331453.783,
     "costo_celular": 513673.30, "seg_celular": 1467638, "costo_fijo": 17120.0, "seg_fijo": 51360, "llamadas": 158722},
]


class ErrorHoja(Exception):
    """La hoja no se pudo leer o no tiene las columnas obligatorias."""


def _normal(texto) -> str:
    t = unicodedata.normalize("NFD", str(texto or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def id_hoja(valor: str) -> str:
    """Acepta el enlace completo de Google Sheets o solo el ID."""
    m = re.search(r"/spreadsheets/d/([\w-]+)", valor or "")
    return m.group(1) if m else (valor or "").strip()


def leer_hoja(sesion, sheet_id: str, pestana: str = "") -> list:
    """Filas (listas) de la hoja. sesion: google.auth AuthorizedSession."""
    rango = f"'{pestana}'!A:Z" if pestana else "A:Z"
    r = sesion.get(SHEETS_URL.format(id=id_hoja(sheet_id), rango=rango),
                   params={"valueRenderOption": "UNFORMATTED_VALUE", "dateTimeRenderOption": "SERIAL_NUMBER"},
                   timeout=60)
    if r.status_code == 403:
        raise ErrorHoja("la hoja no está compartida con la cuenta de servicio de la app")
    if r.status_code == 404:
        raise ErrorHoja("no existe una hoja con ese enlace o pestaña")
    if r.status_code != 200:
        raise ErrorHoja(f"Google Sheets respondió HTTP {r.status_code}")
    return r.json().get("values", [])


def _columnas(encabezados: list) -> dict:
    """{campo: índice} según los encabezados de la fila 1."""
    indices = {}
    for i, enc in enumerate(encabezados):
        t = _normal(enc)
        for campo, palabras in COLUMNAS:
            if campo not in indices and all(p in t for p in palabras):
                indices[campo] = i
                break
    faltan = [c for c in OBLIGATORIAS if c not in indices]
    if faltan:
        raise ErrorHoja("faltan las columnas: " + ", ".join(faltan) + " (fila 1 = encabezados)")
    return indices


def _numero(valor):
    """'530.793,300' / '530793.3' / '$ 530.793' / 530793.3 -> float. '' -> None."""
    if valor is None or valor == "":
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    t = re.sub(r"[^\d,.-]", "", str(valor))
    if not t:
        return None
    if "," in t:                                   # formato colombiano: punto de miles, coma decimal
        t = t.replace(".", "").replace(",", ".")
    elif t.count(".") > 1 or re.search(r"\.\d{3}$", t):
        t = t.replace(".", "")                     # '530.793' = miles
    return float(t)


def _duracion(valor):
    """Segundos: 1518998 / '1518998' / '421:56:38' / '421:56:38 (1518998)'."""
    if valor is None or valor == "":
        return None
    if isinstance(valor, (int, float)):
        return int(valor)
    t = str(valor)
    m = re.search(r"\((\d+)\)", t)
    if m:
        return int(m.group(1))
    m = re.match(r"^\s*(\d+):(\d{2}):(\d{2})\s*$", t)
    if m:
        return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
    n = _numero(t)
    return int(n) if n is not None else None


def _fecha(valor):
    """date | None. Serial de Sheets, '2026-10-15', '15/10/2026', '15/10/26'."""
    if valor is None or valor == "":
        return None
    if isinstance(valor, (int, float)):
        return date(1899, 12, 30) + timedelta(days=int(valor))
    t = str(valor).strip()
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", t)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})", t)
    if m:
        anio = int(m.group(3))
        return date(anio + 2000 if anio < 100 else anio, int(m.group(2)), int(m.group(1)))
    raise ValueError(f"fecha no reconocida: {t!r}")


def filas_consumo(valores: list, hoy: date) -> tuple:
    """
    (filas, avisos). filas: [{'fecha', 'costo', 'segundos', 'saldo', ...}] con
    fecha anterior a hoy (corte: ayer). Las filas con error se saltan y se
    avisan con su número de fila en la hoja.
    """
    if not valores:
        raise ErrorHoja("la hoja está vacía")
    col = _columnas(valores[0])
    filas, avisos, vistas = [], [], {}
    for n, fila in enumerate(valores[1:], start=2):
        celda = lambda campo: fila[col[campo]] if campo in col and col[campo] < len(fila) else None
        if all(v in (None, "") for v in fila):
            continue
        try:
            f = _fecha(celda("fecha"))
            if f is None:
                raise ValueError("sin fecha")
            costo = _numero(celda("costo"))
            if costo is None or costo < 0:
                raise ValueError("sin costo total")
        except ValueError as e:
            avisos.append(f"Fila {n}: {e}")
            continue
        if f >= hoy:
            continue                                      # corte: hasta ayer
        if f.isoformat() in vistas:
            avisos.append(f"Fila {n}: el {f.isoformat()} ya está en la fila {vistas[f.isoformat()]}; se usa la última.")
        vistas[f.isoformat()] = n
        dato = {"fecha": f.isoformat(), "costo": costo, "fila": n}
        for c in NUMERICAS[1:]:
            dato[c] = _numero(celda(c))
        for c in DURACIONES:
            dato[c] = _duracion(celda(c))
        llamadas = _numero(celda("llamadas"))
        dato["llamadas"] = int(llamadas) if llamadas is not None else None
        partes = [dato["costo_celular"], dato["costo_fijo"]]
        if all(p is not None for p in partes) and abs(sum(partes) - costo) > 1:
            avisos.append(f"Fila {n} ({f.isoformat()}): celular + fijo no suman el costo total.")
        filas.append(dato)
    unicas = {f["fecha"]: f for f in filas}               # si un día se repite, gana la última fila
    return sorted(unicas.values(), key=lambda f: f["fecha"]), avisos


def dias_del_mes(mes: str) -> list:
    anio, m = (int(x) for x in mes.split("-"))
    return [date(anio, m, d).isoformat() for d in range(1, calendar.monthrange(anio, m)[1] + 1)]


def mes_anterior(mes: str) -> str:
    anio, m = (int(x) for x in mes.split("-"))
    return f"{anio - 1}-12" if m == 1 else f"{anio}-{m - 1:02d}"


def _es_festivo(dia: date) -> bool:
    import holidays
    return dia in holidays.country_holidays("CO", years=[dia.year])


def dias_sin_cargar(mes: str, cargados: set, hoy: date, festivo=None) -> list:
    """Lunes a sábado no festivos ya cerrados (antes de hoy) del mes que no están cargados."""
    festivo = festivo or _es_festivo
    return [d for d in dias_del_mes(mes)
            if d < hoy.isoformat() and d not in cargados and date.fromisoformat(d).weekday() < 6
            and not festivo(date.fromisoformat(d))]


def resumen_mes(filas: list, mes: str) -> dict:
    """filas: dicts de filas_consumo (de la base). Totales y días del mes."""
    por_fecha = {f["fecha"]: f for f in filas if f["fecha"].startswith(mes)}
    dias = []
    for d in dias_del_mes(mes):
        f = por_fecha.get(d) or {}
        dias.append({"fecha": d, "cargado": bool(f), "costo": f.get("costo") or 0.0,
                     "minutos": (f.get("segundos") or 0) / 60, "llamadas": f.get("llamadas"),
                     "costo_celular": f.get("costo_celular"), "costo_fijo": f.get("costo_fijo"),
                     "saldo": f.get("saldo"), "fila": f.get("fila")})
    costo = sum(f["costo"] for f in por_fecha.values())
    con_tiempo = [f for f in por_fecha.values() if f.get("segundos")]
    minutos = sum(f["segundos"] for f in con_tiempo) / 60
    return {
        "mes": mes, "dias": dias, "costo": costo, "minutos": minutos,
        "dias_cargados": len(por_fecha),
        "costo_minuto": sum(f["costo"] for f in con_tiempo) / minutos if minutos else None,
        "promedio_dia": costo / len(por_fecha) if por_fecha else 0.0,
        "llamadas": sum(f.get("llamadas") or 0 for f in por_fecha.values()),
    }


def acumulado_hasta_dia(filas: list, mes: str, dia: int) -> float:
    return sum(f["costo"] for f in filas if f["fecha"].startswith(mes) and int(f["fecha"][8:10]) <= dia)


def historia_meses(filas: list, hasta_mes: str, n: int = MESES_HISTORIA) -> list:
    meses = [hasta_mes]
    while len(meses) < n:
        meses.append(mes_anterior(meses[-1]))
    return [{"mes": m, "costo": sum(f["costo"] for f in filas if f["fecha"].startswith(m)),
             "dias": sum(1 for f in filas if f["fecha"].startswith(m))} for m in reversed(meses)]


def saldo(filas: list) -> dict:
    """
    Último saldo anotado (Account Balance, ya descontado ese día) y para
    cuántos días alcanza al promedio de los últimos DIAS_RITMO días cargados.
    """
    con_saldo = [f for f in filas if f.get("saldo") is not None]
    if not con_saldo:
        return None
    ultimo = max(con_saldo, key=lambda f: f["fecha"])
    recientes = sorted(filas, key=lambda f: f["fecha"])[-DIAS_RITMO:]
    ritmo = sum(f["costo"] for f in recientes) / len(recientes) if recientes else 0
    return {"valor": ultimo["saldo"], "fecha": ultimo["fecha"], "ritmo": ritmo,
            "dias": ultimo["saldo"] / ritmo if ritmo > 0 else None}
