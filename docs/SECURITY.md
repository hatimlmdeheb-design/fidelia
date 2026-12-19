# Seguridad: cómo está construido

**Aislamiento multiempresa.** Cada tabla de negocio lleva `tenant_id` con políticas Row-Level Security de PostgreSQL en modo `FORCE`. Cada petición fija `app.tenant_id` en la transacción; el rol de la aplicación no es superusuario ni tiene `BYPASSRLS` (ver `deploy/postgres-init.sh`). Aunque un endpoint olvidara filtrar, la base de datos no devuelve filas de otro negocio. Probado en `tests/test_core.py` y `tests/test_support_ai.py`.

**Autenticación.** Contraseñas con Argon2id; sesiones de servidor (token aleatorio, guardado como hash) en cookie `HttpOnly`, `SameSite=Lax`, `Secure` en producción; caducidad 12 h; bloqueo tras 8 intentos fallidos (15 min); límite de intentos por IP+email en Redis; recuperación por enlace de un solo uso.

**CSRF.** Doble envío (cookie + cabecera `X-CSRF-Token`) obligatorio en toda petición que modifica datos.

**Permisos.** RBAC con 21 permisos y roles propietario / encargado / empleado + roles personalizados. Se comprueban en el servidor en cada endpoint; nadie puede conceder permisos que no tiene; siempre queda un propietario activo.

**Operaciones de fidelización.** Solo en servidor: bloqueo de fila (`SELECT … FOR UPDATE`), claves de idempotencia, tiempo mínimo entre sellos, máximos por día/operación, QR firmado con HMAC y revocable. Un empleado de un negocio no puede operar tarjetas de otro (probado). El historial es inmutable (trigger de solo inserción); las correcciones son movimientos inversos con motivo.

**Entradas.** Validación Pydantic en todas las entradas; SQLAlchemy parametrizado (sin SQL concatenado con datos del usuario); imágenes recodificadas con Pillow; CSV protegido contra inyección de fórmulas; React escapa la salida; cabeceras CSP, X-Frame-Options, nosniff y HSTS en el borde.

**Modo soporte.** El superadmin puede entrar en un negocio; cada acción queda auditada con su identidad real (`impersonator_user_id`) y se ve una banda de aviso.

**IA.** Solo propone. Aplicar una propuesta pasa por las mismas validaciones que una edición manual; nunca modifica saldos ni concede recompensas; campañas quedan en borrador y automatizaciones desactivadas. Los datos del negocio se envían al modelo marcados como datos, no instrucciones.

**Secretos.** Variables de entorno y ficheros montados; nada en el repositorio (`.gitignore` excluye `.env`, `*.pem`, `*.p12`, `secrets/`). Los tokens de integraciones por negocio se cifran con Fernet.

**Pendiente antes de producción** (no hecho aún): pentest externo, escaneo de dependencias en CI, 2FA para superadmins, WAF/antibot en el registro público si hay abuso, rotación periódica de `SECRET_KEY`.
