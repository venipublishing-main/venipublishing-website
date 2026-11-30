"""Disposable DB-API connection factory for the offline tests. Never print the CLI status."""

import json
import subprocess
from pathlib import Path
from urllib.parse import urlparse


def principal_connector(lane, cli, role):
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict

    if lane not in ("clean", "upgrade") or role not in {"dispatch", "verify", "ingress", "refund"}:
        raise ValueError("unknown disposable identity")
    fixture = (Path.cwd() / lane / "fixture").resolve()
    project = "veni_c23_" + lane
    assert 'project_id = "' + project + '"' in (fixture / "supabase/config.toml").read_text()
    assert not (fixture / "supabase/.temp/project-ref").exists()
    raw = subprocess.check_output(
        ["node", cli, "status", "-o", "json", "--workdir", str(fixture)], stderr=subprocess.PIPE
    )
    url = json.loads(raw)["DB_URL"]
    local = urlparse(url)
    assert local.hostname == "127.0.0.1" and local.port == (59022 if lane == "clean" else 58922)
    private = conninfo_to_dict(url)
    private["user"] = "supabase_admin"

    def open_connection():
        conn = psycopg.connect(**private, connect_timeout=3)
        try:
            conn.execute(
                sql.SQL("set session authorization {}").format(sql.Identifier("c31_" + role))
            )
            conn.commit()
        except Exception:
            conn.close()
            raise
        return conn

    return open_connection
