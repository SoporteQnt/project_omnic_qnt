"""
«Activar» un flujo de Performance › Flujos (rodri 07/12/2026: «el activar debe crearla»).

Reglas puras (sin Flask, base de datos ni red): de un flujo guardado + la ruedita (Ajustes de Flujos)
sale el PLAN de hoy, que la ruta de app.py ejecuta solo cuando la persona lo confirma:

1. Campañas: cada paso «Omnic la crea» (Predictivo o IVR mudo) se crea HOY en EstaQ, vacía, con su
   hora de inicio, líneas, vueltas y remarcado; el Predictivo va a la skill de la operación. Los pasos
   con ID de campaña usan esa campaña. Los IDs creados quedan escritos en el flujo (así se mide).
2. Base: el paso 1 con consulta se carga con una programación IVR de «una vez» a la hora del paso
   (los mismos filtros de Enviar: tutelas, lista negra, filtro de cartera, ya cargados hoy, señuelos).
3. Ramas: cada rama a un paso de más adelante se vuelve un Puente en vivo:
   - quienes CONTESTARON y siguen al mismo teléfono → puente desde EstaQ (en vivo, cada N min);
   - lo demás (no contestó, máquina, desconectado…) o si el paso destino marca otro teléfono → puente
     con consulta de BigQuery (los resultados llegan ~30 min tarde) que arranca a la hora del paso
     destino (el corte) y trae el teléfono 2 o 3 de Omnic_Telefonos_Cliente cuando hace falta.
   «Dejar de marcar» no crea nada.

Todo vale solo para hoy: mañana se vuelve a «Activar» (crea las campañas de ese día).
"""

import re

import flujos_seguimiento as fs

PROYECTO = "capable-arbor-209819"
TABLA_MARCADOR = f"{PROYECTO}.SalesForce.Campanas_Marcador"
TABLA_TELEFONOS = f"{PROYECTO}.Temporal.Omnic_Telefonos_Cliente"
TIPO_MARCADO = {"Predictivo": "predictivo", "IVR mudo": "audio"}   # tipo de Enviar de cada canal que se crea
MAX_NOMBRE = 30          # EstaQ guarda 45 y Omnic agrega " - DD MES" (y " 2" si se repite)
# SMS de una rama (p. ej. escuchó y no marcó): sale una vez a cada cliente apenas llega, en vueltas
# cada 30 min (lo mínimo de programaciones_intervalo; Campanas_Marcador llega ~30 min tarde) hasta
# HORA_FIN_SMS_RAMA, solo a los nuevos de cada vuelta (ClienteEnviadoVuelta).
CADA_SMS_RAMA_MIN = 30
HORA_FIN_SMS_RAMA = "18:30"
RESULTADOS_ESCUCHO = {"Efectiva Audio 1"}
CADA_CONSULTA_MIN = 15   # puentes con consulta: cada vuelta se cobra en BigQuery
COLUMNA_TELEFONO = "tel1"
COLUMNA_TELEFONO_2 = "tel2"   # el siguiente teléfono del cliente (el marcador lo marca si el 1.º no sale)
_HORA = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")


def hora_de(texto: str):
    """'08:00', 'Puente cada 3 min' → 'HH:MM' o None."""
    m = _HORA.search(texto or "")
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else None


def nombre_campana(flujo: dict, paso: dict, i: int) -> str:
    """Nombre de la campaña de un paso (sin fecha: Omnic le agrega « - DD MES»)."""
    base = paso.get("codigo") or f"FLUJO {flujo.get('id') or ''} P{i} {paso.get('nombre') or ''}"
    base = re.sub(r"[^A-Z0-9 _-]", "", fs._texto(base, 80).upper()
                  .translate(str.maketrans("ÁÉÍÓÚÜÑ", "AEIOUUN")))
    return re.sub(r"\s+", " ", base).strip()[:MAX_NOMBRE].strip()


def es_en_vivo(rama: dict, origen: dict, destino: dict) -> bool:
    """La rama se pasa en vivo desde EstaQ: todos sus resultados son de «Contestó» y el destino marca el
    mismo teléfono (el puente manda el número que contestó)."""
    caja = {r: k for k, _, res in fs.CAJAS for r in res}
    return (all(caja.get(r) == "contesto" for r in rama["resultados"])
            and int(destino.get("telefono") or 1) <= int(origen.get("telefono") or 1))


def _lista_sql(valores) -> str:
    return ", ".join("'" + str(v).replace("\\", "").replace("'", "") + "'" for v in valores)


def consulta_rama(origen_ids: list, resultados: list, tel_origen: int, tel_destino: int) -> str:
    """
    SELECT para el puente con consulta de una rama: los clientes de HOY de las campañas de origen cuyo
    ÚLTIMO resultado está en la rama, con Contacto__c y el teléfono a marcar en `tel1`:
    - mismo teléfono: el que se marcó;
    - otro teléfono: de Omnic_Telefonos_Cliente (h1–h3, los mejores marcables) los que no sean el marcado
      ni estén en «malos»: el teléfono 2 en `tel1` y el teléfono 3 en `tel2` (bcrodriguez 10/12/2026: «que
      ya no sea el tel 2 sino el 2 y 3»; el marcador los marca uno tras otro). Destino «teléfono 3» → el 3.º
      en `tel1`. Sin otro teléfono, el cliente no sale.
    """
    ids = _lista_sql(origen_ids)
    base = f"""WITH m AS (
  SELECT CAST(Info1 AS STRING) AS Contacto__c, CAST(Telefono1 AS STRING) AS marcado, resultado
  FROM `{TABLA_MARCADOR}`
  WHERE Fecha = CURRENT_DATE('America/Bogota') AND CAST(CodCampanna AS STRING) IN ({ids})
    AND Info1 IS NOT NULL AND Info1 != 'SENUELO'
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Info1 ORDER BY FechaMod DESC) = 1
)"""
    filtro = f"m.resultado IN ({_lista_sql(resultados)})"
    if tel_destino <= tel_origen:   # el destino no pide un teléfono nuevo: el que se marcó (p. ej. contestó en el 2)
        return f"{base}\nSELECT m.Contacto__c, m.marcado AS {COLUMNA_TELEFONO}\nFROM m\nWHERE {filtro}"
    salto = max(0, tel_destino - 2)   # teléfono 2 = el 1.º distinto del marcado; teléfono 3 = el 2.º
    return f"""{base},
otros AS (
  SELECT m.Contacto__c,
    ARRAY(SELECT CAST(t AS STRING) FROM UNNEST([c.h1, c.h2, c.h3]) AS t WITH OFFSET o
     WHERE t IS NOT NULL AND CAST(t AS STRING) != m.marcado
       AND CAST(t AS STRING) NOT IN UNNEST(IFNULL(ARRAY(SELECT CAST(x AS STRING) FROM UNNEST(c.malos) x), []))
     ORDER BY o) AS tels
  FROM m JOIN `{TABLA_TELEFONOS}` c ON c.cli = m.Contacto__c
  WHERE {filtro}
)
SELECT Contacto__c, tels[SAFE_OFFSET({salto})] AS {COLUMNA_TELEFONO}, tels[SAFE_OFFSET({salto + 1})] AS {COLUMNA_TELEFONO_2}
FROM otros WHERE tels[SAFE_OFFSET({salto})] IS NOT NULL"""


COLUMNA_MENSAJE = "Mensaje_Operacion"
PLANTILLA_POR_OPERACION = "{{" + COLUMNA_MENSAJE + "}}"
TABLA_INTRADIA = f"{PROYECTO}.Campanas.Campanas_intradia"


def _texto_sql(t: str) -> str:
    """Texto como literal de BigQuery (sin barras invertidas; comillas escapadas)."""
    return "'" + str(t).replace(chr(92), "").replace("'", chr(92) + "'") + "'"


def sql_operacion(col: str, valores: dict) -> str:
    """CASE de BigQuery con la regla de informe_marcador.operacion sobre el operador `col` → valores[op]."""
    import informe_marcador as im
    o = f"UPPER(TRIM(IFNULL({col}, '')))"
    v = lambda op: _texto_sql(valores.get(op) or valores["OTROS"])
    return (f"CASE WHEN STARTS_WITH({o}, 'DIGITAL') THEN {v('DIGITAL')}"
            f" WHEN {o} IN ({_lista_sql(sorted(im.SATELITES))}) THEN {v('SATELITES')}"
            f" WHEN {o} LIKE '%MANT%' THEN {v('MANTENIMIENTO')}"
            f" WHEN STARTS_WITH({o}, 'QNT_RBK') THEN {v('RBK')}"
            f" WHEN {o} IN ({_lista_sql(sorted(im.JURIDICO))}) THEN {v('JURIDICO')}"
            f" WHEN {o} = 'QNT_RECAUDO' THEN {v('RECAUDO')} ELSE {v('OTROS')} END")


def sql_con_mensaje(sql: str, mensajes: dict) -> str:
    """La consulta del SMS + la columna Mensaje_Operacion: el mensaje de la operación de cada cliente
    (Operado_Por__c del intradía; sin cliente en el intradía, el de OTROS). La plantilla es {{Mensaje_Operacion}}."""
    base = sql.strip().rstrip(";")
    return f"""WITH base AS (
{base}
),
op AS (
  SELECT CAST(Contacto__c AS STRING) AS cli, ANY_VALUE(Operado_Por__c) AS operador
  FROM `{TABLA_INTRADIA}`
  WHERE CAST(Contacto__c AS STRING) IN (SELECT CAST(Contacto__c AS STRING) FROM base)
  GROUP BY 1
)
SELECT base.*, {sql_operacion('op.operador', mensajes)} AS {COLUMNA_MENSAJE}
FROM base LEFT JOIN op ON op.cli = CAST(base.Contacto__c AS STRING)"""


def _ajuste(ajustes: dict, operacion: str) -> dict:
    return ((ajustes or {}).get("operaciones") or {}).get(operacion) or {}


def plan(flujo: dict, ajustes: dict, ahora_hhmm: str) -> dict:
    """
    Flujo guardado (to_dict) + ruedita + hora actual 'HH:MM' → {campanas, carga, puentes, faltan, avisos}.
    campanas: [{paso (0-based), nombre, canal, tipo_marcado, crear, id, hora, skill, lineas, vueltas, remarcado_min}]
    carga: {paso, consulta, hora} o None.
    puentes: [{de, a, resultados, fuente: 'ivr'|'consulta', telefono, hora_inicio, cada_minutos, nombre}]
      (de/a = 0-based; los IDs se completan al ejecutar con los de `campanas`).
    faltan: lo que impide activar (textos). avisos: lo que conviene saber.
    """
    pasos = flujo.get("pasos") or []
    operacion = flujo.get("operacion") or ""
    faltan, avisos, campanas, puentes = [], [], [], []
    if not pasos:
        return {"campanas": [], "carga": None, "puentes": [], "faltan": ["El flujo no tiene pasos."], "avisos": []}
    if operacion == fs.TODAS and any(p.get("por_operacion") for p in pasos):
        faltan.append("Los flujos de «Todas las operaciones» todavía no se activan solos: actívalo por operación.")
    aj = _ajuste(ajustes, operacion)
    general = (ajustes or {}).get("general") or fs.GENERAL_DEFECTO
    cada_vivo = int(general.get("puente_min") or 3)
    mixto = operacion not in fs.OPERACIONES_AJUSTE   # OTRA / TODAS: clientes de varias operaciones
    rutas_ruedita = fs.rutas_del_puente(ajustes) if ajustes and ajustes.get("operaciones") else []

    mensajes = fs.mensajes_del_flujo(flujo)
    for i, p in enumerate(pasos):
        n = i + 1
        hora = hora_de(p.get("hora")) or (ahora_hhmm if i == 0 else None)
        c = {"paso": i, "canal": p.get("canal"), "crear": bool(p.get("crear")), "id": (p.get("campanas") or [None])[0],
             "hora": hora, "nombre": nombre_campana(flujo, p, n), "tipo_marcado": TIPO_MARCADO.get(p.get("canal")),
             "telefono": int(p.get("telefono") or 1)}
        if p.get("canal") == fs.CANAL_SMS:
            c.update({"sms": True, "id": None, "crear": False, "mensaje": p.get("mensaje") or "",
                      "proveedor": p.get("proveedor") or fs.PROVEEDORES_SMS[0], "hora": hora or ahora_hhmm})
            if not c["mensaje"]:   # sin mensaje propio: el de la operación de cada cliente (Mensajes del flujo)
                c.update({"mensaje": PLANTILLA_POR_OPERACION, "mensajes": mensajes["sms"]})
            campanas.append(c)
            continue
        if p.get("destino_operacion"):
            c.update({"id": None, "rutas": rutas_ruedita})
            if not rutas_ruedita:
                faltan.append(f"Paso {n} ({p.get('nombre')}): «Predictivo de su operación» necesita la campaña "
                              f"predictivo destino de cada operación en ⚙️ Ajustes.")
            campanas.append(c)
            continue
        if len(p.get("campanas") or []) > 1:
            avisos.append(f"Paso {n}: tiene {len(p['campanas'])} campañas; los puentes usan todas como origen "
                          f"y la primera como destino.")
        if c["crear"]:
            if not c["tipo_marcado"]:
                faltan.append(f"Paso {n}: Omnic solo crea Predictivo o IVR mudo.")
            c["lineas"] = p.get("lineas") or aj.get("lineas") or fs.DEFECTO_CREAR["lineas"]
            c["vueltas"] = p.get("reintentos") if p.get("reintentos") is not None else (
                aj.get("reintentos") if aj.get("reintentos") is not None else fs.DEFECTO_CREAR["reintentos"])
            c["remarcado_min"] = p.get("remarcado_min") or aj.get("remarcado_min") or fs.DEFECTO_CREAR["remarcado_min"]
            c["skill"] = p.get("skill") or aj.get("skill") or ""
            if c["canal"] == "Predictivo" and not c["skill"] and mixto and ajustes:
                # Flujo con varias operaciones: una campaña por operación/operador de la ruedita, cada una
                # con su skill; el puente reparte a cada cliente a la suya (bcrodriguez 10/12/2026: «que ese
                # otro predictivo se cree solo»).
                c["grupos"] = [{"clave": g["clave"], "skill": g["ajuste"]["skill"],
                                "nombre": (c["nombre"][:MAX_NOMBRE - len(g["codigo"]) - 1] + " " + g["codigo"]).strip()}
                               for g in fs.grupos_todas(ajustes) if g["ajuste"].get("skill")]
                if not c["grupos"] and rutas_ruedita:
                    # sin skills en la ruedita: a los predictivos que ya están definidos
                    c.update({"crear": False, "rutas": rutas_ruedita})
                    avisos.append(f"Paso {n}: sin skills en ⚙️ Ajustes; sus clientes van al predictivo de su operación.")
            if c["canal"] == "Predictivo" and not c["skill"] and not c.get("grupos") and not c.get("rutas"):
                faltan.append(f"Paso {n} ({p.get('nombre')}): falta la skill del predictivo "
                              f"(ponla en el paso o en ⚙️ Ajustes de {fs.NOMBRE_OPERACION.get(operacion, operacion or 'la operación')}).")
            if not hora:
                c["hora"] = ahora_hhmm   # sin hora: lista desde ya (le llegan clientes por las ramas)
            elif hora < ahora_hhmm:
                avisos.append(f"Paso {n}: su hora ({hora}) ya pasó; arranca ya.")
                c["hora"] = ahora_hhmm
        elif not c["id"]:
            if p.get("buscar") and p.get("canal") == "Predictivo" and rutas_ruedita:
                c["rutas"] = rutas_ruedita
                avisos.append(f"Paso {n} ({p.get('nombre')}): sin ID; sus clientes van al predictivo de su operación (⚙️ Ajustes).")
            elif p.get("buscar"):
                faltan.append(f"Paso {n} ({p.get('nombre')}): para activar pon el ID de la campaña "
                              f"(con un texto del nombre no se sabe a cuál pasar los clientes).")
            else:
                faltan.append(f"Paso {n} ({p.get('nombre')}): sin campaña.")
        campanas.append(c)

    carga = None
    p1 = pasos[0]
    sms = []   # [{paso, consulta, hora, mensaje, proveedor, nombre}] programaciones SMS de una vez
    if campanas[0].get("sms"):
        if not p1.get("consulta"):
            faltan.append("Paso 1: el SMS necesita la consulta (de dónde salen los datos).")
        elif not campanas[0].get("omitir"):
            sms.append({"paso": 0, "consulta": p1["consulta"], "hora": campanas[0]["hora"],
                        "mensaje": campanas[0]["mensaje"], "proveedor": campanas[0]["proveedor"],
                        "mensajes": campanas[0].get("mensajes"),
                        "nombre": f"Flujo {flujo.get('id') or ''} · P1 SMS"})
    elif p1.get("consulta") and (campanas[0].get("grupos") or campanas[0].get("rutas")):
        # Paso 1 de varias operaciones: la consulta entra por un puente con consulta que reparte a cada
        # cliente al predictivo de su operación (mismos filtros de Enviar) desde la hora del paso.
        carga = {"paso": 0, "consulta": p1["consulta"], "hora": campanas[0]["hora"], "por_operacion": True}
        if "contacto__c" not in p1["consulta"].lower():
            faltan.append("Paso 1: la consulta debe traer la columna Contacto__c.")
    elif p1.get("consulta"):
        if campanas[0]["crear"] or campanas[0]["id"]:
            carga = {"paso": 0, "consulta": p1["consulta"], "hora": campanas[0]["hora"]}
            if "contacto__c" not in p1["consulta"].lower():
                faltan.append("Paso 1: la consulta debe traer la columna Contacto__c.")
    elif campanas[0]["crear"]:
        faltan.append("Paso 1: Omnic la crea, pero no tiene consulta: pon la consulta (de dónde salen los datos).")
    else:
        avisos.append("Paso 1: no tiene consulta; se usa la campaña tal como está cargada.")

    for i, p in enumerate(pasos):
        for r in p.get("ramas") or []:
            if r["destino"] == fs.PARAR:
                continue
            a = r["destino"] - 1
            origen, destino = campanas[i], campanas[a]
            if destino.get("sms"):
                if not destino.get("omitir"):
                    hora_sms = destino["hora"] if destino["hora"] > ahora_hhmm else ahora_hhmm
                    # Quien escuchó el audio y no marcó recibe su SMS de seguimiento (Mensajes del flujo).
                    escucho = destino.get("mensajes") and set(r["resultados"]) & RESULTADOS_ESCUCHO
                    sms.append({"paso": a, "de": i, "resultados": list(r["resultados"]), "tel_origen": origen["telefono"],
                                "telefono": destino["telefono"], "hora": hora_sms, "mensaje": destino["mensaje"],
                                "mensajes": mensajes["sms_escucho"] if escucho else destino.get("mensajes"),
                                "cada_minutos": CADA_SMS_RAMA_MIN,
                                "proveedor": destino["proveedor"],
                                "nombre": f"Flujo {flujo.get('id') or ''} · P{i + 1} → P{a + 1} SMS"})
                continue
            vivo = es_en_vivo(r, p, pasos[a])
            hora_corte = None if vivo else (hora_de(pasos[a].get("hora")) or None)
            puentes.append({"de": i, "a": a, "resultados": list(r["resultados"]),
                            "fuente": "ivr" if vivo else "consulta",
                            "tel_origen": origen["telefono"], "telefono": destino["telefono"],
                            "hora_inicio": hora_corte if hora_corte and hora_corte > ahora_hhmm else None,
                            "cada_minutos": cada_vivo if vivo else CADA_CONSULTA_MIN,
                            "rutas": bool(destino.get("rutas") or destino.get("grupos")),
                            "nombre": f"Flujo {flujo.get('id') or ''} · P{i + 1} → P{a + 1}"[:120]})
            if not vivo and not hora_corte:
                avisos.append(f"Paso {i + 1} → {a + 1}: esos resultados salen de BigQuery (~30 min tarde) y se "
                              f"pasan cada {CADA_CONSULTA_MIN} min desde ya; ponle hora al paso {a + 1} para que "
                              f"espere al corte.")
    return {"campanas": campanas, "carga": carga, "puentes": puentes, "sms": sms, "faltan": faltan, "avisos": avisos}


def texto_plan(pl: dict, pasos: list) -> list:
    """Líneas en español de lo que hará «Activar» (para la ventana de confirmar)."""
    lineas = []
    for c in pl["campanas"]:
        nom = pasos[c["paso"]].get("nombre")
        if c.get("sms"):
            if not c.get("omitir"):
                lineas.append(f"Paso {c['paso'] + 1} ({nom}): SMS por {c['proveedor']} a las {c['hora']}: " + (
                    "cada cliente con el mensaje de su operación (Mensajes del flujo)." if c.get("mensajes") else f"«{c['mensaje'][:80]}»."))
        elif c.get("grupos"):
            lineas.append(f"Paso {c['paso'] + 1} ({nom}): crea {len(c['grupos'])} predictivos, uno por operación: "
                          + ", ".join(f"{g['clave']} (skill {g['skill']})" for g in c["grupos"]) + f", desde las {c['hora']}.")
        elif c.get("rutas"):
            lineas.append(f"Paso {c['paso'] + 1} ({nom}): cada cliente al predictivo de su operación: "
                          + ", ".join(f"{r['clave']} #{r['campana']}" for r in c["rutas"]) + ".")
        elif c["crear"]:
            lineas.append(f"Paso {c['paso'] + 1} ({nom}): crea en EstaQ «{c['nombre']}» — {c['canal']}, "
                          f"{c['lineas']} líneas, {c['vueltas']} vueltas, remarcado cada {c['remarcado_min']} min, "
                          f"desde las {c['hora']}" + (f", skill {c['skill']}" if c.get("skill") and c["canal"] == "Predictivo" else "")
                          + (f", teléfono {c['telefono']}" if c["telefono"] > 1 else "") + ".")
        elif c["id"]:
            lineas.append(f"Paso {c['paso'] + 1} ({nom}): usa la campaña #{c['id']}.")
    if pl["carga"] and pl["carga"].get("por_operacion"):
        lineas.append(f"Carga la consulta del paso 1 desde las {pl['carga']['hora']} con un puente que reparte a "
                      f"cada cliente al predictivo de su operación (tutelas, lista negra y cartera fuera).")
    elif pl["carga"]:
        lineas.append(f"Carga la consulta del paso 1 a las {pl['carga']['hora']} (tutelas, lista negra, cartera "
                      f"y ya cargados hoy fuera).")
    nombre_res = dict(fs.RESULTADOS)
    for m in pl.get("sms") or []:
        if m.get("resultados"):
            res = ", ".join(nombre_res.get(r, r) for r in m["resultados"])
            lineas.append(f"SMS paso {m['de'] + 1} → paso {m['paso'] + 1}: {res}, una vez a las {m['hora']}.")
    for b in pl["puentes"]:
        res = ", ".join(nombre_res.get(r, r) for r in b["resultados"])
        como = (f"en vivo desde EstaQ cada {b['cada_minutos']} min" if b["fuente"] == "ivr"
                else f"con BigQuery cada {b['cada_minutos']} min" + (f" desde las {b['hora_inicio']}" if b["hora_inicio"] else ""))
        tel = f", al teléfono {b['telefono']}" if b["telefono"] > b["tel_origen"] else ""
        lineas.append(f"Puente paso {b['de'] + 1} → paso {b['a'] + 1}: {res}, {como}{tel}.")
    return lineas


def audio_silencio(segundos: int = 3) -> bytes:
    """WAV mudo (8 kHz, 16 bits, mono) para el IVR mudo: EstaQ pide un audio en el tipo Audio."""
    import struct
    datos = b"\x00\x00" * 8000 * segundos
    return (b"RIFF" + struct.pack("<I", 36 + len(datos)) + b"WAVEfmt "
            + struct.pack("<IHHIIHH", 16, 1, 1, 8000, 16000, 2, 16) + b"data" + struct.pack("<I", len(datos)) + datos)
