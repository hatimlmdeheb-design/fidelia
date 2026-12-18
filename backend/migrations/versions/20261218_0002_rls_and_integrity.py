"""Row-Level Security, append-only triggers and ledger views.

Revision ID: 0002
Revises: 0001
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

# Tables whose tenant column must equal the current tenant (or bypass is on).
STRICT_TABLES = [
    "businesses", "subscriptions", "payments", "employees", "loyalty_programs", "rewards",
    "customers", "loyalty_cards", "qr_tokens", "loyalty_transactions", "visits",
    "reward_redemptions", "wallet_passes", "wallet_device_registrations",
    "communication_consents", "suppression_list", "segments", "campaigns",
    "campaign_recipients", "communication_logs", "automation_rules", "automation_executions",
    "usage_counters", "support_tickets", "ticket_messages", "ai_suggestions",
    # rows with tenant_id NULL are platform-level and only visible with bypass:
    "integrations", "notifications", "audit_logs",
]
APPEND_ONLY = ["loyalty_transactions", "audit_logs", "communication_consents"]


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app_tenant() RETURNS uuid
        LANGUAGE sql STABLE AS $$ SELECT NULLIF(current_setting('app.tenant_id', true), '')::uuid $$;

        CREATE OR REPLACE FUNCTION app_bypass() RETURNS boolean
        LANGUAGE sql STABLE AS $$ SELECT coalesce(current_setting('app.bypass_rls', true), 'off') = 'on' $$;

        CREATE OR REPLACE FUNCTION forbid_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF coalesce(current_setting('app.allow_purge', true), 'off') = 'on' THEN
                RETURN COALESCE(NEW, OLD);
            END IF;
            RAISE EXCEPTION 'table % is append-only (% not allowed)', TG_TABLE_NAME, TG_OP
                USING ERRCODE = 'insufficient_privilege';
        END $$;
        """
    )

    for t in STRICT_TABLES:
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {t} USING (app_bypass() OR tenant_id = app_tenant()) "
            f"WITH CHECK (app_bypass() OR tenant_id = app_tenant())"
        )

    # tenants: the row itself is the tenant
    op.execute("ALTER TABLE tenants ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE tenants FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON tenants USING (app_bypass() OR id = app_tenant()) "
        "WITH CHECK (app_bypass() OR id = app_tenant())"
    )

    # roles: system roles (tenant_id NULL) readable by all, writable only with bypass
    op.execute("ALTER TABLE roles ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE roles FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON roles "
        "USING (app_bypass() OR tenant_id IS NULL OR tenant_id = app_tenant()) "
        "WITH CHECK (app_bypass() OR tenant_id = app_tenant())"
    )
    # role_permissions: visible/writable only if the parent role is visible/writable
    op.execute("ALTER TABLE role_permissions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE role_permissions FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY via_role ON role_permissions "
        "USING (EXISTS (SELECT 1 FROM roles r WHERE r.id = role_id)) "
        "WITH CHECK (app_bypass() OR EXISTS (SELECT 1 FROM roles r WHERE r.id = role_id AND r.tenant_id = app_tenant()))"
    )

    for t in APPEND_ONLY:
        op.execute(
            f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} "
            f"FOR EACH ROW EXECUTE FUNCTION forbid_mutation()"
        )

    # Ledger views requested by the spec (no duplicated data)
    op.execute(
        """
        CREATE VIEW stamps WITH (security_invoker = true) AS
            SELECT id, tenant_id, business_id, card_id, customer_id, employee_id, type,
                   stamps_delta AS quantity, stamps_before, stamps_after, reason, created_at
            FROM loyalty_transactions WHERE stamps_delta <> 0;

        CREATE VIEW points_transactions WITH (security_invoker = true) AS
            SELECT id, tenant_id, business_id, card_id, customer_id, employee_id, type,
                   points_delta AS quantity, points_before, points_after, amount_cents, reason, created_at
            FROM loyalty_transactions WHERE points_delta <> 0;
        """
    )


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS points_transactions; DROP VIEW IF EXISTS stamps;")
    for t in APPEND_ONLY:
        op.execute(f"DROP TRIGGER IF EXISTS {t}_append_only ON {t}")
    for t in STRICT_TABLES + ["tenants", "roles"]:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {t}")
        op.execute(f"ALTER TABLE {t} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} DISABLE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS via_role ON role_permissions")
    op.execute("ALTER TABLE role_permissions DISABLE ROW LEVEL SECURITY")
    op.execute("DROP FUNCTION IF EXISTS forbid_mutation(); DROP FUNCTION IF EXISTS app_bypass(); DROP FUNCTION IF EXISTS app_tenant();")
