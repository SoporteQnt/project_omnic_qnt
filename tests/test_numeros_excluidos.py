"""
Números que Omnic quita siempre (numeros_excluidos.py): entran en la lista de tutelas de las cargas
(Wolkvox, IVR, puente) y en la lista negra de los SMS aunque no estén en BigQuery.

    python -m unittest tests.test_numeros_excluidos -v

Sin red: BigQuery es un cliente falso que devuelve una lista de tutelas vacía.
"""
import os
import sys
import unittest

import pandas as pd

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:
    sys.path.insert(0, RAIZ)

import numeros_excluidos  # noqa: E402
import wolkvox_filtros as wf  # noqa: E402
from services import sms_service  # noqa: E402

EXCLUIDO = "3128945992"


class _Resultado:
    def __init__(self, filas):
        self._filas = filas

    def to_dataframe(self):
        return pd.DataFrame({"telefono": [f["telefono"] for f in self._filas]})

    def result(self):
        return [type("Fila", (), f)() for f in self._filas]


class _ClienteFalso:
    """BigQuery sin tutelas: lo que se bloquee sale de numeros_excluidos."""
    def query(self, *_a, **_k):
        return _Resultado([])


class NumerosExcluidos(unittest.TestCase):
    def test_esta_en_la_lista(self):
        self.assertIn(EXCLUIDO, numeros_excluidos.telefonos())

    def test_cargas_ivr_y_wolkvox(self):
        lista = wf.cargar_blacklist_tutelas(_ClienteFalso())
        self.assertIn(EXCLUIDO, lista)
        self.assertIn("57" + EXCLUIDO, lista)
        self.assertTrue(wf.telefono_bloqueado(EXCLUIDO, lista))
        self.assertTrue(wf.telefono_bloqueado("9157" + EXCLUIDO, lista))   # con prefijo de marcación
        self.assertFalse(wf.telefono_bloqueado("3001234567", lista))

    def test_sms(self):
        bloqueados = sms_service.verificar_lista_negra(_ClienteFalso(), ["57" + EXCLUIDO, "3001234567", EXCLUIDO])
        self.assertEqual(bloqueados, {"57" + EXCLUIDO, EXCLUIDO})


if __name__ == "__main__":
    unittest.main()
