# Isolated local PostgreSQL development

Keep production Neon and the existing `phase1-local.sqlite3` untouched. This is a fresh local database, not a migration of existing identities, orders, media or audit records. Use new disposable accounts. Never restore production data here. Local settings contain development-only secrets and must not be deployed. Stop the existing Django server before switching. The frontend URL and local Redis container stay unchanged; PostgreSQL gets a separate quota namespace and signing/encryption keys.

## Git Bash: create the local database once

```bash
read -rsp 'Local PostgreSQL password (choose a new unique password): ' TECHGEAR_LOCAL_PG_PASSWORD; echo
export TECHGEAR_LOCAL_PG_PASSWORD
export POSTGRES_PASSWORD="$TECHGEAR_LOCAL_PG_PASSWORD"
docker volume create techgear-local-pg-data
docker run -d --name techgear-local-postgres --restart unless-stopped \
  -p 127.0.0.1:55432:5432 \
  -e POSTGRES_USER=techgear_local -e POSTGRES_DB=techgear_local -e POSTGRES_PASSWORD \
  -v techgear-local-pg-data:/var/lib/postgresql/data postgres:16-alpine
unset POSTGRES_PASSWORD
docker exec techgear-local-postgres pg_isready -U techgear_local -d techgear_local
```

Run `docker start techgear-local-postgres` on later days if stopped; do not recreate the volume. Enter the same password in each new backend/test terminal. The Docker-created role is a superuser within this disposable local database container, allowing Django to create/drop its dedicated test database; never use this configuration for production. Local host administrators can inspect Docker secrets. Do not paste passwords, QR codes or `.env` files in chat. If readiness is not yet successful, repeat the readiness command; inspect `docker logs techgear-local-postgres` if needed. Do not delete volumes to resolve a password mismatch.

## Migrate and verify

```bash
cd ~/OneDrive/Desktop/ecommerce-crm/backend
python manage.py check --settings=config.local_postgres_settings
python manage.py migrate --settings=config.local_postgres_settings
python manage.py shell --settings=config.local_postgres_settings -c "from django.db import connection; c=connection.cursor(); c.execute('select current_database(), current_user, inet_server_port()'); print(connection.vendor, c.fetchone()); c.close()"
python manage.py test crm.test_business_approvals crm.test_postgres_approval_concurrency --settings=config.local_postgres_settings -v 2
```

Expected local database `techgear_local`, server port 5432 (Docker host port 55432), 28 tests total (26 existing and 2 concurrent). Test database is `techgear_local_test`, never the operational database. The two new transaction tests synchronize before actual MFA; quota is disabled only for these fixtures. Redis concurrency tests are separate. SQLite skips the two PostgreSQL-only tests.

## Initialize fresh disposable data

Create a local platform administrator and enroll it using the existing trusted console commands with `--settings=config.local_postgres_settings`; use the private local platform panel to provision a new organization and invite its admin. Then create Maker, Reviewer and Approver test staff. Use the actual new organization ID, not an assumed ID. File mail lives in `backend/local_mail_postgres`; the local verification-email helper accepts this isolated settings module. Existing SQLite file mail, media and account records are not copied.

```bash
unset ROOT_ADMIN_ENABLED
export LOCAL_STOREFRONT_ORGANIZATION_ID=1 # replace with actual newly provisioned organization ID
python manage.py runserver 127.0.0.1:8000 --settings=config.local_postgres_settings
```

Use the existing frontend API-mode command with `VITE_CRM_CATEGORIES_MODE=api`. Sign out or clear only localhost site storage (not the database), because existing SQLite login tokens are invalid in the new isolated environment. No `--nothreading` workaround is required for normal PostgreSQL testing. To return to SQLite, stop this backend and restart with `--settings=config.local_settings`; existing SQLite database is unchanged. Do not run both on the same port. No production deployment or SQLite data transfer is included.
