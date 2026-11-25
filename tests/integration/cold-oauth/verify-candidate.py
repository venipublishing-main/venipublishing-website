"""Verify the unbound production blobs and inverse using an isolated Git index."""
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

base = "4c17582eda50b582be94cd40a3c0583a3988c56c"
candidate = "125719483f2206f42349e64e73e1ee10e7df41c9"
safety_tree = "d27c06d92b5247e5dac733454b700af8cb4e00c2"
manifest = json.loads(Path(__file__).with_name("offline-manifest.json").read_bytes())

def git(*args, env=None, data=None):
    return subprocess.run(["git", *args], check=True, stdout=subprocess.PIPE, env=env, input=data).stdout

assert git("rev-parse", base + "^{tree}").decode().strip() == safety_tree
binding = json.loads(Path(__file__).with_name("release-binding.json").read_bytes())
registry = "assets/js/veni-oauth-clients.js"
files = manifest["compatibility"]
assert git("diff", "--name-only", base, candidate).decode().splitlines() == sorted(files)
for name, hashes in files.items():
    wanted = git("show", candidate + ":" + name)
    assert hashlib.sha256(wanted).hexdigest() == hashes["target"]
    assert hashlib.sha256(git("show", base + ":" + name)).hexdigest() == hashes["base"]
    if name == registry:
        marker = b"__FRESH_PERFORMANCE_STAGING_CLIENT_UUID__"
        assert wanted.count(marker) == 1
        wanted = wanted.replace(marker, binding["uuid"].encode("ascii"))
        assert hashlib.sha256(wanted).hexdigest() == binding["boundSHA256"]
    assert git("show", "HEAD:" + name) == wanted
assert git("show", "HEAD:assets/js/veni-oauth-clients.js").count(b"__FRESH_PERFORMANCE_STAGING_CLIENT_UUID__") == 0
for name, hashes in manifest["signin"].items():
    assert hashlib.sha256(git("show", "HEAD:" + name)).hexdigest() == hashes["target"]

with tempfile.TemporaryDirectory() as tmp:
    env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index")}
    git("read-tree", candidate, env=env)
    blob = git("rev-parse", "HEAD:" + registry).decode().strip()
    git("update-index", "--cacheinfo", "100644," + blob + "," + registry, env=env)
    assert git("write-tree", env=env).decode().strip() == binding["boundTree"]
    inverse = git("diff", "--cached", "-R", "--binary", "--full-index", base, "--", *files, env=env)
    git("apply", "--cached", "--check", "-", env=env, data=inverse)
    git("apply", "--cached", "-", env=env, data=inverse)
    assert git("write-tree", env=env).decode().strip() == safety_tree
print("PASS four exact client-bound candidate hashes, sign-in safety files and full inverse tree")
