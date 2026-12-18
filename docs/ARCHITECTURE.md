# Fidelia: arquitectura técnica (v1)

"Fidelia" es el nombre interno del proyecto. Se puede cambiar en una variable de entorno (`APP_NAME`).

## Resumen de decisiones

| Decisión | Elección | Por qué |
|---|---|---|
| Estilo | **Monolito modular** (un backend, varios módulos) + workers | Lo más rápido de construir y operar. Sin microservicios prematuros. Escala horizontalmente añadiendo réplicas de API y workers. |
| Backend | Python 3.13, FastAPI, Pydantic v2, SQLAlchemy 2.1 (síncrono), Alembic | Stack pedido. Modo síncrono: más simple, compatible con Celery, rendimiento suficiente hasta miles de negocios (los endpoints corren en threadpool). |
| Base de datos | PostgreSQL 16 | Transacciones, JSONB, Row-Level Security. |
| Multiempresa | BD compartida + `tenant_id` en cada tabla + **Row-Level Security de PostgreSQL** | Doble barrera: el código filtra por tenant **y** la base de datos rechaza filas de otro tenant aunque el código falle. |
| Colas | Redis + Celery (+ Celery Beat) | Campañas, automatizaciones, actualizaciones de Wallet, reintentos. |
| Auth | Sesiones de servidor (token opaco, hash SHA-256 en BD) en cookie `HttpOnly; Secure; SameSite=Lax` + token CSRF de doble envío | Revocables al instante (suspender negocio = cortar acceso). Sin JWT en localStorage (riesgo XSS). |
| Contraseñas | Argon2id | Recomendación OWASP actual. |
| Frontend | React 19 + TypeScript + Vite + Tailwind v4 + TanStack Query + React Router | Stack pedido. SPA servida por Nginx. |
| Pagos | Stripe Billing (Checkout + Customer Portal + webhooks) | Pruebas, cambios de plan, cancelaciones y facturas sin construirlo a mano. |
| Wallets | Apple PassKit (firma PKCS#7 propia con `cryptography`) + Google Wallet REST API | Integraciones oficiales, sin librerías de terceros sin mantener. |
| Mensajería | Capa de proveedores: SMTP/Email API, Twilio SMS, Meta WhatsApp Cloud API | Cambiar de proveedor = una clase nueva, sin tocar campañas. |
| IA | Interfaz de proveedor desacoplada (Claude por defecto) con presupuesto por tenant | La IA solo **propone**; nunca toca saldos. |
| Despliegue | Docker Compose en un VPS Linux: nginx, api, worker, beat, postgres, redis | 1 VPS de ~20-40 €/mes sirve los primeros cientos de negocios. |

## A. Arquitectura técnica

```
                 ┌──────────── Nginx (HTTPS, gzip, estáticos, rate limit) ───────────┐
 Navegador ─────▶│  /            → SPA React (panel superadmin / negocio / empleado) │
 Móvil cliente ─▶│  /r/{slug}    → página pública de registro                        │
 Apple Wallet ──▶│  /api/v1/...  → FastAPI                                           │
 Google/Stripe ─▶│  /api/wallet/apple/v1/... , /api/webhooks/stripe                  │
                 └───────────────────────────┬───────────────────────────────────────┘
                                             │
                    ┌────────────────────────▼─────────────────┐
                    │ FastAPI (módulos: auth, tenancy, loyalty,│
                    │ wallet, crm, marketing, automation,      │
                    │ billing, usage, support, ai, platform)   │
                    └───────┬───────────────────────┬──────────┘
                            │ SQL (RLS por tenant)  │ encola tareas
                    ┌───────▼──────┐        ┌───────▼──────┐
                    │ PostgreSQL 16│        │    Redis     │
                    └───────▲──────┘        └───────┬──────┘
                            │                ┌──────▼─────────────────────┐
                            └────────────────┤ Celery worker + Celery Beat│
                                             │ campañas, automatizaciones,│
                                             │ push Wallet, caducidades   │
                                             └──────┬─────────────────────┘
                                                    ▼
                         APNs · Google Wallet API · SMTP · Twilio · WhatsApp · Stripe · IA
```

### Aislamiento multiempresa (crítico)
1. Cada tabla de negocio tiene `tenant_id NOT NULL` con FK e índice.
2. Cada petición autenticada abre una transacción y ejecuta `set_config('app.tenant_id', <tenant>, true)`.
3. Políticas RLS (`FORCE ROW LEVEL SECURITY`): `tenant_id = current_setting('app.tenant_id')`. Si el código olvida un filtro, PostgreSQL devuelve 0 filas.
4. El superadministrador opera con `app.bypass_rls = on` solo en endpoints de plataforma. El "modo soporte" (entrar en un negocio) usa el tenant concreto y **audita cada acción** con `impersonator_user_id`.
5. Los tests verifican el aislamiento tanto a nivel de API como de base de datos (consulta SQL directa sin filtro).

### Motor de fidelización: libro mayor inmutable
- Todas las operaciones (sello, puntos, visita, recompensa, corrección) se escriben en `loyalty_transactions`, **solo inserción**: un trigger de PostgreSQL bloquea `UPDATE` y `DELETE`.
- Cada movimiento guarda saldo anterior y posterior, empleado, motivo, origen e IP.
- Las correcciones son movimientos nuevos que referencian al original (`reverses_id`). Nunca se edita el historial.
- Concurrencia: `SELECT ... FOR UPDATE` sobre la tarjeta. Dos empleados escaneando a la vez no pueden duplicar ni perder sellos.
- Idempotencia: cada escaneo lleva una `Idempotency-Key` (UUID generado por el dispositivo). Índice único `(tenant_id, idempotency_key)`. Repetir la petición devuelve el mismo resultado sin crear otro movimiento.
- Antifraude: periodo mínimo configurable entre sellos de la misma tarjeta (p. ej. 5 min) y máximo por día.
- `stamps` y `points_transactions` existen como **vistas** sobre el libro mayor (cumplen el modelo pedido sin duplicar datos).

### QR seguros
- **QR de captación**: URL pública `https://dominio/r/{slug}`. Sin datos sensibles.
- **QR personal**: `F1.<id aleatorio 128 bits>.<HMAC-SHA256 truncado>`. No contiene datos personales ni saldo. El HMAC permite descartar QR falsificados sin tocar la BD; el id se busca en `qr_tokens` (revocable y rotable). El QR **solo identifica**: el saldo solo cambia por una petición autenticada de un empleado con permiso, validada en servidor.

## B. Estructura de carpetas

```
fidelia/
├── backend/
│   ├── app/
│   │   ├── main.py                 # crea la app, middlewares, routers
│   │   ├── core/                   # config, db, seguridad, errores, logging, rate limit, i18n
│   │   ├── models/                 # modelos SQLAlchemy por dominio
│   │   ├── schemas/                # Pydantic (entrada/salida)
│   │   ├── services/               # lógica de negocio (sin HTTP)
│   │   │   ├── loyalty_engine.py   # sellos, puntos, recompensas (transaccional)
│   │   │   ├── onboarding.py       # creación automática de negocios
│   │   │   ├── wallet/             # apple.py, google.py
│   │   │   ├── messaging/          # providers: email, sms, whatsapp
│   │   │   ├── automation.py, campaigns.py, consent.py, billing.py, usage.py, ai/
│   │   ├── api/
│   │   │   ├── deps.py             # auth, tenant, permisos
│   │   │   └── v1/                 # routers: auth, platform, business, loyalty, scan, public, crm, ...
│   │   └── worker/                 # Celery app y tareas
│   ├── migrations/                 # Alembic
│   ├── tests/
│   └── pyproject.toml
├── frontend/
│   └── src/ (app/, components/ui, features/{platform,business,staff,public}, lib/, i18n/)
├── deploy/  (docker-compose.yml, nginx.conf, backup.sh, .env.example)
└── docs/    (ARCHITECTURE.md, CREDENTIALS.md, SECURITY.md, GDPR.md, OPERATIONS.md, STATUS.md)
```

## C. Modelo de datos (resumen)

Global (sin tenant): `plans`, `permissions`, `users`, `sessions`, `password_reset_tokens`, `provider_prices`, `infra_costs`, `kb_articles`.

Por tenant (todas con `tenant_id` + RLS):

| Tabla | Contenido clave |
|---|---|
| `tenants` | cuenta comercial: estado (pending/active/suspended/deleted), plan |
| `subscriptions`, `payments` | Stripe ids, estado, periodo, prueba |
| `businesses` | establecimiento: slug público, datos fiscales, colores, logo, campos de registro obligatorios |
| `roles`, `role_permissions` | roles del sistema (owner, admin, staff) y personalizados |
| `employees` | usuario ↔ tenant (↔ negocio) + rol |
| `loyalty_programs` | tipo (sellos, puntos, visitas, gasto, objetivo, personalizado), reglas en JSONB validado |
| `rewards` | recompensas del programa (coste en sellos/puntos) |
| `customers` | datos personales, flags de consentimiento actuales, últimas visitas |
| `loyalty_cards` | serial público, saldos, estado, versión (para Wallet) |
| `qr_tokens` | id del QR personal, revocable |
| `loyalty_transactions` | **libro mayor inmutable** (vistas `stamps`, `points_transactions`) |
| `visits` | visitas registradas |
| `reward_redemptions` | recompensa desbloqueada → canjeada / caducada |
| `wallet_passes`, `wallet_device_registrations` | pases Apple/Google y dispositivos registrados |
| `communication_consents` | historial de consentimientos: canal, versión del texto, origen, IP, fecha |
| `suppression_list` | listas de exclusión por canal |
| `segments`, `campaigns`, `campaign_recipients`, `communication_logs` | marketing |
| `automation_rules`, `automation_executions` | reglas + ejecuciones con clave de deduplicación única |
| `integrations` | configuración por tenant o global, secretos cifrados (Fernet) |
| `usage_counters` | consumo mensual por métrica y coste → límites y rentabilidad |
| `notifications`, `audit_logs` | avisos internos y auditoría inmutable |
| `support_tickets`, `ticket_messages` | soporte |
| `ai_suggestions` | propuestas de la IA y su estado (aceptada/editada/rechazada) |

Todas las tablas: PK UUID, `created_at`, `updated_at`, FK con `ON DELETE` explícito, índices en `tenant_id` + columnas de búsqueda.

## D. Mapa de módulos

| Módulo | Funciones | Nivel |
|---|---|---|
| auth | login, logout, sesiones, CSRF, recuperación de contraseña, rate limit | todos |
| platform | KPIs globales, negocios (crear/editar/suspender/activar/eliminar), planes, suscripciones, usuarios admin, auditoría, salud, costes, modo soporte | superadmin |
| onboarding | crear negocio en 1 paso (tenant + negocio + programa + recompensa + QR + admin + invitación); asistente de 10 pasos para autoregistro | superadmin / negocio |
| loyalty | programas, recompensas, tarjetas, libro mayor, correcciones | negocio |
| scan | identificar QR, añadir sello/puntos, canjear (idempotente) | empleado |
| public | página de registro por slug, alta de cliente, descarga de tarjeta, baja de comunicaciones | público |
| wallet | .pkpass firmado, servicio web Apple, push APNs, clases/objetos Google, enlaces "Guardar" | público / sistema |
| crm | clientes, filtros (nuevos, activos, inactivos 30/60/90, frecuentes, con recompensa), ficha, exportación CSV, derechos RGPD | negocio |
| marketing | segmentos, campañas, plantillas, variables, programación, resultados | negocio (plan Business+) |
| automation | reglas visuales trigger → acciones, motor de eventos, tareas programadas | negocio (plan Business+) |
| billing | Stripe Checkout/Portal, webhooks, límites por plan | negocio / superadmin |
| usage | contadores, costes por proveedor configurables, alertas de consumo, margen por tenant | superadmin |
| support | tickets, notas internas, base de conocimiento | todos |
| ai | asistente de creación de programas con presupuesto | superadmin / negocio |

## E. Dependencias externas y credenciales

| Servicio | Qué hace falta | Coste orientativo (verificar) |
|---|---|---|
| Apple Wallet | Cuenta Apple Developer (99 USD/año), Pass Type ID, certificado de pase (.p12 → cert+key PEM), certificado WWDR G4 | 99 USD/año |
| Google Wallet | Proyecto Google Cloud, Wallet API activada, cuenta de emisor en Google Pay & Wallet Console, service account JSON | gratis |
| Email | SMTP de cualquier proveedor (Brevo, Amazon SES, Postmark, Resend...) | SES ≈ 0,10 USD / 1.000 |
| SMS | Twilio (Account SID, Auth Token, remitente) | ≈ 0,07-0,09 € / SMS en España |
| WhatsApp | Meta WhatsApp Business Platform: app, número verificado, token permanente, plantillas aprobadas | tarifa por mensaje de plantilla (marketing más cara) |
| Stripe | Secret key, webhook secret, Price IDs por plan | 1,5 % + 0,25 € por cobro UE |
| IA | API key del proveedor (Claude por defecto) | por tokens, con presupuesto |
| Infra | VPS Linux (2-4 vCPU, 4-8 GB), dominio, DNS, almacenamiento de backups | 20-40 €/mes inicial |

Los precios de proveedores **no se codifican**: se guardan en `provider_prices` y el superadmin los edita. El detalle de activación paso a paso está en `docs/CREDENTIALS.md`.

## F. Riesgos técnicos y decisiones importantes

1. **Apple Wallet requiere certificado de pago.** Sin él, el código está listo y probado con certificados de prueba autofirmados (la firma se verifica con OpenSSL), pero iPhone no aceptará el pase. El panel muestra "No configurado".
2. **Las notificaciones de Wallet no son marketing.** Apple solo permite avisar de *cambios en el pase* (p. ej., "¡Tienes un café gratis!"). Se implementan como mensajes de cambio de campo, no como canal publicitario.
3. **WhatsApp exige plantillas aprobadas por Meta** para mensajes iniciados por el negocio. Las campañas de WhatsApp usan plantillas registradas; el texto libre solo vale dentro de la ventana de 24 h.
4. **Coste descontrolado de SMS/WhatsApp**: límites por plan + presupuesto mensual + parada automática al superarlo + alerta al 80 %.
5. **RGPD**: la plataforma actúa como **encargado del tratamiento** de cada negocio (responsable). Hace falta contrato de encargo (DPA), política de privacidad y textos de consentimiento revisados por un abogado. El software aporta medidas técnicas; **no certifica cumplimiento**.
6. **RLS**: añade una pequeña complejidad (contexto por transacción); a cambio elimina la clase de fallo más grave en un SaaS multiempresa.
7. **SQLAlchemy síncrono**: suficiente para el volumen previsto; si una ruta concreta lo necesita, se puede pasar a async sin rehacer el resto.
8. **Escalado**: el cuello de botella esperado es el envío de campañas → colas separadas (`default`, `messaging`, `wallet`) con concurrencia y rate limit propios.

## G. Plan por fases

| Fase | Contenido | Criterio de aceptación |
|---|---|---|
| 1 Arquitectura | este documento, esqueleto, modelo de datos, migraciones, RLS | `alembic upgrade head` limpio, tests de RLS pasan |
| 2 Núcleo SaaS | auth, sesiones, CSRF, roles/permisos, superadmin, crear negocio automático, modo soporte, auditoría | tests de auth, permisos, aislamiento, alta de negocio |
| 3 Fidelización | programas, recompensas, registro público, QR, escaneo, sellos, puntos, canje, correcciones | tests de duplicados, concurrencia, manipulación, canje |
| 4 Wallets | .pkpass firmado, servicio web Apple, APNs, Google Wallet | firma verificada con OpenSSL, endpoints Apple según especificación, JWT Google válido |
| 5 CRM y marketing | filtros, ficha, exportación, consentimientos, campañas, proveedores | no se envía sin consentimiento; bajas funcionan |
| 6 Automatizaciones | motor de reglas, Celery Beat, reintentos, deduplicación | una regla nunca se ejecuta dos veces para el mismo evento |
| 7 Comercialización | planes, límites, Stripe, costes y márgenes | límites bloquean en backend; webhooks firmados |
| 8 Producción | Docker, Nginx, HTTPS, backups, monitorización, auditoría final | despliegue reproducible + informe de estado real |
