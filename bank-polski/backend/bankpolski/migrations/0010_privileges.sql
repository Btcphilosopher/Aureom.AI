-- Bank Polski · 0010 · least-privilege database role used by the services
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'bp_app') THEN CREATE ROLE bp_app NOLOGIN; END IF;
END $$;
DO $$ DECLARE s text; BEGIN
  FOREACH s IN ARRAY ARRAY['iam','org','audit','crm','core','payments','lending','corporate','treasury','fx','invest','risk','compliance','accounting','reporting'] LOOP
    EXECUTE format('GRANT USAGE ON SCHEMA %I TO bp_app', s);
    EXECUTE format('GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA %I TO bp_app', s);
    EXECUTE format('GRANT USAGE ON ALL SEQUENCES IN SCHEMA %I TO bp_app', s);
    EXECUTE format('REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA %I FROM PUBLIC', s);
    EXECUTE format('GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA %I TO bp_app', s);
  END LOOP;
END $$;
-- The ledger is written only by core.post_journal / core.reverse_journal / core.seal_ledger (SECURITY DEFINER).
REVOKE INSERT, UPDATE ON core.journals, core.entries, core.balances, core.ledger_seals FROM bp_app;
REVOKE UPDATE ON audit.records, payments.events, payments.messages, core.gl_accounts FROM bp_app;
-- Permission definitions change only through migrations.
REVOKE INSERT, UPDATE ON iam.permissions, iam.roles, iam.role_permissions, core.gl_accounts, core.currencies FROM bp_app;
GRANT DELETE ON iam.user_roles, accounting.daily_balances TO bp_app;
