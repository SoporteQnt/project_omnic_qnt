-- Entrada «todos» de SMS › Subir apoyo (apoyos_comercial.py, 18/12/2026): todos los clientes del intradía de hoy.
-- La operación, el segmento y el operador los filtra apoyos_comercial; las exclusiones, bases.py y la mensajería.
SELECT Contacto__c
FROM `capable-arbor-209819.Campanas.Campanas_intradia`
WHERE IFNULL(Contacto__c, '') != ''
GROUP BY Contacto__c
