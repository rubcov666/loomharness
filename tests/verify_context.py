"""Exercise the three context tools through their public commands with isolated fixtures."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from verify_install import temporary_profile


TOOL = Path(os.environ.get("LOOMHARNESS_REPO", Path(__file__).resolve().parents[1])) / "loomharness/scripts/context.py"


def invoke(cwd, *args, env=None):
    return subprocess.run([sys.executable, "-I", "-X", "utf8", str(TOOL), *args], cwd=cwd, env=env,
                          capture_output=True, encoding="utf8", errors="replace", timeout=25)


def capture(cwd, log, payload, code=0):
    # Put diagnostics on stderr, as real runners do. Check that the full byte
    # stream survives, even for a skipped/empty run or invalid UTF-8.
    (cwd / "fixture.bin").write_bytes(payload)
    program = ("import pathlib,sys; sys.stderr.buffer.write(pathlib.Path('fixture.bin').read_bytes());"
               "sys.exit(int(sys.argv[1]))")
    result = invoke(cwd, "run", "--log", log, "--", sys.executable, "-c", program, str(code))
    assert result.returncode == code, result
    assert (cwd / log).read_bytes() == payload
    return result.stdout


def verify_run(cwd):
    passed = b"test_invoice (__main__.Suite.test_invoice) ... ok\n"
    clean = capture(cwd, "ok.log", passed * 100 + b"Ran 100 tests\nOK\n")
    assert "test_invoice" not in clean and "=100" in clean and "Ran 100 tests" in clean
    for label, payload, code, signals in (
        ("early", b"FAILED tests/test_invoice.py::test_cents\n" + passed * 100 + b"finished\n", 1,
         ["1: FAILED", "finished"]),
        ("late", passed * 100 + b"FINAL: checksum mismatch in ledger\n", 17, ["101: FINAL", "exit=17"]),
        ("skip", passed + b"test_tax ... skipped 'engine missing'\nOK (skipped=1)\n", 0,
         ["engine missing", "skipped=1"]),
        ("none", b"Ran 0 tests in 0.001s\nOK\n", 0, ["Ran 0 tests"]),
        ("empty", b"", 0, ["REVIEW"]),
        ("warn", b"tests/test_x.py::test_x PASSED [100%]\nWarning: fallback parser\n", 0, ["fallback parser"]),
        ("rust", b"test ledger::balance ... ok\nerror: type mismatch\n", 101, ["type mismatch", "=1"]),
        ("build", b"[1/2] Building CXX object src/main.o\ncompiler: bad token\n"
         b"ninja: build stopped: subcommand failed.\n", 1, ["build steps=1", "bad token", "build stopped"]),
        ("bytes", b"\xff bad byte\n", 2, ["\\xff"]),
        ("long", b"error: " + b"x" * 5000 + b" tail\n", 2, ["REVIEW"]),
        ("short", b"stage\n" * 35 + b"cause-tag=CASE732\n" + b"stage\n" * 35, 2, ["cause-tag=CASE732"]),
    ):
        summary = capture(cwd, label + ".log", payload, code)
        assert all(s in summary for s in signals), (label, summary)
    repeated = capture(cwd, "repeat.log", b"polling\n" * 600 + b"warning: retry\n" * 20
                       + b"FATAL: storage closed\n" + b"polling\n" * 40, 4)
    assert repeated.splitlines()[1:] == ["621: FATAL: storage closed", "1-600: polling",
                                        "601-620: warning: retry", "622-661: polling"], repeated
    common = b"x" * 500
    clipped = capture(cwd, "different.log", (common + b"A\n") * 10 + (common + b"B\n") * 10)
    assert "1-10:" in clipped and "11-20:" in clipped and "REVIEW" in clipped, clipped
    colored = capture(cwd, "colored.log", b"\x1b[31merror: unavailable\x1b[0m\n" * 15, 3)
    assert "1-15: error: unavailable" in colored and "\x1b" not in colored
    envelope = b'<Objs Version="1.1.0.1" xmlns="http://schemas.microsoft.com/powershell/2004/04">'
    progress = b'<Obj S="progress"><S N="Activity">loading modules</S></Obj>'
    xml = envelope + progress + b'</Objs>'
    displayed = capture(cwd, "powershell.log", b"#< CLIXML\r\n" + xml + b"\r\n" + xml + b"next step\r\n"
                        + b"before" + xml + b"after\r\n" + envelope + progress
                        + b'<S S="Error">missing &amp; failed</S><S S="Warning">retry</S></Objs>\r\n', 7)
    assert all(s in displayed for s in ("3: next step", "4: beforeafter", "5: Error: missing & failed", "Warning: retry"))
    assert "loading modules" not in displayed and "CLIXML" not in displayed
    full = capture(cwd, "short-powershell.log", xml + b"\n" + b"z" * 430 + b"\n")
    assert "Full output" in full and "loading modules" not in full and "z" * 430 in full
    unknown = envelope + progress + b'<Obj S="error"><Ref RefId="0"/></Obj></Objs>'
    foreign = b'<Objs xmlns="urn:foreign"><Obj S="progress"/></Objs>'
    broken = envelope + b'<Obj S="progress"></Objs>'
    kept = capture(cwd, "unknown-xml.log", b"\n".join((unknown, foreign, broken)))
    assert all(x.decode() in kept for x in (unknown, foreign, broken))
    noise = b"".join(f"phase {i} ".encode() + b"x" * 100 + b"\n" for i in range(40))
    overflow = capture(cwd, "overflow.log", noise + b"FATAL: storage closed\n" + b"error!!\n" * 40, 4)
    assert "41: FATAL: storage closed" in overflow and "REVIEW" in overflow and "15" in overflow
    warnings = b"".join(f"warning: retry {i}\n".encode() for i in range(30))
    late = capture(cwd, "late-fatal.log", noise + warnings + b"x" * 500 + b" FATAL: storage closed\n" + noise, 4)
    assert "FATAL: storage closed" in late.splitlines()[1] and "warning: retry" in late
    short_fatal = capture(cwd, "short-with-fatal.log", warnings + b"FATAL: storage closed\n" + warnings, 4)
    assert short_fatal.index("FATAL: storage closed") < short_fatal.index("warning: retry")
    again = invoke(cwd, "run", "--log", "ok.log", "--", sys.executable, "-c", "raise SystemExit(9)")
    assert again.returncode != 0 and (cwd / "ok.log").read_bytes().endswith(b"Ran 100 tests\nOK\n")
    (cwd / "test_ledger.py").write_text(
        "import unittest\nclass Ledger(unittest.TestCase):\n"
        "    def test_amount(self): self.fail('wrong cents')\n"
        "    def test_load(self): raise ValueError('unknown currency')\n"
        "    @unittest.skip('no provider')\n    def test_remote(self): pass\n"
        "    def test_valid(self): self.assertTrue(True)\n", encoding="utf8")
    real = invoke(cwd, "run", "--log", "ledger.log", "--", sys.executable, "-m", "unittest", "-v", "test_ledger")
    assert real.returncode == 1 and all(label in real.stdout for label in
           ("wrong cents", "unknown currency", "no provider", "failures=1", "errors=1", "skipped=1")), real


def verify_scratch(cwd):
    a = json.loads(invoke(cwd, "scratch", "open").stdout)
    ticket = "a" * 20
    worktree = cwd / "worker checkout"
    worktree.mkdir()
    b = json.loads(invoke(worktree, "scratch", "--project", str(cwd), "open", ticket).stdout)
    assert json.loads(invoke(cwd, "scratch", "open", ticket).stdout) == b
    one, two = Path(a["path"]), Path(b["path"])
    assert one != two and one.parent == two.parent == cwd.resolve() / ".loomharness" / "tmp"
    keep = cwd / "evidence.log"
    keep.write_text("verified output", encoding="utf-8")
    (one / "temporary.txt").write_text("discard", encoding="utf-8")
    (two / "in-flight.txt").write_text("another assignment", encoding="utf-8")
    unrelated = one.parent / ("b" * 32)
    unrelated.mkdir()
    assert invoke(cwd, "scratch", "clean", unrelated.name).returncode
    assert invoke(cwd, "scratch", "clean", "../evidence.log").returncode
    try:
        (one / "linked.log").symlink_to(keep)
    except OSError:
        if os.name != "nt":
            raise
    assert json.loads(invoke(cwd, "scratch", "clean", a["token"]).stdout)["removed"]
    assert not one.exists() and two.is_dir() and unrelated.is_dir() and keep.is_file()
    assert not json.loads(invoke(cwd, "scratch", "clean", a["token"]).stdout)["removed"]
    program = ("import os,pathlib,sys,tempfile; path=pathlib.Path(os.environ['LOOMHARNESS_SCRATCH']);"
               " assert pathlib.Path(tempfile.gettempdir())==path; (path/'output.tmp').touch(); print(path); sys.exit(7)")
    command = invoke(cwd, "scratch", "run", "--", sys.executable, "-c", program)
    assert command.returncode == 7, command
    used = Path(command.stdout.strip())
    assert used.parent == two.parent and not used.exists() and two.is_dir()


def verify_audit(cwd):
    home = cwd / "home"
    home.mkdir()
    (home / "AGENTS.md").write_text("Global instructions loaded for each task.\n", encoding="utf8")
    child = cwd / "service"
    child.mkdir()
    duplicate = "Check the signed invoice against the current tax fixture."
    (cwd / "AGENTS.md").write_text(duplicate + "\nOther root guidance.\n", encoding="utf8")
    (child / "AGENTS.md").write_text("Shadowed\n", encoding="utf8")
    (child / "AGENTS.override.md").write_text(duplicate + "\n", encoding="utf8")
    deep = child / "deep"
    deep.mkdir()
    (deep / "TEAM.md").write_text("x" * 200 + "\n", encoding="utf8")
    (home / "config.toml").write_text(
        'project_doc_fallback_filenames=["TEAM.md"]\nproject_doc_max_bytes=150\n'
        '[mcp_servers.sample]\ncommand="fixture-private-command"\nenabled=false\n'
        '[mcp_servers.sample.env]\nTOKEN="fixture-private-value"\n', encoding="utf8")
    proc = invoke(deep, "audit", env=dict(os.environ, CODEX_HOME=str(home)))
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout
    assert "$CODEX_HOME/AGENTS.md" in out and "AGENTS.md:1 = service/AGENTS.override.md:1" in out, out
    assert "service/AGENTS.md" not in out and "sample | off" in out and "fixture-private" not in out
    used = 150 - len((cwd / "AGENTS.md").read_bytes()) - len((child / "AGENTS.override.md").read_bytes())
    assert f"{used}/" in out and "service/deep/TEAM.md" in out and duplicate not in out, out


def verify_map(cwd):
    (cwd / "service").mkdir(exist_ok=True)
    (cwd / "tracked.py").write_text("def discount_rate():\n    return 5\n", encoding="utf8")
    (cwd / "usage.ts").write_text("const rate = discount_rate();\n", encoding="utf8")
    (cwd / "ignored.py").write_text("def discount_rate(): pass", encoding="utf8")
    (cwd / ".gitignore").write_text("ignored.py\n", encoding="utf8")
    subprocess.run(["git", "add", "tracked.py"], cwd=cwd, check=True)
    (cwd / "too_large.py").write_bytes(b" " * (1024 ** 2 + 1))
    (cwd / "bad.py").write_bytes(b"\xff\n")
    res = invoke(cwd / "service", "map", "discount_rate", "--limit", "1")
    assert res.returncode == 0 and "tracked.py:1  discount_rate" in res.stdout, res
    assert "Matching files: 2" in res.stdout and "Skipped files:" in res.stdout
    all_rows = invoke(cwd, "map", "discount_rate")
    assert "usage.ts:1" in all_rows.stdout and "ignored.py" not in all_rows.stdout
    hidden = cwd / ".build"
    hidden.mkdir()
    (hidden / "rules").write_text("def release_gate(): pass\n", encoding="utf8")
    (hidden / "new").write_text("release_gate()\n", encoding="utf8")
    (cwd / "generated.py").write_text("release_gate()\n", encoding="utf8")
    with (cwd / ".gitignore").open("a") as ignored:
        ignored.write(".build/rules\ngenerated.py\n")
    subprocess.run(["git", "add", "-f", ".build/rules"], cwd=cwd, check=True)
    locations = invoke(cwd / "service", "map", "release_gate")
    output = locations.stdout.replace("\\", "/")
    assert locations.returncode == 0 and ".build/rules:1  release_gate" in output, locations
    assert output.splitlines()[0].endswith("Directory: ..") and cwd.as_posix() not in output
    assert ".build/new:1" in output and "generated.py" not in output
    assert invoke(cwd, "map", "missing_widget").returncode == 1
    assert invoke(cwd, "map", "", "--limit", "0").returncode != 0


def verify_generic(cwd):
    (cwd / "terms-Ω").write_text("Résumé by agreement\n", encoding="utf8")
    (cwd / "support").mkdir()
    (cwd / "support" / "source.txt").write_text("Accepted résumé\n", encoding="utf8")
    (cwd / "import.zig").write_text("const renewal = true;\n", encoding="utf8")
    (cwd / "bytes.bin").write_bytes(b"\x00renewal")
    sources = invoke(cwd, "map", "résumé").stdout.replace("\\", "/")
    assert "terms-Ω:1" in sources and "support/source.txt:1" in sources, sources
    found = invoke(cwd, "map", "renewal")
    assert "import.zig:1" in found.stdout and "bytes.bin" not in found.stdout
    args = ("reuse", "--input", "terms-Ω", "--input", "layout.txt", "--result", "export.bin",
            "--record", "export.receipt", "--method", "Export 1.0 A4")
    (cwd / "layout.txt").write_text("A4")
    artifact = cwd / "export.bin"
    artifact.write_bytes(b"\x01\x02")
    assert invoke(cwd, *args).returncode != 0
    assert invoke(cwd, *args, "--save").returncode == 0
    assert invoke(cwd, *args).stdout.strip() == "UNCHANGED"
    assert invoke(cwd, *args[:-1], "Export 1.0 A3").returncode != 0
    (cwd / "layout.txt").write_text("A3")
    assert invoke(cwd, *args).returncode != 0
    (cwd / "layout.txt").write_text("A4")
    artifact.write_bytes(b"\x01\x03")
    assert invoke(cwd, *args).returncode != 0
    assert invoke(cwd, *args, "--save").returncode == 0
    assert invoke(cwd, *args).returncode == 0
    receipt = cwd / "export.receipt"
    receipt.write_text("user data")
    assert invoke(cwd, *args, "--save").returncode != 0 and receipt.read_text() == "user data"


def verify_background(cwd):
    program = ("import pathlib,sys,time; time.sleep(0.35); "
               "p=pathlib.Path('count'); p.write_text((p.read_text() if p.exists() else '')+'1'); "
               "print('warning: upstream retry'); print('x' * 500 + ' FATAL: database unavailable'); sys.exit(7)")
    argv = ("start", "--id", "sample", "--revision", "rev-1", "--", sys.executable, "-c", program)
    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [pool.submit(invoke, cwd, *argv) for _ in range(2)]
        for call in calls:
            result = call.result()
            assert result.returncode == 0 and json.loads(result.stdout)["run_id"] == "sample", result
    assert invoke(cwd, "start", "--id", "sample", "--", sys.executable, "-V").returncode != 0
    observed = invoke(cwd, "wait", "sample", "--seconds", "8")
    result = json.loads(observed.stdout)
    assert observed.returncode == 7 and result["state"] == "failed" and result["exit_code"] == 7
    assert result["revision"] == "rev-1" and "FATAL: database unavailable" in result["error"]
    assert (cwd / "count").read_text() == "1"
    assert Path(result["log"]).read_text().splitlines() == [
        "warning: upstream retry", "x" * 500 + " FATAL: database unavailable"]
    assert json.loads(invoke(cwd, "status", "sample").stdout) == result
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "harness_run_watch", "arguments": {"project": str(cwd), "run_id": "sample", "wait_seconds": 1}}}
    response = subprocess.run([sys.executable, "-I", "-X", "utf8", str(TOOL.with_name("mcp_server.py"))],
                              cwd=cwd, input=json.dumps(request) + "\n", encoding="utf-8",
                              capture_output=True, timeout=8, check=True)
    reply = json.loads(response.stdout)["result"]
    assert not reply["isError"] and json.loads(reply["content"][0]["text"]) == result

    sleep_command = [sys.executable, "-c", "import time; time.sleep(15)"]
    assert invoke(cwd, "start", "--id", "deadline", "--timeout", "0.5", "--", *sleep_command).returncode == 0
    waiting = invoke(cwd, "wait", "deadline", "--seconds", "0")
    assert waiting.returncode == 124
    state = json.loads(waiting.stdout)
    assert state["state"] == "timed_out" or state["wait_timed_out"]
    finished = invoke(cwd, "wait", "deadline", "--seconds", "8")
    assert finished.returncode == 124 and json.loads(finished.stdout)["state"] == "timed_out"

    checks = [
        {"name": "info", "argv": [sys.executable, "-c", "print('fields')"], "output": True},
        {"name": "failed", "argv": [sys.executable, "-c", "raise SystemExit('error: missing result')"]},
    ]
    manifest = cwd / "batch.json"
    manifest.write_text(json.dumps(checks), encoding="utf-8")
    from verify_resources import NORMAL, cache_sample

    profile = cwd / "batch-profile"
    cache_sample(profile, NORMAL)
    completed = invoke(cwd, "batch", str(manifest), "--jobs", "2", env=dict(os.environ, CODEX_HOME=str(profile)))
    first, second = json.loads(completed.stdout)
    assert completed.returncode == 1 and first["output"] == "fields"
    assert second["error"] == "error: missing result"


if __name__ == "__main__":
    from project_context_cases import run_checks
    with temporary_profile() as folder:
        run_checks(folder, TOOL)
    with temporary_profile() as plain_folder:
        verify_generic(plain_folder)
    with temporary_profile() as cwd:
        subprocess.run(["git", "init", "-q"], cwd=cwd, check=True)
        verify_run(cwd)
        verify_scratch(cwd)
        verify_background(cwd)
        if shutil.which("codex"):
            verify_audit(cwd)
        else:
            print("SKIP: native instruction audit (Codex CLI unavailable)")
        verify_map(cwd)
    print("PASS: summaries and raw evidence, scratch isolation and cleanup, instruction layers and MCP, ranked source locations")
