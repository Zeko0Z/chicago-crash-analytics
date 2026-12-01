"""LAB-ONLY sequential runner for the Kestra flow files (NOT Kestra, NOT part of the project).

Kestra cannot run in this sandbox (Docker Hub and Kestra downloads are blocked), so this
script executes a flow file the way Kestra's Process task runner would, as far as these
flows need it:
  * tasks in order; a task starts only if the previous one ended SUCCESS
  * io.kestra.plugin.scripts.shell.Commands: each command in /bin/sh, non-zero exit = FAILED
  * io.kestra.plugin.core.log.Log: prints the rendered message
  * the Pebble expressions used by these flows: {{ vars.x }}, {{ inputs.x }},
    {{ inputs.a == 'b' ? 'c' : 'd' }}, {{ execution.id }}, {{ tasksWithState('FAILED')[0]['taskId'] }}
  * stderr lines are shown as ERROR, stdout as INFO; "::{outputs}::" lines become outputs
  * on failure the flow-level `errors` tasks run
Paths are mapped like the docker-compose mounts: /opt/chicago -> a mirror folder whose
scripts/ and sql/ are fresh copies of the repository (data/, logs/, docs/ are lab folders),
/opt/pipeline-venv/bin/python -> the sandbox python3 (+ lab psycopg stand-in).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import yaml

REPO = Path("/home/claude/p4/chicago-crash-analytics")
MIRROR = Path("/home/claude/p4lab/opt/chicago")
PY = "/usr/local/bin/python3"


def refresh_mirror() -> None:
    for d in ("scripts", "sql"):
        shutil.rmtree(MIRROR / d, ignore_errors=True)
        shutil.copytree(REPO / d, MIRROR / d, ignore=shutil.ignore_patterns("__pycache__"))
    for d in ("data/raw", "data/clean", "logs", "docs"):
        (MIRROR / d).mkdir(parents=True, exist_ok=True)


def render(text: str, ctx: dict) -> str:
    def expr(m: re.Match) -> str:
        e = m.group(1).strip()
        t = re.fullmatch(r"inputs\.(\w+)\s*==\s*'([^']*)'\s*\?\s*'([^']*)'\s*:\s*'([^']*)'", e)
        if t:
            return t.group(3) if str(ctx["inputs"].get(t.group(1))) == t.group(2) else t.group(4)
        if re.fullmatch(r"tasksWithState\('FAILED'\)\[0\]\['taskId'\]", e):
            return ctx["failed"][0] if ctx["failed"] else ""
        for prefix, key in (("vars.", "vars"), ("inputs.", "inputs")):
            if e.startswith(prefix):
                return str(ctx[key][e[len(prefix):]])
        if e == "execution.id":
            return ctx["execution_id"]
        raise ValueError(f"unsupported expression in lab runner: {e}")
    return re.sub(r"\{\{(.*?)\}\}", expr, text)


def log(level: str, task: str, msg: str) -> None:
    print(f"{datetime.now(timezone.utc):%H:%M:%S} {level:<5} [{task}] {msg}", flush=True)


def run_task(task: dict, ctx: dict) -> str:
    tid, ttype = task["id"], task["type"]
    if ttype == "io.kestra.plugin.core.log.Log":
        log(task.get("level", "INFO"), tid, render(task["message"], ctx))
        return "SUCCESS"
    if ttype != "io.kestra.plugin.scripts.shell.Commands":
        raise ValueError(f"unsupported task type {ttype}")
    assert task["taskRunner"]["type"] == "io.kestra.plugin.core.runner.Process", tid
    workdir = Path(tempfile.mkdtemp(prefix=f"kestra-wd-{tid}-"))
    env = dict(os.environ, WORKING_DIR=str(workdir))
    for cmd in task["commands"]:
        cmd = render(cmd, ctx).replace("/opt/pipeline-venv/bin/python", PY).replace("/opt/chicago", str(MIRROR))
        log("INFO", tid, f"$ {cmd}")
        proc = subprocess.Popen(["/bin/sh", "-c", cmd], cwd=workdir, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        out, err = proc.communicate()
        for line in out.splitlines():
            if line.startswith("::") and line.endswith("::"):
                ctx["outputs"].setdefault(tid, {}).update(json.loads(line[2:-2])["outputs"])
            else:
                log("INFO", tid, line)
        for line in err.splitlines():
            log("ERROR", tid, line)
        if proc.returncode != 0:
            log("ERROR", tid, f"Command failed with exit code {proc.returncode}")
            return "FAILED"
    for name in task.get("outputFiles", []):
        if not (workdir / name).exists():
            log("ERROR", tid, f"output file {name} not found")
            return "FAILED"
        ctx["files"].setdefault(tid, []).append(name)
    return "SUCCESS"


def main() -> int:
    flow_file, inputs = Path(sys.argv[1]), dict(a.split("=", 1) for a in sys.argv[2:])
    flow = yaml.safe_load(flow_file.read_text())
    for i in flow.get("inputs", []):
        inputs.setdefault(i["id"], i.get("defaults"))
        if i["type"] == "SELECT":
            assert inputs[i["id"]] in i["values"], f"invalid value for input {i['id']}"
    refresh_mirror()
    ctx = {"vars": flow.get("variables", {}), "inputs": inputs, "failed": [], "outputs": {}, "files": {},
           "execution_id": uuid.uuid4().hex[:22]}
    print(f"=== LAB RUN of {flow['namespace']}.{flow['id']} ({flow_file.name}) execution {ctx['execution_id']} "
          f"inputs={inputs}", flush=True)
    states, t0 = {}, time.monotonic()
    for task in flow["tasks"]:
        if ctx["failed"]:
            states[task["id"]] = "NOT RUN"
            continue
        start = time.monotonic()
        states[task["id"]] = state = run_task(task, ctx)
        log("STATE", task["id"], f"{state} in {time.monotonic() - start:.1f}s")
        if state == "FAILED":
            ctx["failed"].append(task["id"])
    if ctx["failed"]:
        for task in flow.get("errors", []):
            states["errors." + task["id"]] = run_task(task, ctx)
    final = "FAILED" if ctx["failed"] else "SUCCESS"
    print(f"=== EXECUTION {ctx['execution_id']}: {final} in {time.monotonic() - t0:.1f}s", flush=True)
    for tid, st in states.items():
        print(f"    {tid:<40} {st}")
    if ctx["files"]:
        print(f"    output files: {ctx['files']}")
    if ctx["outputs"]:
        print("    outputs: " + json.dumps(ctx["outputs"]))
    return 0 if final == "SUCCESS" else 1


if __name__ == "__main__":
    sys.exit(main())
