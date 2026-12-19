# Operación

## Desarrollo local
```bash
# requisitos: Python 3.13, Node 22, PostgreSQL 16, Redis 7
cd backend && python -m venv .venv && .venv/bin/pip install -e . pytest  # o instala las dependencias de pyproject
createuser fidelia --pwprompt --no-superuser && createdb -O fidelia fidelia   # rol SIN superusuario
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --reload            # API en :8000
.venv/bin/celery -A app.worker.celery_app worker -B # tareas
cd ../frontend && npm ci && npm run dev             # web en :5173
# datos de demostración (solo desarrollo):
cd ../backend && .venv/bin/python scripts/demo_seed.py http://localhost:8000 demo@fidelia.example.com "Admin" 'UnaClave-Segura1'
```
Pruebas: `cd backend && .venv/bin/pytest tests/` (usa la base `fidelia_test` y Redis db 15).

## Producción (un servidor)
1. Servidor Linux con Docker. DNS del dominio apuntando a él.
2. `cd deploy && cp .env.example .env` y rellénalo (ver `docs/CREDENTIALS.md`).
3. `docker compose up -d --build`
4. `docker compose run --rm api alembic upgrade head`
5. `docker compose run --rm api python -m app.cli create-superadmin tu@email.com "Tu nombre"`
6. TLS: nginx del host + certbot con `deploy/nginx-edge.conf` (o Caddy / balanceador).
7. Backups: `deploy/backup.sh` diario por cron + copia fuera del servidor. Prueba una restauración al mes.

## Monitorización
- Panel **Salud del sistema** (`/admin/salud`): PostgreSQL, Redis y colas, eventos pendientes, automatizaciones fallidas, errores de wallet, campañas, CPU/memoria, consultas lentas (`pg_stat_statements`, activado en el compose).
- Logs JSON por stdout (`docker compose logs -f api worker`). Recomendado: enviarlos a Loki/Datadog/Better Stack y alertar sobre `level=ERROR`.
- Comprobación externa de `GET /api/health` cada minuto (UptimeRobot o similar).

## Escalado
Monolito modular sin estado: escala horizontalmente añadiendo réplicas de `api` y `worker`. Sesiones y límites en Redis; ficheros en volumen (pasar a S3/R2 si hay varias máquinas). PostgreSQL gestionado cuando el volumen lo pida.
