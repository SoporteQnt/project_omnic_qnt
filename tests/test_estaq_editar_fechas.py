"""
Pruebas de «Cambiar fechas y horario» de una campaña de EstaQ (services/estaq_service.py:
leer_formulario_edicion, campos_con_fechas, EstaqClient.cambiar_fechas). Sin red: el formulario es
una copia reducida del de EstaQ (Campanna_Nueva.php?usuEdit=ID, revisado en #181559 el 07/12/2026)
y la sesión es falsa. Correr: python -m unittest tests.test_estaq_editar_fechas -v
"""
import re
import unittest

from services import estaq_service as es


def pagina(dia_final="2026-12-07", hora_final="19:00:00", wp="0", cola_primera="9075"):
    # Como EstaQ: el valor actual de cada <select> es la PRIMERA opción y sin «selected».
    return f"""<html><body><div class="modal"><input name="Fuera" value="x"></div>
<form id="Empleados" name="Empleados" method="post" action="Campanna_Nueva.php" enctype="multipart/form-data">
 <input type="hidden" name="Codigo" value="181559">
 <input type="text" name="Nombre" value="OMNIC CONT AVALO ANALI 2 - 07 DIC">
 <select name="Tipo"><option value="Predictivo">Predictivo</option><option value="Extension">Extension</option><option value="Predictivo">Predictivo</option></select>
 <input type="date" name="DiaInicio" value="2026-12-07"><input type="date" name="DiaFinal" value="{dia_final}">
 <input type="time" name="HoraInicio" value="09:38:00"><input type="time" name="HoraFinal" value="{hora_final}">
 <input type="number" name="Factor" value="1"><input type="number" name="NroPasadas" value="4">
 <input type="checkbox" name="EstadoRemarcar1" checked><input type="checkbox" name="EstadoRemarcar2">
 <select name="ModoAvanceRegistro"><option value="CALIFICAR_ANTES" selected>Calificar</option><option value="REEMPLAZAR">Reemplazar</option></select>
 <input type="radio" name="ModoSiguiente" value="base_cargada"><input type="radio" name="ModoSiguiente" value="por_estados">
 <textarea name="MensajeSaludo">Hola &amp; bienvenido</textarea>
 <select name="ColaDestino"><option value="{cola_primera}">AVALOGIC</option><option value="1">Otra</option><option value="9075">AVALOGIC</option></select>
 <select name="WPDesde"><option value="{wp}">-</option><option value="573102045950">573102045950</option></select>
 <select name="WPDestino"><option value="">Seleccione</option></select>
 <input type="file" name="AudioInicial"><input type="file" name="AudioIVR">
 <input type="text" name="Bloqueado" value="no" disabled>
 <input type="submit" name="Envio" value="Guardar">
</form></body></html>"""


class LeerFormulario(unittest.TestCase):
    def test_como_lo_enviaria_el_navegador(self):
        f = es.leer_formulario_edicion(pagina())
        v = f["valores"]
        self.assertEqual(f["codigo"], "181559")
        self.assertEqual(v["Tipo"], "Predictivo")              # primera opción, sin «selected»
        self.assertEqual(v["ColaDestino"], "9075")
        self.assertEqual(v["ModoAvanceRegistro"], "CALIFICAR_ANTES")   # la «selected» si la hay
        self.assertEqual(v["EstadoRemarcar1"], "on")
        self.assertNotIn("EstadoRemarcar2", v)                  # sin marcar no se envía
        self.assertNotIn("ModoSiguiente", v)
        self.assertEqual(v["MensajeSaludo"], "Hola & bienvenido")
        self.assertEqual(v["Envio"], "Guardar")
        self.assertNotIn("Fuera", v)                            # fuera del <form>
        self.assertNotIn("Bloqueado", v)                        # disabled
        self.assertEqual(f["archivos"], ["AudioInicial", "AudioIVR"])

    def test_no_es_el_formulario(self):
        with self.assertRaises(es.EstaqError):
            es.leer_formulario_edicion("<html>Inicie sesión</html>")

    def test_solo_cambian_fechas_y_horas(self):
        f = es.leer_formulario_edicion(pagina())
        nuevos = es.campos_con_fechas(f, "2026-12-07", "2026-12-31", "09:38", "19:00")
        cambios = {n: v for (n, v), (_, viejo) in zip(nuevos, f["campos"]) if v != viejo}
        self.assertEqual(cambios, {"DiaFinal": "2026-12-31"})
        self.assertEqual([n for n, _ in nuevos], [n for n, _ in f["campos"]])

    def test_datos_que_no_sirven(self):
        f = es.leer_formulario_edicion(pagina())
        for args in (("2026-12-07", "2026-12-01", "08:00", "19:00"), ("2026-13-01", "2026-12-31", "08:00", "19:00"),
                     ("2026-12-07", "2026-12-31", "19:00", "08:00"), ("2026-12-07", "2026-12-31", "8", "19:00")):
            with self.assertRaises(ValueError, msg=args):
                es.campos_con_fechas(f, *args)

    def test_whatsapp_o_otra_campana_no_se_edita(self):
        self.assertIsNone(es.motivo_no_editar_fechas(es.leer_formulario_edicion(pagina()), "181559"))
        self.assertIn("WhatsApp", es.motivo_no_editar_fechas(es.leer_formulario_edicion(pagina(wp="573102045950")), "181559"))
        self.assertIn("otra campaña", es.motivo_no_editar_fechas(es.leer_formulario_edicion(pagina()), "181560"))


class _Resp:
    def __init__(self, texto, status=200):
        self.status_code, self.text, self.content = status, texto, texto.encode("utf-8")


class _SesionFalsa:
    """EstaQ falso: guarda lo que llega por POST y lo devuelve en el siguiente GET."""

    def __init__(self, cambia_cola=False, ignora=False):
        self.estado = {"dia_final": "2026-12-07", "hora_final": "19:00:00", "cola": "9075"}
        self.cambia_cola, self.ignora, self.posts = cambia_cola, ignora, []

    def get(self, url, timeout=None):
        return _Resp(pagina(self.estado["dia_final"], self.estado["hora_final"], cola_primera=self.estado["cola"]))

    def post(self, url, files=None, headers=None, timeout=None):
        self.posts.append((url, files, headers))
        if not self.ignora:
            datos = {n: v[1] for n, v in files if v[0] is None}
            self.estado.update(dia_final=datos["DiaFinal"], hora_final=datos["HoraFinal"])
            if self.cambia_cola:
                self.estado["cola"] = "1"
        return _Resp("<html>ok</html>")


def cliente(sesion):
    c = es.EstaqClient.__new__(es.EstaqClient)
    c.session, c.base = sesion, "https://estaq.falso"
    c._url = lambda ruta: f"{c.base}/{ruta}"
    c._asegurar_login = lambda: None
    c._mensaje_respuesta = lambda texto: ""
    return c


class CambiarFechas(unittest.TestCase):
    def test_guarda_y_comprueba(self):
        s = _SesionFalsa()
        r = cliente(s).cambiar_fechas("181559", "2026-12-07", "2026-12-31", "09:38", "18:00")
        self.assertEqual(r["despues"]["DiaFinal"], "2026-12-31")
        self.assertEqual(r["despues"]["HoraFinal"], "18:00:00")
        self.assertEqual(r["antes"]["DiaFinal"], "2026-12-07")
        self.assertEqual(r["otros_cambios"], [])
        url, files, headers = s.posts[0]
        self.assertTrue(url.endswith("/Campanna_Nueva.php"))
        enviados = {n: v[1] for n, v in files if v[0] is None}
        self.assertEqual(enviados["Codigo"], "181559")
        self.assertEqual(enviados["ColaDestino"], "9075")
        self.assertEqual(enviados["Tipo"], "Predictivo")
        self.assertEqual([n for n, v in files if v[0] == ""], ["AudioInicial", "AudioIVR"])   # audios vacíos
        self.assertIn("usuEdit=181559", headers["Referer"])

    def test_avisa_si_cambio_otra_cosa(self):
        r = cliente(_SesionFalsa(cambia_cola=True)).cambiar_fechas("181559", "2026-12-07", "2026-12-31", "09:38", "19:00")
        self.assertEqual(r["otros_cambios"], [("ColaDestino", "9075", "1")])

    def test_si_estaq_no_guardo_falla(self):
        with self.assertRaises(es.EstaqError):
            cliente(_SesionFalsa(ignora=True)).cambiar_fechas("181559", "2026-12-07", "2026-12-31", "09:38", "19:00")

    def test_datos_malos_no_envian_nada(self):
        s = _SesionFalsa()
        with self.assertRaises(ValueError):
            cliente(s).cambiar_fechas("181559", "2026-12-31", "2026-12-07", "09:38", "19:00")
        self.assertEqual(s.posts, [])


if __name__ == "__main__":
    unittest.main()
