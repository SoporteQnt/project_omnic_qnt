"""
Números que Omnic quita SIEMPRE de cualquier envío, además de la lista de tutelas de BigQuery
(Tablas_Reporteria.Telefonos_Tutela). Se suman a las dos listas que usan todas las cargas:
  - wolkvox_filtros.cargar_blacklist_tutelas: Wolkvox, Marcador › Enviar (IVR), el puente, el agente
    y la tipificación del marcador.
  - services.sms_service.verificar_lista_negra: SMS de Omnic (programaciones, Excel) y Raptor.
Así se bloquean sin escribir en la tabla de BigQuery, que es de la empresa.

Para agregar otro: una línea más en NUMEROS_EXCLUIDOS con el celular a 10 dígitos (sin 57) y quién
lo pidió y cuándo. Pruebas: tests/test_numeros_excluidos.py.
"""

NUMEROS_EXCLUIDOS = {
    "3128945992": "jtortiz 16/12/2026: «a partir de ahora quita siempre este número cuando vaya a enviar una campaña»",
}


def telefonos() -> set:
    """Los números excluidos, a 10 dígitos."""
    return set(NUMEROS_EXCLUIDOS)
