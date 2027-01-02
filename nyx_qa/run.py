"""Local gates. Only a complete, comparable Full run can be READY."""
import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from nyx_qa import live, support

RELEASE_GROUPS = {"snapshot and source consistency", "core", "contracts", "catalog", "bridge",
                  "r2-js", "studio", "installer", "local-setup", "llama-cuda", "copy-storage",
                  "windows-transfer", "managed-python", "bootstrap-and-resume", "studio-build", "live"}
MODES = ("quick", "regression", "windows", "live", "performance", "full")
UI = ("active-reasoning-intent", "chat-stream-*", "reasoning-duration",
      "reasoning-live-tail", "sse-*", "stop-persists-cancelled", "thinking-fold", "nyx-channel")


def git(*args, **kwargs):
    return subprocess.check_output(["git", "-C", ROOT, *args], text=True, **kwargs).strip()


def revision(staged):
    head = git("rev-parse", "--verify", "HEAD")
    if git("diff", "--name-only") or git("ls-files", "--others", "--exclude-standard"):
        raise support.Blocked("Stage new or modified files before testing. No files were changed.")
    tree = git("write-tree")
    if not staged and git("rev-parse", "HEAD^{tree}") != tree:
        raise support.Blocked("Use -Staged for pending changes or test a committed candidate.")
    return {"commit": head, "tree": tree, "staged": staged}


def export(folder, tree):
    # A private index also supports a baseline ref without switching the user's checkout.
    env = dict(os.environ, GIT_INDEX_FILE=str(folder.with_suffix(".index")))
    git("read-tree", tree, env=env)
    prefix = folder.resolve().as_posix() + "/"
    git("-c", "core.longpaths=true", "checkout-index", "--all", "--prefix=" + prefix, env=env)


def check_temp(folder):
    if any((p / ".git").exists() for p in (folder, *folder.parents)):
        raise support.Blocked("Choose a system temporary folder outside every Git working tree for TMP/TEMP/TMPDIR.")


def environment(home):
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(
        ("GIT_", "NYX_", "UNSLOTH_", "STUDIO_", "PYTHON", "HF_", "VIRTUAL_ENV",
         "CONDA_", "NODE_OPTIONS", "NODE_PATH", "UV_", "GH_", "GITHUB_"))}
    env.update(POWERSHELL_TELEMETRY_OPTOUT="1", DOTNET_CLI_TELEMETRY_OPTOUT="1",
               POWERSHELL_UPDATECHECK="Off", HOME=str(home), USERPROFILE=str(home), PYTHONDONTWRITEBYTECODE="1",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               HF_HUB_OFFLINE="1", HF_HOME=str(home / "hf"), TORCH_HOME=str(home / "torch"),
               TMP=str(home), TEMP=str(home), TMPDIR=str(home), PYTHONUTF8="1",
               NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
    return env


def totals(log, kind):
    if kind == "node":
        values = {name: int(n) for name, n in re.findall(
            r"^# (tests|pass|fail|cancelled|skipped|todo) (\d+)\s*$", log, re.M)}
        if not values.get("tests") or len(values) != 6 or values["cancelled"] or values["fail"]:
            raise ValueError("Missing or failed Node test summary")
        skipped = values["skipped"] + values["todo"]
        if values["tests"] != values["pass"] + skipped:
            raise ValueError("Unaccounted Node results")
        return dict(tests=values["tests"], skipped=skipped)
    if kind == "python":
        line, = re.findall(r"^NYX_TEST_RESULT (.+)$", log, re.M)
        stats = json.loads(line)
        if not stats["tests"] or stats["failures"]:
            raise ValueError("Missing or failed Python test summary")
        return stats
    return {}


class Run:
    def __init__(self, args, output):
        self.args = args
        self.output = output
        self.report = dict(schema="nyx.checks/1", mode=args.mode, groups=[],
                           utc=datetime.now(timezone.utc).isoformat(), python=sys.version.split()[0],
                           platform=sys.platform, ready=False)

    def step(self, name, check):
        print(f"NYX | {name} ...", flush=True)
        start = time.monotonic()
        row = dict(name=name, status="FAIL")
        self.report["groups"].append(row)
        try:
            row.update(check() or {})
            row["status"] = "BLOCKED" if row.get("skipped") else "PASS"
        except support.Blocked as exc:
            row.update(status="BLOCKED", reason=str(exc))
        except Exception as exc:
            row["reason"] = type(exc).__name__
            print(str(exc)[:600], file=sys.stderr)
        row["seconds"] = round(time.monotonic() - start, 3)
        detail = str(row["tests"]) + " tests" if "tests" in row else row.get("reason")
        print(f"NYX | {name} | {row['status']}" + (" | " + detail if detail else ""), flush=True)
        return row["status"] == "PASS"

    def execute(self, cmd, kind=None, cwd=None, env=None):
        try:
            proc = subprocess.run(cmd, cwd=cwd or self.src, env=env or self.env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8",
                                  errors="replace", timeout=self.args.timeout)
        except FileNotFoundError:
            raise support.Blocked("Missing executable " + Path(cmd[0]).name) from None
        if proc.returncode:
            print(proc.stdout[-3500:], file=sys.stderr)
            if "ModuleNotFoundError: No module named" in proc.stdout:
                missing = re.findall(r"ModuleNotFoundError: No module named '([^']+)'", proc.stdout)
                if missing and set(missing) <= {"fastapi", "httpx", "starlette", "pydantic"}:
                    raise support.Blocked("Install missing test dependencies in the development environment.")
            raise RuntimeError(f"{Path(cmd[0]).name} exited with {proc.returncode}")
        return totals(proc.stdout, kind)

    def suite(self, name, exe=sys.executable):
        self.step(name, lambda: self.execute([exe, "-B", "-m", "nyx_qa.suites", name], "python"))

    def node(self, ui=False):
        folder = self.src / "studio/frontend" if ui else self.src
        files = ["r2/nyx-turn.test.mjs"]
        if ui:
            support.prepare_ui(ROOT, folder, self.cache, self.args.prepare)
            files = []
            for pattern in UI:
                matches = sorted((folder / "tests").glob(pattern + ".test.ts"))
                if not matches:
                    raise ValueError("Missing UI suite " + pattern)
                files.extend(str(p.relative_to(folder)) for p in matches)
        return self.execute(["node", "--experimental-strip-types", "--test", "--test-reporter=tap",
                             *files], "node", cwd=folder)

    def studio_build(self):
        if not self.args.prepare:
            raise support.Blocked("Use -Prepare for the isolated npm production build.")
        folder = self.src / "studio/frontend"
        npm = shutil.which("npm.cmd" if os.name == "nt" else "npm", path=self.env["PATH"])
        if not npm:
            raise support.Blocked("npm unavailable")
        env = dict(self.env, NODE_OPTIONS="--max-old-space-size=6144", npm_config_update_notifier="false")
        self.execute([npm, "ci", "--ignore-scripts", "--prefer-offline", "--no-audit", "--no-fund"],
                     cwd=folder, env=env)
        self.execute([npm, "run", "build"], cwd=folder, env=env)
        from standalone.update_channel import ENTRY
        dist = folder / "dist"
        if not (dist / "index.html").is_file() or not (dist / ENTRY).is_file() or not any((dist / "assets").glob("*.js")):
            raise ValueError("Studio build incomplete")

    def windows(self):
        def run_script(file):
            return self.execute(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
                                 "RemoteSigned", "-File", str(file)])
        if os.name != "nt":
            def unavailable():
                raise support.Blocked("Requires Windows x64 and Windows PowerShell.")
            self.step("windows", unavailable)
            return
        scripts = self.src / "standalone/windows"
        for action in ("local-setup", "llama-cuda", "copy-storage"):
            self.step(action, lambda: run_script(scripts / ("test-" + action + ".ps1")))
        self.step("windows-transfer", lambda: self.execute(
            [sys.executable, "-B", "-m", "standalone.windows.check_transfer"]))
        def runtime():
            if sys.version_info[:2] != (3, 12) or not shutil.which("uv", path=self.env["PATH"]):
                raise support.Blocked("Use the installer Python 3.12 and portable uv for managed Python checks.")
            self.execute([sys.executable, "-B", "-m", "standalone.windows.check_runtime_python"])
        self.step("managed-python", runtime)
        def bootstrap():
            if not self.args.prepare:
                raise support.Blocked("Use -Prepare to allow the disposable bootstrap dependency downloads.")
            run_script(self.src / "nyx_qa/bootstrap.ps1")
        self.step("bootstrap-and-resume", bootstrap)

    def checks(self, tmp):
        a = self.args
        check_temp(tmp)
        self.src = tmp / "source"
        self.env = environment(tmp / "profile")
        self.env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + self.env["PATH"]
        self.cache = Path(git("rev-parse", "--absolute-git-dir")) / "nyx-checks/cache"
        self.report["source"] = revision(a.staged)
        export(self.src, self.report["source"]["tree"])
        self.report["git"] = git("--version")
        if shutil.which("node", path=self.env["PATH"]):
            self.report["node"] = subprocess.check_output(["node", "--version"], env=self.env, text=True).strip()
        # Do not pass Git hook index variables, a developer database or a running profile to children.
        if a.mode in ("quick", "regression", "full"):
            for name in ("core", "contracts", "catalog"):
                self.suite(name)
            if a.mode == "quick":
                self.suite("packaging")  # part of installer discovery in the other modes
        if a.mode in ("regression", "full"):
            py = support.cuda_python(a.installed, optional=True)
            self.suite("bridge", py or sys.executable)
            self.step("r2-js", self.node)
            self.step("studio", lambda: self.node(True))
        if a.mode in ("regression", "windows", "full"):
            self.suite("installer")
        if a.mode == "full":
            self.step("studio-build", self.studio_build)
        if a.mode in ("windows", "full"):
            self.windows()
        if a.mode in ("live", "performance", "full"):
            self.step("live", lambda: self.measure(tmp))
        if revision(a.staged) != self.report["source"]:
            raise support.Blocked("Source changed during the run. Repeat on a stable revision.")

    def measure(self, tmp):
        a = self.args
        config = live.resolve(a)
        baseline = None
        if a.mode == "full" and not (a.baselineref or a.baseline):
            raise support.Blocked("Full needs a reference. Use Live to record one.")
        if a.baselineref:
            old = git("rev-parse", "--verify", "--end-of-options", a.baselineref + "^{commit}")
            git("merge-base", "--is-ancestor", old, "HEAD")
            folder = tmp / "reference"
            export(folder, old)
            self.report["reference"] = old
            baseline = live.sample(folder, config, tmp, environment(tmp / "reference-profile"), a.timeout)
            self.report["reference_run"] = baseline
        elif a.baseline:
            data = json.loads(a.baseline.read_bytes())
            if data.get("schema") != "nyx.checks/1" or data.get("verdict") != "PASS":
                raise support.Blocked("Supply a successful NYX baseline report.")
            if "measurements" not in data or data["source"].get("staged"):
                raise support.Blocked("Use a live baseline from a committed snapshot.")
            baseline = data["measurements"]
            self.report["reference"] = data["source"]["commit"]
            if not re.fullmatch(r"[0-9a-f]{40,64}", self.report["reference"]):
                raise ValueError("Malformed baseline revision")
            git("merge-base", "--is-ancestor", self.report["reference"], "HEAD")
        if a.mode == "full" and self.report.get("reference") == self.report["source"]["commit"]:
            raise support.Blocked("Compare two distinct revisions for a release.")
        result = live.sample(self.src, config, tmp, self.env, a.timeout)
        self.report["measurements"] = result
        self.report["tolerance_percent"] = a.tolerance
        live.validate_samples(config, result)
        if baseline is not None:
            live.validate_samples(config, baseline)
        problems = live.evaluate(result, baseline, a.tolerance)
        if problems:
            self.report["regressions"] = problems
            raise ValueError(", ".join(problems))
        if a.mode in ("performance", "full"):
            if not baseline or a.tolerance is None:
                raise support.Blocked("Provide -Baseline or -BaselineRef and an explicit -Tolerance percentage.")
        return {"samples": len(result["rows"])}

    def finish(self):
        states = {row["status"] for row in self.report["groups"]}
        result = 1 if "FAIL" in states else 2 if states != {"PASS"} else 0
        verdict = ("PASS", "FAIL", "BLOCKED")[result]
        if self.args.mode == "full" and not result:
            seen = {row["name"] for row in self.report["groups"]}
            missing = sorted(RELEASE_GROUPS - seen)
            if missing or "reference" not in self.report or "measurements" not in self.report:
                self.report["missing_groups"] = missing
                result, verdict = 2, "BLOCKED"
        ready = result == 0 and self.args.mode == "full" and not self.args.staged
        count = sum(g.get("tests", 0) - g.get("skipped", 0) for g in self.report["groups"])
        self.report.update(verdict=verdict, ready=ready, passed_tests=count)
        support.save(self.output / "report.json", self.report)
        print(f"NYX | {verdict} | {count} automated tests passed | " + ("READY" if ready else "NOT READY"))
        print(self.output / "report.json")
        return result


def arguments(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", type=str.lower, choices=MODES, nargs="?", default="regression")
    p.add_argument("--installed", type=Path, default=ROOT)
    for name in ("server", "model", "cases", "outputdirectory"):
        p.add_argument("--" + name, type=Path)
    p.add_argument("--checkpoint")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--baseline", type=Path)
    group.add_argument("--baselineref")
    p.add_argument("--prepare", action="store_true")
    p.add_argument("--staged", action="store_true")
    p.add_argument("--repeats", type=int)
    p.add_argument("--context", type=int)
    p.add_argument("--maxtokens", type=int)
    p.add_argument("--tolerance", type=float)
    p.add_argument("--timeout", type=int, default=3600)
    args = p.parse_args(argv)
    if args.tolerance is not None and (args.tolerance < 0 or not math.isfinite(args.tolerance)):
        p.error("Tolerance must be a non-negative finite percentage.")
    if args.staged and args.mode != "quick":
        p.error("Only Quick can use the index before a commit.")
    if sys.version_info < (3, 12) or not shutil.which("git"):
        p.error("Python 3.12+ and Git are required.")
    return args


def main():
    args = arguments()
    folder = args.outputdirectory or Path(git("rev-parse", "--absolute-git-dir")) / "nyx-checks"
    output = folder.resolve() / uuid.uuid4().hex
    output.mkdir(parents=True)
    run = Run(args, output)
    with tempfile.TemporaryDirectory(prefix="nyx-") as td:
        run.step("snapshot and source consistency", lambda: run.checks(Path(td).resolve()))
    return run.finish()


if __name__ == "__main__":
    sys.exit(main())
