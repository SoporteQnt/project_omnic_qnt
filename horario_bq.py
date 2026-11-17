"""
horario_bq.py — Ajustes del horario de contacto (Programaciones › Horarios),
compartidos por todas las copias de Omnic en BigQuery (bcrodriguez 17/11/2026).

  Temporal.Omnic_Horario_Contacto  una fila por cambio (solo se agregan: es el
                                   historial de quién cambió qué y cuándo); vale
                                   la última por clave.
  clave: 'dia:<0-5>' (lunes=0) o 'fecha:AAAA-MM-DD'. cerrado = ese día no se
  carga; quitado = vuelve al máximo legal (sin ajuste).

Cada copia los lee al arrancar y cada minuto (job horario_contacto_sync en
app.py) y los deja en horario_contacto.fijar_ajustes. Si BigQuery no responde
se quedan los últimos leídos; antes de la primera lectura vale el máximo legal
(lo mismo que había antes de los ajustes). La copia de prueba usa la tabla con
sufijo _Prueba.

Sin Flask: el cliente de BigQuery llega como parámetro.
"""
import threading
from datetime import date, datetime

import pandas as pd
from google.cloud import bigquery

import horario_contacto as hc

DATASET = "capable-arbor-209819.Temporal"
T = bigquery.SchemaField
ESQUEMA = [T("clave", "STRING", "REQUIRED"), T("inicio", "STRING"), T("fin", "STRING"),
           T("cerrado", "BOOL"), T("quitado", "BOOL"), T("nota", "STRING"),
           T("actualizado", "DATETIME"), T("usuario", "STRING")]

_lock = threading.Lock()
_lista = set()
_leido = {"firma": None, "detalle": {}, "cuando": None, "modificada": None}


def _sufijo() -> str:
    try:
        from modo_prueba import es_copia_prueba
        return "_Prueba" if es_copia_prueba() else ""
    except Exception:
        return ""


def tabla() -> str:
    return f"{DATASET}.Omnic_Horario_Contacto{_sufijo()}"


def _ahora() -> datetime:
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("America/Bogota")).replace(tzinfo=None)


def asegurar(client):
    """Crea la tabla si no existe (una vez por arranque)."""
    t = tabla()
    if t in _lista:
        return
    obj = bigquery.Table(t, schema=ESQUEMA)
    obj.description = ("Ajustes del horario de contacto de Omnic (Programaciones › Horarios, horario_bq.py): "
                       "una fila por cambio, vale la última por clave. Solo acortan el máximo legal.")
    client.create_table(obj, exists_ok=True)
    _lista.add(t)


def clave_dia(dia_semana: int) -> str:
    return f"dia:{int(dia_semana)}"


def clave_fecha(dia: date) -> str:
    return f"fecha:{dia.isoformat()}"


def ajustes_de_filas(filas) -> tuple:
    """(semana, fechas, detalle) de las últimas filas por clave (sin las quitadas). Sin BigQuery."""
    semana, fechas, detalle = {}, {}, {}
    for r in filas:
        if r.get("quitado"):
            continue
        clave = str(r.get("clave") or "")
        ini, fin = hc.leer_hora(r.get("inicio")), hc.leer_hora(r.get("fin"))
        valor = None if r.get("cerrado") else ((ini, fin) if ini and fin and ini < fin else "malo")
        if valor == "malo":
            continue
        if clave.startswith("dia:") and clave[4:].isdigit():
            semana[int(clave[4:])] = valor
        elif clave.startswith("fecha:"):
            try:
                fechas[date.fromisoformat(clave[6:16])] = valor
            except ValueError:
                continue
        else:
            continue
        cuando = r.get("actualizado")
        detalle[clave] = {"nota": r.get("nota") or "", "usuario": r.get("usuario") or "",
                          "actualizado": cuando.strftime("%Y-%m-%d %H:%M") if cuando else ""}
    return semana, fechas, detalle


def _ultimas(client) -> list:
    asegurar(client)
    sql = f"""SELECT * FROM `{tabla()}`
QUALIFY ROW_NUMBER() OVER (PARTITION BY clave ORDER BY actualizado DESC) = 1"""
    return [dict(r) for r in client.query(sql).result()]


def sincronizar(client, forzar: bool = False) -> bool:
    """
    Lee los ajustes y los deja en horario_contacto. True si cambiaron respecto a la
    última lectura. Primero mira solo los metadatos de la tabla (gratis): si no se
    modificó desde la última lectura no la consulta (el job corre cada minuto).
    """
    asegurar(client)
    modificada = client.get_table(tabla()).modified
    with _lock:
        if not forzar and _leido["firma"] is not None and modificada == _leido.get("modificada"):
            _leido["cuando"] = _ahora()
            return False
    semana, fechas, detalle = ajustes_de_filas(_ultimas(client))
    firma = (tuple(sorted(semana.items())), tuple(sorted(fechas.items())))
    with _lock:
        cambio = _leido["firma"] is not None and firma != _leido["firma"]
        _leido.update(firma=firma, detalle=detalle, cuando=_ahora(), modificada=modificada)
    hc.fijar_ajustes(semana, fechas)
    return cambio


def estado() -> dict:
    """Notas y autores de los ajustes vigentes y cuándo se leyeron por última vez."""
    with _lock:
        cuando = _leido["cuando"]
        return {"detalle": dict(_leido["detalle"]),
                "leido": cuando.strftime("%Y-%m-%d %H:%M:%S") if cuando else ""}


def guardar(client, cambios: list, usuario: str):
    """
    Agrega una fila por cambio: [{clave, inicio, fin, cerrado, quitado, nota}]
    (horas 'HH:MM'; ya validadas con horario_contacto.motivo_ajuste) y vuelve a leer.
    """
    if not cambios:
        return
    asegurar(client)
    ahora = _ahora()
    df = pd.DataFrame([{"clave": c["clave"], "inicio": c.get("inicio") or None, "fin": c.get("fin") or None,
                        "cerrado": bool(c.get("cerrado")), "quitado": bool(c.get("quitado")),
                        "nota": (c.get("nota") or "")[:300], "actualizado": ahora, "usuario": usuario or ""}
                       for c in cambios])
    cfg = bigquery.LoadJobConfig(schema=ESQUEMA, write_disposition="WRITE_APPEND")
    client.load_table_from_dataframe(df, tabla(), job_config=cfg).result()
    sincronizar(client, forzar=True)


def historial(client, limite: int = 200) -> list:
    """Últimos cambios (el más reciente primero)."""
    asegurar(client)
    sql = f"SELECT * FROM `{tabla()}` ORDER BY actualizado DESC LIMIT {int(limite)}"
    salida = []
    for r in client.query(sql).result():
        d = dict(r)
        d["actualizado"] = d["actualizado"].strftime("%Y-%m-%d %H:%M") if d.get("actualizado") else ""
        salida.append(d)
    return salida
