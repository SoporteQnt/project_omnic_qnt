"""
Crea una campaña en EstaQ imitando el formulario "Nueva campaña".

Uso:
  py -m pip install requests
  (usuario y clave se leen de la sección "estaq" de config.json)

  py MANTENIMIENTO.PY descubrir   -> muestra los campos y el "action" de los formularios
  py MANTENIMIENTO.PY crear       -> inicia sesión y crea la campaña
"""
import html
import os
import re
import sys
from html.parser import HTMLParser

import requests

BASE = "https://estaqueue.udpsa.com"
LOGIN_PAGE = f"{BASE}/Login.php"
CAMPANA_PAGE = f"{BASE}/Campanna_Nueva.php"
LISTADO_PAGE = f"{BASE}/Campanna_Listado.php"

# --- Credenciales: sección "estaq" de config.json (o ESTAQ_USER / ESTAQ_PASS) --
from services.estaq_service import get_estaq_config

_cfg = get_estaq_config()
USUARIO = _cfg["usuario"]
CLAVE = _cfg["clave"]
CODIGO_2FA = _cfg["codigo_2fa"]

# --- Valores obtenidos con "descubrir" -----------------------------------
LOGIN_POST_URL = f"{BASE}/LoginAction.php"       # action real del formulario de login
CAMPANA_POST_URL = f"{BASE}/Campanna_Nueva.php"  # el "action" del formulario de campaña
CAMPO_USUARIO = "username"
CAMPO_CLAVE = "psPassword"
CAMPO_2FA = "2FA"
EXTRA_LOGIN = {"psRefer": ""}
# -------------------------------------------------------------------------

CAMPOS_TEXTO = {
    "Nombre": "PRUEBA API2323",
    "Tipo": "Audio",
    "DiaInicio": "2026-10-02",
    "DiaFinal": "2026-10-02",
    "HoraInicio": "",
    "HoraFinal": "",
    "Factor": "1",
    "NroPasadas": "1",
    "TiempoRemarcar": "1",
    "TiempoDial": "25",
    "URL_Adminfo": "https://bpm.qnt.com.co/Web/Management/GetInfoContact.aspx?id=",
    "VersionAdminfo": "",
    "AsignadaXAgente": "",
    "TipoMarcador": "Automatico",
    "SubTipo": "AMBAS",
    "RespConsecutivo": "",
    "ModoAvanceRegistro": "CALIFICAR_ANTES",
    "DetectaBuzon": "SI",
    "Siguiente": "",
    "Guion": "",
    "CodGuion": "0",
    "MensajeSaludo": "",
    "Prompt": "",
    "TipoBot": "cobranza",
    "TipoVoz": "Masculino",
    "Area": "0",
    "ExtensionDestino": "",
    "ColaDestino": "",
    "WPDesde": "",
    "WPDestino": "",
    **{f"NameResp{c}": "" for c in "0123456789A"},
    "Envio": "Guardar",
}

# Ruta local a cada audio, o None para enviarlo vacío (como hace el navegador).
AUDIOS = {
    "AudioInicial": None,
    "AudioInicial2": None,
    "AudioInicial3": None,
    "AudioIVR": None,
    "AudioPregunta": None,
    "AudioInvalido": None,
    "AudioFinal": None,
}


class FormParser(HTMLParser):
    """Lista formularios: método, action y nombres de inputs/selects/textareas."""

    def __init__(self):
        super().__init__()
        self.forms = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.forms.append({"action": a.get("action"), "method": a.get("method"),
                               "enctype": a.get("enctype"), "campos": []})
        elif tag in ("input", "select", "textarea") and self.forms and a.get("name"):
            self.forms[-1]["campos"].append((a.get("name"), a.get("type", tag), a.get("value", "")))


def mostrar_formularios(session, url):
    r = session.get(url, timeout=30)
    print(f"\n=== {url}  (final: {r.url}, status {r.status_code})")
    p = FormParser()
    p.feed(r.text)
    if not p.forms:
        print("  (sin formularios en el HTML)")
    for i, f in enumerate(p.forms):
        print(f"  Formulario {i}: method={f['method']} action={f['action']} enctype={f['enctype']}")
        for nombre, tipo, valor in f["campos"]:
            v = "" if tipo == "password" else valor
            print(f"    - {nombre:25} type={tipo:10} value={v!r}")


def login(session):
    user, clave = USUARIO, CLAVE
    if not user or not clave:
        sys.exit("Llena USUARIO y CLAVE al inicio del archivo.")
    session.get(LOGIN_PAGE, timeout=30)  # obtiene PHPSESSID inicial
    datos = {CAMPO_USUARIO: user, CAMPO_CLAVE: clave,
             CAMPO_2FA: CODIGO_2FA, **EXTRA_LOGIN}
    r = session.post(LOGIN_POST_URL, data=datos, headers={"Referer": LOGIN_PAGE}, timeout=30)
    if r.url.endswith("/Login.php") or 'type="password"' in r.text:
        sys.exit("El login parece haber fallado. Revisa CAMPO_USUARIO/CAMPO_CLAVE con 'descubrir'.")
    print("Login OK")


def crear_campana(session):
    partes = [(k, (None, v)) for k, v in CAMPOS_TEXTO.items()]
    abiertos = []
    for campo, ruta in AUDIOS.items():
        if ruta:
            fh = open(ruta, "rb")
            abiertos.append(fh)
            partes.append((campo, (os.path.basename(ruta), fh, "audio/wav")))
        else:
            partes.append((campo, ("", b"", "application/octet-stream")))
    try:
        r = session.post(CAMPANA_POST_URL, files=partes,
                         headers={"Referer": CAMPANA_PAGE}, timeout=120)
    finally:
        for fh in abiertos:
            fh.close()
    if r.status_code != 200:
        sys.exit(f"Error al crear la campaña: status {r.status_code}")
    ids = buscar_campanas(session, CAMPOS_TEXTO["Nombre"])
    if ids:
        print(f"Campaña '{CAMPOS_TEXTO['Nombre']}' creada. ID(s) con ese nombre: {', '.join(ids)}")
    else:
        print("El servidor respondió 200 pero la campaña no aparece en el listado. Revísala en la web.")


def buscar_campanas(session, nombre):
    """Devuelve los IDs (#123456) de las campañas cuyo nombre es exactamente `nombre`."""
    r = session.get(LISTADO_PAGE, timeout=60)
    ids = []
    for fila in re.findall(r"<tr[^>]*>(.*?)</tr>", r.text, re.S | re.I):
        celdas = [html.unescape(c).strip() for c in re.split(r"<[^>]+>", fila)]
        celdas = [c for c in celdas if c]
        if nombre in celdas:
            ids += [c for c in celdas if re.fullmatch(r"#\d+", c)]
    return ids


if __name__ == "__main__":
    accion = sys.argv[1] if len(sys.argv) > 1 else "crear"
    s = requests.Session()
    s.headers["User-Agent"] = "Mozilla/5.0"
    if accion == "descubrir":
        mostrar_formularios(s, LOGIN_PAGE)
        login(s)
        mostrar_formularios(s, CAMPANA_PAGE)
    elif accion == "crear":
        login(s)
        if buscar_campanas(s, CAMPOS_TEXTO["Nombre"]):
            sys.exit(f"Ya existe una campaña llamada '{CAMPOS_TEXTO['Nombre']}'. Cambia 'Nombre' para no duplicarla.")
        crear_campana(s)
    else:
        sys.exit("Uso: py MANTENIMIENTO.PY descubrir | crear")