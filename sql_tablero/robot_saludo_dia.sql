/* ============================================================
   Robot_Saludo_Dia — resumen diario para el tablero de robots

   Una fila por día, hora, servidor, saludo/flujo y grupo operador.
   Se guarda como TABLA (Operacion_Analitica.Robot_Saludo_Dia) y se
   refresca al final de cada corrida de bigquery_processor.py, para
   que Looker Studio no recalcule el detalle (v_robot_embudo) en
   cada consulta.

   Las tasas (conversión, costo por venta, retorno) se calculan en
   Looker como SUM(a) / SUM(b), nunca promediando tasas.
   ============================================================ */

SELECT
    DATE(Fecha_dia)                                   AS Fecha,
    servidor                                          AS Servidor,
    Saludo,
    COALESCE(Grupo_Operador, 'OTRO')                  AS Grupo_Operador,
    Hora,

    COUNT(*)                                          AS Llamadas,
    SUM(Duracion_Seg) / 60                            AS Minutos,
    SUM(Contacto_Identificado_Robot)                  AS Contactos_Robot,
    SUM(Contacto_Identificado_Humano)                 AS Contactos_Humano,
    SUM(Gestion_Humano)                               AS Gestiones_Humano,

    SUM(Cliente_Con_Venta_Unico)                      AS Ventas,
    SUM(Cantidad_Acuerdos_Unico)                      AS Acuerdos,
    CAST(SUM(Vr_Total_Acuerdo_Unico) AS FLOAT64)      AS Valor_Acuerdos,
    SUM(Recaudo_Total_Unico)                          AS Recaudo_Mes_Venta,
    SUM(Recaudo_Desde_Venta_Unico)                    AS Recaudo_Desde_Venta,
    SUM(Cliente_Con_Recaudo_Unico)                    AS Clientes_Con_Recaudo,

    SUM(Costo_IVR)                                    AS Costo_IVR,
    SUM(Costo_TTS)                                    AS Costo_TTS,
    SUM(Costo_ASR)                                    AS Costo_ASR,
    SUM(Costo_Robot)                                  AS Costo_Robot,
    COUNTIF(Costo_Robot IS NOT NULL)                  AS Llamadas_Con_Costo

FROM `capable-arbor-209819.Operacion_Analitica.v_robot_embudo`
GROUP BY 1, 2, 3, 4, 5
