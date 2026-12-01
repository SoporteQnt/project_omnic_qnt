"""
Revisión de la configuración de los predictivos de EstaQ para Marcador › En vivo
(bcrodriguez 01/12/2026: «que en En vivo aparezca una alerta si algo se llega a cargar mal: número de
vueltas siempre 4, remarcado cada 5 minutos y estos estados, para los predictivos; la alerta solo
después de 15 minutos de haber cargado la base»).

Cómo debe ir todo predictivo:
  - 4 vueltas (NroPasadas): el total se lee del listado («reintentos» hechas / total); la página de
    edición de EstaQ muestra las que QUEDAN (baja con cada pasada) y solo se usa si el listado no lo trae.
  - remarcado inmediato cada 5 minutos (TiempoRemarcar).
  - remarca Máquina contestadora, Ocupado, Ingreso cola y Contesta sin procesar (EstadoRemarcar 1, 3, 4, 5)
    y NO Desconectado ni Efectiva primer T2S (2, 6). «Marcado no contestado» EstaQ lo remarca siempre.
Así venían los predictivos de Analítica el 01/12/2026 (Juliana.Tique, Alison.Gomez).

Reglas puras: sin Flask, base de datos ni red. El listado y la página de edición llegan ya leídos
(services.estaq_service.leer_listado_campanas / leer_configuracion_campana). Pruebas:
tests/test_revision_predictivos.py.
"""
from datetime import datetime, timedelta

VUELTAS = 4
REMARCAR_MINUTOS = 5
ESTADOS = {1: "Máquina contestadora", 2: "Desconectado", 3: "Ocupado", 4: "Ingreso cola",
           5: "Contesta sin procesar", 6: "Efectiva primer T2S"}
ESTADOS_SI = (1, 3, 4, 5)
# La alerta sale cuando pasaron estos minutos desde que se cargó la base (antes se deja corregir).
MINUTOS_ESPERA = 15
# La página de edición de EstaQ tarda ~4,5 s por campaña (01/12/2026): no se lee en cada refresco.
RELEER_MAL_SEGUNDOS = 120     # una mal configurada: para quitar la alerta poco después de que la arreglen
RELEER_BIEN_SEGUNDOS = 1800   # una bien: por si alguien la cambia después
RELEER_ERROR_SEGUNDOS = 120
# Si En vivo no leyó el listado de hoy en estos minutos, los predictivos nuevos que aparezcan no se
# sabe cuándo se cargaron: se toma su hora de inicio (ver anotar_vistos).
HUECO_VISTO_MINUTOS = 10


def reglas() -> dict:
    """Lo acordado, para la página."""
    return {"vueltas": VUELTAS, "remarcar_minutos": REMARCAR_MINUTOS, "minutos_espera": MINUTOS_ESPERA,
            "remarcar_si": [ESTADOS[i] for i in ESTADOS_SI],
            "remarcar_no": [ESTADOS[i] for i in ESTADOS if i not in ESTADOS_SI]}


def campos_estaq() -> dict:
    """Los campos del formulario de EstaQ (Campanna_Nueva.php) de un predictivo como debe ir."""
    return {"NroPasadas": str(VUELTAS), "TiempoRemarcar": str(REMARCAR_MINUTOS),
            **{f"EstadoRemarcar{i}": ("on" if i in ESTADOS_SI else "") for i in ESTADOS}}


def se_revisa(c: dict, hoy: str) -> bool:
    """Predictivo con base cargada que marca o va a marcar hoy: no terminado, con registros y que
    empieza hoy o está en ejecución (los predictivos viejos pausados, como los «robot» de octubre, no).
    c: una campaña del listado de EstaQ; hoy: AAAA-MM-DD."""
    if c.get("tipo") != "Predictivo":
        return False
    estado = c.get("estado") or ""
    if estado.startswith("Terminada"):
        return False
    prog = c.get("progreso")
    if not prog or not prog[1]:
        return False
    return c.get("inicio") == hoy or estado == "En ejecución"


def _lista(nombres, conector="y") -> str:
    nombres = list(nombres)
    return nombres[0] if len(nombres) == 1 else ", ".join(nombres[:-1]) + f" {conector} " + nombres[-1]


def vueltas_de(c: dict, cfg: dict = None):
    """Vueltas configuradas: el total del listado; si no lo trae, las que quedan en la página de edición."""
    total = (c.get("reintentos") or [None, None])[1]
    if total is None and cfg:
        total = cfg.get("nro_pasadas")
    return total


def problemas(c: dict, cfg: dict = None) -> list:
    """Lo que el predictivo tiene distinto de lo acordado: [{"que", "texto"}] ([] = bien o sin datos).
    Sin cfg (la página de edición aún no se ha leído) solo se revisan las vueltas del listado."""
    salida = []
    total = vueltas_de(c, cfg)
    if total is not None and total != VUELTAS:
        salida.append({"que": "vueltas",
                       "texto": f"{total} {'vuelta' if total == 1 else 'vueltas'} (deben ser {VUELTAS})"})
    if cfg:
        t = cfg.get("tiempo_remarcar")
        if t != REMARCAR_MINUTOS:
            salida.append({"que": "remarcado", "texto": (f"remarca cada {t} min" if t else "sin remarcado inmediato")
                           + f" (debe ser cada {REMARCAR_MINUTOS} min)"})
        marcados = set(cfg.get("remarcar") or [])
        faltan = [ESTADOS[i] for i in ESTADOS_SI if i not in marcados]
        sobran = [ESTADOS[i] for i in sorted(marcados) if i in ESTADOS and i not in ESTADOS_SI]
        if faltan:
            salida.append({"que": "estados", "texto": "no remarca " + _lista(faltan, "ni")})
        if sobran:
            salida.append({"que": "estados", "texto": "remarca " + _lista(sobran) + " (no debe)"})
    return salida


def inicio_campana(c: dict):
    """Fecha y hora de inicio del listado (inicio + primera hora del horario), o None."""
    try:
        hora = (c.get("horario") or "").split("-")[0].strip()[:5] or "00:00"
        return datetime.strptime(f"{c.get('inicio')} {hora}", "%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return None


def hora_carga(c: dict, cargue: datetime = None, visto: datetime = None):
    """(cuándo se cargó la base, de dónde sale): el primer cargue de hoy desde este Omnic; si no, la
    primera vez que En vivo la vio con registros; si no, su hora de inicio en EstaQ."""
    if cargue:
        return cargue, "cargue"
    if visto:
        return visto, "visto"
    return inicio_campana(c), "inicio"


def revisar(c: dict, cfg: dict, ahora: datetime, cargue: datetime = None, visto: datetime = None) -> dict:
    """La revisión de un predictivo (que ya pasó se_revisa) para En vivo:
      {"estado": "bien" | "mal" | "leyendo", "problemas", "alerta" (mal y ya pasaron MINUTOS_ESPERA desde
       la carga), "cargada" (HH:MM), "fuente", "alerta_desde" (HH:MM)}.
    "leyendo" = aún no se leyó su página de edición y las vueltas del listado están bien."""
    lista = problemas(c, cfg)
    carga, fuente = hora_carga(c, cargue, visto)
    desde = carga + timedelta(minutes=MINUTOS_ESPERA) if carga else None
    estado = "mal" if lista else ("bien" if cfg else "leyendo")
    return {"estado": estado, "problemas": lista,
            "alerta": bool(lista) and (desde is None or ahora >= desde),
            "cargada": carga.strftime("%H:%M") if carga else "", "fuente": fuente,
            "alerta_desde": desde.strftime("%H:%M") if desde else ""}


def anotar_vistos(vistos: dict, ultima, campanas: list, ahora: datetime, hoy: str):
    """Anota en vistos {id: datetime | None} la primera vez que este Omnic vio cada predictivo de hoy
    con registros. Si la lectura anterior del listado fue hace más de HUECO_VISTO_MINUTOS (o es la
    primera desde que arrancó), los nuevos quedan en None: no se sabe cuándo se cargaron. Devuelve la
    hora de esta lectura (la nueva `ultima`)."""
    seguido = ultima is not None and ahora - ultima <= timedelta(minutes=HUECO_VISTO_MINUTOS)
    for c in campanas:
        if c.get("id") not in vistos and se_revisa(c, hoy):
            vistos[c["id"]] = ahora if seguido else None
    return ahora


def por_leer(campanas: list, hoy: str, leidas: dict, ahora_ts: float) -> list:
    """IDs de los predictivos cuya página de edición toca leer, en orden: nunca leídos, luego los mal
    configurados o con error (cada RELEER_MAL_SEGUNDOS) y los bien (cada RELEER_BIEN_SEGUNDOS); dentro
    de cada grupo, primero los que están en ejecución.
    leidas: {id: (time.time() de la lectura, cfg o None, error)}."""
    grupos = []
    for c in campanas:
        if not se_revisa(c, hoy):
            continue
        l = leidas.get(c["id"])
        if not l:
            grupo = 0
        else:
            ts, cfg, error = l
            edad = ahora_ts - ts
            if error or not cfg:
                grupo = 1 if edad >= RELEER_ERROR_SEGUNDOS else None
            elif problemas(c, cfg):
                grupo = 1 if edad >= RELEER_MAL_SEGUNDOS else None
            else:
                grupo = 2 if edad >= RELEER_BIEN_SEGUNDOS else None
        if grupo is not None:
            grupos.append((grupo, 0 if c.get("estado") == "En ejecución" else 1, c["id"]))
    return [cid for _, _, cid in sorted(grupos)]
