"""
ritmo_recaudo.py — Performance › Ritmo de recaudo: el recaudo de HOY de cada operación
(bloques del comité) contra dos competencias, y si a esta hora vamos bien o hay que apretar.

  1. Meta propia: la que pone el equipo para el día (p. ej. $10 M en Jurídica y JUD), guardada
     en app.db (MetaRecaudoPropia) y editada en la página (solo Admin).
  2. Mejor mes: de los últimos MESES_HISTORIA meses cerrados, el de más recaudo en esa operación;
     se compara con lo que ese mes hizo en el MISMO día hábil (el 3.er día hábil contra el 3.º),
     el día solo y acumulado hasta ese día.

"A esta hora deberíamos llevar" = meta × la parte del recaudo de un día que normalmente ya entró a
esa hora (curva_hora). Mientras no se mida la curva real por hora, la curva por defecto es una
línea recta entre la apertura y el cierre del horario de contacto (L–V 7–19, sábado 8–15): a las
12:00 de un lunes, 5/12 = 42 %. Se puede cambiar en config.json `ritmo_recaudo.curva`
({"7": 0, "8": 0.05, …, "19": 1}, parte acumulada a esa hora en punto).

Las cifras salen de cumplimiento.py (las mismas del comité y del Inicio: el recaudo de hoy es el
casi en vivo del Inicio). Funciones de cálculo puras: sin Flask ni BigQuery.
"""

from datetime import date

MESES_HISTORIA = 6
UMBRAL_BIEN = 1.0     # llevamos ≥ 100 % de lo esperado a esta hora → vamos bien
UMBRAL_ATENCION = 0.85  # entre 85 % y 100 % → atención; debajo → apretar
# Bloques que se muestran (los de cumplimiento.BLOQUES sin "Otros" ni "Fuera").
BLOQUES_RITMO = ("JURIDICA", "RBK", "MANTENIMIENTO", "DIGITAL", "EXTERNO", "RECAUDO")


def horario(dia: date) -> tuple:
    """(apertura, cierre) en horas del horario legal de contacto (Ley 2300)."""
    return (8, 15) if dia.weekday() == 5 else (7, 19)


def parte_esperada(dia: date, minuto: int, curva: dict | None = None) -> float:
    """Parte (0–1) del recaudo de un día que debería haber entrado al minuto `minuto`
    (minutos desde la medianoche). Con curva {hora: parte acumulada} interpola entre horas;
    sin curva, línea recta entre apertura y cierre."""
    abre, cierra = horario(dia)
    h = minuto / 60
    if curva:
        puntos = sorted((int(k), float(v)) for k, v in curva.items())
        if h <= puntos[0][0]:
            return max(0.0, puntos[0][1])
        for (h0, p0), (h1, p1) in zip(puntos, puntos[1:]):
            if h0 <= h <= h1:
                return p0 + (p1 - p0) * (h - h0) / (h1 - h0)
        return min(1.0, puntos[-1][1])
    if h <= abre:
        return 0.0
    if h >= cierra:
        return 1.0
    return (h - abre) / (cierra - abre)


def estado(llevamos: float, esperado: float) -> str:
    """bien / atencion / apretar (sin_meta si no hay contra qué comparar)."""
    if not esperado:
        return "sin_meta"
    r = llevamos / esperado
    if r >= UMBRAL_BIEN:
        return "bien"
    if r >= UMBRAL_ATENCION:
        return "atencion"
    return "apretar"


def recaudo_por_dia(calc: dict, bloque: str) -> dict:
    """{fecha ISO: recaudo} de un bloque desde la salida de cumplimiento.calcular."""
    salida = {}
    for d in calc.get("dias") or []:
        x = (d.get("b") or {}).get(bloque)
        if x:
            salida[d["fecha"]] = float(x[1] or 0)
    return salida


def mejor_mes(historia: dict, bloque: str, habiles: dict, n: int) -> dict | None:
    """El mes cerrado de más recaudo del bloque y lo que hizo en su día hábil n.
    historia {mes: salida de cumplimiento.calcular}; habiles {mes: [date, …]}."""
    mejor = None
    for mes, calc in historia.items():
        por_dia = recaudo_por_dia(calc, bloque)
        total = sum(por_dia.values())
        if not total:
            continue
        dias = [d.isoformat() for d in habiles.get(mes, [])]
        k = min(n, len(dias))
        dia_n = dias[k - 1] if k else None
        acum = sum(v for f, v in por_dia.items() if dia_n and f <= dia_n)
        x = {"mes": mes, "total": round(total), "dia_habil": k, "fecha": dia_n,
             "dia": round(por_dia.get(dia_n, 0)) if dia_n else 0, "acumulado": round(acum),
             "promedio_dia": round(total / len(dias)) if dias else 0}
        if mejor is None or x["total"] > mejor["total"]:
            mejor = x
    return mejor


BASE_MINIMA_MEJOR_MES = 0.01   # el mejor mes llevaba < 1 % de su total a ese día hábil → no se da el %


def base_baja(mm: dict) -> bool:
    """El mejor mes casi no tenía recaudo a ese día hábil: las fuentes del comité (reporteMes /
    Recaudo_Dias_Habiles_2 / fotos diarias) cargan muy poco en los primeros días del mes (prueba con
    BigQuery 03/12/2026: Jurídica septiembre llevaba $0,3 M al 3.er día hábil de $395,8 M y la
    página decía «vamos en 4.768 %»). Ese % no dice nada y se reemplaza por una nota."""
    return bool(mm and mm.get("total") and (mm.get("acumulado") or 0) < BASE_MINIMA_MEJOR_MES * mm["total"])


def meta_mejor_mes(mm: dict | None) -> float:
    """Meta del día de la competencia «Mejor mes»: lo que ese mes hizo en el mismo día hábil; si a esa
    altura casi no tenía recaudo cargado (base_baja), su promedio por día hábil, porque el día solo
    (p. ej. $0,1 M) daba «vamos bien» con cualquier cosa."""
    if not mm:
        return 0.0
    return float(mm["promedio_dia"] if base_baja(mm) else mm["dia"])


def armar(actual: dict, historia: dict, hoy: date, minuto: int, metas_propias: dict,
          habiles_actual: list, habiles_hist: dict, nombres: dict, curva: dict | None = None) -> dict:
    """Todo lo que muestra la página (pura).
    actual: cumplimiento.calcular del mes en curso (con el recaudo de hoy del Inicio).
    metas_propias {bloque: valor}; nombres {bloque: nombre del comité}."""
    hoy_iso = hoy.isoformat()
    n = sum(1 for d in habiles_actual if d <= hoy)
    parte = parte_esperada(hoy, minuto, curva)
    parte_12 = parte_esperada(hoy, 12 * 60, curva)
    bloques_calc = {b["id"]: b for b in actual.get("bloques") or []}
    filas = []
    for bid in BLOQUES_RITMO:
        b = bloques_calc.get(bid, {})
        por_dia = recaudo_por_dia(actual, bid)
        rec_hoy = float(b.get("rec_hoy") or por_dia.get(hoy_iso, 0) or 0)
        acum_mes = sum(v for f, v in por_dia.items() if f <= hoy_iso)
        propia = float(metas_propias.get(bid) or 0)
        comite = float(b.get("meta_hoy") or 0)
        mm = mejor_mes(historia, bid, habiles_hist, n)
        competencias = []
        for clave, nombre, meta in (("propia", "Nuestra meta", propia),
                                    ("comite", "Meta del comité", comite),
                                    ("mejor_mes", f"Mejor mes ({mm['mes']})" if mm else "Mejor mes",
                                     meta_mejor_mes(mm))):
            esperado = meta * parte
            competencias.append({
                "clave": clave, "nombre": nombre, "meta": round(meta),
                "esperado_ahora": round(esperado), "esperado_12": round(meta * parte_12),
                "falta": round(max(0.0, meta - rec_hoy)),
                "pct": round(100 * rec_hoy / meta, 1) if meta else None,
                "estado": estado(rec_hoy, esperado) if meta else "sin_meta",
            })
        if not (rec_hoy or acum_mes or propia or comite or mm):
            continue
        filas.append({
            "id": bid, "nombre": nombres.get(bid, bid), "rec_hoy": round(rec_hoy),
            "acumulado_mes": round(acum_mes), "mejor_mes": mm,
            "acumulado_vs_mejor": (round(100 * acum_mes / mm["acumulado"], 1)
                                   if mm and mm["acumulado"] and not base_baja(mm) else None),
            "mejor_mes_base_baja": bool(mm and base_baja(mm)),
            "competencias": competencias,
        })
    return {"hoy": hoy_iso, "dia_habil": n, "dias_habiles_mes": len(habiles_actual),
            "minuto": minuto, "parte_esperada": round(parte, 3), "parte_12": round(parte_12, 3),
            "curva_medida": bool(curva), "horario": list(horario(hoy)), "operaciones": filas,
            "umbrales": {"bien": UMBRAL_BIEN, "atencion": UMBRAL_ATENCION}}


def leer(client, hoy: date, minuto: int, metas_propias: dict, curva: dict | None = None,
         refrescar: bool = False) -> dict:
    """Lee el mes en curso y los últimos MESES_HISTORIA cerrados con cumplimiento.py y arma."""
    import contacto as ct
    import cumplimiento as cu
    mes = hoy.strftime("%Y-%m")
    datos = cu.leer(client, mes, hoy, refrescar, True)
    try:
        rec_hoy = cu.recaudo_hoy(client, hoy, refrescar)
    except Exception:
        rec_hoy = None
    actual = cu.calcular(datos, mes, hoy, rec_hoy, True)
    historia, habiles_hist = {}, {}
    disponibles = set(cu.meses_disponibles(hoy))
    for i in range(1, MESES_HISTORIA + 1):
        m = ct.mes_menos(mes, i)
        if m not in disponibles:
            break
        historia[m] = cu.calcular(cu.leer(client, m, hoy, refrescar, False), m, hoy, None, False)
        habiles_hist[m] = ct.dias_habiles(m)
    nombres = dict(cu.BLOQUES)
    return armar(actual, historia, hoy, minuto, metas_propias, ct.dias_habiles(mes),
                 habiles_hist, nombres, curva)
