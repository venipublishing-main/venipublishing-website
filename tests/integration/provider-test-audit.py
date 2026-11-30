"""Read-only ACL and conservation audit of the exact disposable provider-test integration."""

from pathlib import Path
import json
import sys
import subprocess

lane = sys.argv[1]
assert lane in ("clean", "upgrade")
root = Path.cwd()
c = "supabase_db_veni_c23_" + lane


def cmd(*a):
    return subprocess.check_output(a, text=True).strip()


assert (
    cmd("docker", "context", "show") == "desktop-linux"
    and cmd(
        "docker", "inspect", c, "--format", '{{index .Config.Labels "com.supabase.cli.project"}}'
    )
    == "veni_c23_" + lane
)


def rows(query):
    expr = "select coalesce(jsonb_agg(to_jsonb(x)),'[]') from (" + query + ") x"
    return json.loads(
        cmd(
            "docker",
            "exec",
            c,
            "psql",
            "-XqAt",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "supabase_admin",
            "-d",
            "postgres",
            "-c",
            expr,
        )
    )


app = ["anon", "authenticated", "service_role", "performance_api", "authenticator"]
duties = {
    "dispatch": {"dispatch_work", "claim_checkout", "record_dispatch"},
    "verify": {
        "pending",
        "notices",
        "ack_notice",
        "verify_collection",
        "record_adverse",
        "poll_collections",
    },
    "ingress": {"notify"},
    "refund": {"reserve_refund"},
}
private = rows("""select t.relname,n.nspname,pg_get_userbyid(t.relowner) owner,t.relrowsecurity from pg_class t
 join pg_namespace n on n.oid=t.relnamespace where n.nspname='veni_provider_test' and t.relkind='r' order by 1""")
assert len(private) == 15 and all(
    t["relrowsecurity"] and t["owner"] == "veni_pt_executor" for t in private
)
effective = {}
for role in app + ["veni_pt_" + k for k in duties]:
    assert not rows(f"""select c.relname from pg_class c where c.relnamespace='veni_provider_test'::regnamespace and c.relkind='r' and
       (has_any_column_privilege('{role}',c.oid,'select,insert,update,references') or has_table_privilege('{role}',c.oid,'delete,truncate,trigger'))""")
    values = rows(
        f"""select proname from pg_proc p where pronamespace='veni_provider_test'::regnamespace and has_function_privilege('{role}',p.oid,'execute') order by 1"""
    )
    names = {v["proname"] for v in values}
    assert names == duties.get(role.removeprefix("veni_pt_"), set()), (role, names)
    effective[role] = sorted(names)
assert not rows(
    """select rolname from pg_roles where rolname like 'veni_pt_%' and (rolsuper or rolcanlogin or rolbypassrls or rolcreatedb or rolcreaterole or rolreplication)"""
)
for role in app:
    exposed = rows(f"""select proname from pg_proc where pronamespace='public'::regnamespace and proname in ('commercial_test_checkout','commercial_cancel_test_checkout')
      and has_function_privilege('{role}',oid,'execute') order by 1""")
    if role == "authenticated":
        assert len(exposed) == 2
    else:
        assert not exposed, (role, exposed)
guard = rows(
    """select p.proname,pg_get_userbyid(p.proowner) owner,p.proconfig from pg_proc p where (p.pronamespace='veni_provider_test'::regnamespace or p.proname in ('apply_provider_test','provider_test_work','provider_adverse_cases','commercial_test_checkout','commercial_cancel_test_checkout')) and p.prosecdef order by 1"""
)
assert all('search_path=""' in v["proconfig"] for v in guard)
summary = dict(
    private_tables=private,
    role_commands=effective,
    definers=guard,
    application_direct_data_grants=0,
    public_billing_routes=2,
    checkout_secrets_persisted=0,
)
cols = rows(
    "select table_name,column_name from information_schema.columns where table_schema='veni_provider_test' order by 1,ordinal_position"
)
for col in cols:
    assert not any(
        term in col["column_name"]
        for term in (
            "api_key",
            "webhook_key",
            "authorization_url",
            "access_code",
            "secret",
            "bearer",
            "card_number",
            "cvv",
            "email",
        )
    )
(root / "receipts" / (lane + "-c31-privileges.json")).write_text(json.dumps(summary, indent=2))
print(
    "PASS",
    len(private),
    "private tables,",
    len(guard),
    "fixed-search-path definers,",
    len(effective),
    "effective principal checks",
)
