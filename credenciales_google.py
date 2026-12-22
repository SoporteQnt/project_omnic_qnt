"""
credenciales_google.py — Con qué cuenta entra Omnic a BigQuery (jcdelgadillo 22/12/2026).

Orden: 1) config/google_usuario.json (sesión de una persona de QNT, temporal mientras IT entrega
otra cuenta de servicio) y 2) config/google_key.json (cuenta de servicio). Sin el primer archivo todo
funciona como antes; para volver a la cuenta de servicio se borra o renombra y se reinicia la app.

  python credenciales_google.py --login    abre el navegador y guarda la sesión
  python credenciales_google.py --probar   revisa los permisos de esa sesión; no toca datos reales

El archivo es una credencial: no se sube a git ni se comparte. Solo permite BigQuery (ni Drive ni correo).
"""
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROYECTO = "capable-arbor-209819"
CONFIG = Path(__file__).resolve().parent / "config"
ARCHIVO_USUARIO = CONFIG / "google_usuario.json"
ALCANCES = ["https://www.googleapis.com/auth/bigquery"]


def credenciales_usuario(archivo=None):
    """Credenciales de la persona, o None si no hay sesión guardada. Un archivo dañado lanza ValueError:
    no se pasa en silencio a la cuenta de servicio."""
    archivo = Path(archivo or ARCHIVO_USUARIO)
    if not archivo.exists():
        return None
    from google.oauth2.credentials import Credentials
    return Credentials.from_authorized_user_info(json.loads(archivo.read_text(encoding="utf-8")), ALCANCES)


def iniciar_sesion(archivo=None):
    """Abre el navegador y guarda la sesión. Devuelve el correo con el que se entró."""
    import pydata_google_auth
    from google.cloud import bigquery
    archivo = Path(archivo or ARCHIVO_USUARIO)
    creds = pydata_google_auth.get_user_credentials(ALCANCES, credentials_cache=pydata_google_auth.cache.NOOP)
    if not creds.refresh_token:
        raise RuntimeError("Google no entregó una sesión renovable; quita el permiso en "
                           "myaccount.google.com/connections y repite --login.")
    # Se prueba antes de guardar: así una cuenta equivocada nunca queda en uso.
    correo = _correo(bigquery.Client(project=PROYECTO, credentials=creds))
    if not correo.endswith("@qnt.com.co"):
        raise RuntimeError(f"Entraste con {correo}; debe ser la cuenta de QNT. No se guardó nada.")
    archivo.parent.mkdir(parents=True, exist_ok=True)
    temporal = archivo.with_suffix(".tmp")
    temporal.write_text(json.dumps({"type": "authorized_user", "client_id": creds.client_id,
                                    "client_secret": creds.client_secret, "refresh_token": creds.refresh_token}),
                        encoding="utf-8")
    os.replace(temporal, archivo)
    return correo


def _correo(client):
    return next(iter(client.query("SELECT SESSION_USER() u").result())).u


# Conjuntos que Omnic escribe y lee. Lista fija: IT pidió no consultar INFORMATION_SCHEMA (Joel 22/12/2026).
ESCRIBE = ("Temporal", "Mensajeria", "Campanas", "Operacion_Analitica", "Terceros", "volkvox2")
LEE = ("SalesForce", "MySql", "QNT_Comercial", "Tablas_Reporteria", "Tablas_Mensuales", "Whatsapp")
TABLAS_POR_CONJUNTO = 40


def usos_omnic(client):
    """[(tabla, escribe)]: hasta TABLAS_POR_CONJUNTO tablas de cada conjunto."""
    from itertools import islice
    usos = []
    for conjunto in ESCRIBE + LEE:
        for t in islice(client.list_tables(f"{PROYECTO}.{conjunto}"), TABLAS_POR_CONJUNTO):
            nombre = f"{PROYECTO}.{conjunto}.{t.table_id}"
            usos.append((nombre, False))
            if conjunto in ESCRIBE and t.table_type == "TABLE":
                usos.append((nombre, True))
    return usos


def conjuntos_sin_crear(client):
    """Conjuntos de ESCRIBE donde la cuenta no puede crear tablas (consulta en seco: no crea nada)."""
    from google.api_core.exceptions import Forbidden
    from google.cloud import bigquery
    faltan = []
    for conjunto in ESCRIBE:
        try:
            client.query(f"CREATE TABLE `{PROYECTO}.{conjunto}.zz_prueba_en_seco` (x INT64)",
                         job_config=bigquery.QueryJobConfig(dry_run=True), timeout=20)
        except Forbidden:
            faltan.append(conjunto)
    return faltan


def permisos_faltantes(client, usos):
    """[(tabla, qué falta)] para la cuenta de client. usos: [(tabla, escribe)]. Las tablas ya borradas se omiten.

    Todo con consultas en seco: no cuestan, no ejecutan nada y validan también lo que hay debajo de una
    vista. (test_iam_permissions no sirve: Google deja muy pocas por minuto y responde 429.)"""
    from google.api_core.exceptions import BadRequest, Forbidden, NotFound
    from google.cloud import bigquery

    def revisar(uso):
        tabla, escribe = uso
        try:
            sql = f"DELETE FROM `{tabla}` WHERE FALSE" if escribe else f"SELECT 1 FROM `{tabla}`"
            client.query(sql, job_config=bigquery.QueryJobConfig(dry_run=True), timeout=20)
        except (NotFound, BadRequest):   # borrada, o exige filtro de partición: no es falta de permiso
            return None
        except Forbidden:
            return (tabla, "escribir" if escribe else "leer")
        except Exception as e:
            return (tabla, f"no se pudo revisar: {type(e).__name__}: {str(e)[:120]}")
    with ThreadPoolExecutor(8) as ex:
        return [x for x in ex.map(revisar, usos) if x]


def probar():
    import uuid
    from google.cloud import bigquery
    creds = credenciales_usuario()
    if creds is None:
        print("No hay sesión guardada: corre primero  python credenciales_google.py --login")
        return 1
    c = bigquery.Client(project=PROYECTO, credentials=creds)
    print("Cuenta:", _correo(c))
    usos, sin_crear = usos_omnic(c), conjuntos_sin_crear(c)
    faltan = permisos_faltantes(c, usos)
    print(f"Tablas revisadas: {len(usos)} · sin permiso: {len(faltan)}")
    for tabla, permiso in faltan[:60]:
        print("  FALTA", tabla, permiso)
    print("Conjuntos donde no puede crear tablas:", ", ".join(sin_crear) or "ninguno")
    # Crear, escribir y borrar una tabla propia, que vence sola en 1 hora
    t = f"`{PROYECTO}.Temporal.Omnic_Prueba_Credencial_{uuid.uuid4().hex[:8]}`"
    c.query(f"CREATE TABLE {t} (x INT64) OPTIONS(expiration_timestamp="
            f"TIMESTAMP_ADD(CURRENT_TIMESTAMP(), INTERVAL 1 HOUR))").result()
    c.query(f"INSERT {t} VALUES (1)").result()
    c.query(f"DROP TABLE {t}").result()
    print("Crear, escribir y borrar en Temporal: OK")
    return 1 if faltan or sin_crear or not usos else 0


if __name__ == "__main__":
    if "--login" in sys.argv:
        print("Sesión guardada de", iniciar_sesion())
    elif "--probar" in sys.argv:
        sys.exit(probar())
    else:
        print(__doc__)
