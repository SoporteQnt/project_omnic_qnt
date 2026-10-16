"""
gastos_email.py — Control de gastos de Email (EnvíaloSimple, api.esmsv.com).

Todo sale de la API, en vivo y solo lectura:

  - GET  /v1/administrator/profile  subscription.Type ("Prepaid") y
                                    subscription.Credits = saldo de la cuenta.
                                    1 crédito = 1 correo.
  - POST /v1/campaign/getAll        una fila por campaña: start_date (hora de
                                    Colombia, la cuenta está en -05:00) y
                                    recipients_count = correos enviados.

Puede haber varias cuentas (cada una con su API key): email.api_Campañas,
email.api_key y las de email.cuentas_gastos en config.json (cuentas()).

Costo = correos × tarifa por correo (4 pesos por defecto, se edita en la
pestaña). Las campañas sin start_date (borradores) o con 0 destinatarios no
gastan. Los nombres de campaña son texto libre: no se agrupan por operación.

Sin Flask ni base local: las funciones HTTP llegan como parámetro.
"""

import calendar
from datetime import date, datetime, timedelta

BASE_URL = "https://api.esmsv.com/v1"
TIMEOUT_SEGUNDOS = 60
POR_PAGINA = 100
TARIFA_DEFECTO = 4.0
DIAS_RITMO = 30          # ventana para el promedio diario que estima cuánto dura el saldo
MESES_HISTORIA = 12


class ErrorEmail(Exception):
    """La API de EnvíaloSimple no respondió como se esperaba."""


def cuentas(email_config: dict) -> list:
    """
    [{'nombre', 'api_key'}] de las cuentas con API key, sin repetir claves:
    email.api_Campañas (la cuenta de campañas actual, la que usan los reportes
    de email), email.api_key (la de Enviar Email; nombre email.nombre_cuenta o
    'QNT') y las de email.cuentas_gastos ([{'nombre': 'Valoro', 'api_key': '...'}]).
    """
    candidatas = []
    # Tolera espacios en el nombre del campo (p. ej. "api_Campañas "), como email_tabla_bigquery.
    campanas = next((v for k, v in email_config.items() if k.strip() == "api_Campañas"), "")
    candidatas.append(("Campañas", campanas))
    candidatas.append((email_config.get("nombre_cuenta") or "QNT", email_config.get("api_key")))
    for c in email_config.get("cuentas_gastos") or []:
        candidatas.append((c.get("nombre"), c.get("api_key")))
    salida, vistas = [], set()
    for nombre, clave in candidatas:
        clave = (clave or "").strip()
        if clave and clave not in vistas:
            vistas.add(clave)
            salida.append({"nombre": nombre or f"Cuenta {len(salida) + 1}", "api_key": clave})
    return salida


def _json(r, que: str) -> dict:
    try:
        datos = r.json()
    except ValueError:
        raise ErrorEmail(f"{que}: HTTP {r.status_code}, respuesta no es JSON")
    if datos.get("status") != "ok":
        raise ErrorEmail(f"{que}: HTTP {r.status_code} {datos.get('code') or ''}".strip())
    return datos.get("data") or {}


def leer_perfil(api_key: str, http_get) -> dict:
    """{'tipo': 'Prepaid', 'creditos': 1234}."""
    r = http_get(f"{BASE_URL}/administrator/profile", headers={"Authorization": api_key,
                 "Accept": "application/json"}, timeout=TIMEOUT_SEGUNDOS)
    sub = _json(r, "administrator/profile").get("subscription") or {}
    try:
        creditos = float(sub.get("Credits"))
    except (TypeError, ValueError):
        creditos = None
    return {"tipo": sub.get("Type") or "", "creditos": creditos}


def leer_campanas(api_key: str, http_post) -> list:
    """Todas las campañas de la cuenta (todas las páginas de campaign/getAll)."""
    campanas, pagina = [], 1
    while True:
        r = http_post(f"{BASE_URL}/campaign/getAll", data={"limit": POR_PAGINA, "page": pagina},
                      headers={"Authorization": api_key, "Accept": "application/json"},
                      timeout=TIMEOUT_SEGUNDOS)
        datos = _json(r, f"campaign/getAll página {pagina}")
        campanas += datos.get("data") or []
        if pagina >= int(datos.get("last_page") or 1):
            return campanas
        pagina += 1


def enviadas(campanas: list, cuenta: str = "") -> list:
    """Campañas que gastaron: con fecha de inicio y destinatarios > 0."""
    salida = []
    for c in campanas:
        inicio = (c.get("start_date") or "").strip()
        correos = int(c.get("recipients_count") or 0)
        if not inicio or correos <= 0:
            continue
        salida.append({"cuenta": cuenta, "id": c.get("id"), "nombre": c.get("name") or "", "estado": c.get("status") or "",
                       "inicio": inicio[:16], "fecha": inicio[:10], "correos": correos})
    return salida


def dias_del_mes(mes: str) -> list:
    anio, m = (int(x) for x in mes.split("-"))
    return [date(anio, m, d).isoformat() for d in range(1, calendar.monthrange(anio, m)[1] + 1)]


def mes_anterior(mes: str) -> str:
    anio, m = (int(x) for x in mes.split("-"))
    return f"{anio - 1}-12" if m == 1 else f"{anio}-{m - 1:02d}"


def resumen_mes(env: list, mes: str, tarifa: float) -> dict:
    """Por día y por campaña del mes 'AAAA-MM'. env: salida de enviadas()."""
    del_mes = sorted((c for c in env if c["fecha"].startswith(mes)), key=lambda c: c["inicio"])
    por_dia = {d: {"fecha": d, "campanas": 0, "correos": 0} for d in dias_del_mes(mes)}
    for c in del_mes:
        por_dia[c["fecha"]]["campanas"] += 1
        por_dia[c["fecha"]]["correos"] += c["correos"]
    for d in por_dia.values():
        d["costo"] = d["correos"] * tarifa
    correos = sum(c["correos"] for c in del_mes)
    return {
        "mes": mes,
        "dias": list(por_dia.values()),
        "campanas": [{**c, "costo": c["correos"] * tarifa} for c in del_mes],
        "correos": correos,
        "costo": correos * tarifa,
        "num_campanas": len(del_mes),
    }


def acumulado_hasta_dia(env: list, mes: str, dia: int) -> int:
    """Correos del mes hasta el día 'dia' inclusive (para comparar meses al mismo día)."""
    return sum(c["correos"] for c in env if c["fecha"].startswith(mes) and int(c["fecha"][8:10]) <= dia)


def historia_meses(env: list, hasta_mes: str, tarifa: float, n: int = MESES_HISTORIA) -> list:
    """Los últimos n meses hasta 'hasta_mes' inclusive, del más viejo al más nuevo."""
    meses = [hasta_mes]
    while len(meses) < n:
        meses.append(mes_anterior(meses[-1]))
    salida = []
    for mes in reversed(meses):
        correos = sum(c["correos"] for c in env if c["fecha"].startswith(mes))
        salida.append({"mes": mes, "correos": correos, "costo": correos * tarifa,
                       "campanas": sum(1 for c in env if c["fecha"].startswith(mes))})
    return salida


def ritmo_diario(env: list, hoy: date, dias: int = DIAS_RITMO) -> float:
    """Correos por día calendario en los últimos 'dias' días (sin contar hoy)."""
    desde = (hoy - timedelta(days=dias)).isoformat()
    return sum(c["correos"] for c in env if desde <= c["fecha"] < hoy.isoformat()) / dias


def activa(env: list, hoy: date, dias: int = 14) -> bool:
    """
    True si la cuenta mandó una campaña real (más de 10 correos) en los
    últimos 'dias' días. Una cuenta que ya no se usa sin saldo no es alerta.
    """
    desde = (hoy - timedelta(days=dias)).isoformat()
    return any(c["correos"] > 10 and c["fecha"] >= desde for c in env)


def saldo(perfil: dict, tarifa: float, ritmo: float) -> dict:
    """Créditos, su valor en pesos y cuántos días duran al ritmo de los últimos 30 días."""
    creditos = perfil.get("creditos")
    if creditos is None:
        return {"tipo": perfil.get("tipo", ""), "creditos": None, "pesos": None, "dias": None, "ritmo": ritmo}
    return {
        "tipo": perfil.get("tipo", ""),
        "ritmo": ritmo,
        "creditos": creditos,
        "pesos": creditos * tarifa,
        "dias": (creditos / ritmo) if ritmo > 0 else None,
    }


def mes_actual(ahora: datetime) -> str:
    return ahora.strftime("%Y-%m")
