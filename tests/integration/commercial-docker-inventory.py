"""Read-only inventory guard for the two local commercial acceptance projects.

Run snapshot before provisioning. Run before and after around each project's teardown.
The receipt is evidence of observed state, not attribution of unrelated changes.
"""

import argparse
import json
import subprocess
from pathlib import Path

PROJECTS = {"veni_c23_clean", "veni_c23_upgrade"}
COMPONENTS = {"db", "auth", "rest", "storage", "kong", "realtime"}


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def inventory():
    return {
        key: sorted(docker(*args).splitlines())
        for key, args in {
            "containers": ("ps", "-a", "--format", "{{.ID}} {{.Names}} {{.State}}"),
            "volumes": ("volume", "ls", "--format", "{{.Name}}"),
            "networks": ("network", "ls", "--format", "{{.ID}} {{.Name}}"),
        }.items()
    }


def resources(project):
    return {
        "containers": {"supabase_" + s + "_" + project for s in COMPONENTS},
        "networks": {project + "_bridge"},
        "volumes": {"supabase_" + s + "_" + project for s in ("db", "storage")},
    }


def resource_name(kind, row):
    return row if kind == "volumes" else row.split()[1]


def verify_owned(project):
    expected = resources(project)
    label = "com.supabase.cli.project=" + project
    names = set(
        docker(
            "ps", "-a", "--filter", "label=" + label, "--format", "{{.Names}}"
        ).splitlines()
    )
    volumes = set(
        docker(
            "volume", "ls", "--filter", "label=" + label, "--format", "{{.Name}}"
        ).splitlines()
    )
    if names != expected["containers"] or volumes != expected["volumes"]:
        raise RuntimeError("fixture labels and expected resource names disagree")
    (network,) = json.loads(docker("network", "inspect", project + "_bridge"))
    if (
        network["Labels"].get("veni.c23") != "20261128"
        or {v["Name"] for v in network["Containers"].values()} != names
    ):
        raise RuntimeError("fixture network label or membership changed")
    for c in json.loads(docker("inspect", *sorted(names))):
        if set(c["NetworkSettings"]["Networks"]) != expected["networks"]:
            raise RuntimeError("unexpected attached network")
        if any(x["Type"] == "volume" and x["Name"] not in volumes for x in c["Mounts"]):
            raise RuntimeError("unexpected attached volume")
    for v in volumes:
        users = set(
            docker(
                "ps", "-a", "--filter", "volume=" + v, "--format", "{{.Names}}"
            ).splitlines()
        )
        if not users <= names:
            raise RuntimeError("another container uses a fixture volume")


def check(phase, baseline, project):
    if not docker(
        "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"
    ).startswith(("npipe:////./pipe/", "unix:///")):
        raise RuntimeError("local Docker daemon required")
    current = inventory()
    owned = {k: set.union(*(resources(p)[k] for p in PROJECTS)) for k in current}
    if phase == "snapshot":
        if any(
            resource_name(k, r) in owned[k] for k, rows in current.items() for r in rows
        ):
            raise RuntimeError("fixture already present at snapshot")
        with baseline.open("x") as out:
            json.dump(current, out, indent=2)
        return
    original = json.loads(baseline.read_text())
    if original.keys() != current.keys() or any(
        resource_name(k, r) in owned[k] for k, rows in original.items() for r in rows
    ):
        raise RuntimeError("invalid baseline")
    changes = {}
    for k, rows in current.items():
        other = {r for r in rows if resource_name(k, r) not in owned[k]}
        changes[k] = {
            "added": sorted(other - set(original[k])),
            "removed": sorted(set(original[k]) - other),
        }
    print(
        json.dumps({"project": project, "phase": phase, "unrelated_changes": changes}),
        flush=True,
    )
    if any(v for pair in changes.values() for v in pair.values()):
        raise RuntimeError("unrelated Docker inventory changed")
    if phase == "before":
        verify_owned(project)
    if phase == "after" and any(
        resource_name(k, r) in resources(project)[k]
        for k, rows in current.items()
        for r in rows
    ):
        raise RuntimeError("fixture resources remain after teardown")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["snapshot", "before", "after"])
    parser.add_argument("baseline", type=Path)
    parser.add_argument("project", choices=sorted(PROJECTS))
    opts = parser.parse_args()
    check(opts.phase, opts.baseline, opts.project)
