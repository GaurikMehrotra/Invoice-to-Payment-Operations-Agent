"""Row-level security, runtime-role grants and immutability triggers.

Revision ID: 0002
Revises: 0001
"""

from alembic import op

from ap_agent.models import TENANT_TABLES

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

RUNTIME_ROLE = "ap_app"

# Append-only tables: UPDATE and DELETE raise.
IMMUTABLE = ["audit_events", "workflow_events", "approval_decisions", "invoice_versions", "exception_events",
             "extraction_corrections"]
# Documents: the original file metadata can never change; only scan fields and page_count may be set.
DOCUMENT_MUTABLE_COLS = ["scan_status", "scan_engine", "scan_detail", "scanned_at", "page_count",
                         "duplicate_of_document_id"]


def upgrade() -> None:
    op.execute(f"GRANT USAGE ON SCHEMA public TO {RUNTIME_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {RUNTIME_ROLE}")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {RUNTIME_ROLE}")
    op.execute(f"REVOKE UPDATE, DELETE ON alembic_version FROM {RUNTIME_ROLE}")

    for t in TENANT_TABLES:
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        if t == "memberships":
            # A user may list their own memberships across tenants (login / org switch).
            using = ("org_id::text = current_setting('app.current_org', true) "
                     "OR user_id::text = current_setting('app.current_user', true)")
        else:
            using = "org_id::text = current_setting('app.current_org', true)"
        op.execute(f"CREATE POLICY tenant_isolation ON {t} USING ({using}) "
                   f"WITH CHECK (org_id::text = current_setting('app.current_org', true))")

    op.execute("""
    CREATE OR REPLACE FUNCTION ap_forbid_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION 'table % is append-only', TG_TABLE_NAME USING ERRCODE = 'insufficient_privilege';
    END $$;
    """)
    for t in IMMUTABLE:
        op.execute(f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} "
                   f"FOR EACH ROW EXECUTE FUNCTION ap_forbid_mutation()")
        op.execute(f"REVOKE UPDATE, DELETE ON {t} FROM {RUNTIME_ROLE}")

    checks = " OR ".join(f"NEW.{c} IS DISTINCT FROM OLD.{c}" for c in
                         ["org_id", "sha256", "original_filename", "safe_filename", "extension", "detected_mime",
                          "size_bytes", "storage_key", "channel", "uploaded_by", "received_at"])
    op.execute(f"""
    CREATE OR REPLACE FUNCTION ap_documents_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'documents are never deleted'; END IF;
        IF {checks} THEN RAISE EXCEPTION 'original document metadata is immutable'; END IF;
        RETURN NEW;
    END $$;
    """)
    op.execute("CREATE TRIGGER documents_immutable BEFORE UPDATE OR DELETE ON documents "
               "FOR EACH ROW EXECUTE FUNCTION ap_documents_immutable()")

    # Payment instructions: amount/currency/beneficiary/invoice binding cannot change after creation.
    op.execute("""
    CREATE OR REPLACE FUNCTION ap_payment_instruction_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'payment instructions are never deleted'; END IF;
        IF NEW.amount IS DISTINCT FROM OLD.amount OR NEW.currency IS DISTINCT FROM OLD.currency
           OR NEW.beneficiary_ref IS DISTINCT FROM OLD.beneficiary_ref OR NEW.invoice_id IS DISTINCT FROM OLD.invoice_id
           OR NEW.approval_request_id IS DISTINCT FROM OLD.approval_request_id
           OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key OR NEW.simulated IS DISTINCT FROM OLD.simulated THEN
            RAISE EXCEPTION 'payment instruction financial fields are immutable';
        END IF;
        IF NEW.simulated IS NOT TRUE THEN RAISE EXCEPTION 'only simulated payment instructions are permitted'; END IF;
        RETURN NEW;
    END $$;
    """)
    op.execute("CREATE TRIGGER payment_instructions_guard BEFORE UPDATE OR DELETE ON payment_instructions "
               "FOR EACH ROW EXECUTE FUNCTION ap_payment_instruction_guard()")
    op.execute("ALTER TABLE payment_instructions ADD CONSTRAINT ck_payment_instructions_simulated_only "
               "CHECK (simulated IS TRUE)")
    op.execute("ALTER TABLE payment_instructions ADD CONSTRAINT ck_payment_instructions_amount_positive "
               "CHECK (amount > 0)")


def downgrade() -> None:
    op.execute("ALTER TABLE payment_instructions DROP CONSTRAINT IF EXISTS ck_payment_instructions_amount_positive")
    op.execute("ALTER TABLE payment_instructions DROP CONSTRAINT IF EXISTS ck_payment_instructions_simulated_only")
    op.execute("DROP TRIGGER IF EXISTS payment_instructions_guard ON payment_instructions")
    op.execute("DROP TRIGGER IF EXISTS documents_immutable ON documents")
    for t in IMMUTABLE:
        op.execute(f"DROP TRIGGER IF EXISTS {t}_append_only ON {t}")
    for t in TENANT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {t}")
        op.execute(f"ALTER TABLE {t} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} DISABLE ROW LEVEL SECURITY")
    op.execute("DROP FUNCTION IF EXISTS ap_payment_instruction_guard()")
    op.execute("DROP FUNCTION IF EXISTS ap_documents_immutable()")
    op.execute("DROP FUNCTION IF EXISTS ap_forbid_mutation()")
