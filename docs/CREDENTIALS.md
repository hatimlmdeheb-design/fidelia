# Credenciales necesarias

Ninguna credencial va en el código. Todas se configuran en `deploy/.env` (variables) y `deploy/secrets/` (ficheros, montados en solo lectura). Mientras falten, el panel **Salud del sistema** y el **Resumen** muestran la integración como «Sin configurar» y la funcionalidad queda desactivada (no se simula).

| Integración | Qué necesitas | Dónde se obtiene | Variables |
|---|---|---|---|
| Apple Wallet | Cuenta Apple Developer (99 $/año), un **Pass Type ID**, su certificado (.p12 → PEM cert + key) y el certificado **WWDR G4** | developer.apple.com → Certificates, IDs & Profiles → Pass Type IDs | `APPLE_PASS_TYPE_ID`, `APPLE_TEAM_ID`, `APPLE_PASS_CERT_PATH`, `APPLE_PASS_KEY_PATH`, `APPLE_PASS_KEY_PASSWORD`, `APPLE_WWDR_CERT_PATH`. `API_BASE_URL` debe ser HTTPS público (Apple llama al web service). |
| Google Wallet | Cuenta de emisor en Google Pay & Wallet Console, proyecto de Google Cloud con la Wallet API activada y una **service account** con rol de emisor | pay.google.com/business/console + console.cloud.google.com | `GOOGLE_WALLET_ISSUER_ID`, `GOOGLE_WALLET_SERVICE_ACCOUNT_FILE` |
| Email | Servidor SMTP transaccional (Brevo, Postmark, SES, Mailgun…) con dominio verificado (SPF, DKIM, DMARC) | Proveedor elegido | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM` |
| SMS | Cuenta Twilio y número/remitente alfanumérico autorizado en España | twilio.com | `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM` |
| WhatsApp | WhatsApp Business Platform (Cloud API de Meta): número verificado, token permanente y **plantillas aprobadas** para marketing | business.facebook.com → WhatsApp Manager | `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID` |
| Cobros | Cuenta Stripe, un **Price** recurrente por plan (pegar el `price_…` en Planes) y un webhook a `https://TU_DOMINIO/api/v1/billing/webhook` con los eventos `checkout.session.completed`, `customer.subscription.*`, `invoice.paid`, `invoice.payment_failed` | dashboard.stripe.com | `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` |
| Asistente IA | API key de Anthropic (Claude) | console.anthropic.com | `AI_API_KEY`, `AI_MODEL` (por defecto `claude-opus-5-5`), `AI_EFFORT`, `AI_MONTHLY_BUDGET_MICROS` |

Después de configurar proveedores de pago por uso, registra sus **precios reales** en *Costes y márgenes → Precios de proveedores* (email, SMS, WhatsApp y tokens de IA por cada 1.000). Sin precio registrado el consumo se cuenta pero su coste figura como 0 y el panel lo avisa.

Claves internas obligatorias en producción (la app se niega a arrancar sin ellas): `SECRET_KEY`, `ENCRYPTION_KEY`, `COOKIE_SECURE=true`, `PUBLIC_BASE_URL` en HTTPS.
