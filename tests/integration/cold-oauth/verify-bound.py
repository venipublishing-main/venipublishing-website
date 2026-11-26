"""Exercise the inverse for the current disposable registration. Never package a fixture UUID for release."""
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import UUID

root = Path(__file__).resolve().parent
record = json.load(sys.stdin)
client = str(UUID(record["client_id"]))
assert client == record["client_id"] and record["client_name"] == "Veni Performance staging"
assert record["redirect_uris"] == ["https://vf-performance-stg.veni-reserve.workers.dev/auth/veni/callback"]
assert record["client_type"] == "confidential" and record["token_endpoint_auth_method"] == "client_secret_basic"
manifest = json.loads((root/"offline-manifest.json").read_bytes())["compatibility"]
files = list(manifest)
registry = "assets/js/veni-oauth-clients.js"
marker = b"__FRESH_PERFORMANCE_STAGING_CLIENT_UUID__"
assert client != "708f2b73-1c2c-4565-bf94-4325c4af0d31"
with tempfile.TemporaryDirectory() as tmp:
    directory = Path(tmp)
    def git(*args, data=None):
        return subprocess.run(["git","-C",tmp,*args],input=data,capture_output=True,check=True).stdout
    git("init","--quiet")
    git("config","core.autocrlf","false")
    for f in files:
        p = directory/f
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_bytes(subprocess.check_output(["git","-C",str(root.parents[2]),"show","4c17582eda50b582be94cd40a3c0583a3988c56c:"+f]))
    git("add","--",*files)
    for f in files:
        # Use canonical Git bytes where the workstation checkout uses CRLF.
        content = subprocess.check_output(["git","-C",str(root.parents[2]),"show","HEAD:"+f])
        if f == registry:
            binding = json.loads((root/"release-binding.json").read_bytes())
            fresh = str(UUID(binding["uuid"])).encode("ascii")
            assert fresh != client.encode("ascii") and content.count(fresh) == 1
            assert hashlib.sha256(content).hexdigest() == binding["boundSHA256"]
            content = content.replace(fresh,marker)
        assert hashlib.sha256(content).hexdigest() == manifest[f]["target"]
        if f == registry:
            assert content.count(marker)==1
            content = content.replace(marker,client.encode("ascii"))
            bound_hash = hashlib.sha256(content).hexdigest()
        (directory/f).write_bytes(content)
    assert set(git("diff","--name-only").decode().splitlines())==set(files)
    inverse=git("diff","--binary","--full-index","-R")
    git("apply","--check","-",data=inverse)
    git("apply","-",data=inverse)
    assert all(hashlib.sha256((directory/f).read_bytes()).hexdigest()==manifest[f]["base"] for f in files)
print("PASS independent four-file inverse with freshly registered local client, allowlist SHA-256 "+bound_hash)
