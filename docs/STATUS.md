# Fidelia: informe de estado y auditoría (19-12-2026)

Resumen honesto de lo que está hecho y verificado, lo que está hecho pero no probado contra servicios reales, y lo que falta. Nada de esto está "certificado"; es software listo para un piloto controlado tras configurar credenciales.

## 1. Verificado (pruebas automáticas o prueba manual en navegador)
**52 pruebas automáticas pasando** (`backend/tests`, PostgreSQL y Redis reales, sin mocks de base de datos):
- Alta de negocio en un paso (espacio, programa, tarjeta, página de registro, QR, admin con invitación).
- Aislamiento: un negocio no ve ni modifica datos, tarjetas, tickets ni clientes de otro; RLS bloquea aunque el endpoint no filtre.
- Usuarios, roles, permisos, escalada de privilegios bloqueada, último propietario protegido, bloqueo por intentos, CSRF.
- Registro de clientes (honeypot, duplicados), QR firmado y rotación, escaneo, sellos, puntos, límites, tiempo mínimo, idempotencia, concurrencia (hilos simultáneos sin dobles sellos), desbloqueo y canje, correcciones con movimiento inverso, caducidad.
- Apple Wallet: genera `.pkpass` firmado (verificado con `openssl cms -verify` usando certificados de prueba) y el web service de Apple (registro, seriales actualizados, descarga). Google Wallet: JWT "guardar en Google Wallet" firmado.
- Consentimientos por canal, baja, lista de exclusión, campañas que solo envían a quien consintió, cuotas del plan, automatizaciones con deduplicación.
- Webhooks de Stripe (firma, altas, cambios, impagos).
- Soporte: tickets aislados por negocio, notas internas invisibles para el negocio.
- Asistente IA: propuesta → aplicación con las mismas validaciones, nunca toca saldos, campañas en borrador, automatizaciones desactivadas, cuota por plan, coste calculado con precios registrados.

**Prueba manual en navegador real (Chrome)** con datos de demostración: login, todas las pantallas de superadmin y de negocio, escáner (búsqueda y sello), registro público y tarjeta del cliente en móvil. Imágenes Docker de API y web construidas; configuración de nginx validada.

## 2. Hecho pero no probado contra el servicio real (faltan credenciales)
- Apple Wallet en un iPhone real y notificaciones push APNs.
- Google Wallet guardando el pase en un Android real.
- Envío real de email (SMTP), SMS (Twilio) y WhatsApp (Meta Cloud API con plantillas aprobadas).
- Pago real con Stripe Checkout y portal de cliente.
- Llamada real al modelo de IA (Claude). La integración sigue la documentación oficial del SDK; las pruebas usan un doble del proveedor.
- Despliegue completo con `docker compose` en un servidor con dominio y TLS.

## 3. Pendiente / limitaciones conocidas
- Traducciones fr/en/ar: la arquitectura está lista (diccionario y RTL), los textos solo están en español.
- Editor visual de automatizaciones es por formulario (disparador → acciones), no un lienzo de arrastrar.
- Varios establecimientos por cuenta: el modelo de datos lo soporta; la interfaz gestiona uno.
- Sin 2FA para superadmins, sin pentest externo, sin CI configurado en GitHub.
- Ficheros subidos en disco local (volumen); para varias máquinas pasar a S3/R2.
- Asistente IA de soporte sobre la base de conocimiento: no implementado (solo la base de conocimiento y los tickets).

## 4. Errores encontrados y corregidos durante el desarrollo
FK circular en la migración inicial; RLS en auditoría dentro de un ámbito temporal; `FOR UPDATE` con joins externos; precisión de fechas en el web service de Apple (204 vs 200); fechas UTC en cabeceras; objetos de Stripe; validación de emails `.test`; IP inválida del cliente de pruebas; anchos de selectores en la interfaz; animación del gráfico; plural de "sello".

## 5. Costes operativos (estimación, verificar con tus proveedores)
- Servidor único (4 vCPU / 8 GB) + backups: ~25-60 €/mes, suficiente para cientos de negocios.
- Apple Developer: 99 $/año. Google Wallet: sin coste.
- Email transaccional, SMS y WhatsApp: por uso; registra los precios reales en *Costes y márgenes* y el panel calcula el margen por negocio.
- IA: por tokens; el panel calcula el coste con los precios que registres. Cuota mensual por plan configurable.

## 6. Recomendaciones antes de vender
1. Configurar Apple Developer + Google Wallet y probar en dispositivos reales (lo más diferencial del producto).
2. SMTP con dominio propio verificado y Stripe en modo test → live.
3. Piloto con 3-5 negocios reales durante 2-4 semanas.
4. Revisión legal (contrato de encargado, privacidad, condiciones) y 2FA de superadmin.
5. CI en GitHub (pruebas + build) y monitorización externa.

**Estado de producción:** apto para piloto controlado una vez configuradas las credenciales y el servidor. No apto todavía para venta masiva sin los puntos 1, 4 y 5.
