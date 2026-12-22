"""
Envío de SMS igual a Valoro (services/sms_service.enviar_sms_desde_filas), sin red:
Infobip, BigQuery, horario y copia de prueba se reemplazan por fakes.

    python -m unittest tests.test_envio_sms_valoro -v
"""
import json
import unittest
from unittest import mock

from services import sms_service as s

CONFIG = {"api_key": "k", "base_url": "https://x", "sender_id": "QNT", "batch_size": 2, "max_workers": 1}
FILAS = [
    {"celular": "3001111111", "Nombre": "Ana", "Id Mensaje": "viejo"},
    {"celular": "3002222222", "Nombre": "Luis"},
    {"celular": "3003333333", "Nombre": "Eva"},
]


def respuesta(lote, rechazar=()):
    return {"bulkId": "B1", "messages": [
        {"to": m["destinations"][0]["to"], "messageId": "M" + m["destinations"][0]["to"][-4:],
         "status": {"groupName": "REJECTED" if m["destinations"][0]["to"][-10:] in rechazar else "PENDING",
                    "name": "REJECTED_NOT_ENOUGH_CREDITS"}} for m in lote]}


class EnvioSms(unittest.TestCase):
    def setUp(self):
        self.lotes = []
        self.log = []
        parches = [
            mock.patch("modo_prueba.es_copia_prueba", return_value=False),
            mock.patch("horario_contacto.motivo_fuera_de_horario", return_value=None),
            mock.patch.object(s, "verificar_lista_negra", return_value=set()),
            mock.patch.object(s, "verificar_duplicados", return_value=set()),
            mock.patch.object(s, "_guardar_bulkids_txt"),
            mock.patch.object(s, "guardar_sms_log", side_effect=self._log),
            mock.patch("senuelos.leer_config", return_value={}),  # no leer el config.json real
        ]
        for p in parches:
            p.start()
            self.addCleanup(p.stop)

    def _log(self, client, items, **kw):
        self.log.extend(items)
        self.log_kw = kw
        return {"total": len(items), "guardados": len(items), "errores": []}

    def enviar(self, rechazar=(), fallar_lote=None, **kw):
        def enviar_lote(_self, lote):
            self.lotes.append(lote)
            if fallar_lote is not None and len(self.lotes) - 1 == fallar_lote:
                raise s.SmsServiceError("Infobip no respondió a tiempo")
            return respuesta(lote, rechazar)
        with mock.patch.object(s.InfobipSenderV2, "enviar_lote", enviar_lote):
            return s.enviar_sms_desde_filas(FILAS, "Hola {{Nombre}}", CONFIG, client=object(), **kw)

    def test_ids_en_callback_y_campaign_reference(self):
        self.enviar(id_mensaje="MSG7", id_campana="CAMP9")
        m = self.lotes[0][0]
        datos = json.loads(m["callbackData"])
        self.assertEqual(list(datos)[:2], ["Id Campaña", "Id Mensaje"])
        self.assertEqual(datos["Id Mensaje"], "MSG7")  # reemplaza el de la consulta
        self.assertEqual(m["campaignReferenceId"], "CAMP9")

    def test_flash_va_a_infobip_y_a_smslog(self):
        self.enviar(flash=True)
        self.assertTrue(all(m.get("flash") is True for lote in self.lotes for m in lote))
        self.assertIs(self.log_kw.get("flash"), True)

    def test_normal_no_lleva_flash(self):
        self.enviar()
        self.assertNotIn("flash", self.lotes[0][0])
        self.assertIs(self.log_kw.get("flash"), False)

    def test_sin_id_campana_no_va_campaign_reference(self):
        self.enviar()
        self.assertNotIn("campaignReferenceId", self.lotes[0][0])

    def test_callback_largo_queda_json_valido_y_conserva_ids(self):
        fila = {"celular": "1", **{f"col{i}": "x" * 100 for i in range(80)}}
        texto = s.callback_data(fila, "M", "C")
        self.assertLessEqual(len(texto), 4000)
        datos = json.loads(texto)
        self.assertEqual(datos["Id Mensaje"], "M")
        self.assertEqual(datos["Id Campaña"], "C")

    def test_rechazados_no_cuentan_ni_van_a_smslog(self):
        r = self.enviar(rechazar={"3002222222"})
        self.assertEqual(r["enviados"], 2)
        self.assertEqual(r["fallidos"], 1)
        self.assertEqual(r["rechazos"], {"REJECTED_NOT_ENOUGH_CREDITS": 1})
        self.assertIn("sin saldo", r["message"])
        self.assertNotIn("573002222222", [i["phone"] for i in self.log])

    def test_lote_que_no_salio_no_va_a_smslog(self):
        r = self.enviar(fallar_lote=0)  # lotes de 2: el primero falla
        self.assertEqual(r["enviados"], 1)
        self.assertEqual(r["lotes_fallidos"], 1)
        self.assertEqual([i["phone"] for i in self.log], ["573003333333"])

    def test_numeros_de_control_no_cuentan(self):
        config = {**CONFIG, "numeros_control": [{"telefono": "3009999999", "nombre": "Control"}]}
        with mock.patch.object(s.InfobipSenderV2, "enviar_lote", lambda _s, lote: respuesta(lote)):
            r = s.enviar_sms_desde_filas(FILAS, "Hola {{Nombre}}", config, client=object())
        self.assertEqual(r["total_preparados"], 3)
        self.assertEqual(r["enviados"], 3)
        self.assertEqual(r["fallidos"], 0)

    def test_fuera_de_horario_no_llama_a_infobip(self):
        with mock.patch("horario_contacto.motivo_fuera_de_horario", return_value="Fuera del horario"):
            with self.assertRaises(s.SmsServiceError):
                self.enviar()
        self.assertEqual(self.lotes, [])

    def test_copia_de_prueba_no_envia(self):
        with mock.patch("modo_prueba.es_copia_prueba", return_value=True):
            with self.assertRaises(s.SmsServiceError):
                self.enviar()
        self.assertEqual(self.lotes, [])



class Duplicados(unittest.TestCase):
    def test_si_no_se_leen_duplicados_se_cancela(self):
        class ClienteMalo:
            def query(self, *a, **k):
                raise RuntimeError("BigQuery caído")
        with self.assertRaises(s.SmsServiceError):
            s.verificar_duplicados(ClienteMalo(), ["573001111111"])


class Polling(unittest.TestCase):
    def test_pagina_con_cursor(self):
        paginas = [
            {"results": [{"messageId": "1", "to": "57300"}], "cursor": {"nextCursor": "c2"}},
            {"results": [{"messageId": "2", "to": "57301"}], "cursor": {}},
        ]
        llamadas = []

        def get(url, headers=None, params=None, timeout=None):
            llamadas.append(dict(params))
            r = mock.Mock(status_code=200)
            r.json.return_value = paginas[len(llamadas) - 1]
            return r
        with mock.patch.object(s.requests, "get", side_effect=get):
            res = s.consultar_estados_infobip("B1", "k", "https://x")
        self.assertEqual([x["messageId"] for x in res], ["1", "2"])
        self.assertEqual(llamadas[1]["cursor"], "c2")


if __name__ == "__main__":
    unittest.main()
