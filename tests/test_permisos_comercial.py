"""Comercial ve Marcador › En vivo y Seguimiento de procesos (solo GET); sus acciones siguen
siendo de Admin y Analítica no cambia (usuarios.VISIBLES_COMERCIAL, jcdelgadillo 18/12/2026)."""
import unittest

import usuarios as u


class PermisosComercial(unittest.TestCase):
    def test_ve_en_vivo_y_seguimiento(self):
        for r in ("/ivr/campanas-estaq", "/api/ivr/estaq/campanas", "/api/ivr/estaq/campanas/1/resumen",
                  "/api/ivr/estaq/campanas/1/positivos", "/ivr/seguimiento", "/api/ivr/seguimiento/sms"):
            self.assertTrue(u.puede("comercial", r, "GET"), r)
            self.assertFalse(u.puede("analitica", r, "GET"), r)

    def test_no_mueve_estaq(self):
        for r in ("/api/ivr/estaq/campanas/1/accion", "/api/ivr/estaq/campanas/1/fechas"):
            self.assertFalse(u.puede("comercial", r, "POST"), r)
            self.assertTrue(u.puede("admin", r, "POST"), r)

    def test_lo_demas_sigue_bloqueado(self):
        for r in ("/ivr/censo", "/ivr/puente", "/ivr/campanas", "/licuadora", "/usuarios"):
            self.assertFalse(u.puede("comercial", r, "GET"), r)


if __name__ == "__main__":
    unittest.main()
