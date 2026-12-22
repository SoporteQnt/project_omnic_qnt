"""
reportes_inbound.py — Reportes de Inbound para descargar (Inbound › Reportes).

Misma estructura que SMS › Reportes (un reporte por pestaña ?tipo=, vista previa de
200 renglones y CSV ; con BOM armado por partes), con datos de la línea inbound:

  - resumen: un renglón por día: llamadas, clientes, contestadas, perdidas por causa,
    devueltas, gestionadas, contactadas, clientes con acuerdo y pagos.
  - llamadas: un renglón por llamada con su gestión, por qué se perdió, qué pasó
    después, qué hizo llamar al cliente, acuerdo y pago (el detalle del tablero).
  - clientes: un renglón por cliente con su segmento de Positivos.
  - agentes: un renglón por agente y día con lo que atendió y cerró.
  - gestiones: todas las gestiones (MySql.qnt_GestionOportunidad, cualquier etiqueta)
    de los clientes que llamaron, del día de su primera llamada a 7 días después,
    marcadas como "De la llamada", "Devolución" u "Otra gestión".

Los cuatro primeros salen de inbound.llamadas (la misma consulta validada del tablero,
con su caché), así que las cifras cuadran con Tablero y Positivos. Respetan el filtro
de operación (varias, separadas por coma) y el de tipo de atención (Cobro por defecto,
"todos" = todas las llamadas de la línea).

Sin Flask ni base local: el cliente de BigQuery llega como parámetro.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta

from google.cloud import bigquery

import inbound

P = "capable-arbor-209819"
FILAS_VISTA = 200

REPORTES = {
    "resumen": {"titulo": "Resumen diario", "max_dias": inbound.MAX_DIAS,
                "descripcion": "Un renglón por día: llamadas, clientes, contestadas, perdidas por causa, devueltas, gestionadas, "
                               "contactadas, clientes con acuerdo y pagos."},
    "llamadas": {"titulo": "Detalle de llamadas", "max_dias": inbound.MAX_DIAS,
                 "descripcion": "Un renglón por llamada: cliente, operador, si se contestó o por qué se perdió, agente, espera, "
                                "duración, su gestión (resultado, explicación, observación), devolución, qué lo hizo llamar, "
                                "acuerdo y pago."},
    "clientes": {"titulo": "Clientes", "max_dias": inbound.MAX_DIAS,
                 "descripcion": "Un renglón por cliente que llamó: segmento de Positivos, llamadas, agente, resultado, "
                                "devolución, qué lo hizo llamar, barridos, localizado, acuerdo y pago."},
    "agentes": {"titulo": "Agentes por día", "max_dias": inbound.MAX_DIAS,
                "descripcion": "Un renglón por agente y día: llamadas atendidas, clientes, minutos hablados, gestiones "
                               "registradas, contactadas, clientes con acuerdo y encuesta."},
    "gestiones": {"titulo": "Gestiones de los clientes", "max_dias": 31,
                  "descripcion": "Todas las gestiones (cualquier etiqueta) de los clientes que llamaron, del día de su primera "
                                 "llamada a 7 días después, marcadas como de la llamada, devolución u otra gestión."},
}

COLUMNAS = {
    "resumen": [("fecha", "Fecha"), ("dia_semana", "Día"), ("llamadas", "Llamadas"), ("clientes", "Clientes"),
                ("contestadas", "Contestadas"), ("pct_contestadas", "% contestadas"), ("perdidas", "Perdidas"),
                ("fuera_horario", "Fuera de horario"), ("time_out", "Nadie la tomó"), ("cola", "Colgó en cola"),
                ("menu", "Colgó en el menú"), ("devueltas", "Perdidas devueltas"), ("devueltas_2h", "Devueltas en 2 h"),
                ("gestionadas", "Contestadas con gestión"), ("contactadas", "Contactadas"),
                ("cli_acuerdo", "Clientes con acuerdo"), ("valor_acuerdos", "Valor acuerdos"),
                ("cli_pago", "Clientes que pagaron"), ("valor_pagos", "Pagos 7 días")],
    "llamadas": [("recibida", "Recibida"), ("id_llamada", "Id llamada"), ("tipo_txt", "Tipo de atención"), ("motivo", "Motivo"),
                 ("opcion", "Opción"), ("cola", "Cola"), ("estado_txt", "Estado del cliente"), ("cli", "Contacto__c"), ("nombre", "Nombre"),
                 ("telefono", "Teléfono"), ("operador", "Operador"), ("grupo", "Grupo de operación"),
                 ("contestada_txt", "Contestada"), ("perdida_txt", "Por qué se perdió"), ("recuperacion_txt", "Qué pasó después"),
                 ("agente", "Agente"), ("espera", "Espera (s)"), ("hablado", "Hablado (s)"), ("encuesta", "Encuesta"),
                 ("gestion_ts", "Gestión"), ("min_gestion", "Min. hasta la gestión"), ("gestion_etiqueta", "Etiqueta"),
                 ("gestion_estado", "Estado de contacto"), ("resultado", "Resultado"), ("accion", "Acción"),
                 ("explicacion", "Explicación"), ("observacion", "Observación"), ("gestor", "Registró la gestión"),
                 ("devolucion_ts", "Devolución"), ("min_devolucion", "Min. hasta la devolución"),
                 ("disparo_canal", "Qué lo hizo llamar (canal)"), ("disparo_campana", "Qué lo hizo llamar (campaña)"),
                 ("llamadas_previas", "Llamadas 30 días antes"), ("barridos", "Barridos del mes"), ("localizado", "Localizado"),
                 ("acuerdo_dia", "Acuerdo (fecha)"), ("acuerdo_valor", "Acuerdo (valor)"), ("acuerdo_canal", "Acuerdo (canal)"),
                 ("pago_dia", "Pago (fecha)"), ("pago_valor", "Pago (valor)")],
    "clientes": [("segmento_txt", "Segmento"), ("tipo_txt", "Tipo de atención"), ("estado_txt", "Estado del cliente"),
                 ("motivo", "Motivo (última llamada)"), ("cola", "Cola (última llamada)"), ("cli", "Contacto__c"), ("nombre", "Nombre"), ("telefono", "Teléfono"),
                 ("operador", "Operador"), ("grupo", "Grupo de operación"), ("llamadas", "Llamadas"),
                 ("contestadas", "Contestadas"), ("primera", "Primera llamada"), ("ultima", "Última llamada"),
                 ("agente", "Agente"), ("resultado", "Resultado"), ("observacion", "Observación"),
                 ("devuelta_min", "Min. hasta la devolución"), ("disparo_canal", "Qué lo hizo llamar (canal)"),
                 ("disparo_campana", "Qué lo hizo llamar (campaña)"), ("barridos", "Barridos del mes"),
                 ("localizado", "Localizado"), ("saldo", "Saldo capital"), ("acuerdo_dia", "Acuerdo (fecha)"),
                 ("acuerdo_valor", "Acuerdo (valor)"), ("vigente_fecha", "Acuerdo vigente anterior"),
                 ("pago_dia", "Pago (fecha)"), ("pago_valor", "Pago (valor)")],
    "agentes": [("fecha", "Fecha"), ("agente", "Agente"), ("llamadas", "Llamadas atendidas"), ("clientes", "Clientes"),
                ("minutos", "Minutos hablados"), ("min_mediana", "Min. por llamada (mediana)"),
                ("gestionadas", "Con gestión"), ("contactadas", "Contactadas"), ("cli_acuerdo", "Clientes con acuerdo"),
                ("valor_acuerdos", "Valor acuerdos"), ("encuesta", "Encuesta promedio")],
    "gestiones": [("fecha_gestion", "Gestión"), ("cli", "Contacto__c"), ("tipo", "Tipo"), ("etiqueta", "Etiqueta"),
                  ("estado", "Estado de contacto"), ("resultado", "Resultado"), ("accion", "Acción"),
                  ("explicacion", "Explicación"), ("resultado_detalle", "Resultado detalle"), ("observacion", "Observación"),
                  ("gestor", "Registró"), ("primera_llamada", "Primera llamada del cliente")],
}
NUMERICAS = {"llamadas", "clientes", "contestadas", "perdidas", "fuera_horario", "time_out", "cola", "menu", "devueltas",
             "devueltas_2h", "gestionadas", "contactadas", "cli_acuerdo", "cli_pago", "espera", "hablado", "min_gestion",
             "min_devolucion", "llamadas_previas", "barridos", "devuelta_min", "minutos", "min_mediana"}
PESOS = {"valor_acuerdos", "valor_pagos", "acuerdo_valor", "pago_valor", "saldo"}
PORCENTAJES = {"pct_contestadas"}


def validar_rango(tipo: str, desde: str, hasta: str, hoy: date) -> tuple:
    """(date desde, date hasta) o ValueError con el motivo en español."""
    if tipo not in REPORTES:
        raise ValueError("Reporte desconocido.")
    try:
        d = datetime.strptime(desde, "%Y-%m-%d").date()
        h = datetime.strptime(hasta or desde, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise ValueError("Fechas con formato inválido (AAAA-MM-DD).")
    h = min(h, hoy)
    if d > h:
        raise ValueError("La fecha inicial es posterior a la final.")
    maximo = REPORTES[tipo]["max_dias"]
    if (h - d).days + 1 > maximo:
        raise ValueError(f"{REPORTES[tipo]['titulo']}: máximo {maximo} días por descarga.")
    return d, h


def _resumen(filas) -> list:
    por_dia = defaultdict(list)
    for f in filas:
        por_dia[f["dia"]].append(f)
    salida = []
    for dia in sorted(por_dia):
        ls = por_dia[dia]
        cont = [f for f in ls if f["contestada"]]
        perdidas = [f for f in ls if not f["contestada"]]
        tipos = defaultdict(int)
        for f in perdidas:
            tipos[inbound.tipo_perdida(f)] += 1
        cli = inbound.clientes(ls)
        con_acuerdo = [c for c in cli.values() if c["segmento"] == "acuerdo"]
        salida.append({
            "fecha": dia, "dia_semana": inbound.DIAS_SEMANA[date.fromisoformat(dia).isoweekday() - 1],
            "llamadas": len(ls), "clientes": len(cli), "contestadas": len(cont),
            "pct_contestadas": inbound._pct(len(cont), len(ls)), "perdidas": len(perdidas),
            "fuera_horario": tipos["fuera_horario"], "time_out": tipos["time_out"], "cola": tipos["cola"], "menu": tipos["menu"],
            "devueltas": sum(1 for f in perdidas if f["min_devolucion"] is not None),
            "devueltas_2h": sum(1 for f in perdidas if f["min_devolucion"] is not None and f["min_devolucion"] <= 120),
            "gestionadas": sum(1 for f in cont if f["gestion_ts"]),
            "contactadas": sum(1 for f in cont if f["gestion_estado"] == inbound.CONTACTADO),
            "cli_acuerdo": len(con_acuerdo), "valor_acuerdos": sum(c["acuerdo_valor"] or 0 for c in con_acuerdo),
            "cli_pago": sum(1 for c in con_acuerdo if c["pago_valor"]),
            "valor_pagos": sum(c["pago_valor"] or 0 for c in con_acuerdo),
        })
    return salida


def _agentes(filas) -> list:
    grupos = defaultdict(list)
    for f in filas:
        if f["contestada"]:
            grupos[(f["dia"], f["agente"])].append(f)
    salida = []
    for (dia, agente), ls in sorted(grupos.items()):
        cli = inbound.clientes(ls)
        con_acuerdo = [c for c in cli.values() if c["segmento"] == "acuerdo"]
        hablado = [f["hablado"] for f in ls if f["hablado"] is not None]
        encuestas = [f["encuesta"] for f in ls if f["encuesta"]]
        salida.append({
            "fecha": dia, "agente": agente, "llamadas": len(ls), "clientes": len(cli),
            "minutos": round(sum(hablado) / 60, 1), "min_mediana": round(inbound._mediana(hablado) / 60, 1) if hablado else None,
            "gestionadas": sum(1 for f in ls if f["gestion_ts"]),
            "contactadas": sum(1 for f in ls if f["gestion_estado"] == inbound.CONTACTADO),
            "cli_acuerdo": len(con_acuerdo), "valor_acuerdos": sum(c["acuerdo_valor"] or 0 for c in con_acuerdo),
            "encuesta": round(sum(encuestas) / len(encuestas), 2) if encuestas else None,
        })
    return salida


def _llamadas(filas) -> list:
    salida = []
    for f in sorted(filas, key=lambda f: f["recibida"]):
        tipo = inbound.tipo_perdida(f)
        salida.append({**f, "contestada_txt": "Sí" if f["contestada"] else "No",
                       "perdida_txt": inbound.PERDIDAS[tipo][0] if tipo else "",
                       "recuperacion_txt": inbound.RECUPERACION.get(inbound.recuperacion(f), "")})
    return salida


def _clientes(filas) -> list:
    cli = sorted(inbound.clientes(filas).values(), key=lambda c: c["ultima"], reverse=True)
    return [{**c, "segmento_txt": inbound.SEGMENTOS[c["segmento"]][0]} for c in cli]


def _gestiones(client, filas, hasta: date) -> list:
    """Gestiones de los clientes que llamaron, de su primera llamada a 7 días después, con su tipo."""
    primera = {}
    for f in filas:
        if f["cli"] not in primera or f["recibida"] < primera[f["cli"]]:
            primera[f["cli"]] = f["recibida"]
    if not primera:
        return []
    de_llamada = {(f["cli"], f["gestion_ts"]) for f in filas if f["gestion_ts"]}
    devoluciones = {(f["cli"], f["devolucion_ts"]) for f in filas if f.get("devolucion_ts")}
    desde = min(primera.values())[:10]
    sql = f"""
      SELECT ID_ContactoSalesforce AS cli, FORMAT_DATETIME('%Y-%m-%d %H:%M', ges_fechaGestion) AS fecha_gestion,
             ges_canal AS etiqueta, ges_estadoContacto AS estado, ges_resultadoPrincipal AS resultado, ges_accion AS accion,
             ges_explicacion AS explicacion, ges_resultadoDetalle AS resultado_detalle, ges_observacion AS observacion,
             ges_creadoPor AS gestor
      FROM `{inbound.TABLA_GESTION}`
      WHERE ges_fechaGestion >= DATETIME(@desde) AND ges_fechaGestion < DATETIME(@hasta)
        AND ges_fechaGestion <= CURRENT_DATETIME('America/Bogota')
        AND ID_ContactoSalesforce IN UNNEST(@clientes)
      ORDER BY ges_fechaGestion"""
    params = [bigquery.ScalarQueryParameter("desde", "DATE", date.fromisoformat(desde)),
              bigquery.ScalarQueryParameter("hasta", "DATE", hasta + timedelta(days=inbound.VENTANA_DIAS + 1)),
              bigquery.ArrayQueryParameter("clientes", "STRING", sorted(primera))]
    salida = []
    for g in client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params)).result():
        g = dict(g.items())
        inicio = primera[g["cli"]]
        limite = (datetime.strptime(inicio[:10], "%Y-%m-%d") + timedelta(days=inbound.VENTANA_DIAS + 1)).strftime("%Y-%m-%d")
        if not (inicio[:10] <= g["fecha_gestion"] < limite):
            continue
        clave = (g["cli"], g["fecha_gestion"])
        g["tipo"] = "De la llamada" if clave in de_llamada else "Devolución" if clave in devoluciones else "Otra gestión"
        g["primera_llamada"] = inicio
        salida.append(g)
    return salida


def _datos(client, desde: date, hasta: date, operacion: str, atencion: str = inbound.TIPO_DEFECTO) -> list:
    """Llamadas del periodo con los filtros de operación y tipo de atención (Cobro por defecto, 'todos' = todas)."""
    return inbound.filtrar(inbound.llamadas(client, desde, hasta)["actual"], operacion, "", inbound.tipo_valido(atencion))


def filas(client, tipo: str, desde: date, hasta: date, operacion: str = "", atencion: str = inbound.TIPO_DEFECTO) -> list:
    """Renglones del reporte (todos), ya ordenados."""
    datos = _datos(client, desde, hasta, operacion, atencion)
    if tipo == "resumen":
        return _resumen(datos)
    if tipo == "llamadas":
        return _llamadas(datos)
    if tipo == "clientes":
        return _clientes(datos)
    if tipo == "agentes":
        return _agentes(datos)
    return _gestiones(client, datos, hasta)


def _total(renglones, datos) -> dict:
    """Renglón Total del resumen diario. Las llamadas se suman; lo que es por cliente (clientes, acuerdos, pagos)
    sale del periodo completo, porque un cliente que llama varios días no se cuenta dos veces (igual que el tablero)."""
    t = {c: sum(r[c] or 0 for r in renglones) for c, _ in COLUMNAS["resumen"] if c not in ("fecha", "dia_semana", "pct_contestadas")}
    k = inbound.kpis(datos)
    t.update({"fecha": "Total", "dia_semana": "", "pct_contestadas": inbound._pct(t["contestadas"], t["llamadas"]),
              "clientes": k["clientes"], "cli_acuerdo": k["cli_acuerdo"], "valor_acuerdos": k["valor_acuerdos"],
              "cli_pago": k["cli_pago"], "valor_pagos": k["valor_pagos"]})
    return t


def vista(client, tipo: str, desde: date, hasta: date, operacion: str = "", atencion: str = inbound.TIPO_DEFECTO) -> dict:
    """Total de renglones y los primeros FILAS_VISTA (el resumen va completo, con su total)."""
    renglones = filas(client, tipo, desde, hasta, operacion, atencion)
    columnas = COLUMNAS[tipo]
    mostrar = renglones if tipo == "resumen" else renglones[:FILAS_VISTA]
    salida = [{c: r.get(c) for c, _ in columnas} for r in mostrar]
    total = _total(renglones, _datos(client, desde, hasta, operacion, atencion)) if tipo == "resumen" and renglones else None
    return {"total": len(renglones), "filas": salida, "columnas": columnas, "fila_total": total,
            "numericas": sorted(NUMERICAS), "pesos": sorted(PESOS), "porcentajes": sorted(PORCENTAJES)}


def _celda(valor) -> str:
    if valor is None:
        return ""
    if isinstance(valor, bool):
        return "Sí" if valor else "No"
    if isinstance(valor, float):
        return f"{valor:.2f}".rstrip("0").rstrip(".").replace(".", ",")
    texto = str(valor).replace("\r", " ").replace("\n", " ")
    if any(c in texto for c in ';"'):
        texto = '"' + texto.replace('"', '""') + '"'
    return texto


def csv_por_partes(client, tipo: str, desde: date, hasta: date, operacion: str = "", atencion: str = inbound.TIPO_DEFECTO):
    """CSV (; y BOM, decimales con coma para Excel en español) de a bloques."""
    renglones = filas(client, tipo, desde, hasta, operacion, atencion)
    columnas = COLUMNAS[tipo]
    yield "﻿" + ";".join(t for _, t in columnas) + "\r\n"
    if tipo == "resumen" and renglones:
        renglones = renglones + [_total(renglones, _datos(client, desde, hasta, operacion, atencion))]
    for i in range(0, len(renglones), 5000):
        yield "\r\n".join(";".join(_celda(r.get(c)) for c, _ in columnas) for r in renglones[i:i + 5000]) + "\r\n"
