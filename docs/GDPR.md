# Protección de datos (RGPD / LOPDGDD): qué ofrece la herramienta

> Esto describe funciones técnicas. **No significa que la plataforma sea conforme por defecto**: cada negocio (responsable del tratamiento) y la plataforma (encargada) deben firmar un contrato de encargo, redactar su política de privacidad y su registro de actividades con asesoramiento legal.

- **Consentimiento por canal** (email, SMS, WhatsApp) separado de la aceptación de condiciones, nunca premarcado. Se guarda prueba inmutable: canal, finalidad, concedido/retirado, fecha, origen, IP, versión y texto exacto mostrado (`communication_consents`).
- **Baja en un clic** desde cada mensaje (enlace firmado) y desde la tarjeta del cliente; lista de exclusión que bloquea envíos futuros.
- **Ningún envío comercial sin consentimiento vigente** para ese canal: lo comprueba el servidor por cada destinatario (probado).
- **Derechos del interesado**: acceso/portabilidad (exportación JSON por cliente), rectificación (edición auditada), supresión (borrado de datos personales, revocación de tarjetas y consentimientos, conservando el historial contable anonimizado), oposición (baja por canal).
- **Minimización**: el formulario de registro solo pide los campos que el negocio active; el QR personal no contiene datos personales.
- **Registro de actividad** de accesos administrativos, exportaciones, supresiones y acciones en modo soporte.
- **Eliminación de un negocio**: suspensión inmediata y purga definitiva a los 30 días.
- **Pendiente de definir por el titular**: plazos de conservación concretos, ubicación de servidores en la UE, subencargados (proveedores de email/SMS/WhatsApp/IA/pagos) y su base de transferencia internacional, procedimiento de brechas (notificación a la AEPD en 72 h).
