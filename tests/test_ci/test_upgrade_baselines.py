from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / ".github" / "scripts"
DRIVER = ROOT / "desktop/electron/scripts/test-packaged-real-update-flow.mjs"


@pytest.fixture
def nsis_regression():
    spec = importlib.util.spec_from_file_location(
        "nsis_regression", SCRIPTS / "verify-nsis-upgrade-regression.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("relative,method,field", [
    (".", "is_dir", None),
    ("old-install", "is_dir", "oldInstallObserved"),
    ("old-uninstaller.exe", "is_file", "oldUninstallerObserved"),
])
def test_nsis_directory_sampling_recovers_from_windows_access_race(
    nsis_regression, tmp_path, monkeypatch, relative, method, field,
):
    directory = tmp_path / "nsSynthetic.tmp"
    (directory / "old-install").mkdir(parents=True)
    (directory / "old-uninstaller.exe").write_bytes(b"synthetic")
    target = directory / relative
    original = getattr(Path, method)
    attempts = 0

    def sample(path):
        nonlocal attempts
        if path == target:
            attempts += 1
            if attempts <= 2:
                error = PermissionError(13, "synthetic access denied", str(path))
                error.winerror = 5
                raise error
        return original(path)

    monkeypatch.setattr(Path, method, sample)
    observed, errors = {}, []
    for seconds in (1.0, 2.0):
        nsis_regression.sample_nsis_plugin_directory(directory, observed, errors, seconds)
        if field is None:
            assert observed == {}
        else:
            assert observed[str(directory)][field] is False
    assert len(errors) == 1
    assert errors[0] == {
        "path": str(target), "sample": method, "errno": 13, "winerror": 5,
        "firstObservedSeconds": 1.0, "lastObservedSeconds": 2.0, "observations": 2,
    }
    nsis_regression.sample_nsis_plugin_directory(directory, observed, errors, 3.0)
    assert observed[str(directory)]["oldInstallObserved"] is True
    assert observed[str(directory)]["oldUninstallerObserved"] is True


def test_nsis_directory_sampling_preserves_real_evidence_after_access_race(
    nsis_regression, tmp_path, monkeypatch,
):
    directory = tmp_path / "nsSynthetic.tmp"
    (directory / "old-install").mkdir(parents=True)
    observed, errors = {}, []
    nsis_regression.sample_nsis_plugin_directory(directory, observed, errors, 1.0)
    original = Path.is_dir

    def denied(path):
        if path == directory / "old-install":
            error = PermissionError(13, "synthetic access denied", str(path))
            error.winerror = 5
            raise error
        return original(path)

    monkeypatch.setattr(Path, "is_dir", denied)
    nsis_regression.sample_nsis_plugin_directory(directory, observed, errors, 2.0)
    assert observed[str(directory)]["oldInstallObserved"] is True
    assert observed[str(directory)]["oldUninstallerObserved"] is False
    assert errors[0]["winerror"] == 5


@pytest.mark.parametrize("error_type,winerror", [
    (PermissionError, None), (PermissionError, 32), (OSError, 5),
])
def test_nsis_directory_sampling_does_not_suppress_other_errors(
    nsis_regression, tmp_path, monkeypatch, error_type, winerror,
):
    directory = tmp_path / "nsSynthetic.tmp"
    error = error_type("synthetic unexpected filesystem error")
    if winerror is not None:
        error.winerror = winerror

    def failed(_path):
        raise error

    monkeypatch.setattr(Path, "is_dir", failed)
    observed, errors = {}, []
    with pytest.raises(error_type) as raised:
        nsis_regression.sample_nsis_plugin_directory(directory, observed, errors, 1.0)
    assert raised.value is error
    assert observed == {} and errors == []


@pytest.fixture
def fresh_nsis_arguments(tmp_path):
    node = tmp_path / "synthetic-node.exe"
    node.write_bytes(b"never executed")
    return [
        "--case", "fresh", "--install-path", "default", "--node", str(node),
        "--candidate-installer", str(tmp_path / "candidate.exe"),
        "--candidate-version", "0.5.5.0", "--candidate-source-sha", "a" * 40,
        "--candidate-installer-sha256", "b" * 64, "--candidate-asar-sha256", "c" * 64,
        "--candidate-executable-sha256", "d" * 64,
        "--candidate-dependency-inventory-sha256", "e" * 64,
        "--evidence-root", str(tmp_path / "evidence"),
    ]


def test_nsis_fresh_arguments_have_no_old_baseline(nsis_regression, fresh_nsis_arguments):
    args = nsis_regression.parse_args(fresh_nsis_arguments)
    assert args.baseline_installer is None and args.baseline_version is None
    assert args.candidate_version == "0.5.5"


@pytest.mark.parametrize("extra", [
    ["--baseline-version", "0.5.4"], ["--baseline-installer", "old.exe"],
    ["--candidate-asar-sha256", ""], ["--candidate-executable-sha256", ""],
    ["--candidate-installer-sha256", ""], ["--candidate-dependency-inventory-sha256", ""],
    ["--case", "baseline"], ["--case", "readlock"], ["--case", "longpath"],
])
def test_nsis_rejects_ambiguous_baselines_and_unbound_candidates(
    nsis_regression, fresh_nsis_arguments, extra,
):
    with pytest.raises(SystemExit):
        nsis_regression.parse_args([*fresh_nsis_arguments, *extra])


@pytest.mark.parametrize("case", ["baseline", "readlock", "longpath"])
def test_nsis_upgrade_still_requires_pinned_baseline(nsis_regression, fresh_nsis_arguments, case):
    args = nsis_regression.parse_args([
        *fresh_nsis_arguments, "--case", case,
        "--baseline-installer", "old.exe", "--baseline-version", "0.5.4",
    ])
    assert args.case == case and args.baseline_version == "0.5.4"


def _fresh_interaction_success():
    desktop_records = _fresh_shutdown_log()
    main_records = [
        {"event": "observation-start", "index": 0, "at": "2026-09-17T01:00:00.000Z"},
        {"event": "cleanup-start", "index": 1, "at": "2026-09-17T01:00:01.000Z"},
        {"event": "observation-exit", "index": 2, "at": "2026-09-17T01:00:02.000Z",
         "code": 0, "writeErrors": 0},
    ]

    def summary(records):
        raw = ("\n".join(json.dumps(item) for item in records) + "\n").encode()
        return {
            "complete": True, "malformedRecords": 0, "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(), "records": records,
        }

    return {
        "reportType": "packaged-first-send", "schemaVersion": 2,
        "ok": True, "executable": "OpenSquilla.exe", "iterations": 20,
        "rpc": {"chatSend": 40, "uniqueSessions": 20}, "provider": {"chatRequestCount": 40},
        "renderer": {
            "pageErrors": 0, "consoleErrors": 0, "pageErrorDetails": [], "consoleErrorDetails": [],
        },
        "externalRendererRequests": 0,
        "observation": {
            "completed": True, "errors": [], "targetPageId": 1, "targetWebContentsId": 7,
            "subframePageIds": [],
            "mainConsoleRecords": [], "journal": summary(main_records),
        },
        "acceptance": {
            "version": 1, "cleanupSucceeded": True, "consoleMatches": [],
            "unexpectedConsoleIndices": [], "unexpectedMainRecordIndices": [],
            "unexpectedDesktopRecordIndices": [], "failures": [],
        },
        "desktopLog": {
            **summary(desktop_records),
            "forbiddenErrorCount": 0, "unexpectedRendererErrorCount": 0,
            "eventCounts": {record["event"]: 1 for record in desktop_records},
        },
    }


def test_nsis_fresh_probe_requires_final_report_after_phase_logs(nsis_regression):
    success = _fresh_interaction_success()
    output = '\ufeff{"phase":"cleanup-complete"}\n' + json.dumps(success, indent=2)
    assert nsis_regression.fresh_interaction_result(output) == success
    with pytest.raises(RuntimeError, match="did not pass"):
        nsis_regression.fresh_interaction_result(output + '\n{"phase":"unfinished"}')


@pytest.mark.parametrize("missing", ["ok", "rpc", "provider", "renderer", "desktopLog"])
def test_nsis_fresh_probe_rejects_incomplete_success(nsis_regression, missing):
    report = _fresh_interaction_success()
    del report[missing]
    with pytest.raises(RuntimeError):
        nsis_regression.fresh_interaction_result(json.dumps(report))


@pytest.mark.parametrize("event", [
    "before_quit", "quit_gateway_shutdown_requested", "quit_gateway_exit",
])
def test_nsis_fresh_probe_requires_normal_quit(nsis_regression, event):
    report = _fresh_interaction_success()
    del report["desktopLog"]["eventCounts"][event]
    with pytest.raises(RuntimeError, match="normal Quit"):
        nsis_regression.fresh_interaction_result(json.dumps(report))


def _fresh_shutdown_log():
    # Native packaged first-send evidence: Gateway clean exit precedes commit.
    return [dict(at="2026-09-17T01:00:01.000Z", **record) for record in [
        {"event": "before_quit", "gatewayDrainInFlight": False},
        {"event": "quit_gateway_shutdown_requested", "accepted": True, "alreadyStopping": False},
        {"event": "quit_gateway_exit", "exited": True, "hardTerminated": False},
        {"event": "desktop_exit_phase", "from": "draining", "to": "committed",
         "reason": "all lifecycle-owned Gateways exited"},
    ]]


@pytest.mark.parametrize("mutation", [
    "none", "hard-terminated", "not-exited", "missing-commit", "reversed", "late-dirty-exit",
])
def test_nsis_fresh_normal_quit_requires_clean_gateway_then_commit(nsis_regression, mutation):
    records = _fresh_shutdown_log()
    if mutation == "hard-terminated":
        records[2]["hardTerminated"] = True
    elif mutation == "not-exited":
        records[2]["exited"] = False
    elif mutation == "missing-commit":
        records.pop()
    elif mutation == "reversed":
        records.reverse()
    elif mutation == "late-dirty-exit":
        records.append({"event": "quit_gateway_exit", "exited": True, "hardTerminated": True})
    output = "\n".join(json.dumps(item) for item in records)
    if mutation == "none":
        assert nsis_regression.fresh_shutdown_evidence(output) == {
            "gatewayExitCount": 1, "allGatewayExitsClean": True, "committedAfterGatewayExits": True,
        }
    else:
        with pytest.raises(RuntimeError):
            nsis_regression.fresh_shutdown_evidence(output)


@pytest.mark.parametrize("install_mode", ["default", "custom"])
def test_nsis_fresh_installs_bound_candidate_then_launches_unseeded_installed_exe(
    nsis_regression, fresh_nsis_arguments, tmp_path, monkeypatch, install_mode,
):
    module = nsis_regression
    audit = module.Audit.__new__(module.Audit)
    audit.args = module.parse_args([*fresh_nsis_arguments, "--install-path", install_mode])
    audit.root = tmp_path / "isolated"
    audit.install = audit.root / (
        "default-install" if install_mode == "default" else "Custom Apps/OpenSquilla"
    )
    audit.user_data = audit.root / "fresh-user-data"
    audit.evidence = tmp_path / "evidence"
    audit.evidence.mkdir()
    audit.short_temp = audit.root / "t"
    audit.short_temp.mkdir(parents=True)
    audit.report = {"proofs": {"fixedUpgrade": None, "restart": None}}
    candidate = Path(audit.args.candidate_installer)
    candidate.write_bytes(b"candidate installer")
    audit.args.candidate_installer_sha256 = module.digest(candidate)
    bindings = {
        "OpenSquilla.exe": "candidate_executable_sha256",
        "resources/app.asar": "candidate_asar_sha256",
        "resources/runtime/gateway/dependency-inventory.json": (
            "candidate_dependency_inventory_sha256"
        ),
    }
    for name, attribute in bindings.items():
        setattr(audit.args, attribute, hashlib.sha256(name.encode()).hexdigest())
    build = tmp_path / "repo/desktop/electron/dist"
    build.mkdir(parents=True)
    for name in ("desktop-gateway-ownership.js", "gateway-lifecycle.js"):
        (build / name).touch()
    monkeypatch.setattr(module, "REPOSITORY", tmp_path / "repo")
    monkeypatch.setattr(module, "installed_registry", lambda: [])
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "user"))
    events = []
    audit.save = lambda: None
    audit.require_no_product_processes = lambda stage: events.append(stage)
    audit.check_environment_registry = lambda stage: None
    audit.assert_version = lambda state, version: events.append(("version", version))
    audit.seed_retained_profile = lambda: pytest.fail("Fresh must not seed an old profile")
    audit.uninstall_candidate = lambda **kwargs: events.append(("uninstall", kwargs))

    def run(label, executable, arguments, temp):
        assert temp == audit.short_temp
        assert not audit.user_data.exists()
        events.append(label)
        if label == "candidate-fresh":
            assert executable == candidate
            assert arguments == (["/S", "/currentuser"] if install_mode == "default" else [
                "/S", "/currentuser", "/D=" + str(audit.install),
            ])
            for name in bindings:
                destination = audit.install / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(name.encode())
            return {"exitCode": 0}
        assert label == "fresh-first-interaction"
        assert arguments == [
            str(module.FIRST_SEND_PROBE), "--executable", str(audit.install / "OpenSquilla.exe"),
            "--user-data-dir", str(audit.user_data), "--iterations", "20",
        ]
        audit.user_data.mkdir()
        (audit.user_data / "logs").mkdir()
        (audit.user_data / "logs/desktop.log").write_text(
            "\n".join(json.dumps(item) for item in _fresh_shutdown_log()) + "\n",
            encoding="utf-8", newline="\n",
        )
        (audit.evidence / "fresh-first-interaction-stdout.log").write_text(
            '{"phase":"cleanup-complete"}\n' + json.dumps(_fresh_interaction_success()),
            encoding="utf-8",
        )
        (audit.evidence / "fresh-first-interaction-stderr.log").write_text("", encoding="utf-8")
        (audit.user_data / "first-send-main-console.jsonl").write_text(
            "\n".join(json.dumps(item) for item
                      in _fresh_interaction_success()["observation"]["journal"]["records"]) + "\n",
            encoding="utf-8", newline="\n",
        )
        return {"exitCode": 0, "tempEnvironmentSamples": [{
            "image": str(audit.install / "OpenSquilla.exe"), "TEMP": str(temp), "TMP": str(temp),
        }]}

    audit.run = run
    audit.state = lambda *args, **kwargs: {
        "asarSha256": module.digest(audit.install / "resources/app.asar"),
        "executableSha256": module.digest(audit.install / "OpenSquilla.exe"),
    }
    audit.execute()
    assert events.index("candidate-fresh") < events.index("fresh-first-interaction")
    assert events[-1] == ("uninstall", {"retained_profile": False})
    assert audit.report["inputs"]["baselineInstaller"] is None
    assert audit.report["freshProfileBeforeInstall"]["exists"] is False
    assert audit.report["freshProfileBeforeLaunch"]["exists"] is False
    assert audit.report["proofs"] == {
        "fixedUpgrade": None, "restart": None, "auditedDependenciesInstalled": True,
        "freshInstall": True, "realClientStarted": True, "firstSend": True, "normalQuit": True,
    }
    # Existing data must fail before a second installer or probe can run.
    with pytest.raises(RuntimeError, match="absent test profile"):
        audit.execute_fresh(candidate)
    with pytest.raises(RuntimeError, match="unseeded profile"):
        audit.run_fresh_interaction(audit.short_temp)
    standard_profile = tmp_path / "user/.opensquilla"
    standard_profile.mkdir(parents=True)
    with pytest.raises(RuntimeError, match="Preexisting application profile"):
        audit.execute()
    monkeypatch.setattr(module, "installed_registry", lambda: [{"existing": True}])
    with pytest.raises(RuntimeError, match="Preexisting OpenSquilla registration"):
        audit.execute()
    assert events.count("candidate-fresh") == events.count("fresh-first-interaction") == 1


def test_nsis_matrix_adds_current_stable_and_fresh_cells_with_shared_candidate_binding():
    path = ROOT / ".github/workflows/windows-nsis-upgrade-regression.yml"
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    job = workflow["jobs"]["upgrade-and-start"]
    matrix = job["strategy"]["matrix"]
    assert matrix["baseline"] == (
        "${{ fromJSON(inputs.acceptance_profile == 'smoke' && '[\"0.5.4\"]' || "
        "'[\"0.5.3\",\"0.5.4\"]') }}"
    )
    assert matrix["install-path"] == ["default", "custom"]
    assert matrix["scenario"] == (
        "${{ fromJSON(inputs.acceptance_profile == 'smoke' && '[\"baseline\"]' || "
        "'[\"baseline\",\"readlock\",\"longpath\"]') }}"
    )
    assert matrix["include"] == [
        {"baseline": version, "install-path": path, "scenario": case}
        for version, case in (("0.5.8", "baseline"), ("fresh", "fresh"))
        for path in ("default", "custom")
    ]
    download = next(step for step in job["steps"]
                    if step.get("name") == "Download pinned official baseline")
    assert download["if"] == "matrix.scenario != 'fresh'"
    download_script = download["run"]
    assert "for ($attempt = 1; $attempt -le 3; $attempt++)" in download_script
    assert "Remove-Item -LiteralPath $asset" in download_script
    assert "HTTP (429|5\\d\\d)" in download_script
    assert "if (-not $retryable -or $attempt -eq 3)" in download_script
    verify = next(step["run"] for step in job["steps"]
                  if "--candidate-source-sha" in step.get("run", ""))
    baseline_branch = "if ('${{ matrix.scenario }}' -ne 'fresh')"
    assert baseline_branch in verify
    assert verify.index(baseline_branch) < verify.index("'--baseline-installer'")
    assert "needs" not in job
    assert "'--candidate-artifact-name', 'nsis-regression-installer'" in verify
    assert "'--candidate-source-sha', $env:GITHUB_SHA" in verify
    audit_source = (SCRIPTS / "verify-nsis-upgrade-regression.py").read_text(encoding="utf-8")
    for binding in (
        "sourceSha", "installerSha256", "asarSha256", "executableSha256",
        "dependencyInventorySha256",
    ):
        assert f"'{binding}'" in audit_source
    assert "Candidate source mismatch" in audit_source
    assert "Candidate installer differs from the pinned build manifest" in audit_source
    assert "& python @arguments" in verify and "if ($LASTEXITCODE -ne 0) { throw" in verify


async def test_current_stable_profile_opens_writes_and_reopens(
    nsis_regression, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """Run the retained-profile handoff on all native packaging CI runners."""
    from opensquilla.session.manager import SessionManager
    from opensquilla.session.storage import SessionStorage

    monkeypatch.syspath_prepend(str(SCRIPTS))
    probe = nsis_regression.profile_helper()
    home = tmp_path / "retained profile"
    database = home / "state/sessions.db"
    version = "0.5.8"
    assert nsis_regression.OFFICIAL_BASELINE_SHA256[version] == (
        "3d894c726a9fe3e57d2fb844b9a709449bca35e7aabc761bd8562feceae97fe0"
    )
    probe.seed_profile(home, "stable", baseline_version=version, signed_retained=True)
    (home / "config.toml").write_text(
        probe._runtime_config_text(home, signed_retained=True, baseline_version=version),
        encoding="utf-8", newline="",
    )
    for launch in (1, 2):
        storage = await SessionStorage.open(str(database))
        try:
            transcript = await storage.get_transcript(probe.LONG_SESSION_ID)
            assert [row.content for row in transcript] == [
                probe._long_history_message("stable", i)
                for i in range(1, probe.LONG_SESSION_MESSAGE_COUNT + 1)
            ]
            if launch == 1:
                manager = SessionManager(storage, inject_time_prefix=False)
                await manager.append_message(probe.SWITCH_SESSION_KEY, "user", "After upgrade")
            else:
                retained = await storage.get_transcript(probe.SWITCH_SESSION_ID)
                assert [row.content for row in retained] == ["After upgrade"]
        finally:
            await storage.close()
        probe.verify_profile(
            home, "stable", runtime_migrated=True, signed_retained=True, baseline_version=version,
        )
        with closing(sqlite3.connect(database)) as connection:
            assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)


@pytest.fixture
def complete_v054_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import upgrade_baseline

    spec = importlib.util.spec_from_file_location(
        "v054_preservation", SCRIPTS / "verify-release-profile-preservation.py"
    )
    assert spec and spec.loader
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    home = tmp_path / "legacy-profile"
    probe.seed_profile(home, "v054", baseline_version="0.5.4")
    probe.verify_profile(home, "v054")
    return home, probe, upgrade_baseline


def test_complete_v054_fixture_retains_original_files_and_both_v010_ids(complete_v054_profile):
    home, _, baseline = complete_v054_profile
    manifest = baseline.manifest()
    assert len(manifest["migration_files"]) == 41
    for name, digest in manifest["migration_files"].items():
        # The baseline hashes Git blobs; Windows checkouts may use CRLF.
        payload = (ROOT / "migrations" / name).read_text(encoding="utf-8").encode("utf-8")
        assert hashlib.sha256(payload).hexdigest() == digest
    ledger = baseline.verify_ledger(home / "state/sessions.db", exact=True)
    assert {key for key in ledger if key.startswith("V010__")} == {
        "V010__meta_skill_runs", "V010__transcript_turn_usage",
    }


def test_complete_v054_upgrade_preserves_history_and_is_idempotent(complete_v054_profile):
    from opensquilla.persistence.migrator import apply_pending

    home, probe, baseline = complete_v054_profile
    database = home / "state/sessions.db"
    original = baseline.read_ledger(database)
    candidate_ids = {path.stem for path in (ROOT / "migrations").glob("V*.py")}
    assert set(apply_pending(str(database), ROOT / "migrations")) == candidate_ids - original.keys()
    assert set(baseline.verify_ledger(database)) == candidate_ids
    probe.verify_profile(home, "v054")
    assert apply_pending(str(database), ROOT / "migrations") == []
    probe.verify_profile(home, "v054")
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)


@pytest.mark.parametrize("missing", [
    "V010__meta_skill_runs.py", "V010__transcript_turn_usage.py", "V040__document_resources.py",
])
def test_complete_v054_missing_migration_refuses_without_writes_then_recovers(
    complete_v054_profile, tmp_path: Path, missing: str,
):
    from opensquilla.persistence.migrator import SchemaAheadError, apply_pending

    home, probe, baseline = complete_v054_profile
    database = home / "state/sessions.db"
    incomplete = tmp_path / "incomplete"
    shutil.copytree(ROOT / "migrations", incomplete)
    (incomplete / missing).unlink()
    before = database.read_bytes()
    with pytest.raises(SchemaAheadError, match=Path(missing).stem):
        apply_pending(str(database), incomplete)
    assert database.read_bytes() == before
    baseline.verify_ledger(database, exact=True)
    probe.verify_profile(home, "v054")
    apply_pending(str(database), ROOT / "migrations")
    probe.verify_profile(home, "v054")
    assert apply_pending(str(database), ROOT / "migrations") == []


def test_complete_v054_seed_refuses_overwrite(complete_v054_profile):
    home, probe, _ = complete_v054_profile
    before = (home / "state/sessions.db").read_bytes()
    with pytest.raises(FileExistsError):
        probe.seed_profile(home, "v054", baseline_version="0.5.4")
    assert (home / "state/sessions.db").read_bytes() == before


def test_complete_v054_seed_rejects_tampered_sql(complete_v054_profile, tmp_path, monkeypatch):
    _, probe, baseline = complete_v054_profile
    fixture = tmp_path / "tampered"
    shutil.copytree(baseline.FIXTURE, fixture)
    with (fixture / "sessions.sql").open("ab") as stream:
        stream.write(b"\n-- changed\n")
    monkeypatch.setattr(baseline, "FIXTURE", fixture)
    with pytest.raises(ValueError, match="SQL digest mismatch"):
        probe.seed_profile(tmp_path / "new-profile", "v054", baseline_version="0.5.4")


def test_complete_v054_ledger_verification_rejects_missing_old_id(complete_v054_profile):
    home, _, baseline = complete_v054_profile
    database = home / "state/sessions.db"
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("DELETE FROM _yoyo_migration WHERE migration_id = ?", (
            "V040__document_resources",
        ))
    with pytest.raises(AssertionError, match="V040__document_resources"):
        baseline.verify_ledger(database)


def test_windows_upgrade_gates_complete_old_ledger_before_install_and_after_restart():
    source = (SCRIPTS / "verify-release-windows-upgrade.ps1").read_text(encoding="utf-8")
    seed = source.index("python $probe seed --home $migrationProfile")
    candidate_install = source.index("$installed = Start-Process")
    native_gate = source.index("python $migrationProbe --gateway $gateway.FullName")
    uninstall = source.index("$uninstall = Start-Process")
    assert seed < candidate_install < native_gate < uninstall
    assert "--baseline-version '0.5.4'" in source[seed:candidate_install]
    assert "if ($LASTEXITCODE -ne 0) { throw" in source[native_gate:native_gate + 330]
    for line in source.splitlines():
        if "python $probe verify --home $profile" in line:
            assert "--baseline-version $BaselineVersion" in line


@pytest.mark.parametrize(
    ("workflow_name", "job_name", "windows"),
    [
        ("desktop-fault-injection.yml", "windows-release-upgrade-audit", True),
        ("wheelhouse-release.yml", "audit-downloaded-macos-release", False),
        ("wheelhouse-release.yml", "audit-downloaded-windows-release", True),
        ("wheelhouse-release.yml", "audit-internal-windows-artifact", True),
    ],
)
def test_fresh_release_audits_build_and_import_harness_before_installing(
    workflow_name: str, job_name: str, windows: bool
) -> None:
    workflow = yaml.safe_load(
        (ROOT / ".github/workflows" / workflow_name).read_text(encoding="utf-8")
    )
    steps = workflow["jobs"][job_name]["steps"]
    preparation = [
        (index, step)
        for index, step in enumerate(steps)
        if "release verification dependencies" in step.get("name", "")
    ]
    assert len(preparation) == 1
    preparation_index, step = preparation[0]
    assert step["working-directory"] == "desktop/electron"
    script = step["run"]
    install_dependencies = script.index("npm ci")
    build = script.index("npm run build")
    import_probe = script.index("node --input-type=module -e")
    assert install_dependencies < build < import_probe
    assert "await import('./scripts/packaged-first-send-cleanup.mjs')" in script
    assert "|| true" not in script
    if windows:
        assert step["shell"] == "pwsh"
        for start, stop in ((install_dependencies, build), (build, import_probe)):
            assert "if ($LASTEXITCODE -ne 0) { throw" in script[start:stop]
        assert "if ($LASTEXITCODE -ne 0) { throw" in script[import_probe:]
    else:
        # The default GitHub-hosted macOS run shell is bash -e.
        assert step.get("shell", "bash") == "bash"
    installer_indices = [
        index
        for index, candidate in enumerate(steps)
        if ".github/scripts/verify-release-" in candidate.get("run", "")
    ]
    assert installer_indices
    assert preparation_index < min(installer_indices)


def test_packaged_recovery_transport_contract_runs_in_desktop_node_ci() -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    unit_step = next(
        step
        for step in workflow["jobs"]["desktop-check"]["steps"]
        if step.get("name") == "Run desktop unit tests"
    )
    assert "node scripts/test-ci-case-telemetry.mjs" in unit_step["run"].splitlines()
    telemetry = ROOT / "desktop/electron/scripts/test-ci-case-telemetry.mjs"
    native_test = ROOT / "desktop/electron/scripts/test-session-recovery-transport-contract.mjs"
    assert "await import('./test-session-recovery-transport-contract.mjs')" in telemetry.read_text(
        encoding="utf-8"
    )
    assert "from './session-recovery-transport-contract.mjs'" in native_test.read_text(
        encoding="utf-8"
    )
    suites = json.loads((ROOT / ".github/ci/suites.v1.json").read_text(encoding="utf-8"))
    for suite in ("python-targeted", "release-packaging"):
        inputs = suites["suites"][suite]["execution_inputs"]
        assert telemetry.relative_to(ROOT).as_posix() in inputs
        assert native_test.relative_to(ROOT).as_posix() in inputs


@pytest.mark.parametrize(
    ("launch_fails", "cleanup_fails"), [(False, False), (False, True), (True, False)]
)
@pytest.mark.ci_serial
def test_packaged_recovery_preserves_original_failure_after_cleanup(
    tmp_path: Path, launch_fails: bool, cleanup_fails: bool
) -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for the packaged recovery harness")
    scripts = ROOT / "desktop/electron/scripts"
    for name in (
        "test-packaged-session-recovery.mjs",
        "session-recovery-transport-contract.mjs",
        "session-recovery-rpc-evidence.mjs",
    ):
        shutil.copyfile(scripts / name, tmp_path / name)
    (tmp_path / "packaged-smoke-helpers.mjs").write_text(
        "export const DESKTOP_GATEWAY_STARTUP_TIMEOUT_MS = 120_000;\n"
        "export function requiredOption(name) {\n"
        "return process.argv[process.argv.indexOf(name) + 1] }\n"
        "export async function waitFor() { throw new Error('Unexpected fixture wait') }\n"
        "export async function launchPackagedCandidate() {\n"
        + ("throw new Error('synthetic recovery fault');\n" if launch_fails else "")
        + "return { context() { return { routeWebSocket() {\n"
        "throw new Error('synthetic recovery fault') } } } };\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "packaged-first-send-cleanup.mjs").write_text(
        "import assert from 'node:assert/strict';\n"
        "export async function captureFirstSendDiagnostic(operation) {\n"
        "try { return await operation() }\n"
        "catch (error) { return { diagnosticError: error.message } } }\n"
        "export async function captureElectronProcessIdentity() {\n"
        "return { wrapperPid: 111, electronPid: 222 } }\n"
        "export function electronProcessSnapshot(identity) { return { ...identity } }\n"
        "export async function cleanupPackagedFirstSend(options) {\n"
        "assert.equal(options.deferQuit, undefined);\n"
        "assert.equal(options.unrouteBeforeQuit, undefined);\n"
        "if (options.app) assert.deepEqual(\n"
        "options.processIdentity, { wrapperPid: 111, electronPid: 222 });\n"
        "assert.deepEqual(options.diagnostics(), { processes: options.processIdentity });\n"
        "options.onPhase('synthetic-cleanup-ran');\n"
        + ("throw new Error('synthetic cleanup fault');\n" if cleanup_fails else "")
        + "}\n",
        encoding="utf-8",
    )
    # This is a synthetic error/cleanup contract, not a recovery-latency check.
    # File-backed output avoids Windows pipe-reader threads and preserves partial
    # diagnostics even when the child has not exited by the original deadline.
    stdout_path = tmp_path / "node-stdout.log"
    stderr_path = tmp_path / "node-stderr.log"
    with stdout_path.open("wb") as stdout_file, stderr_path.open("wb") as stderr_file:
        try:
            result = subprocess.run(
                [
                    node,
                    str(tmp_path / "test-packaged-session-recovery.mjs"),
                    "--executable",
                    str(tmp_path / "synthetic.exe"),
                    "--user-data-dir",
                    str(tmp_path / "profile"),
                    "--session-key",
                    "synthetic-main",
                    "--switch-session-key",
                    "synthetic-peer",
                    "--label",
                    "synthetic",
                ],
                stdout=stdout_file,
                stderr=stderr_file,
                check=False,
                timeout=30 if os.name == "nt" else 10,
            )
        except subprocess.TimeoutExpired as error:
            error.add_note(
                f"Captured stdout: {stdout_path.read_text(encoding='utf-8', errors='replace')!r}\n"
                f"Captured stderr: {stderr_path.read_text(encoding='utf-8', errors='replace')!r}"
            )
            raise
    stdout = stdout_path.read_text(encoding="utf-8")
    stderr = stderr_path.read_text(encoding="utf-8")
    assert result.returncode != 0
    assert "packaged_session_recovery_failed_before_cleanup" in stderr
    assert "synthetic-cleanup-ran" in stderr
    assert "Error: synthetic recovery fault" in stderr
    assert "packaged_session_recovery_failure_evidence" in stderr
    evidence_path = tmp_path / "profile/logs/packaged-session-recovery/failure.json"
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    assert evidence["ui"] == {"pageUnavailable": True}
    assert evidence["rpc"] == {"overflow": False, "events": []}
    assert evidence["screenshot"] == {"captured": False}
    assert not stdout
    if cleanup_fails:
        assert stderr.rindex("Error: synthetic recovery fault") > stderr.rindex(
            "Error: synthetic cleanup fault"
        )


def test_downloaded_release_audits_cover_legacy_and_previous_stable_baselines() -> None:
    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/wheelhouse-release.yml").read_text(encoding="utf-8")
    )
    jobs = workflow["jobs"]
    assert jobs["prestage-draft-updater-assets"]["outputs"]["upgrade_baselines"] == (
        "${{ steps.upgrade-baselines.outputs.versions }}"
    )
    for platform in ("macos", "windows"):
        audit = jobs[f"audit-downloaded-{platform}-release"]
        assert audit["strategy"]["matrix"]["baseline-version"] == (
            "${{ fromJSON(needs.prestage-draft-updater-assets.outputs.upgrade_baselines) }}"
        )
        assert audit["strategy"]["fail-fast"] is False
        assert audit["needs"] == "prestage-draft-updater-assets"
        updater_steps = [
            step for step in audit["steps"] if "Verify official baseline" in step["name"]
        ]
        preview_steps = [step for step in audit["steps"] if "Verify preview" in step["name"]]
        assert len(updater_steps) == len(preview_steps) == 1
        assert "prerelease == 'false'" in updater_steps[0]["if"]
        assert "prerelease == 'true'" in preview_steps[0]["if"]
        for step in (*updater_steps, *preview_steps):
            assert step["env"]["BASELINE_VERSION"] == "${{ matrix.baseline-version }}"
            assert "BASELINE_VERSION" in step["run"]
        if platform == "windows":
            assert audit["strategy"]["matrix"]["install-mode"] == ["default", "custom"]
            assert audit["runs-on"] == "windows-2022"
        # Build-time compatibility keeps the implicit v0.5.3 baseline.
        build = jobs[f"build-desktop-{platform}"]
        preservation = [step for step in build["steps"] if "v0.5.3-to-candidate" in step["name"]]
        assert len(preservation) == 1
        assert "baseline" not in preservation[0]["run"].lower()
        assert "0.5.4" not in preservation[0]["run"]


@pytest.mark.skipif(os.name == "nt", reason="Draft prestaging runs in Bash on Ubuntu")
@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("v0.5.3", []),
        ("v0.5.7", ["0.5.3", "0.5.4"]),
        ("v0.5.8rc1", ["0.5.3", "0.5.4", "0.5.7"]),
        ("v0.5.8", ["0.5.3", "0.5.4", "0.5.7"]),
        ("v0.5.9rc1", ["0.5.3", "0.5.4", "0.5.7", "0.5.8"]),
        ("v0.5.9", ["0.5.3", "0.5.4", "0.5.7", "0.5.8"]),
        ("v0.5.10", ["0.5.3", "0.5.4", "0.5.7", "0.5.8"]),
    ],
)
def test_draft_matrix_runs_only_genuine_upgrades(
    tmp_path: Path, tag: str, expected: list[str],
) -> None:
    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/wheelhouse-release.yml").read_text(encoding="utf-8")
    )
    steps = workflow["jobs"]["prestage-draft-updater-assets"]["steps"]
    selection = next(step for step in steps if step.get("id") == "upgrade-baselines")
    output = tmp_path / "github-output"
    result = subprocess.run(
        ["bash", "-e", "-c", selection["run"]],
        cwd=ROOT,
        env={**os.environ, "TAG": tag, "GITHUB_OUTPUT": str(output)},
        capture_output=True,
        text=True,
        timeout=10,
    )
    if not expected:
        assert result.returncode != 0 and "No supported upgrade baseline" in result.stderr
        return
    assert result.returncode == 0, result.stderr
    key, versions = output.read_text(encoding="utf-8").strip().split("=", 1)
    assert key == "versions" and json.loads(versions) == expected


@pytest.mark.skipif(os.name == "nt", reason="Git executable mode is checked on POSIX hosts")
def test_macos_workflow_helpers_are_executable() -> None:
    for script in ("verify-release-macos-upgrade.sh", "verify-release-macos-real-update.sh"):
        assert os.access(SCRIPTS / script, os.X_OK)


@pytest.mark.skipif(os.name == "nt", reason="macOS Bash helper validation runs on POSIX hosts")
@pytest.mark.parametrize(
    "script", ["verify-release-macos-upgrade.sh", "verify-release-macos-real-update.sh"]
)
@pytest.mark.parametrize(
    "baseline", ["", "0.5.2", "0.5.6", "0.5.4rc1", "../0.5.4", "0.5.4;false"]
)
def test_macos_helpers_reject_unsupported_baseline_before_side_effects(
    tmp_path: Path, script: str, baseline: str
) -> None:
    sandbox = tmp_path / "runner"
    result = subprocess.run(
        ["bash", str(SCRIPTS / script), "missing-candidate", "synthetic", baseline],
        env={**os.environ, "RUNNER_TEMP": str(sandbox)},
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 2
    assert "baseline version must be 0.5.3, 0.5.4, 0.5.7, or 0.5.8" in result.stderr
    assert not sandbox.exists()


@pytest.mark.skipif(os.name == "nt", reason="macOS Bash helper validation runs on POSIX hosts")
@pytest.mark.parametrize("baseline", [None, "0.5.3", "0.5.4", "0.5.7", "0.5.8"])
def test_macos_download_selects_exact_official_baseline(
    tmp_path: Path, baseline: str | None
) -> None:
    selected = baseline or "0.5.3"
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    captured = tmp_path / "download-arguments"
    gh = fake_bin / "gh"
    gh.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$CAPTURED_ARGS"\nexit 41\n', encoding="utf-8")
    gh.chmod(0o755)
    candidate = tmp_path / "OpenSquilla-0.5.9-rc1-mac-arm64.dmg"
    candidate.touch()
    arguments = [
        "bash",
        str(SCRIPTS / "verify-release-macos-upgrade.sh"),
        str(candidate),
        "synthetic",
    ]
    if baseline is not None:
        arguments.append(baseline)
    result = subprocess.run(
        arguments,
        env={
            **os.environ,
            "PATH": str(fake_bin) + os.pathsep + os.environ.get("PATH", ""),
            "CAPTURED_ARGS": str(captured),
            "RUNNER_TEMP": str(tmp_path / "runner"),
            "GITHUB_WORKSPACE": str(ROOT),
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 41
    arguments = captured.read_text(encoding="utf-8").splitlines()
    assert arguments[:3] == ["release", "download", f"v{selected}"]
    assert arguments[arguments.index("--repo") + 1] == "TokenRhythm/opensquilla"
    assert arguments[arguments.index("--pattern") + 1] == f"OpenSquilla-{selected}-mac-arm64.dmg"
    assert Path(arguments[arguments.index("--dir") + 1]).parts[-2:] == (
        f"opensquilla-release-preservation-synthetic-{selected}",
        f"v{selected}",
    )


@pytest.mark.skipif(os.name == "nt", reason="macOS Bash helper validation runs on POSIX hosts")
@pytest.mark.parametrize("candidate", ["0.5.7", "0.5.8", "0.5.8-rc1"])
def test_macos_replacement_rejects_same_version_and_downgrade(
    tmp_path: Path, candidate: str,
) -> None:
    sandbox = tmp_path / "runner"
    result = subprocess.run(
        [
            "bash", str(SCRIPTS / "verify-release-macos-upgrade.sh"),
            str(tmp_path / f"OpenSquilla-{candidate}-mac-arm64.dmg"), "synthetic", "0.5.8",
        ],
        env={**os.environ, "RUNNER_TEMP": str(sandbox), "GITHUB_WORKSPACE": str(ROOT)},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode != 0 and "candidate must be newer" in result.stderr
    assert not sandbox.exists()


@pytest.mark.skipif(os.name == "nt", reason="macOS Bash helper validation runs on POSIX hosts")
@pytest.mark.parametrize(
    ("baseline", "candidate"),
    [("0.5.4", "0.5.3"), ("0.5.4", "0.5.4"), ("0.5.4", "0.5.5rc1"), ("0.5.8", "0.5.8")],
)
def test_macos_real_updater_requires_newer_stable_than_selected_baseline(
    tmp_path: Path, baseline: str, candidate: str
) -> None:
    manifest = tmp_path / "channel.json"
    manifest.write_text(
        json.dumps({"version": candidate, "tag": f"v{candidate}", "prerelease": False}),
        encoding="utf-8",
    )
    sandbox = tmp_path / "runner"
    result = subprocess.run(
        [
            "bash",
            str(SCRIPTS / "verify-release-macos-real-update.sh"),
            str(manifest),
            "synthetic",
            baseline,
        ],
        env={**os.environ, "RUNNER_TEMP": str(sandbox), "GITHUB_WORKSPACE": str(ROOT)},
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert result.returncode != 0
    assert "AssertionError" in result.stderr
    assert not sandbox.exists()


@pytest.fixture
def rehearsal_driver(tmp_path: Path) -> tuple[str, Path]:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required to execute the packaged updater driver contract")
    # Run the actual driver with an in-memory desktop bridge. The loopback
    # manifest is real; no application, release download, or installer is run.
    driver = tmp_path / "driver.mjs"
    shutil.copyfile(DRIVER, driver)
    # Only exercise driver orchestration here. Native process identities and
    # inherited handles have independent signed-exit-observer contract tests.
    observer = tmp_path / "fixtures/packaged-cached-handoff/signed-exit-observer.mjs"
    observer.parent.mkdir(parents=True)
    observer.write_text(
        """
import assert from 'node:assert/strict'
export function trackSignedChildClose(child) { assert.equal(child.pid, 12345) }
export async function captureSignedHandoffProcesses({ app }) {
  return { child: app.process(), electronPid: 12345 }
}
export async function observeSignedHandoff({ child, clickPromise }) {
  assert.equal(child.pid, 12345)
  await clickPromise
  return { syntheticOrchestrationOnly: true }
}
export async function releaseExitedHandoffTransport(child, evidence) {
  assert.equal(child.pid, 12345)
  assert.equal(evidence.syntheticOrchestrationOnly, true)
}
export async function preserveFailedDriverUntilExit({ originalError }) {
  assert.ok(originalError instanceof Error)
}
""",
        encoding="utf-8",
    )
    (tmp_path / "packaged-first-send-cleanup.mjs").write_text(
        "export async function closeElectronAndObserveExit(app) { await app.close() }\n",
        encoding="utf-8",
    )
    (tmp_path / "packaged-smoke-helpers.mjs").write_text(
        """
import { EventEmitter } from 'node:events'
import { mkdir, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
export const DESKTOP_GATEWAY_STARTUP_TIMEOUT_MS = 120000
export function requiredOption(name) {
  const index = process.argv.indexOf(name)
  if (index < 0 || !process.argv[index + 1]) throw new Error(`Missing ${name}`)
  return process.argv[index + 1]
}
export async function waitFor(check) {
  for (let attempt = 0; attempt < 6; attempt += 1) {
    if (await check()) return
  }
  throw new Error('bridge unavailable')
}
export async function launchPackagedCandidate({ env, userDataDir, model }) {
  console.log('SYNTHETIC_DESKTOP_LAUNCHED')
  if (env.OPENSQUILLA_DESKTOP_UPDATE_SOURCE !== process.env.SYNTHETIC_EXPECTED_SOURCE) {
    throw new Error('requested source was not passed to the packaged client')
  }
  const signed = process.env.SYNTHETIC_UPDATE_MODE === 'signed-handoff'
  if (signed) {
    if (model !== 'opensquilla-release-session-recovery-smoke') {
      throw new Error('signed handoff must preserve the seed provider model')
    }
    await mkdir(userDataDir, { recursive: true })
    await writeFile(join(userDataDir, 'desktop-credential.json'), 'synthetic retained credential')
  }
  if (signed && (env.OPENSQUILLA_DESKTOP_ENABLE_WIN_INSTALL !== '1'
      || env.OPENSQUILLA_DESKTOP_ENABLE_WIN_UPDATE !== '0'
      || env.OPENSQUILLA_DESKTOP_MOCK_UPDATE_VERSION !== '')) {
    throw new Error('signed handoff must use the production installation path')
  }
  let checks = 0
  let startupPolls = 0
  const updateListeners = new Set()
  const version = process.env.SYNTHETIC_BASELINE_VERSION
  const desktop = {
    getGatewayStatus: async () => {
      startupPolls += 1
      const ready = process.env.SYNTHETIC_STARTUP_STATE !== 'blocked' && startupPolls >= 2
      return { status: ready ? 'ready' : 'starting', owned: ready }
    },
    onUpdateState: (listener) => {
      updateListeners.add(listener)
      return () => updateListeners.delete(listener)
    },
    checkForUpdates: async () => {
      if (process.env.SYNTHETIC_STARTUP_STATE && startupPolls < 3) {
        return { status: process.env.SYNTHETIC_STARTUP_STATE }
      }
      const root = env.OPENSQUILLA_DESKTOP_UPDATE_CHANNEL_ROOT
      const response = await fetch(`${root}/channels/stable.json`)
      if (checks++ === 0) {
        if (response.status !== 503) throw new Error('missing pre-handoff failure')
        console.log('SYNTHETIC_DISCOVERY_FAILURE')
        return { status: 'error', errorCode: 'source_unreachable' }
      }
      const manifest = await response.json()
      const available = {
        status: 'available', latestVersion: manifest.version,
        source: 'oss', installMode: signed ? 'manual' : 'native',
        fallbackUsed: process.env.SYNTHETIC_FALLBACK_FAULT !== 'discovery',
      }
      if (process.env.SYNTHETIC_DOWNLOAD_STATE !== 'without-available') {
        for (const listener of updateListeners) listener(available)
      }
      const downloadState = process.env.SYNTHETIC_DOWNLOAD_STATE
      return downloadState
        ? { ...available,
            status: downloadState === 'without-available' ? 'downloading' : downloadState }
        : available
    },
  }
  if (version !== '0.5.3') {
    desktop.getGatewayConnection = async () => {
      const ready = startupPolls >= 3
      if (ready) console.log('SYNTHETIC_STARTUP_READY')
      return { status: ready ? 'ready' : 'starting' }
    }
  }
  globalThis.window = { opensquillaDesktop: desktop }
  const app = new EventEmitter()
  return Object.assign(app, {
    firstWindow: async () => ({
      locator: (selector) => ({
        waitFor: async () => {},
        isEnabled: async () => true,
        click: async () => {
          console.log(`SYNTHETIC_UI_CLICK:${selector}`)
          if (selector.includes('desktop-update-relaunch')) {
            console.log('SYNTHETIC_RELAUNCH_REQUESTED')
            queueMicrotask(() => app.emit('close'))
          }
        },
      }),
      evaluate: async (callback) => {
      const body = callback.toString()
      if (body.includes('typeof window')) return true
      if (body.includes('getUpdateState')) return { currentVersion: version }
      if (body.includes('getGatewayStatus')) return await callback()
      if (body.includes('checkForUpdates')) {
        return await callback()
      }
      if (body.includes('downloadUpdate')) {
        if (process.env.SYNTHETIC_COMPLETE_SIGNED !== '1') {
          throw new Error(`DOWNLOAD_REACHED:${version}`)
        }
        return {
          status: 'downloaded', latestVersion: process.env.SYNTHETIC_CANDIDATE_VERSION,
          source: 'oss', installMode: 'manual', progress: 100,
          fallbackUsed: process.env.SYNTHETIC_FALLBACK_FAULT !== 'download',
          canInstall: process.env.SYNTHETIC_CAN_INSTALL === '1',
        }
      }
      if (body.includes('relaunchToUpdate')) {
        console.log('SYNTHETIC_RELAUNCH_REQUESTED')
        queueMicrotask(() => app.emit('close'))
        return true
      }
      throw new Error(`unexpected desktop call: ${body}`)
    } }),
    process: () => ({ killed: false, pid: 12345 }),
    close: async () => {},
  })
}
""",
        encoding="utf-8",
    )
    return node, driver


def _run_rehearsal_driver(
    rehearsal_driver: tuple[str, Path],
    *,
    baseline: str | None,
    installed: str,
    candidate: str = "0.5.5",
    mode: str = "native",
    source_sha: str | None = "a" * 40,
    expected_sha: str | None = hashlib.sha256(b"candidate artifact").hexdigest(),
    cached_bytes: bytes = b"candidate artifact",
    complete_signed: bool = False,
    can_install: bool = True,
    download_source_mode: str | None = None,
    fallback_fault: str = '',
    startup_state: str = '',
    download_state: str = '',
) -> subprocess.CompletedProcess[str]:
    node, driver = rehearsal_driver
    manifest = driver.parent / "channel.json"
    manifest.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "version": candidate,
                "tag": f"v{candidate}",
                "prerelease": False,
                "platforms": {"win32-x64": {"installer": f"OpenSquilla-{candidate}-win-x64.exe"}},
            }
        ),
        encoding="utf-8",
    )
    arguments = [
        node,
        str(driver),
        "--executable",
        str(driver.parent / "synthetic-app"),
        "--user-data-dir",
        str(driver.parent / "user-data"),
        "--channel-manifest",
        str(manifest),
        "--expected-version",
        candidate,
        "--mode",
        mode,
    ]
    if baseline is not None:
        arguments.extend(["--baseline-version", baseline])
    if download_source_mode is not None:
        arguments.extend(["--download-source-mode", download_source_mode])
    if mode == "signed-handoff":
        arguments.extend(["--ready-output", str(driver.parent / "handoff.json")])
        if source_sha is not None:
            arguments.extend(["--source-sha", source_sha])
        if expected_sha is not None:
            arguments.extend(["--expected-sha256", expected_sha])
        cache = driver.parent / "user-data" / "update-downloads"
        cache.mkdir(parents=True, exist_ok=True)
        (cache / f"OpenSquilla-{candidate}-win-x64.exe").write_bytes(cached_bytes)
    environment = {
        **os.environ,
        "SYNTHETIC_BASELINE_VERSION": installed,
        "SYNTHETIC_CANDIDATE_VERSION": candidate,
        "SYNTHETIC_UPDATE_MODE": mode,
        "SYNTHETIC_COMPLETE_SIGNED": "1" if complete_signed else "0",
        "SYNTHETIC_CAN_INSTALL": "1" if can_install else "0",
        "SYNTHETIC_EXPECTED_SOURCE": (
            "github" if download_source_mode == "github-to-oss" else "oss"
        ),
        "SYNTHETIC_FALLBACK_FAULT": fallback_fault,
        "SYNTHETIC_STARTUP_STATE": startup_state,
        "SYNTHETIC_DOWNLOAD_STATE": download_state,
    }
    # Keep the process deadline independent of Windows pipe-reader threads.
    # Files also retain partial diagnostics if the driver itself hangs.
    stdout_path = driver.parent / "rehearsal-stdout.log"
    stderr_path = driver.parent / "rehearsal-stderr.log"
    with stdout_path.open("wb") as stdout_file, stderr_path.open("wb") as stderr_file:
        try:
            result = subprocess.run(
                arguments,
                env=environment,
                stdout=stdout_file,
                stderr=stderr_file,
                check=False,
                timeout=15,
            )
        except subprocess.TimeoutExpired as error:
            error.add_note(
                f"Captured stdout: {stdout_path.read_text(encoding='utf-8', errors='replace')!r}\n"
                f"Captured stderr: {stderr_path.read_text(encoding='utf-8', errors='replace')!r}"
            )
            raise
    return subprocess.CompletedProcess(
        result.args,
        result.returncode,
        stdout_path.read_text(encoding="utf-8"),
        stderr_path.read_text(encoding="utf-8"),
    )


@pytest.mark.parametrize("baseline", [None, "0.5.3", "0.5.4", "0.5.7", "0.5.8"])
@pytest.mark.ci_serial
def test_rehearsal_driver_accepts_selected_baseline(
    rehearsal_driver: tuple[str, Path], baseline: str | None
) -> None:
    selected = baseline or "0.5.3"
    result = _run_rehearsal_driver(
        rehearsal_driver, baseline=baseline, installed=selected,
        candidate="0.5.9",
    )
    assert result.returncode != 0  # The stub deliberately stops before downloading.
    assert f"DOWNLOAD_REACHED:{selected}" in result.stderr


@pytest.mark.parametrize("startup_state", ["idle", "checking"])
@pytest.mark.ci_serial
def test_rehearsal_waits_for_baseline_startup_before_exercising_update_failure(
    rehearsal_driver: tuple[str, Path], startup_state: str,
) -> None:
    result = _run_rehearsal_driver(
        rehearsal_driver, baseline="0.5.7", installed="0.5.7", candidate="0.5.8",
        startup_state=startup_state,
    )
    assert "DOWNLOAD_REACHED:0.5.7" in result.stderr
    assert result.stdout.index("SYNTHETIC_STARTUP_READY") < result.stdout.index(
        "SYNTHETIC_DISCOVERY_FAILURE"
    )


@pytest.mark.ci_serial
def test_rehearsal_does_not_check_updates_before_failed_startup(
    rehearsal_driver: tuple[str, Path],
) -> None:
    result = _run_rehearsal_driver(
        rehearsal_driver, baseline="0.5.7", installed="0.5.7", candidate="0.5.8",
        startup_state="blocked",
    )
    assert "bridge unavailable" in result.stderr
    assert "SYNTHETIC_DISCOVERY_FAILURE" not in result.stdout
    assert "DOWNLOAD_REACHED" not in result.stderr


@pytest.mark.parametrize("download_state", ["downloading", "downloaded"])
@pytest.mark.ci_serial
def test_rehearsal_observes_available_before_automatic_download_advances(
    rehearsal_driver: tuple[str, Path], download_state: str,
) -> None:
    result = _run_rehearsal_driver(
        rehearsal_driver, baseline="0.5.7", installed="0.5.7", candidate="0.5.8",
        download_state=download_state,
    )
    assert "DOWNLOAD_REACHED:0.5.7" in result.stderr


@pytest.mark.parametrize("download_state", ["without-available", "error", "checking"])
@pytest.mark.ci_serial
def test_rehearsal_rejects_missing_discovery_or_failed_automatic_download(
    rehearsal_driver: tuple[str, Path], download_state: str,
) -> None:
    result = _run_rehearsal_driver(
        rehearsal_driver, baseline="0.5.7", installed="0.5.7", candidate="0.5.8",
        download_state=download_state,
    )
    assert "AssertionError" in result.stderr
    assert "DOWNLOAD_REACHED" not in result.stderr


# Keep all consumers of the shared Node driver in the serial phase. Otherwise
# moving one cold-start probe leaves the next consumer exposed to the same
# Windows runner contention; these are behavior contracts, not latency checks.
@pytest.mark.ci_serial
def test_rehearsal_driver_rejects_mislabeled_official_baseline(
    rehearsal_driver: tuple[str, Path],
) -> None:
    result = _run_rehearsal_driver(rehearsal_driver, baseline="0.5.4", installed="0.5.3")
    assert result.returncode != 0
    assert "AssertionError" in result.stderr
    assert "DOWNLOAD_REACHED" not in result.stderr


@pytest.mark.parametrize(
    ("baseline", "candidate", "message"),
    [
        ("0.5.2", "0.5.5", "--baseline-version must be"),
        ("0.5.4", "0.5.4", "candidate must be newer"),
        ("0.5.4", "0.5.3", "candidate must be newer"),
        ("0.5.4", "0.5.5rc1", "must be a canonical stable version"),
        ("0.5.7", "0.5.7", "candidate must be newer"),
        ("0.5.7", "0.5.6", "candidate must be newer"),
        ("0.5.8", "0.5.8", "candidate must be newer"),
        ("0.5.8", "0.5.7", "candidate must be newer"),
    ],
)
@pytest.mark.ci_serial
def test_rehearsal_driver_rejects_invalid_versions_before_launch(
    rehearsal_driver: tuple[str, Path], baseline: str, candidate: str, message: str
) -> None:
    result = _run_rehearsal_driver(
        rehearsal_driver, baseline=baseline, installed=baseline, candidate=candidate
    )
    assert result.returncode != 0
    assert message in result.stderr
    assert "SYNTHETIC_DESKTOP_LAUNCHED" not in result.stdout


@pytest.mark.parametrize("baseline", [None, "0.5.3", "0.5.4", "0.5.5rc1"])
@pytest.mark.ci_serial
def test_signed_handoff_rejects_missing_or_legacy_baseline_before_launch(
    rehearsal_driver: tuple[str, Path], baseline: str | None
) -> None:
    result = _run_rehearsal_driver(
        rehearsal_driver,
        baseline=baseline,
        installed=baseline or "0.5.3",
        candidate="0.5.6",
        mode="signed-handoff",
    )
    assert result.returncode != 0
    assert "signed-handoff requires" in result.stderr
    assert "SYNTHETIC_DESKTOP_LAUNCHED" not in result.stdout


@pytest.mark.parametrize("missing", ["source_sha", "expected_sha"])
@pytest.mark.ci_serial
def test_signed_handoff_requires_pinned_artifact_before_launch(
    rehearsal_driver: tuple[str, Path], missing: str
) -> None:
    result = _run_rehearsal_driver(
        rehearsal_driver,
        baseline="0.5.5",
        installed="0.5.5",
        candidate="0.5.6",
        mode="signed-handoff",
        **{missing: None},
    )
    assert result.returncode != 0
    assert "signed-handoff requires --ready-output" in result.stderr
    assert "SYNTHETIC_DESKTOP_LAUNCHED" not in result.stdout


@pytest.mark.parametrize("fault", ["capability-denied", "cache-replaced"])
@pytest.mark.ci_serial
def test_signed_handoff_rejects_unverified_or_changed_candidate(
    rehearsal_driver: tuple[str, Path], fault: str
) -> None:
    result = _run_rehearsal_driver(
        rehearsal_driver,
        baseline="0.5.5",
        installed="0.5.5",
        candidate="0.5.6",
        mode="signed-handoff",
        complete_signed=True,
        can_install=fault != "capability-denied",
        cached_bytes=b"tampered" if fault == "cache-replaced" else b"candidate artifact",
    )
    assert result.returncode != 0
    assert "SYNTHETIC_RELAUNCH_REQUESTED" not in result.stdout
    assert "AssertionError" in result.stderr
    assert "ERR_MODULE_NOT_FOUND" not in result.stderr
    assert not (rehearsal_driver[1].parent / "handoff.json").exists()


@pytest.mark.ci_serial
def test_signed_handoff_records_only_handoff_until_outer_audit_verifies_install(
    rehearsal_driver: tuple[str, Path],
) -> None:
    result = _run_rehearsal_driver(
        rehearsal_driver,
        baseline="0.5.5",
        installed="0.5.5",
        candidate="0.5.6",
        mode="signed-handoff",
        complete_signed=True,
    )
    assert result.returncode == 0, result.stderr
    output = json.loads((rehearsal_driver[1].parent / "handoff.json").read_text(encoding="utf-8"))
    assert output["ok"] is False
    assert output["stage"] == "installer-handoff"
    assert output["handoffObserved"] is True
    assert output["requiresPostInstallVerification"] is True
    assert output["installMode"] == "manual"
    assert output["mode"] == "signed-handoff"
    assert output["canInstall"] is True
    assert output["fromVersion"] == "0.5.5"
    assert output["toVersion"] == "0.5.6"
    assert output["sha256"] == hashlib.sha256(b"candidate artifact").hexdigest()
    assert (
        output["credentialSha256"] == hashlib.sha256(b"synthetic retained credential").hexdigest()
    )
    assert output["sourceSha"] == "a" * 40
    assert 'SYNTHETIC_UI_CLICK:[data-testid="desktop-update-indicator"]' in result.stdout
    assert 'SYNTHETIC_UI_CLICK:[data-testid="desktop-update-relaunch"]' in result.stdout


@pytest.mark.parametrize("fault", ["", "discovery", "download"])
@pytest.mark.ci_serial
def test_signed_download_fallback_requires_both_stage_observations(
    rehearsal_driver: tuple[str, Path], fault: str
) -> None:
    result = _run_rehearsal_driver(
        rehearsal_driver, baseline="0.5.5", installed="0.5.5", candidate="0.5.6",
        mode="signed-handoff", complete_signed=True,
        download_source_mode="github-to-oss", fallback_fault=fault,
    )
    if fault:
        assert result.returncode != 0
        assert "SYNTHETIC_RELAUNCH_REQUESTED" not in result.stdout
        assert not (rehearsal_driver[1].parent / "handoff.json").exists()
    else:
        assert result.returncode == 0, result.stderr
        output = json.loads((rehearsal_driver[1].parent / "handoff.json").read_text())
        assert output["sourceFallbackVerified"] is True
        assert output["source"] == "oss"
        assert output["networkIsolationVerified"] is False
        assert output["remotePublicationVerified"] is False
        assert output["discoveryScope"] == "controlled loopback channel; production asset sources"


@pytest.mark.parametrize("mode,source", [
    ("native", "github-to-oss"), ("manual", "oss"),
    ("signed-cached-handoff", "github-to-oss"), ("signed-handoff", "invalid"),
])
@pytest.mark.ci_serial
def test_download_source_override_rejects_other_modes_before_launch(
    rehearsal_driver: tuple[str, Path], mode: str, source: str
) -> None:
    result = _run_rehearsal_driver(
        rehearsal_driver, baseline="0.5.5", installed="0.5.5",
        candidate="0.5.6", mode=mode, download_source_mode=source,
    )
    assert result.returncode != 0
    assert "--download-source-mode" in result.stderr
    assert "SYNTHETIC_DESKTOP_LAUNCHED" not in result.stdout


@pytest.fixture
def windows_upgrade_harness(tmp_path: Path) -> tuple[str, Path]:
    pwsh = shutil.which("pwsh")
    if not pwsh:
        message = "PowerShell is required to execute the Windows upgrade helper contract"
        if os.environ.get("GITHUB_ACTIONS") == "true":
            pytest.fail(message)
        pytest.skip(message)
    wrapper = tmp_path / "upgrade-harness.ps1"
    helper_scripts = tmp_path / ".github" / "scripts"
    helper_scripts.mkdir(parents=True)
    helper_source = (SCRIPTS / "verify-release-windows-upgrade.ps1").read_text(encoding="utf-8")
    known_folder_read = "$programsDirectory = Get-NSISUserProgramsDirectory"
    assert helper_source.count(known_folder_read) == 1
    # Replace only the native Windows KnownFolder boundary. The fixture's NSIS
    # stub installs there independently of the helper's overwritten LOCALAPPDATA.
    (helper_scripts / "verify-release-windows-upgrade.ps1").write_text(
        helper_source.replace(
            known_folder_read, "$programsDirectory = $env:SYNTHETIC_USER_PROGRAMS"
        ),
        encoding="utf-8",
    )
    # Isolate signature verification at its real script boundary. The production
    # helper keeps mandatory verification; these version fixtures have no signed
    # installer or installed uninstaller and also run under PowerShell on POSIX.
    (helper_scripts / "verify-windows-signatures.ps1").write_text(
        r"""
param(
  [Parameter(Mandatory = $true)][string]$InstallerPath,
  [Parameter(Mandatory = $true)][string]$InstalledRoot
)
$ErrorActionPreference = 'Stop'
@{ InstallerPath = $InstallerPath; InstalledRoot = $InstalledRoot } |
  ConvertTo-Json -Compress | Set-Content -LiteralPath $env:SYNTHETIC_SIGNATURE_ARGUMENTS
if ($env:SYNTHETIC_SIGNATURE_FAILURE -eq 'throw') {
  throw 'SYNTHETIC_SIGNATURE_REJECTED'
}
if ($env:SYNTHETIC_SIGNATURE_FAILURE -eq 'exit') { exit 23 }
$global:LASTEXITCODE = 0
""",
        encoding="utf-8",
    )
    # Exercise the real helper with synthetic Win32 version resources. Only external
    # downloads, installer execution, signature checks, and profile probes are replaced; no Windows
    # executable runs, so the same regression also runs under PowerShell on POSIX.
    wrapper.write_text(
        r"""
$ErrorActionPreference = 'Stop'
function New-SyntheticDesktop {
  param([string]$Path, [string]$Version)
  if ($Version -notmatch '^(\d+\.\d+\.\d+)') { throw 'Invalid synthetic numeric version.' }
  $fileVersion = $Matches[1] + '.0'
  $source = @"
[assembly: System.Reflection.AssemblyInformationalVersion("$Version")]
[assembly: System.Reflection.AssemblyFileVersion("$fileVersion")]
public class SyntheticDesktop {}
"@
  $tree = [Microsoft.CodeAnalysis.CSharp.CSharpSyntaxTree]::ParseText($source)
  $reference = [Microsoft.CodeAnalysis.MetadataReference]::CreateFromFile(
    [object].Assembly.Location
  )
  $options = [Microsoft.CodeAnalysis.CSharp.CSharpCompilationOptions]::new(
    [Microsoft.CodeAnalysis.OutputKind]::DynamicallyLinkedLibrary
  )
  $compilation = [Microsoft.CodeAnalysis.CSharp.CSharpCompilation]::Create(
    [IO.Path]::GetFileNameWithoutExtension($Path), [Microsoft.CodeAnalysis.SyntaxTree[]]@($tree),
    [Microsoft.CodeAnalysis.MetadataReference[]]@($reference), $options
  )
  # Add-Type alone omits Win32 resources. Unix FileVersionInfo falls back to
  # managed metadata, whereas Windows requires this native version resource.
  $resources = $compilation.CreateDefaultWin32Resources($true, $false, $null, $null)
  $stream = [IO.File]::Create($Path)
  try {
    $result = $compilation.Emit($stream, $null, $null, $resources, $null, $null,
      [Threading.CancellationToken]::None)
    if (-not $result.Success) { throw ($result.Diagnostics -join "`n") }
  } finally {
    $stream.Dispose()
    $resources.Dispose()
  }
  $reader = [Reflection.PortableExecutable.PEReader]::new([IO.File]::OpenRead($Path))
  try {
    $directory = $reader.PEHeaders.PEHeader.ResourceTableDirectory
    if ($directory.RelativeVirtualAddress -le 0 -or $directory.Size -le 0) {
      throw 'Synthetic PE is missing its Win32 resource directory.'
    }
    $resourceBytes = $reader.GetSectionData($directory.RelativeVirtualAddress).GetContent(
      0, $directory.Size
    )
    $resourceText = [Text.Encoding]::Unicode.GetString([byte[]]$resourceBytes)
    if ($resourceText -cnotmatch ('ProductVersion\x00+' + [regex]::Escape($Version) + '\x00')) {
      throw 'Synthetic PE is missing its exact native ProductVersion.'
    }
    if ($resourceText -cnotmatch ('FileVersion\x00+' + [regex]::Escape($fileVersion) + '\x00')) {
      throw 'Synthetic PE is missing its exact native FileVersion.'
    }
  } finally {
    $reader.Dispose()
  }
}
$baselinePe = Join-Path $PSScriptRoot 'baseline.exe'
New-SyntheticDesktop -Path $baselinePe -Version $env:SYNTHETIC_BASELINE_PRODUCT_VERSION
$replacementPe = Join-Path $PSScriptRoot 'replacement.exe'
if ($env:SYNTHETIC_INSTALLED_VERSION -ne 'no-op') {
  New-SyntheticDesktop -Path $replacementPe -Version $env:SYNTHETIC_INSTALLED_VERSION
}
$script:installerCount = 0
function gh {
  Write-Host 'BASELINE_DOWNLOAD_REACHED'
  $global:LASTEXITCODE = 0
}
function python { $global:LASTEXITCODE = 0 }
function Get-Process { param($Name, $ErrorAction) }
function Start-Process {
  param($FilePath, $ArgumentList, [switch]$Wait, [switch]$PassThru)
  if ([IO.Path]::GetFileName($FilePath) -eq 'OpenSquilla.exe') {
    throw 'POST_INSTALL_LAUNCH_REACHED'
  }
  $script:installerCount += 1
  $destination = @($ArgumentList | Where-Object { $_.StartsWith('/D=') })
  $installPath = if ($destination.Count) { $destination[0].Substring(3) } else {
    if ($env:SYNTHETIC_WRONG_DEFAULT_ROOT -eq '1') {
      Join-Path $env:LOCALAPPDATA 'unrelated/OpenSquilla'
    } else { Join-Path $env:SYNTHETIC_USER_PROGRAMS 'OpenSquilla' }
  }
  $argumentMode = if ($destination.Count) { 'custom' } else { 'default' }
  Write-Host "SYNTHETIC_INSTALLER_MODE:$script:installerCount`:$argumentMode"
  $runtime = Join-Path $installPath 'resources/runtime'
  New-Item -ItemType Directory -Force -Path $runtime | Out-Null
  foreach ($metadata in @('runtime-manifest.json', 'runtime-pack-catalog.json')) {
    Set-Content -LiteralPath (Join-Path $runtime $metadata) -Value '{}'
  }
  $app = Join-Path $installPath 'OpenSquilla.exe'
  if ($script:installerCount -eq 1) {
    Copy-Item -LiteralPath $baselinePe -Destination $app
  } elseif ($env:SYNTHETIC_INSTALLED_VERSION -ne 'no-op') {
    Copy-Item -LiteralPath $replacementPe -Destination $app -Force
  }
  Write-Host "SYNTHETIC_INSTALLER_EXIT_ZERO:$script:installerCount"
  return [PSCustomObject]@{ ExitCode = 0 }
}
$arguments = @{
  CandidateInstaller = $env:SYNTHETIC_CANDIDATE
  Label = 'version-regression'
  BaselineVersion = $env:SYNTHETIC_BASELINE_VERSION
  InstallMode = $env:SYNTHETIC_INSTALL_MODE
}
if ($env:SYNTHETIC_MANIFEST) {
  $arguments.RealUpdateChannelManifest = $env:SYNTHETIC_MANIFEST
}
try {
  & $env:SYNTHETIC_HELPER @arguments
  throw 'HELPER_COMPLETED_UNEXPECTEDLY'
} catch {
  [Console]::Error.WriteLine($_.Exception.Message)
  exit 1
}
""",
        encoding="utf-8",
    )
    return pwsh, wrapper


@pytest.mark.parametrize("github_actions", ["true", ""])
def test_windows_upgrade_requires_powershell_in_ci(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, github_actions: str
) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    monkeypatch.setenv("GITHUB_ACTIONS", github_actions)
    expected = pytest.fail.Exception if github_actions == "true" else pytest.skip.Exception
    with pytest.raises(expected, match="PowerShell is required"):
        windows_upgrade_harness.__wrapped__(tmp_path)


def _run_windows_upgrade_helper(
    harness: tuple[str, Path],
    *,
    candidate_name: str,
    installed_version: str = "no-op",
    install_mode: str = "custom",
    manifest: dict[str, object] | None = None,
    signature_failure: str = "",
    baseline: str = "0.5.4",
    baseline_product_version: str = "0.5.4",
    wrong_default_root: bool = False,
    existing_default_root: bool = False,
) -> subprocess.CompletedProcess[str]:
    pwsh, wrapper = harness
    candidate = wrapper.parent / candidate_name
    candidate.touch()
    known_programs = wrapper.parent / "known-folder" / "Programs"
    if existing_default_root:
        existing = known_programs / "OpenSquilla"
        existing.mkdir(parents=True)
        (existing / "preserve.txt").write_text("existing installation", encoding="utf-8")
    manifest_path = wrapper.parent / "channel.json"
    if manifest is not None:
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return subprocess.run(
        [pwsh, "-NoProfile", "-NonInteractive", "-File", str(wrapper)],
        cwd=wrapper.parent,
        env={
            **os.environ,
            "RUNNER_TEMP": str(wrapper.parent / "runner"),
            "SYNTHETIC_HELPER": str(
                wrapper.parent / ".github/scripts/verify-release-windows-upgrade.ps1"
            ),
            "SYNTHETIC_CANDIDATE": str(candidate),
            "SYNTHETIC_INSTALLED_VERSION": installed_version,
            "SYNTHETIC_INSTALL_MODE": install_mode,
            "SYNTHETIC_MANIFEST": str(manifest_path) if manifest is not None else "",
            "SYNTHETIC_SIGNATURE_ARGUMENTS": str(wrapper.parent / "signature-arguments.json"),
            "SYNTHETIC_SIGNATURE_FAILURE": signature_failure,
            "SYNTHETIC_BASELINE_VERSION": baseline,
            "SYNTHETIC_BASELINE_PRODUCT_VERSION": baseline_product_version,
            "SYNTHETIC_USER_PROGRAMS": str(known_programs),
            "SYNTHETIC_WRONG_DEFAULT_ROOT": "1" if wrong_default_root else "",
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=45,
    )


def _assert_windows_signature_arguments(
    harness: tuple[str, Path], *, candidate: str, install_mode: str
) -> None:
    root = harness[1].parent
    captured = json.loads((root / "signature-arguments.json").read_text(encoding="utf-8-sig"))
    sandbox = (
        root
        / "runner"
        / (f"opensquilla-release-preservation-version-regression-{install_mode}-0.5.4")
    )
    installed = (
        sandbox / "OpenSquilla"
        if install_mode == "custom"
        else root / "known-folder/Programs/OpenSquilla"
    )
    assert Path(captured["InstallerPath"]) == root / f"OpenSquilla-{candidate}-win-x64.exe"
    assert Path(captured["InstalledRoot"]) == installed


# These subprocess contracts cold-start PowerShell and compile native PE version
# resources. Keep them out of the parallel migration workers so the existing
# 45-second process watchdog measures the helper, not competing cold starts.
@pytest.mark.ci_serial
@pytest.mark.parametrize("install_mode", ["default", "custom"])
@pytest.mark.parametrize(
    ("candidate", "installed"),
    [
        ("0.5.5", "no-op"),
        ("0.5.5-rc1", "no-op"),
        ("0.5.5-rc1", "0.5.5-rc0"),
        ("0.5.5-rc1", "0.5.5-RC1"),
        ("0.5.5", "0.5.5.1"),
        ("0.5.5", "0.5.5.0.0"),
        ("0.5.5", "0.5.50"),
        ("0.5.5-rc1", "0.5.5.0"),
    ],
)
def test_windows_replacement_rejects_successful_installer_with_stale_app(
    windows_upgrade_harness: tuple[str, Path],
    install_mode: str,
    candidate: str,
    installed: str,
) -> None:
    result = _run_windows_upgrade_helper(
        windows_upgrade_harness,
        candidate_name=f"OpenSquilla-{candidate}-win-x64.exe",
        installed_version=installed,
        install_mode=install_mode,
    )
    assert result.returncode != 0
    assert "SYNTHETIC_INSTALLER_EXIT_ZERO:2" in result.stdout
    actual = "0.5.4" if installed == "no-op" else installed
    expected_error = f"ProductVersion {actual} does not match the rehearsed version {candidate}"
    assert expected_error in result.stderr
    assert "POST_INSTALL_LAUNCH_REACHED" not in result.stderr
    _assert_windows_signature_arguments(
        windows_upgrade_harness, candidate=candidate, install_mode=install_mode
    )


@pytest.mark.ci_serial
@pytest.mark.parametrize("install_mode", ["default", "custom"])
@pytest.mark.parametrize("candidate", ["0.5.5", "0.5.5-rc1"])
def test_windows_replacement_accepts_exact_installed_candidate_version(
    windows_upgrade_harness: tuple[str, Path], install_mode: str, candidate: str
) -> None:
    result = _run_windows_upgrade_helper(
        windows_upgrade_harness,
        candidate_name=f"OpenSquilla-{candidate}-win-x64.exe",
        installed_version=candidate,
        install_mode=install_mode,
    )
    assert result.returncode != 0  # Stop before any real application is launched.
    assert "SYNTHETIC_INSTALLER_EXIT_ZERO:2" in result.stdout
    assert "POST_INSTALL_LAUNCH_REACHED" in result.stderr
    assert f"SYNTHETIC_INSTALLER_MODE:1:{install_mode}" in result.stdout
    assert f"SYNTHETIC_INSTALLER_MODE:2:{install_mode}" in result.stdout
    _assert_windows_signature_arguments(
        windows_upgrade_harness, candidate=candidate, install_mode=install_mode
    )


@pytest.mark.ci_serial
@pytest.mark.parametrize("install_mode", ["default", "custom"])
def test_windows_upgrade_accepts_zero_revision_for_stable_pe_versions(
    windows_upgrade_harness: tuple[str, Path], install_mode: str
) -> None:
    result = _run_windows_upgrade_helper(
        windows_upgrade_harness,
        candidate_name="OpenSquilla-0.5.5-win-x64.exe",
        installed_version="0.5.5.0",
        baseline_product_version="0.5.4.0",
        install_mode=install_mode,
    )
    assert result.returncode != 0
    assert "POST_INSTALL_LAUNCH_REACHED" in result.stderr
    assert f"SYNTHETIC_INSTALLER_MODE:1:{install_mode}" in result.stdout
    assert f"SYNTHETIC_INSTALLER_MODE:2:{install_mode}" in result.stdout
    _assert_windows_signature_arguments(
        windows_upgrade_harness, candidate="0.5.5", install_mode=install_mode
    )


@pytest.mark.ci_serial
@pytest.mark.parametrize("candidate", ["0.5.7", "0.5.8-rc1", "0.5.8", "0.5.9-rc1"])
def test_windows_replacement_requires_newer_candidate_for_v058(
    windows_upgrade_harness: tuple[str, Path], candidate: str,
) -> None:
    result = _run_windows_upgrade_helper(
        windows_upgrade_harness,
        candidate_name=f"OpenSquilla-{candidate}-win-x64.exe",
        installed_version=candidate,
        baseline="0.5.8",
        baseline_product_version="0.5.8",
    )
    assert result.returncode != 0  # Synthetic replacement stops before launching the app.
    if candidate == "0.5.9-rc1":
        assert "POST_INSTALL_LAUNCH_REACHED" in result.stderr
        assert "SYNTHETIC_INSTALLER_EXIT_ZERO:2" in result.stdout
    else:
        assert "candidate must be newer" in result.stderr
        assert "BASELINE_DOWNLOAD_REACHED" not in result.stdout


@pytest.mark.ci_serial
@pytest.mark.parametrize("baseline_product_version", ["0.5.4.1", "0.5.40"])
def test_windows_upgrade_rejects_other_baseline_pe_versions(
    windows_upgrade_harness: tuple[str, Path], baseline_product_version: str
) -> None:
    result = _run_windows_upgrade_helper(
        windows_upgrade_harness,
        candidate_name="OpenSquilla-0.5.5-win-x64.exe",
        installed_version="0.5.5.0",
        baseline_product_version=baseline_product_version,
    )
    assert result.returncode != 0
    assert (
        f"Expected official v0.5.4, found installed version: {baseline_product_version}"
        in result.stderr
    )
    assert "SYNTHETIC_INSTALLER_EXIT_ZERO:2" not in result.stdout
    assert "POST_INSTALL_LAUNCH_REACHED" not in result.stderr


@pytest.mark.ci_serial
def test_windows_default_install_rejects_unrelated_executable_outside_known_folder(
    windows_upgrade_harness: tuple[str, Path],
) -> None:
    result = _run_windows_upgrade_helper(
        windows_upgrade_harness,
        candidate_name="OpenSquilla-0.5.5-win-x64.exe",
        installed_version="0.5.5",
        install_mode="default",
        wrong_default_root=True,
    )
    assert result.returncode != 0
    assert (
        "default installation did not publish OpenSquilla.exe at the expected installation root"
        in result.stderr
    )
    assert "SYNTHETIC_INSTALLER_EXIT_ZERO:2" not in result.stdout
    assert not (windows_upgrade_harness[1].parent / "signature-arguments.json").exists()


@pytest.mark.ci_serial
def test_windows_default_install_refuses_existing_installation_before_download(
    windows_upgrade_harness: tuple[str, Path],
) -> None:
    result = _run_windows_upgrade_helper(
        windows_upgrade_harness,
        candidate_name="OpenSquilla-0.5.5-win-x64.exe",
        installed_version="0.5.5",
        install_mode="default",
        existing_default_root=True,
    )
    assert result.returncode != 0
    assert "requires a fresh runner" in result.stderr
    assert "BASELINE_DOWNLOAD_REACHED" not in result.stdout
    sentinel = windows_upgrade_harness[1].parent / "known-folder/Programs/OpenSquilla/preserve.txt"
    assert sentinel.read_text(encoding="utf-8") == "existing installation"


@pytest.mark.skipif(os.name != "nt", reason="Native Windows KnownFolder read")
@pytest.mark.ci_serial
def test_windows_nsis_known_folder_is_independent_of_localappdata_environment(
    windows_upgrade_harness: tuple[str, Path],
) -> None:
    pwsh, wrapper = windows_upgrade_harness
    # Parse and invoke only the read-only native resolver, never the installer body.
    command = r"""
$ErrorActionPreference = 'Stop'
$ast = [Management.Automation.Language.Parser]::ParseFile(
  $env:SYNTHETIC_ORIGINAL_HELPER, [ref]$null, [ref]$null
)
$function = $ast.Find({ param($node)
  $node -is [Management.Automation.Language.FunctionDefinitionAst] -and
  $node.Name -eq 'Get-NSISUserProgramsDirectory'
}, $true)
Invoke-Expression $function.Extent.Text
$before = Get-NSISUserProgramsDirectory
$env:LOCALAPPDATA = $env:SYNTHETIC_SHADOW_LOCALAPPDATA
$after = Get-NSISUserProgramsDirectory
@{ before = $before; after = $after } | ConvertTo-Json -Compress
"""
    result = subprocess.run(
        [pwsh, "-NoProfile", "-NonInteractive", "-Command", command],
        cwd=wrapper.parent,
        env={
            **os.environ,
            "SYNTHETIC_ORIGINAL_HELPER": str(SCRIPTS / "verify-release-windows-upgrade.ps1"),
            "SYNTHETIC_SHADOW_LOCALAPPDATA": str(wrapper.parent / "shadow-localappdata"),
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    paths = json.loads(result.stdout)
    assert Path(paths["before"]).is_absolute()
    assert paths["before"] == paths["after"]
    assert not Path(paths["after"]).is_relative_to(wrapper.parent)


@pytest.mark.ci_serial
@pytest.mark.parametrize("install_mode", ["default", "custom"])
@pytest.mark.parametrize("signature_failure", ["exit", "throw"])
def test_windows_upgrade_propagates_signature_failure_before_launch(
    windows_upgrade_harness: tuple[str, Path], install_mode: str, signature_failure: str
) -> None:
    result = _run_windows_upgrade_helper(
        windows_upgrade_harness,
        candidate_name="OpenSquilla-0.5.5-win-x64.exe",
        installed_version="0.5.5",
        install_mode=install_mode,
        signature_failure=signature_failure,
    )
    assert result.returncode != 0
    assert "SYNTHETIC_INSTALLER_EXIT_ZERO:2" in result.stdout
    message = (
        "SYNTHETIC_SIGNATURE_REJECTED"
        if signature_failure == "throw"
        else "Candidate or installed Windows Authenticode verification failed."
    )
    assert message in result.stderr
    assert "POST_INSTALL_LAUNCH_REACHED" not in result.stderr
    assert "HELPER_COMPLETED_UNEXPECTEDLY" not in result.stderr
    _assert_windows_signature_arguments(
        windows_upgrade_harness, candidate="0.5.5", install_mode=install_mode
    )


@pytest.mark.ci_serial
@pytest.mark.parametrize(
    "candidate_name",
    [
        "OpenSquilla-0.05.5-win-x64.exe",
        "OpenSquilla-0.5.5rc1-win-x64.exe",
        "OpenSquilla-0.5.5-rc01-win-x64.exe",
        "OpenSquilla-0.5.5-win-arm64.exe",
    ],
)
def test_windows_upgrade_rejects_noncanonical_asset_before_side_effects(
    windows_upgrade_harness: tuple[str, Path], candidate_name: str
) -> None:
    result = _run_windows_upgrade_helper(windows_upgrade_harness, candidate_name=candidate_name)
    assert result.returncode != 0
    assert "canonical stable or RC asset name" in result.stderr
    assert "BASELINE_DOWNLOAD_REACHED" not in result.stdout
    assert not (windows_upgrade_harness[1].parent / "runner").exists()


@pytest.mark.ci_serial
@pytest.mark.parametrize("manifest_version", ["0.5.6", "0.5.5-rc1"])
def test_windows_upgrade_rejects_manifest_candidate_mismatch_before_side_effects(
    windows_upgrade_harness: tuple[str, Path], manifest_version: str
) -> None:
    result = _run_windows_upgrade_helper(
        windows_upgrade_harness,
        candidate_name="OpenSquilla-0.5.5-win-x64.exe",
        manifest={
            "schemaVersion": 1,
            "version": manifest_version,
            "tag": f"v{manifest_version}",
            "prerelease": False,
        },
    )
    assert result.returncode != 0
    assert "manifest version does not match installer version 0.5.5" in result.stderr
    assert "BASELINE_DOWNLOAD_REACHED" not in result.stdout
    assert not (windows_upgrade_harness[1].parent / "runner").exists()


def test_v058_fixture_has_fresh_startup_schema_and_pinned_ledger(tmp_path, monkeypatch):
    from opensquilla.persistence.migrator import apply_pending

    monkeypatch.syspath_prepend(str(SCRIPTS))
    import upgrade_baseline as baseline

    spec = baseline.manifest_v058()
    assert spec["source_sha"] == "e41d20356bf41053f5c3f65aa95ca537ccc2d6dc"
    assert spec["baseline_version"] == "0.5.8"
    assert len(spec["ledger"]) == len(spec["migration_files"]) == 51
    assert baseline.manifest()["ledger"].items() <= spec["ledger"].items()
    for name, digest in spec["migration_files"].items():
        source = (ROOT / "migrations" / name).read_text(encoding="utf-8")
        assert hashlib.sha256(source.encode()).hexdigest() == digest

    path = tmp_path / "sessions.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(baseline.schema_sql_v058())
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("SELECT COUNT(*) FROM transcript_entries").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM _yoyo_log").fetchone() == (51,)
        assert db.execute(
            "SELECT COUNT(*) FROM _yoyo_log WHERE username IS NOT NULL "
            "OR hostname IS NOT NULL OR created_at_utc IS NOT NULL"
        ).fetchone() == (0,)
        # A fresh start installs execution_workspace before agent_id. An
        # upgraded v0.5.4 database appends it to the end of the table.
        columns = [row[1] for row in db.execute("PRAGMA table_info(sessions)")]
        assert columns.index("execution_workspace") < columns.index("agent_id")
        objects = {row[0] for row in db.execute("SELECT name FROM sqlite_master")}
        assert {
            "transcript_fts", "transcript_fts_ai", "compacted_transcript_entries",
            "usage_attribution_runs", "artifact_office_materializations",
            "plan_presentations", "retired_meta_skill_runs",
        } <= objects
        assert "meta_skill_runs" not in objects
    assert baseline.verify_ledger_v058(path, exact=True) == spec["ledger"]
    candidate = {p.stem for p in (ROOT / "migrations").glob("V*.py")}
    assert set(apply_pending(str(path), ROOT / "migrations")) == candidate - spec["ledger"].keys()
    assert set(baseline.verify_ledger_v058(path)) == candidate
    assert apply_pending(str(path), ROOT / "migrations") == []


def test_v058_fixture_rejects_modified_delta(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import upgrade_baseline as baseline

    fixture = tmp_path / "altered"
    shutil.copytree(baseline.FIXTURE_V058, fixture)
    monkeypatch.setattr(baseline, "FIXTURE_V058", fixture)
    with (fixture / "sessions.delta.sql").open("a", encoding="utf-8") as delta:
        delta.write("CREATE TABLE unexpected(value TEXT);\n")
    with pytest.raises(ValueError, match="SQL digest mismatch"):
        baseline.schema_sql_v058()
