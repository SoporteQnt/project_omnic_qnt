"""Reglas de la revisión de predictivos de En vivo (revision_predictivos.py) y el lector de la página de
edición de EstaQ (estaq_service.leer_configuracion_campana). Sin red ni Flask.

python -m unittest tests.test_revision_predictivos -v
"""
import unittest
from datetime import datetime

import revision_predictivos as rp
from services.estaq_service import EstaqError, TIPOS_MARCADO, leer_configuracion_campana

HOY = "2026-12-01"
AHORA = datetime(2026, 12, 1, 9, 0)
BIEN = {"tipo": "Predictivo", "nro_pasadas": 4, "tiempo_remarcar": 5, "remarcar": [1, 3, 4, 5]}


def camp(**k):
    base = {"id": "180571", "tipo": "Predictivo", "nombre": "PRUEBA", "creador": "Alguien", "inicio": HOY, "fin": HOY,
            "horario": "08:28:00 - 18:00:00", "estado": "En ejecución", "reintentos": [0, 4], "progreso": [10, 1447]}
    base.update(k)
    return base


def pagina(pasadas=4, remarcar_min=5, marcados=(1, 3, 4, 5), tipo="Predictivo"):
    cajas = "".join(f'<input class="form-check-input" type="checkbox" name="EstadoRemarcar{i}" id="EstadoRemarcar{i}" '
                    f'{"checked" if i in marcados else ""}/> Estado {i}' for i in range(1, 7))
    return (f'<select class="form-select" name="Tipo" id="Tipo" required><OPTION value="{tipo}">{tipo}</OPTION>'
            '<OPTION value="Audio">Audio</OPTION><OPTION value="Predictivo">Predictivo</OPTION></select>'
            '<input type="text" name="Nombre" value="PRUEBA"/>'
            f'<input type="number" name="NroPasadas" id="NroPasadas" value="{pasadas}" onchange="x"/>'
            f'<input type="number" name="TiempoRemarcar" id="TiempoRemarcar" value="{remarcar_min}"/>'
            '<input type="number" name="TiempoDial" value="25"/><input type="number" name="Factor" value="2"/>' + cajas)


class LectorEstaq(unittest.TestCase):
    def test_lee_la_pagina_de_edicion(self):
        cfg = leer_configuracion_campana(pagina(pasadas=4, remarcar_min=0, marcados=(1, 4, 5), tipo="ColaOpcion"))
        self.assertEqual((cfg["tipo"], cfg["nro_pasadas"], cfg["tiempo_remarcar"], cfg["remarcar"], cfg["factor"]),
                         ("ColaOpcion", 4, 0, [1, 4, 5], 2))

    def test_sin_formulario_es_error(self):
        with self.assertRaises(EstaqError):
            leer_configuracion_campana("<form><input type='password'></form>")

    def test_omnic_crea_los_predictivos_como_deben_ir(self):
        p = TIPOS_MARCADO["predictivo"]
        self.assertEqual((p["remarcar"], p["pasadas"], p["remarcar_min"]), ([1, 3, 4, 5], 4, 5))
        campos = rp.campos_estaq()
        self.assertEqual((campos["NroPasadas"], campos["TiempoRemarcar"], campos["EstadoRemarcar2"], campos["EstadoRemarcar3"]),
                         ("4", "5", "", "on"))


class Problemas(unittest.TestCase):
    def test_bien(self):
        self.assertEqual(rp.problemas(camp(), BIEN), [])

    def test_vueltas_del_listado_no_de_la_pagina(self):
        # La página de edición baja NroPasadas con cada pasada: el total es el del listado.
        self.assertEqual(rp.problemas(camp(reintentos=[2, 4]), {**BIEN, "nro_pasadas": 2}), [])
        textos = [p["texto"] for p in rp.problemas(camp(reintentos=[0, 1]), BIEN)]
        self.assertEqual(textos, ["1 vuelta (deben ser 4)"])
        # Sin vueltas en el listado, las de la página.
        self.assertEqual(len(rp.problemas(camp(reintentos=None), {**BIEN, "nro_pasadas": 2})), 1)

    def test_remarcado_y_estados(self):
        cfg = {**BIEN, "tiempo_remarcar": 0, "remarcar": [1, 2, 4, 5]}
        textos = [p["texto"] for p in rp.problemas(camp(), cfg)]
        self.assertEqual(textos, ["sin remarcado inmediato (debe ser cada 5 min)", "no remarca Ocupado",
                                  "remarca Desconectado (no debe)"])
        textos = [p["texto"] for p in rp.problemas(camp(), {**BIEN, "tiempo_remarcar": 1, "remarcar": [1]})]
        self.assertEqual(textos, ["remarca cada 1 min (debe ser cada 5 min)",
                                  "no remarca Ocupado, Ingreso cola ni Contesta sin procesar"])

    def test_sin_configuracion_solo_vueltas(self):
        self.assertEqual(rp.problemas(camp(), None), [])


class QueSeRevisa(unittest.TestCase):
    def test_predictivos_de_hoy_con_base(self):
        self.assertTrue(rp.se_revisa(camp(), HOY))
        self.assertTrue(rp.se_revisa(camp(estado="Programada"), HOY))
        self.assertFalse(rp.se_revisa(camp(tipo="Audio"), HOY))
        self.assertFalse(rp.se_revisa(camp(estado="Terminada"), HOY))
        self.assertFalse(rp.se_revisa(camp(progreso=None), HOY))
        self.assertFalse(rp.se_revisa(camp(progreso=[0, 0]), HOY))

    def test_viejos_solo_si_marcan(self):
        self.assertFalse(rp.se_revisa(camp(inicio="2026-10-07", fin="2026-12-31", estado="Pausada"), HOY))
        self.assertTrue(rp.se_revisa(camp(inicio="2026-10-07", fin="2026-12-31"), HOY))


class Alerta(unittest.TestCase):
    MAL = {**BIEN, "tiempo_remarcar": 0}

    def test_solo_despues_de_15_minutos(self):
        r = rp.revisar(camp(), self.MAL, datetime(2026, 12, 1, 8, 40), cargue=datetime(2026, 12, 1, 8, 30))
        self.assertEqual((r["estado"], r["alerta"], r["alerta_desde"], r["fuente"]), ("mal", False, "08:45", "cargue"))
        r = rp.revisar(camp(), self.MAL, datetime(2026, 12, 1, 8, 45), cargue=datetime(2026, 12, 1, 8, 30))
        self.assertTrue(r["alerta"])

    def test_sin_cargue_usa_visto_y_si_no_el_inicio(self):
        r = rp.revisar(camp(), self.MAL, AHORA, visto=datetime(2026, 12, 1, 8, 50))
        self.assertEqual((r["fuente"], r["alerta"]), ("visto", False))
        r = rp.revisar(camp(horario="08:28:00 - 18:00:00"), self.MAL, AHORA)
        self.assertEqual((r["fuente"], r["cargada"], r["alerta"]), ("inicio", "08:28", True))

    def test_bien_y_leyendo_no_alertan(self):
        self.assertEqual(rp.revisar(camp(), BIEN, AHORA)["estado"], "bien")
        r = rp.revisar(camp(), None, AHORA)
        self.assertEqual((r["estado"], r["alerta"]), ("leyendo", False))
        # Las vueltas se ven sin leer la página.
        self.assertTrue(rp.revisar(camp(reintentos=[0, 1]), None, AHORA)["alerta"])


class Vistos(unittest.TestCase):
    def test_al_arrancar_no_se_sabe_cuando_se_cargo(self):
        vistos = {}
        ultima = rp.anotar_vistos(vistos, None, [camp(id="1")], datetime(2026, 12, 1, 8, 0), HOY)
        self.assertEqual(vistos, {"1": None})
        rp.anotar_vistos(vistos, ultima, [camp(id="1"), camp(id="2")], datetime(2026, 12, 1, 8, 1), HOY)
        self.assertEqual(vistos, {"1": None, "2": datetime(2026, 12, 1, 8, 1)})

    def test_despues_de_un_hueco_tampoco(self):
        vistos = {}
        rp.anotar_vistos(vistos, datetime(2026, 12, 1, 8, 0), [camp(id="3")], datetime(2026, 12, 1, 9, 0), HOY)
        self.assertEqual(vistos, {"3": None})


class PorLeer(unittest.TestCase):
    def test_orden_y_tiempos(self):
        campanas = [camp(id="nuevo", estado="Programada"), camp(id="mal"), camp(id="bien"), camp(id="bien_viejo")]
        leidas = {"mal": (1900.0, {**BIEN, "tiempo_remarcar": 0}, ""), "bien": (1900.0, BIEN, ""),
                  "bien_viejo": (0.0, BIEN, "")}
        # Nunca leído primero; el mal a los 2 min; el bien a los 30 min.
        self.assertEqual(rp.por_leer(campanas, HOY, leidas, 2030.0), ["nuevo", "mal", "bien_viejo"])
        self.assertEqual(rp.por_leer(campanas, HOY, leidas, 1960.0), ["nuevo", "bien_viejo"])


if __name__ == "__main__":
    unittest.main()
