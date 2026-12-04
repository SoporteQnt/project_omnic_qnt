-- Clientes que SOLO tienen productos habilitados en BANCO DE BOGOTA9 (cartera para venta, pedido jcdelgadillo 02/12/2026).
-- Misma consulta del usuario (producto BdB9 habilitado, sin pago con/sin acuerdo, operador valido)
-- + condicion: el cliente no tiene ningun producto habilitado de otra entidad.
WITH Solo_BdB9 AS (
  SELECT Contacto__c
  FROM `capable-arbor-209819.Tablas_Reporteria.maestra_producto`
  WHERE Estado_Base__c = 'Habilitado'
  GROUP BY Contacto__c
  HAVING LOGICAL_AND(IFNULL(Entidad__c, '') = 'BANCO DE BOGOTA9')
)
SELECT DISTINCT A.Contacto__c
FROM `capable-arbor-209819.Tablas_Reporteria.maestra_producto` A
     JOIN Solo_BdB9 S
        ON A.Contacto__c = S.Contacto__c
     LEFT JOIN `capable-arbor-209819.Campanas.Campanas_intradia` B
        ON A.Contacto__c = B.Contacto__c
     LEFT JOIN (SELECT Oportunidad_Producto__c, SUM(Valor_Pago_Producto) AS Valor_Pago_Producto,
                       CASE WHEN Oportunidad_Producto__c IN (SELECT DISTINCT Oportunidad_Producto__c
                                                             FROM `capable-arbor-209819.Tablas_Reporteria.RegistroPagoProducto`
                                                             WHERE Estado__c = 'NA'
                                                            ) THEN SUM(Valor_Pago_Producto)
                       END AS Pago_Con_Acuerdo,
                       CASE WHEN Oportunidad_Producto__c IN (SELECT DISTINCT Oportunidad_Producto__c
                                                             FROM `capable-arbor-209819.Tablas_Reporteria.RegistroPagoProducto`
                                                             WHERE Estado__c = 'POR APLICAR'
                                                            ) THEN SUM(Valor_Pago_Producto)
                       END AS Pago_Sin_Acuerdo
                FROM `capable-arbor-209819.Tablas_Reporteria.RegistroPagoProducto`
                WHERE UPPER(Canal__c) NOT IN (SELECT UPPER(Canal_Pago) FROM `capable-arbor-209819.Produccion.Canal_Pagos_Excluir_Tableros`)
                      AND Oportunidad_Producto__c NOT IN (SELECT DISTINCT Oportunidad_Producto__c
                                                          FROM `capable-arbor-209819.SalesForce.Oportunidad_Producto_Ventas`
                                                         )
                GROUP BY Oportunidad_Producto__c
               ) C
        ON A.Oportunidad_Producto__c = C.Oportunidad_Producto__c
WHERE A.Entidad__c = 'BANCO DE BOGOTA9'
      AND A.Estado_Base__c = 'Habilitado'
      AND C.Pago_Con_Acuerdo IS NULL
      AND C.Pago_Sin_Acuerdo IS NULL
      AND B.Operado_Por__c NOT LIKE '%_CD%'
      AND B.Operado_Por__c NOT IN ('PAZ_SALVO', 'QNT_FALLECIDO', 'QNT_FALLECIDOS', 'VENTAS_TERCEROSJUD', 'QNT_OPERADOR_ESPECIAL')
