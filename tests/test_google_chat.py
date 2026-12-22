import unittest

import google_chat as gc

URL = "https://chat.googleapis.com/v1/spaces/ABC123/messages?key=k&token=t"


class _Resp:
    def __init__(self, code=200, datos=None, text=""):
        self.status_code, self._d, self.text = code, datos or {}, text

    def json(self):
        return self._d


class _Post:
    def __init__(self, resp):
        self.resp, self.llamadas = resp, []

    def __call__(self, url, json=None, timeout=None):
        self.llamadas.append((url, json))
        return self.resp


def _config(activo=True, url=URL):
    return {"google_chat": {"activo": activo, "espacios": {"tmo": url}}}


class TestGoogleChat(unittest.TestCase):
    def test_envia_texto(self):
        p = _Post(_Resp(200, {"name": "spaces/ABC123/messages/x"}))
        r = gc.enviar(_config(), "tmo", "Hola", post=p, environ={})
        self.assertTrue(r["enviado"])
        self.assertEqual(p.llamadas, [(URL, {"text": "Hola"})])

    def test_inactivo_no_envia(self):
        p = _Post(_Resp())
        r = gc.enviar(_config(activo=False), "tmo", "Hola", post=p, environ={})
        self.assertFalse(r["enviado"])
        self.assertEqual(p.llamadas, [])

    def test_forzar_envia_aunque_inactivo(self):
        p = _Post(_Resp())
        self.assertTrue(gc.enviar(_config(activo=False), "tmo", "Hola", post=p, environ={}, forzar=True)["enviado"])

    def test_copia_prueba_nunca_envia(self):
        p = _Post(_Resp())
        with self.assertRaises(gc.ErrorGoogleChat):
            gc.enviar(_config(), "tmo", "Hola", post=p, environ={"WOLKVOX_COPIA_PRUEBA": "1"}, forzar=True)
        self.assertEqual(p.llamadas, [])

    def test_sin_webhook_o_url_rara(self):
        for cfg in (_config(url=""), _config(url="https://example.com/x")):
            with self.assertRaises(gc.ErrorGoogleChat):
                gc.enviar(cfg, "tmo", "Hola", post=_Post(_Resp()), environ={})

    def test_error_de_google_no_reintenta(self):
        p = _Post(_Resp(400, text="bad"))
        with self.assertRaises(gc.ErrorGoogleChat):
            gc.enviar(_config(), "tmo", "Hola", post=p, environ={})
        self.assertEqual(len(p.llamadas), 1)

    def test_vacio_y_largo(self):
        with self.assertRaises(gc.ErrorGoogleChat):
            gc.cuerpo("  ")
        self.assertEqual(len(gc.cuerpo("x" * 9000)["text"]), gc.MAX_TEXTO)

    def test_no_importa_backend(self):
        import sys
        sys.modules.pop("backend", None)
        gc.enviar(_config(), "tmo", "Hola", post=_Post(_Resp()), environ={})
        self.assertNotIn("backend", sys.modules)

    def test_tarjeta(self):
        m = gc.cuerpo("", {"id": "tmo", "header": {"title": "TMO"}, "sections": []})
        self.assertNotIn("text", m)
        self.assertEqual(m["cardsV2"], [{"cardId": "tmo", "card": {"header": {"title": "TMO"}, "sections": []}}])

    def test_menciones_e_id(self):
        self.assertEqual(gc.mencion_todos(), "<users/all>")
        self.assertEqual(gc.mencion(123), "<users/123>")
        self.assertEqual(gc.id_espacio(URL), "ABC123")


if __name__ == "__main__":
    unittest.main()
