"""Gateway run command — start ASGI gateway with uvicorn."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import socket
import sys
import threading
import time
from collections.abc import Callable
from typing import NoReturn
from uuid import UUID, uuid4

import structlog
import typer
from pydantic import ValidationError

from opensquilla.cli.gateway_lifecycle import (
    DESKTOP_CONFIG_OUTSIDE_PROFILE,
    GatewayLifecycleManager,
    GatewayLifecycleResult,
    desktop_config_path_is_profile_local,
    desktop_profile_lifecycle_active,
    remote_gateway_status,
)
from opensquilla.cli.port_validation import (
    GATEWAY_PORT_MESSAGE,
    has_gateway_port_error,
    validate_gateway_port,
)
from opensquilla.cli.ui import ACCENT_MARKUP, console
from opensquilla.startup_timing import startup_phase_end, startup_phase_start

_boot_import_started = startup_phase_start("gateway_boot_import")
from opensquilla.gateway.boot import (  # noqa: E402
    gateway_shutdown_deadline,
    start_gateway_server,
)

startup_phase_end("gateway_boot_import", _boot_import_started)
from opensquilla.gateway.config import (  # noqa: E402
    GatewayConfig,
    is_public_bind,
    resolve_listen_address,
)
from opensquilla.gateway.config_migration import ConfigParseError  # noqa: E402
from opensquilla.gateway.desktop_ownership import DESKTOP_GATEWAY_INSTANCE_ID_ENV  # noqa: E402
from opensquilla.gateway.market_seam import set_market_rpc_provider  # noqa: E402
from opensquilla.gateway.shutdown import ShutdownRequest  # noqa: E402
from opensquilla.market import gateway_rpc as _market_gateway_rpc  # noqa: E402
from opensquilla.paths import default_opensquilla_home  # noqa: E402

# Composition-root wiring: the gateway owns the market.* RPC registration
# surface but not the market implementation (architecture import contract).
# Inject the market provider once at boot so every registered handler can
# delegate to it.
set_market_rpc_provider(_market_gateway_rpc)

log = structlog.get_logger(__name__)

_SHUTDOWN_SIGNALS: tuple[signal.Signals, ...] = tuple(
    sig
    for sig in (getattr(signal, "SIGINT", None), getattr(signal, "SIGTERM", None))
    if sig is not None
)


def _gateway_process_diagnostic_id() -> str:
    """Correlate a wrapped Desktop launch without exposing control authority."""

    value = os.environ.get(DESKTOP_GATEWAY_INSTANCE_ID_ENV, "").strip()
    if len(value) == 36:
        try:
            parsed = UUID(value)
        except ValueError:
            pass
        else:
            if str(parsed) == value.lower():
                return str(parsed)
    return str(uuid4())


def _flush_shutdown_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (OSError, ValueError):
            # A closed or failed stream must not prevent the watchdog exit.
            continue


def _force_process_exit(exit_code: int) -> None:
    """End the real Gateway process without running cancellation cleanup again."""

    os._exit(exit_code)


class _GatewayShutdownWatchdog:
    """Process boundary for a close path that cannot cooperatively finish."""

    def __init__(self, *, timeout: float, exit_code: int) -> None:
        self._timeout = max(0.0, timeout)
        self._exit_code = exit_code
        self._disarmed = threading.Event()
        self._changed = threading.Event()
        self._deadline_lock = threading.Lock()
        self._deadline = time.monotonic() + self._timeout
        self._thread = threading.Thread(
            target=self._run,
            name="opensquilla-gateway-shutdown-watchdog",
            daemon=True,
        )

    def start(self) -> None:
        self._thread.start()

    def disarm(self) -> None:
        self._disarmed.set()
        self._changed.set()

    def tighten(self, deadline: float) -> None:
        with self._deadline_lock:
            self._deadline = min(self._deadline, deadline)
        self._changed.set()

    def _run(self) -> None:
        while not self._disarmed.is_set():
            self._changed.clear()
            with self._deadline_lock:
                remaining = self._deadline - time.monotonic()
            if remaining <= 0:
                break
            self._changed.wait(remaining)
        if self._disarmed.is_set():
            return
        log.error(
            "gateway.shutdown_watchdog_expired",
            pid=os.getpid(),
            timeout=self._timeout,
            exit_code=self._exit_code,
        )
        _flush_shutdown_streams()
        _force_process_exit(self._exit_code)


def _install_shutdown_handlers(
    loop: asyncio.AbstractEventLoop, on_signal: Callable[[str], None]
) -> list[signal.Signals]:
    """Install asyncio SIGINT/SIGTERM handlers that trigger a graceful drain.

    Returns the signals that were actually wired so the caller can remove them.
    ``loop.add_signal_handler`` is unsupported on Windows (NotImplementedError)
    and outside the main thread (ValueError); in those cases SIGINT still
    surfaces as KeyboardInterrupt for the caller to catch, and SIGTERM falls back
    to the platform default (no in-process drain — Windows has no real SIGTERM).
    """
    installed: list[signal.Signals] = []
    for sig in _SHUTDOWN_SIGNALS:
        try:
            loop.add_signal_handler(sig, on_signal, sig.name.lower())
        except (NotImplementedError, RuntimeError, ValueError):
            continue
        installed.append(sig)
    return installed


def _remove_shutdown_handlers(
    loop: asyncio.AbstractEventLoop, installed: list[signal.Signals]
) -> None:
    for sig in installed:
        try:
            loop.remove_signal_handler(sig)
        except (NotImplementedError, RuntimeError, ValueError):
            continue


def gateway_startup_guidance(host: str, port: int, scheme: str = "http") -> tuple[str, ...]:
    """Return operator-facing guidance shown after the gateway starts."""

    base_url = f"{scheme}://{host}:{port}"
    return (
        f"[bold]Web UI:[/bold] {base_url}/control/",
        f"[bold]API base:[/bold] {base_url}",
        f"[bold]Debug log:[/bold] {default_opensquilla_home() / 'logs' / 'debug.log'}",
        "[dim]Keep this terminal open. Press Ctrl+C to stop.[/dim]",
    )


def _gateway_bind_available(host: str, port: int) -> bool:
    if port == 0:
        return True
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        infos = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (host, port))]

    last_error: OSError | None = None
    for family, socktype, proto, _canonname, sockaddr in infos:
        with socket.socket(family, socktype, proto) as sock:
            # Mirror how uvicorn/asyncio binds the real listener so the probe
            # never reports a false "in use": asyncio.create_server sets
            # SO_REUSEADDR on POSIX (letting it bind a port still in TIME_WAIT
            # after a restart) but deliberately does not on Windows, where the
            # option allows two live sockets on one port.
            if os.name != "nt":
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                except OSError:
                    pass
            try:
                sock.bind(sockaddr)
            except OSError as exc:
                last_error = exc
                continue
            return True
    return False if last_error is not None else True


def _invalid_gateway_port(*, action: str, json_output: bool) -> NoReturn:
    if json_output:
        typer.echo(json.dumps({
            "ok": False,
            "action": action,
            "state": f"{action}_failed",
            "code": "INVALID_PORT",
            "message": GATEWAY_PORT_MESSAGE,
        }))
    else:
        typer.echo(f"Error: {GATEWAY_PORT_MESSAGE}", err=True)
    raise typer.Exit(code=2)


def _check_gateway_port(port: int | None, *, action: str, json_output: bool) -> None:
    if port is not None:
        try:
            validate_gateway_port(port)
        except ValidationError:
            _invalid_gateway_port(action=action, json_output=json_output)


def _load_gateway_config(
    config_path: str | None,
    *,
    read_only: bool = False,
    action: str = "run",
    json_output: bool = False,
) -> GatewayConfig:
    try:
        return GatewayConfig.load(config_path, read_only=read_only)
    except ValidationError as exc:
        if not has_gateway_port_error(exc):
            raise
        _invalid_gateway_port(action=action, json_output=json_output)
    except ConfigParseError as exc:
        console.print(f"[red]Invalid gateway config:[/red] {exc}")
        console.print(
            "Fix the file, or restore the newest valid backup with "
            "[bold]opensquilla recovery recover-config --home <profile>[/bold]."
        )
        raise typer.Exit(code=1) from None


async def _record_gateway_start_failure(
    config: GatewayConfig,
    *,
    started_at: float,
    failure: BaseException,
    existing_sink: object | None = None,
) -> None:
    """Report failures only after valid configuration provides the privacy policy."""

    if desktop_profile_lifecycle_active():
        return
    from opensquilla.telemetry.contracts.common import ResultOutcome
    from opensquilla.telemetry.contracts.reliability import (
        GatewayStartErrorCode,
        GatewayStartFailureStage,
    )
    from opensquilla.telemetry.reliability_sink import ReliabilityEventSink
    from opensquilla.telemetry.runtime import (
        SHUTDOWN_UPLOAD_TIMEOUT_SECONDS,
        ScopedTelemetryRuntime,
    )

    outcome = ResultOutcome.FAIL
    stage = GatewayStartFailureStage.SPAWN
    code = GatewayStartErrorCode.INTERNAL_ERROR
    if isinstance(failure, TimeoutError):
        outcome = ResultOutcome.TIMEOUT
        stage = GatewayStartFailureStage.HEALTH
        code = GatewayStartErrorCode.HEALTH_TIMEOUT
    elif isinstance(failure, (asyncio.CancelledError, KeyboardInterrupt)):
        outcome = ResultOutcome.CANCEL
        code = GatewayStartErrorCode.STARTUP_CANCELLED
    elif isinstance(failure, (OSError, SystemExit)):
        code = GatewayStartErrorCode.SPAWN_FAILED

    try:
        observe = getattr(existing_sink, "observe_gateway_start", None)
        duration_ms = max(0, round((time.monotonic() - started_at) * 1_000))
        if callable(observe):
            observe(
                outcome=outcome,
                error_code=code,
                failure_stage=stage,
                duration_ms=duration_ms,
            )
            return
        runtime = ScopedTelemetryRuntime(config=config)
        try:
            sink = ReliabilityEventSink(runtime)
            async with asyncio.timeout(SHUTDOWN_UPLOAD_TIMEOUT_SECONDS):
                await sink.record_gateway_start(
                    outcome=outcome,
                    error_code=code,
                    failure_stage=stage,
                    duration_ms=duration_ms,
                )
                await runtime.close()
        finally:
            await runtime.close(flush=False)
    except Exception:
        log.debug("gateway.startup_telemetry_unavailable")


def run_gateway(
    port: int | None = typer.Option(18791, "--port", "-p", help="Port to bind"),
    bind: str | None = typer.Option("127.0.0.1", "--bind", "-b", help="Host to bind"),
    listen: str = typer.Option("", "--listen", help="Host to bind (wins over --bind)"),
    debug: bool = typer.Option(False, "--debug", help="Enable debug mode"),
    config_path: str | None = typer.Option(None, "--config", help="Override config path"),
) -> None:
    """Start the ASGI gateway server.

    Precedence: ``--listen`` > ``--bind`` > ``OPENSQUILLA_LISTEN`` >
    ``OPENSQUILLA_GATEWAY_HOST`` > toml ``host`` field > default ``127.0.0.1``.

    The toml ``host`` field was previously silently ignored — operators
    setting ``host = "0.0.0.0"`` in opensquilla.toml then ran the gateway
    expecting public binding and got loopback instead. The toml is now
    honoured as the fallback when no CLI flag or env var is supplied,
    matching what the field name promises.
    """
    gateway_startup_started_at = time.monotonic()
    startup_phase_start("gateway_run_enter")
    _check_gateway_port(port, action="run", json_output=False)
    requested_config = config_path or os.environ.get("OPENSQUILLA_GATEWAY_CONFIG_PATH")
    if not desktop_config_path_is_profile_local(requested_config):
        console.print("DESKTOP_CONFIG_OUTSIDE_PROFILE")
        console.print(
            "[red]Gateway could not start:[/red] Desktop config is outside the selected "
            f"profile ({DESKTOP_CONFIG_OUTSIDE_PROFILE})."
        )
        raise typer.Exit(code=1)
    # Load config FIRST so its ``host`` field can act as the final
    # fallback below ``OPENSQUILLA_GATEWAY_HOST``.
    config = _load_gateway_config(config_path or os.environ.get("OPENSQUILLA_GATEWAY_CONFIG_PATH"))
    if config_path and not config.config_path:
        config.config_path = str(config_path)
    # Treat the CLI ``--bind`` default as "not explicitly supplied" so the
    # env vars + toml get a chance to participate when the operator only
    # sets one of them.
    explicit_flag: str | None = listen or (bind if bind and bind != "127.0.0.1" else None)
    host = resolve_listen_address(explicit_flag, default=config.host or "127.0.0.1")
    resolved_port = port if port is not None else config.port
    stored_host, stored_port, stored_debug = config.host, config.port, config.debug
    config = config.model_copy(update={"host": host, "port": resolved_port, "debug": debug})
    # CLI-resolved listen/port/debug are runtime state for this process, not
    # operator config edits: record runtime provenance (the same mechanism
    # env application uses for llm.base_url/proxy) so an RPC-surface persist
    # from the Web UI never bakes a one-off ``--listen 0.0.0.0`` / ``--debug``
    # into config.toml. The sparse persister restores the stored value while
    # the field still equals the applied one; an explicit post-boot operator
    # edit wins as usual.
    for field_path, stored, applied in (
        ("host", stored_host, host),
        ("port", stored_port, resolved_port),
        ("debug", stored_debug, debug),
    ):
        if applied != stored:
            config.record_runtime_override(field_path, stored, applied)

    if not _gateway_bind_available(host, resolved_port):
        asyncio.run(
            _record_gateway_start_failure(
                config,
                started_at=gateway_startup_started_at,
                failure=OSError(),
            )
        )
        console.print("OPENSQUILLA_GATEWAY_PORT_IN_USE")
        console.print(
            f"[red]Gateway could not start:[/red] {host}:{resolved_port} is already in use."
        )
        if os.name == "nt":
            find_hint = f"netstat -ano | findstr :{resolved_port}"
        else:
            find_hint = f"lsof -iTCP:{resolved_port} -sTCP:LISTEN -n -P"
        console.print(f"[dim]Find the listener with: {find_hint}[/dim]")
        raise typer.Exit(code=1)

    banner_host = f"[red]{host}[/red]" if is_public_bind(host) else f"[{ACCENT_MARKUP}]{host}[/]"
    console.print(
        f"[bold green]Starting OpenSquilla gateway[/bold green] on {banner_host}:{resolved_port}"
    )
    scheme = "https" if (config.tls.keyfile and config.tls.certfile) else "http"
    for line in gateway_startup_guidance(host, resolved_port, scheme=scheme):
        console.print(line)
    if is_public_bind(host):
        # Use ASCII-only glyphs here so the warning still prints on Windows
        # consoles configured for legacy GBK code pages (where U+26A0 / em-dash
        # crash Rich's legacy renderer with UnicodeEncodeError).
        console.print(
            "[yellow]WARNING: gateway is bound to a wildcard address - "
            "reachable from every interface.[/yellow]"
        )
        if config.auth.mode == "none":
            console.print(
                "[yellow]  auth.mode=none + wildcard bind = LAN-open. "
                "Anyone reachable on this network can use the chat, sessions, "
                "and config surfaces with your provider credentials.[/yellow]"
            )
        console.print(
            "[yellow]  Bypass / elevated mode remains owner-only and "
            "is unreachable from non-loopback peers; the chat UI will "
            "self-disable that pill.[/yellow]"
        )

    watchdog: _GatewayShutdownWatchdog | None = None
    stall_watchdog = None
    stall_heartbeat_task: asyncio.Task[None] | None = None

    async def _run_inner() -> bool:
        nonlocal watchdog, stall_watchdog, stall_heartbeat_task
        from opensquilla.gateway.stall_watchdog import GatewayStallWatchdog

        # This is deliberately opt-in.  The diagnostic thread is the only
        # component that can sample the Gateway while its event loop is
        # synchronously blocked; normal clients pay no thread or file cost.
        stall_watchdog = GatewayStallWatchdog.from_environment()
        active_watchdog = stall_watchdog
        if active_watchdog is not None and active_watchdog.start():

            async def _stall_heartbeat() -> None:
                loop = asyncio.get_running_loop()
                interval_s = 0.1
                expected_wake = loop.time() + interval_s
                while True:
                    # Set the deadline before sleeping.  If the event loop is
                    # blocked, the wake callback runs late and this delta is
                    # the actual scheduling delay; resetting the deadline
                    # before measuring would erase the very stall we need to
                    # observe.
                    await asyncio.sleep(interval_s)
                    now = loop.time()
                    active_watchdog.record_loop_lag(
                        max(0.0, now - expected_wake) * 1000.0,
                        expected_wake_s=expected_wake,
                        wake_s=now,
                        wake_perf_ns=time.perf_counter_ns(),
                        wake_ts=time.time(),
                    )
                    active_watchdog.beat()
                    expected_wake = now + interval_s

            stall_heartbeat_task = asyncio.create_task(
                _stall_heartbeat(), name="gateway-stall-heartbeat"
            )

            def _stall_heartbeat_done(task: asyncio.Task[None]) -> None:
                if task.cancelled():
                    return
                try:
                    error = task.exception()
                except asyncio.CancelledError:
                    return
                if error is not None:
                    active_watchdog.heartbeat_failed(error)
                    log.error(
                        "gateway.stall_heartbeat_failed",
                        error_type=type(error).__name__,
                    )

            stall_heartbeat_task.add_done_callback(_stall_heartbeat_done)

        # Subscription manager is gateway-specific (WS event routing)
        from opensquilla.gateway.websocket import SubscriptionManager

        subscription_mgr = SubscriptionManager()

        # build_services() inside start_gateway_server handles:
        # session_manager, provider_selector, tool_registry, usage_tracker,
        # memory, skills, scheduler, search, MCP discovery.
        try:
            server = await start_gateway_server(
                config=config,
                subscription_manager=subscription_mgr,
                run=True,
                _startup_started_at=gateway_startup_started_at,
            )
        except (Exception, asyncio.CancelledError) as exc:
            await _record_gateway_start_failure(
                config,
                started_at=gateway_startup_started_at,
                failure=exc,
            )
            raise
        assert server._task is not None

        app = getattr(server, "app", None)
        app_state = getattr(app, "state", None)
        startup_ready_event = getattr(app_state, "gateway_start_ready_event", None)

        from opensquilla.telemetry.contracts.common import (
            ClientEntrypoint,
            ClientSurface,
            ExecutionMode,
        )

        growth_sink = getattr(getattr(server, "_services", None), "growth_event_sink", None)
        record_launch = getattr(growth_sink, "record_client_launch", None)
        record_launch_task: asyncio.Task[object] | None = None
        if callable(record_launch):
            async def _record_client_launch_after_ready() -> None:
                if isinstance(startup_ready_event, asyncio.Event):
                    await startup_ready_event.wait()
                await record_launch(
                    surface=(
                        ClientSurface.DESKTOP
                        if desktop_profile_lifecycle_active()
                        else ClientSurface.CLI
                    ),
                    entrypoint=ClientEntrypoint.GATEWAY_RUN,
                    execution_mode=ExecutionMode.GATEWAY,
                )

            if isinstance(startup_ready_event, asyncio.Event):
                # Identity and marker writes include synchronous locking and
                # fsync. Keep them out of the listener-startup critical path.
                record_launch_task = asyncio.create_task(
                    _record_client_launch_after_ready(),
                    name="opensquilla-gateway-client-launch",
                )
            else:
                # Embedded/fake servers from older integrations have no
                # readiness event; preserve their existing behavior.
                await _record_client_launch_after_ready()

        # Trigger OpenSquilla's graceful drain on SIGINT/SIGTERM. uvicorn's own
        # handlers are suppressed in start_gateway_server, so server.close() —
        # the only path that drains in-flight agent turns and background
        # completions — runs whether shutdown comes from a signal (POSIX) or the
        # server task ending on its own.
        loop = asyncio.get_running_loop()
        shutdown = asyncio.Event()
        shutdown_reason = "shutdown"

        def _request_shutdown(reason: str) -> None:
            nonlocal shutdown_reason
            request = getattr(getattr(getattr(server, "app", None), "state", None),
                              "shutdown_request", None)
            if isinstance(request, ShutdownRequest) and watchdog is not None:
                watchdog.tighten(request.termination_deadline)
            if reason == "desktop_quit":
                shutdown_reason = reason
            if not shutdown.is_set():
                log.info("gateway.shutdown_requested", reason=reason)
                shutdown_reason = reason
                shutdown.set()

        installed_signals = _install_shutdown_handlers(loop, _request_shutdown)
        # Expose the same trigger to the owner-only HTTP shutdown endpoint so a
        # graceful stop also works where POSIX signals can't drain — notably
        # Windows, where SIGTERM maps to an immediate TerminateProcess.
        if app is not None and hasattr(app, "state"):
            install_shutdown_handler = getattr(app.state, "install_shutdown_handler", None)
            if callable(install_shutdown_handler):
                install_shutdown_handler(_request_shutdown)
            else:
                app.state.request_shutdown = _request_shutdown
        server_task = server._task
        waiter = asyncio.ensure_future(shutdown.wait())
        explicit_shutdown = False
        try:
            await asyncio.wait({server_task, waiter}, return_when=asyncio.FIRST_COMPLETED)
            close_reason = shutdown_reason
            explicit_shutdown = shutdown.is_set()
        except (KeyboardInterrupt, asyncio.CancelledError):
            # Fallback for platforms where add_signal_handler is unavailable
            # (Windows / non-main-thread): SIGINT arrives as KeyboardInterrupt.
            shutdown.set()
            close_reason = "keyboard_interrupt"
            explicit_shutdown = True
        finally:
            waiter.cancel()
            _remove_shutdown_handlers(loop, installed_signals)
            if record_launch_task is not None:
                record_launch_task.cancel()
                try:
                    await record_launch_task
                except asyncio.CancelledError:
                    pass

        # The serve task binds the listener after start_gateway_server returns.
        # Startup can still fail here (including uvicorn's SystemExit on a bind
        # race), before the combined listener/runtime readiness checkpoint.
        if (
            getattr(getattr(app, "state", None), "gateway_start_ready", None) is False
            and server_task.done()
            and not server_task.cancelled()
        ):
            startup_failure = server_task.exception()
            if startup_failure is not None or not explicit_shutdown:
                await _record_gateway_start_failure(
                    config,
                    started_at=gateway_startup_started_at,
                    failure=startup_failure or RuntimeError(),
                    existing_sink=getattr(
                        getattr(server, "_services", None), "reliability_event_sink", None
                    ),
                )
                explicit_shutdown = False

        exit_code = 0 if explicit_shutdown else 1
        request = getattr(getattr(getattr(server, "app", None), "state", None),
                          "shutdown_request", None)
        watchdog = _GatewayShutdownWatchdog(
            timeout=(max(0.0, request.termination_deadline - time.monotonic())
                     if isinstance(request, ShutdownRequest) else gateway_shutdown_deadline()),
            exit_code=exit_code,
        )
        watchdog.start()
        close_result = await server.close(close_reason)
        clean = close_result is None or bool(getattr(close_result, "clean", False))
        if not clean:
            log.error(
                "gateway.shutdown_incomplete_force_exit",
                reason=close_reason,
                exit_code=exit_code,
                remaining_drivers=getattr(
                    close_result,
                    "remaining_driver_count",
                    None,
                ),
                remaining_reservations=getattr(
                    close_result,
                    "remaining_reservation_count",
                    None,
                ),
                remaining_auxiliary=getattr(
                    close_result,
                    "remaining_auxiliary_count",
                    None,
                ),
            )
            # ``_force_process_exit`` uses an immediate process exit and does
            # not unwind the outer ``finally`` below.  Flush opt-in stall
            # diagnostics before taking that path so a forced shutdown keeps
            # its loop-lag evidence instead of silently truncating the JSONL.
            if stall_watchdog is not None:
                stall_watchdog.stop()
                stall_watchdog = None
            request = getattr(getattr(getattr(server, "app", None), "state", None),
                              "shutdown_request", None)
            if isinstance(request, ShutdownRequest) and request.mode == "quit":
                # Keep the owned root alive while Desktop terminates its tree.
                # Its force-stop window is the five seconds after our cleanup
                # deadline; the watchdog remains the fallback if Desktop died.
                await asyncio.Event().wait()
            watchdog.disarm()
            _flush_shutdown_streams()
            _force_process_exit(exit_code)
            return explicit_shutdown
        if explicit_shutdown:
            console.print("\n[yellow]Gateway stopped.[/yellow]")
        return explicit_shutdown

    async def _run() -> bool:
        """Run the Gateway and always retire the diagnostic heartbeat task."""

        nonlocal stall_heartbeat_task
        process_instance_id = _gateway_process_diagnostic_id()
        diagnostic_started_at = time.monotonic()
        diagnostic = {
            "process_instance_id": process_instance_id,
            "pid": os.getpid(),
            "parent_pid": os.getppid(),
            "platform": sys.platform,
        }

        def record_run_boundary(event: str, **fields: object) -> None:
            try:
                log.info(event, **diagnostic, **fields)
            except Exception:
                # Diagnostic sinks must not prevent startup or mask its failure.
                pass

        outcome = "exception"
        error_type: str | None = None
        record_run_boundary("gateway.run_started")
        try:
            explicit_shutdown = await _run_inner()
            outcome = "shutdown_requested" if explicit_shutdown else "server_task_finished"
            return explicit_shutdown
        except BaseException as exc:
            # Exception messages and tracebacks can contain user-controlled data.
            error_type = type(exc).__name__
            if isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt)):
                outcome = "interrupted"
            raise
        finally:
            try:
                task = stall_heartbeat_task
                stall_heartbeat_task = None
                if task is not None:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task
            except BaseException as exc:
                error_type = type(exc).__name__
                outcome = (
                    "interrupted"
                    if isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt)) else "exception"
                )
                raise
            finally:
                # This is a runtime boundary, not proof that the OS process has
                # exited. Its parent observes exit separately, including hard kills.
                record_run_boundary(
                    "gateway.run_finished",
                    outcome=outcome,
                    error_type=error_type,
                    duration_ms=round((time.monotonic() - diagnostic_started_at) * 1000, 3),
                )

    try:
        try:
            explicit_shutdown = asyncio.run(_run())
        finally:
            if watchdog is not None:
                watchdog.disarm()
        if not explicit_shutdown:
            raise typer.Exit(code=1)
    except ValueError as exc:
        from opensquilla.onboarding.next_steps import env_recovery_commands
        from opensquilla.onboarding.status import get_onboarding_status

        console.print(f"[red]Gateway could not start:[/red] {exc}")
        status = get_onboarding_status(config)
        recovery_entries = env_recovery_commands(status)
        if not recovery_entries:
            embedding = getattr(getattr(config, "memory", None), "embedding", None)
            remote = getattr(embedding, "remote", None)
            env_key = str(getattr(remote, "api_key_env", "") or "").strip()
            if not env_key and config.config_path:
                try:
                    import tomllib

                    with open(config.config_path, "rb") as f:
                        raw_config = tomllib.load(f)
                    env_key = str(
                        raw_config.get("memory", {})
                        .get("embedding", {})
                        .get("remote", {})
                        .get("api_key_env", "")
                        or ""
                    ).strip()
                except (OSError, tomllib.TOMLDecodeError):
                    env_key = ""
            if env_key and not os.environ.get(env_key):
                from opensquilla.onboarding.next_steps import set_env_command

                # ``command`` is the machine-shaped field: keep it the bare
                # command on every platform, matching env_recovery_commands
                # (the primary path feeding this same list).
                recovery_entries.append(
                    {"label": "Set memory key", "command": set_env_command(env_key)}
                )
        for entry in recovery_entries:
            console.print(f"{entry['label']}: {entry['command']}")
        if config.config_path:
            console.print(
                f"Inspect onboarding: opensquilla onboard status --config {config.config_path}"
            )
        raise typer.Exit(code=1) from exc
    except KeyboardInterrupt:
        console.print("\n[yellow]Gateway stopped.[/yellow]")
    finally:
        if stall_watchdog is not None:
            stall_watchdog.stop()


def _resolve_lifecycle_host(*, bind: str, listen: str) -> str:
    explicit_flag: str | None = listen or (bind if bind and bind != "127.0.0.1" else None)
    return resolve_listen_address(explicit_flag)


def _lifecycle_manager(
    *,
    port: int | None,
    bind: str | None,
    listen: str,
    config_path: str | None = None,
    health_timeout: float = 60.0,
    shutdown_timeout: float = 10.0,
    action: str = "start",
    json_output: bool = False,
) -> GatewayLifecycleManager:
    _check_gateway_port(port, action=action, json_output=json_output)
    config = _load_gateway_config(
        config_path or os.environ.get("OPENSQUILLA_GATEWAY_CONFIG_PATH"),
        read_only=desktop_profile_lifecycle_active(),
        action=action,
        json_output=json_output,
    )
    host = _resolve_lifecycle_host(bind=bind or "127.0.0.1", listen=listen)
    if not listen and (bind is None or bind == "127.0.0.1"):
        host = resolve_listen_address(None, default=config.host or "127.0.0.1")
    resolved_port = port if port is not None else config.port
    return GatewayLifecycleManager(
        host=host,
        port=resolved_port,
        config_path=config_path or os.environ.get("OPENSQUILLA_GATEWAY_CONFIG_PATH") or None,
        health_timeout=health_timeout,
        shutdown_timeout=shutdown_timeout,
    )


def _emit_lifecycle_result(result: GatewayLifecycleResult, *, json_output: bool) -> None:
    if json_output:
        typer.echo(json.dumps(result.to_payload(), ensure_ascii=False, default=str))
    elif result.ok:
        typer.echo(f"{result.state}: {result.url}")
    else:
        typer.echo(f"Error: {result.message or result.code or result.state}", err=True)

    if result.exit_code != 0:
        raise typer.Exit(code=result.exit_code)


def start_gateway(
    port: int | None = typer.Option(18791, "--port", "-p", help="Port to bind"),
    bind: str | None = typer.Option("127.0.0.1", "--bind", "-b", help="Host to bind"),
    listen: str = typer.Option("", "--listen", help="Host to bind (wins over --bind)"),
    config_path: str | None = typer.Option(None, "--config", help="Override config path"),
    health_timeout: float = typer.Option(60.0, "--timeout", help="Readiness wait timeout"),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Start the gateway in the background and wait for readiness."""

    manager = _lifecycle_manager(
        port=port,
        bind=bind,
        listen=listen,
        config_path=config_path,
        health_timeout=health_timeout,
        action="start",
        json_output=json_output,
    )
    _emit_lifecycle_result(manager.start(), json_output=json_output)


def status_gateway(
    port: int | None = typer.Option(18791, "--port", "-p", help="Port to inspect"),
    bind: str | None = typer.Option("127.0.0.1", "--bind", "-b", help="Host to inspect"),
    listen: str = typer.Option("", "--listen", help="Host to inspect (wins over --bind)"),
    config_path: str | None = typer.Option(None, "--config", help="Override config path"),
    gateway_url: str | None = typer.Option(None, "--gateway", help="Remote gateway URL"),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Inspect the managed gateway process without mutating state."""

    _check_gateway_port(port, action="status", json_output=json_output)
    if gateway_url:
        _emit_lifecycle_result(remote_gateway_status(gateway_url), json_output=json_output)
        return

    manager = _lifecycle_manager(
        port=port, bind=bind, listen=listen, config_path=config_path,
        action="status", json_output=json_output,
    )
    _emit_lifecycle_result(manager.status(), json_output=json_output)


def stop_gateway(
    port: int | None = typer.Option(18791, "--port", "-p", help="Port to stop"),
    bind: str | None = typer.Option("127.0.0.1", "--bind", "-b", help="Host to stop"),
    listen: str = typer.Option("", "--listen", help="Host to stop (wins over --bind)"),
    config_path: str | None = typer.Option(None, "--config", help="Override config path"),
    shutdown_timeout: float | None = typer.Option(
        None,
        "--timeout",
        help="SIGKILL deadline in seconds (default: exceeds the graceful drain budget)",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Stop the recorded gateway process."""

    manager = _lifecycle_manager(
        port=port,
        bind=bind,
        listen=listen,
        config_path=config_path,
        shutdown_timeout=(
            shutdown_timeout if shutdown_timeout is not None else gateway_shutdown_deadline()
        ),
        action="stop",
        json_output=json_output,
    )
    _emit_lifecycle_result(manager.stop(), json_output=json_output)


def restart_gateway(
    port: int | None = typer.Option(18791, "--port", "-p", help="Port to restart"),
    bind: str | None = typer.Option("127.0.0.1", "--bind", "-b", help="Host to restart"),
    listen: str = typer.Option("", "--listen", help="Host to restart (wins over --bind)"),
    config_path: str | None = typer.Option(None, "--config", help="Override config path"),
    health_timeout: float = typer.Option(60.0, "--timeout", help="Readiness wait timeout"),
    shutdown_timeout: float | None = typer.Option(
        None,
        "--shutdown-timeout",
        help="SIGKILL deadline in seconds (default: exceeds the graceful drain budget)",
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Restart the recorded gateway process."""

    manager = _lifecycle_manager(
        port=port,
        bind=bind,
        listen=listen,
        config_path=config_path,
        health_timeout=health_timeout,
        shutdown_timeout=(
            shutdown_timeout if shutdown_timeout is not None else gateway_shutdown_deadline()
        ),
        action="restart",
        json_output=json_output,
    )
    _emit_lifecycle_result(manager.restart(), json_output=json_output)


def reload_gateway(
    config_path: str | None = typer.Option(None, "--config", help="Override config path"),
    gateway_url: str | None = typer.Option(None, "--gateway", help="Gateway WebSocket URL to call"),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Re-read the on-disk config into the running gateway (hot-apply).

    Calls the admin ``config.reload`` RPC. Hand-edited TOML is otherwise
    only read at boot; RPC/Web-UI edits already hot-apply. Channel, memory
    embedding, and sandbox posture changes still need a full
    ``opensquilla gateway restart`` — the summary printed here says so.
    """
    from opensquilla.cli.gateway_rpc import run_gateway_sync
    from opensquilla.cli.output import print_json

    async def _run(client):
        return await client.call("config.reload", {})

    payload = run_gateway_sync(
        _run,
        gateway_url=gateway_url,
        config_path=config_path,
        json_output=json_output,
    )
    if not isinstance(payload, dict):
        payload = {}

    if json_output:
        print_json(payload)
        if payload.get("ok") is not True:
            raise typer.Exit(code=1)
        return

    if payload.get("ok") is not True:
        typer.echo(f"Reload failed: {payload.get('error', 'unknown error')}", err=True)
        if payload.get("path"):
            typer.echo(f"Config file: {payload['path']}", err=True)
        typer.echo("The running config was left unchanged.", err=True)
        raise typer.Exit(code=1)

    if payload.get("path"):
        typer.echo(f"Reloaded config from {payload['path']}")
    live_applied = payload.get("liveApplied") or []
    typer.echo("Applied live: " + (", ".join(live_applied) if live_applied else "(no changes)"))
    if payload.get("restartRequired"):
        sections = payload.get("restartSections") or []
        suffix = f" ({', '.join(sections)})" if sections else ""
        typer.echo(
            f"Restart required{suffix}: run `opensquilla gateway restart` "
            "to finish applying these sections."
        )
