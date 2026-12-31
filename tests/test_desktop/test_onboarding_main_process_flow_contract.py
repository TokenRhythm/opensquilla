import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _main_source() -> str:
    return (ROOT / "desktop/electron/src/main.ts").read_text(encoding="utf-8")


def _section(source: str, start: str, end: str) -> str:
    start_index = source.index(start)
    return source[start_index : source.index(end, start_index)]


def test_onboarding_window_uses_coordinator_lifecycle() -> None:
    source = _main_source()
    run = _section(source, "async function runOnboarding", "async function pathExists")

    assert "const onboardingFlows = new OnboardingFlowCoordinator" in source
    assert run.index("await onboardingFlows.waitForAbandonedSave()") < run.index(
        "await loadPendingMigrationProviderSetup()"
    )
    assert "const window = new BrowserWindow({" in run
    assert "const flow: OnboardingFlow = {" in run
    assert "onboardingFlows.activate(flow)" in run
    assert "if (onboardingWindow === window) onboardingWindow = null" in run
    assert "if (flow.window === window) flow.window = null" in run


def test_onboarding_save_ipc_checks_trust_and_maps_coordinator_results() -> None:
    source = _main_source()
    handler = _section(
        source,
        "ipcMain.handle('desktop:onboarding:save'",
        "ipcMain.handle('desktop:onboarding:cancel'",
    )

    trust = "if (!flow || !trustedOnboardingIpc(event, flow))"
    request_save = "const request = onboardingFlows.requestSave("
    assert handler.index(trust) < handler.index(request_save)
    assert "'save_in_progress'" in handler
    assert "if (request.kind === 'conflict')" in handler
    assert "if (request.kind === 'inactive')" in handler
    assert "return await request.promise" in handler


def test_onboarding_save_preserves_recovery_and_writer_ordering() -> None:
    source = _main_source()
    save = _section(
        source,
        "async function performOnboardingSave(",
        "async function withRecoveryOperation",
    )

    telemetry_start = save.index("const telemetry = new OnboardingSaveTelemetry(")
    recovery_stage = save.index("'primary_recovery_inspect'")
    recovery = save.index("() => refreshPrimaryRecoveryAfterImportAttempt()")
    admission = save.index("beginDesktopWriterOperation('complete desktop onboarding')")
    writer_admitted = save.index("telemetry.markWriterAdmitted()")
    marker_stage = save.index("'pending_setup_read'")
    marker = save.index("() => readPendingMigrationProviderSetup()")
    settings_stage = save.index("telemetry.stage('settings_persist'")
    imported = save.index("await saveImportedDesktopCredential(")
    ordinary = save.index(
        "await saveDesktopCredential(payload, true, true, accountPrimary, commitSource)"
    )
    refresh_keychain = save.index("invalidateSecretStorageBackendCache()")
    account_verification = save.index("await desktopAccount().account.prepareOnboardingSource(")
    assert "accountPrimary ? 'account' : 'manual'" in save
    assert ".selectSource(" not in save
    settings_persisted = save.index("telemetry.markSettingsPersistedConfirmed()")
    finalize_stage = save.index("telemetry.stage('local_finalize'")
    locale = save.index("applyDesktopLocaleChoice(payload.locale)")
    clear_marker = save.index("await clearPendingMigrationProviderSetup()")
    finish = save.index("finishWriter()")
    handoff_stage = save.index("telemetry.stageSync('flow_handoff'")
    lifecycle_guard = save.index(
        "if (desktopWriters.closed || isQuitting || appExitPhase !== 'running')"
    )
    complete = save.index("if (!completeOnboardingFlow(flow, credential))")
    telemetry_finish = save.index("telemetry.finish()")

    assert telemetry_start < recovery_stage < recovery < admission < writer_admitted
    assert "probeOnboardingProvider" not in save
    assert writer_admitted < marker_stage < marker < settings_stage
    assert settings_stage < refresh_keychain < imported < settings_persisted
    assert refresh_keychain < ordinary < settings_persisted
    assert refresh_keychain < account_verification < ordinary
    assert "accountPrimary = false" in save
    assert settings_persisted < finalize_stage < locale < clear_marker < finish
    assert finish < handoff_stage < lifecycle_guard < complete < telemetry_finish
    assert "app.isPackaged" in save
    assert "(event, detail) => desktopLog(event, detail)" in save
    assert "return telemetry.recordReturned(" in save
    assert "if (flow.state === 'saving') flow.state = 'editing'" in save
    assert "throw error" in save


def test_account_onboarding_uses_trusted_coordinated_save_before_success() -> None:
    source = _main_source()
    handler = _section(
        source, "ipcMain.handle('desktop:onboarding:account'",
        "ipcMain.handle('desktop:onboarding:skip'",
    )
    trust = handler.index("if (!flow || !trustedOnboardingIpc(event, flow))")
    request = handler.index("onboardingFlows.requestSave(")
    assert trust < request < handler.index("return await request.promise")
    assert "performOnboardingSave(flow, payload, true)" in handler
    assert "provider: 'tokenrhythm', credentialSource: 'account'" in handler
    assert "request.kind === 'conflict'" in handler
    assert "request.kind === 'inactive'" in handler
    assert "dismissOnboardingFlow" not in handler


def test_fresh_onboarding_runs_before_gateway_without_changing_existing_prompt_path() -> None:
    source = _main_source()
    startup = _section(
        source,
        "async function startGateway(): Promise<GatewayState>",
        "async function startGatewayWithPortRecovery",
    )
    run = _section(source, "async function runOnboarding", "async function pathExists")

    assert "await prepareDesktopStartupConnection()" in startup
    assert "const shouldRunFreshOnboarding" in startup
    assert "await runOnboarding()" in startup
    assert "await onboardingFlows.waitForAbandonedSave()" in startup
    assert startup.index("await runOnboarding()") < startup.index("sendBootStatus('gateway-start')")
    assert "void runOnboarding()" in source
    assert "Promise<DesktopConnection | null>" in run
    assert "modal: true" not in run


def test_onboarding_skip_is_trusted_and_does_not_quit_the_client() -> None:
    source = _main_source()
    skip = _section(
        source,
        "ipcMain.handle('desktop:onboarding:skip'",
        "ipcMain.handle('desktop:onboarding:cancel'",
    )
    preload = (ROOT / "desktop/electron/src/preload.cts").read_text(encoding="utf-8")

    assert "trustedOnboardingIpc(event, flow)" in skip
    assert "app.quit()" not in skip
    assert "skipOnboarding" in preload
    assert "desktop:onboarding:skip" in preload


def test_profile_import_retires_the_previous_onboarding_draft_after_admission() -> None:
    source = _main_source()
    migration = _section(
        source,
        "ipcMain.handle('desktop:migration:run'",
        "ipcMain.handle('desktop:migration:last-result'",
    )
    admission = migration.index("desktopWriters.tryBeginExclusive('complete profile import')")
    refused = migration.index("if (!exclusive)", admission)
    dismissal = migration.index(
        "if (onboardingFlows.active) dismissOnboardingFlow(onboardingFlows.active)",
        refused,
    )
    pause = migration.index("accountPause = pauseAccountsForMaintenance(")
    drain = re.search(r"await\s+Promise\.all\(\[(.*?)\]\)", migration, re.DOTALL)
    assert drain is not None
    assert "waitForDesktopWriterOperations(1)" in drain.group(1)
    assert "accountPause.wait(" in drain.group(1)
    publish = migration.index("await beginMigrationReconciliationIntent(candidate)")

    # The non-modal window can coexist with Data Transfer. Retire its draft
    # before import changes the credential authority, but preserve it when the
    # import was refused or cancelled before obtaining exclusive admission.
    assert admission < refused < dismissal < pause < drain.start() < drain.end() < publish
    assert "dismissOnboardingFlow" not in migration[:admission]
    assert migration.index("return {", refused) < dismissal


def test_onboarding_save_and_cancel_have_closed_flow_and_typed_failure_contracts() -> None:
    source = _main_source()
    error_codes = _section(
        source,
        "type OnboardingSaveErrorCode =",
        "type OnboardingSaveResult =",
    )
    complete = _section(
        source,
        "function completeOnboardingFlow(",
        "async function performOnboardingSave(",
    )
    cancel = _section(
        source,
        "ipcMain.handle('desktop:onboarding:cancel'",
        "// Keep the normal app-quit gateway drain single-flight.",
    )

    assert set(re.findall(r"'([^']+)'", error_codes)) == {
        "onboarding_inactive",
        "recovery_required",
        "save_in_progress",
        "lifecycle_deferred",
    }
    assert "!onboardingFlows.complete(flow)" in complete
    assert "const window = flow.window" in complete
    assert "onboardingWindow?.close()" not in complete

    trusted = "if (!flow || !trustedOnboardingIpc(event, flow))"
    abandon = "abandonOnboardingFlow(flow, new Error('OpenSquilla setup was cancelled.'), true)"
    assert cancel.index(trusted) < cancel.index(abandon) < cancel.index("app.quit()")
