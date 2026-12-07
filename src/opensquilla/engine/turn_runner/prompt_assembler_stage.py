"""Stage object for prompt assembly + pre-turn pipeline execution.

Owns the source slice that previously lived inline at the top of
``TurnRunner._run_turn`` between the provider/tools stage boundary and the
runtime-budget resolve. The harness invokes ``PromptAssemblerStage.run``
once per turn, AFTER ProviderAndToolsStage and BEFORE AgentBootstrapStage.
Side-effect contract: re-raises any exception from the prompt-assembly
helpers, the pre-turn pipeline, or the prompt-finalization helper exactly
as the inline body did. The harness catches it through the existing
CancelledError / Exception terminal handlers in ``_run_turn``.
``PromptAssemblerStage`` does NOT call any ``TurnHook`` directly —
observability emit (``turn_call_logger.write("prompt_report", ...)`` and
``turn_call_logger.write("turn_start", ...)``) is performed by THE HARNESS
upon receiving the ``StageOutcome``. The stage returns the prompt-report
dict and the model-resolve fields as part of its output; the harness
writes them.

NEVER terminates. Always returns ``StageOutcome.success(...)``. The
``StageOutcome`` shape is preserved for forward-compatibility with a
future prompt-failure early-yield branch.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

import structlog

from opensquilla.provider.protocol import configured_provider_id
from opensquilla.tools.types import CallerKind, is_goal_owned_main_default_turn

if TYPE_CHECKING:
    from opensquilla.engine.turn_runner.attachment_stage import (
        AttachmentMaterializationStats,
    )
    from opensquilla.engine.turn_runner.outcome import StageOutcome
    from opensquilla.engine.turn_runner.transcript_snapshot import (
        TurnTranscriptSnapshot,
    )
    from opensquilla.identity.project_instructions import ProjectRulesSnapshot
    from opensquilla.observability.decision_log import PipelineStepRecord
    from opensquilla.observability.prompt_report import PromptReport
    from opensquilla.provider.selector import ProviderConfig
    from opensquilla.provider.types import ProviderRequestCorrelation
    from opensquilla.tools.types import ToolContext

# ---------------------------------------------------------------------------
# RunPipelineRequest — typed dataclass that folds the 6 inline
# ``_accepts_keyword_arg(self._run_pipeline, ...)`` introspection calls.
#
# All fields are optional because the pre-turn pipeline accepts every one of
# them as a keyword today; the stage consistently passes the value or
# ``None`` and the pipeline branches on truthiness internally.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RouterHistoryReplayRequest:
    """Turn-local replay inputs consumed only after routing has completed.

    This object must never enter ``TurnContext.metadata``: it can retain a
    transcript snapshot whose rows include user content and inline media.
    Every field is hidden from ``repr`` so recording test doubles and error
    reports cannot accidentally render those rows.
    """

    exclude_last_user: bool = field(repr=False)
    bound_user_message_id: str | None = field(default=None, repr=False)
    transcript_snapshot: TurnTranscriptSnapshot[Any] | None = field(
        default=None,
        repr=False,
    )
    expected_session_id: str | None = field(default=None, repr=False)
    expected_session_epoch: int | None = field(default=None, repr=False)


@dataclass(frozen=True)
class RunPipelineRequest:
    """Typed input for ``PipelineExecutionPort.run_pipeline``.

    Folds the 6 inline ``_accepts_keyword_arg(self._run_pipeline, name)``
    introspection branches into a single typed payload. The stage builds
    this once, the port consumes it once. The introspection cleanup is
    bounded to the prompt-assembler slice — ``_accepts_keyword_arg`` stays
    in ``runtime.py`` because two other call sites (``agent.run_turn`` and
    ``session_manager.append_message``) still rely on it.
    """

    runtime_message: str
    session_key: str
    provider: Any
    cloned_selector: Any
    tool_defs: list[Any]
    base_prompt: str | tuple[str, str]
    attachments: list[dict[str, Any]]
    model: str | None = None
    attachment_materialization: AttachmentMaterializationStats | None = None
    semantic_message: str | None = None
    # Process-local semantic hint used only by routing and skill retrieval.
    # It must never enter prompt text, metadata, transcripts, or wire payloads.
    routing_hint: str | None = field(default=None, repr=False)
    ingress_pipeline_steps: list[PipelineStepRecord] | None = None
    prev_assistant_text: str | None = None
    prev_assistant_usage: dict[str, Any] | None = None
    history_user_texts: list[str] | None = None
    model_router_context: dict[str, Any] | None = field(default=None, repr=False)
    history_capacity_estimated_tokens: int = 0
    history_capacity_message_count: int = 0
    history_capacity_estimate_complete: bool = True
    history_has_recent_image: bool = False
    history_image_turn_count: int = 0
    vision_sticky_remaining: int = 0
    turns_since_last_image: int | None = None
    last_image_turn_text: str | None = None
    vision_candidate_turns: int = 0
    flags_text_override: str | None = None
    tool_context: ToolContext | None = None
    normalization_metadata: dict[str, Any] | None = None
    input_provenance: dict[str, Any] | str | None = None
    skill_catalog: Any | None = None
    usage_execution_context: Any | None = None
    provider_request_correlation: ProviderRequestCorrelation | None = field(
        default=None,
        repr=False,
    )
    router_history_replay_request: RouterHistoryReplayRequest | None = field(
        default=None,
        repr=False,
    )
    bound_user_message_id: str | None = field(default=None, repr=False)
    expected_session_id: str | None = field(default=None, repr=False)
    expected_session_epoch: int | None = field(default=None, repr=False)
    transcript_snapshot: TurnTranscriptSnapshot[Any] | None = field(
        default=None,
        repr=False,
    )
    # Reference data appended after routing, excluding the base prompt's dynamic suffix.
    additional_request_context_tokens: int = 0

# ---------------------------------------------------------------------------
# Ports — narrow Protocols so the stage is unit-testable without the full
# TurnRunner. The runtime adapters in ``harness.py`` bind these to the
# concrete TurnRunner methods (or to the module-level helper for prompt
# report).
# ---------------------------------------------------------------------------

@runtime_checkable
class PromptAssemblerPort(Protocol):
    """Wraps ``TurnRunner._assemble_prompt``.

    Returns ``str`` for the prompt-cache-stable case; returns
    ``(base, dynamic_context)`` only when daily notes, workspace files, or
    tool-context blocks need to stay outside the cacheable prefix.
    """

    def assemble_prompt(
        self,
        agent_id: str,
        tool_defs: list[Any],
        *,
        session_key: str | None,
        semantic_message: str | None,
        extra_context: dict[str, str] | None,
        prompt_metadata: dict[str, Any],
        bootstrap_context_mode: str | None,
        fresh_user_session: bool = False,
        workspace_dir: str | None = None,
        webui_rendering: bool = False,
        project_rules_snapshot: ProjectRulesSnapshot | None = None,
        persistence_tools: frozenset[str] | None = None,
    ) -> str | tuple[str, str]: ...

@runtime_checkable
class PipelineExecutionPort(Protocol):
    """Wraps ``TurnRunner._run_pipeline``.

    The port forwards a typed ``RunPipelineRequest`` to the underlying
    helper. The adapter at the harness side unpacks the request into the
    helper's keyword arguments. The 6 inline ``_accepts_keyword_arg``
    introspection branches are eliminated in favor of always passing every
    kwarg — the helper accepts all 6 today; the introspection is dead code.
    """

    async def run_pipeline(
        self,
        request: RunPipelineRequest,
    ) -> tuple[Any, Any]: ...

@runtime_checkable
class RouterContextPort(Protocol):
    """Wraps ``TurnRunner._router_previous_assistant_context``.

    Async because the underlying helper awaits ``get_transcript`` if it is
    awaitable. Returns the pipeline-router context dict
    (``prev_assistant_text``, ``prev_assistant_usage``,
    ``history_user_texts``) or empty dict when no SessionManager is
    configured.
    """

    async def fetch_router_context(
        self,
        session_key: str,
        *,
        exclude_last_user: bool,
        bound_user_message_id: str | None = None,
        include_capacity: bool = False,
        transcript_snapshot: TurnTranscriptSnapshot[Any] | None = None,
        expected_session_id: str | None = None,
        expected_session_epoch: int | None = None,
    ) -> dict[str, Any]: ...

@runtime_checkable
class PromptConfigResolverPort(Protocol):
    """Wraps ``TurnRunner._resolve_prompt_config``.

    Returns the ``(final_prompt, cache_breakpoints, request_context_prompt)``
    triple from the post-pipeline TurnContext.
    """

    def resolve_prompt_config(
        self,
        turn: Any,
    ) -> tuple[str, list[Any] | None, str | None]: ...

@runtime_checkable
class PromptReportBuilderPort(Protocol):
    """Wraps ``opensquilla.observability.prompt_report.build_prompt_report``.

    Pure function port — no instance state. Bound at the harness side as a
    thin shim around the module-level helper. Stage uses it to build the
    ``PromptReport`` carried in the output (the harness later writes it
    through ``turn_call_logger``).
    """

    def build_prompt_report(
        self,
        *,
        turn_id: str,
        session_key: str,
        session_id: str | None,
        agent_id: str,
        system_prompt: str,
        tool_defs: list[Any],
        metadata: dict[str, Any],
        tool_profile: str | None,
    ) -> PromptReport: ...

@runtime_checkable
class SessionIdResolverPort(Protocol):
    """Wraps ``TurnRunner._resolve_session_id_for_log``.

    Async because the underlying helper awaits SessionManager
    asynchronously. Returns the durable session_id string or ``None`` when
    not yet persisted.
    """

    async def resolve_session_id_for_log(
        self,
        session_key: str,
    ) -> str | None: ...

@runtime_checkable
class MemoryFingerprintPort(Protocol):
    """Wraps ``TurnRunner._config.memory_mode_fingerprint`` if present.

    Optional — the inline body swallows exceptions and skips the merge if
    the config does not expose the method. The port mirrors that defensive
    behavior. Returning ``None`` means "skip the merge".
    """

    def memory_mode_fingerprint(self) -> dict[str, str] | None: ...

# ---------------------------------------------------------------------------
# Stage I/O dataclasses (frozen)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PromptAssemblerStageInput:
    """Inputs the ``PromptAssemblerStage`` needs at the boundary it owns.

    Mirrors the locals visible to the original inline slice at the point
    ``ProviderAndToolsStage`` has finished. The 6 fields below
    (``provider``, ``cloned_selector``, ``tool_defs``,
    ``effective_tool_context``, ``tool_metadata``, ``runtime_message``) come
    from the prior two stages. Everything else is per-turn input visible at
    the call site of ``_run_turn``.
    """

    # From ProviderAndToolsStage / InputStage
    runtime_message: str
    semantic_input: str
    extra_prompt_context: dict[str, str] | None
    provider: Any
    cloned_selector: Any
    tool_defs: list[Any]
    effective_tool_context: ToolContext | None
    tool_metadata: dict[str, Any]

    # Per-turn inputs from _run_turn locals
    session_key: str
    agent_id: str
    turn_id: str
    attachments: list[dict[str, Any]]
    bootstrap_context_mode: str | None
    model: str | None
    history_has_persisted_user: bool
    persist_input: bool
    attachment_materialization: AttachmentMaterializationStats | None = None
    fresh_user_session: bool = False
    bound_user_message_id: str | None = None
    ingress_pipeline_steps: list[PipelineStepRecord] | None = None
    normalization_metadata: dict[str, Any] | None = None
    input_provenance: dict[str, Any] | str | None = None
    skill_catalog: Any | None = None
    usage_execution_context: Any | None = None
    provider_request_correlation: ProviderRequestCorrelation | None = field(
        default=None,
        repr=False,
    )
    transcript_snapshot: TurnTranscriptSnapshot[Any] | None = field(
        default=None,
        repr=False,
    )
    expected_session_id: str | None = field(default=None, repr=False)
    expected_session_epoch: int | None = field(default=None, repr=False)
    provider_metadata: dict[str, Any] = field(default_factory=dict)
    project_rules_snapshot: ProjectRulesSnapshot | None = field(default=None, repr=False)
    on_initial_provider_ready: Callable[[ProviderConfig], None] | None = field(
        default=None,
        repr=False,
    )

@dataclass(frozen=True)
class PromptAssemblerStageOutput:
    """The pieces of state ``AgentBootstrapStage`` and downstream consume.

    - ``provider``: provider AFTER possible model override + selector
      fallback wrapping (NOT the input provider — the stage may re-resolve
      via ``cloned_selector.override_model(model)`` and wrap with
      ``_SelectorFallbackProvider``).
    - ``turn``: the post-pipeline pipeline ``TurnContext`` (its ``metadata``
      carries ``memory_mode_fingerprint``, ``tool_profile``, cache info,
      etc.). Downstream stages read ``turn.metadata`` and ``turn.tool_defs``.
    - ``effective_runtime_message``: the message string the agent loop
      should pass to the provider — may be the post-pipeline-rewritten
      ``turn.message`` (e.g. squilla router rewrites).
    - ``final_prompt``: the resolved system prompt string.
    - ``cache_breakpoints``: the cache-break list for the provider call,
      or ``None``.
    - ``request_context_prompt``: the dynamic context for non-cached
      prefix, or ``None``.
    - ``resolved_model``: the final selector deployment's model id, falling
      back to the explicit or pipeline model when no selector is available.
    - ``provider_name``: the provider's name attribute or class name.
    - ``session_id_for_log``: the durable session_id for trace_context.
    - ``trace_context_session_id``: the same value, surfaced explicitly so
      the harness can ``replace(trace_context, session_id=...)``.
    - ``prompt_report``: the freshly-built ``PromptReport`` instance. The
      harness writes this through ``turn_call_logger`` if logging is
      enabled.
    - ``selector_model``: the selector's ``current_config.model`` or empty
      string (for the ``log.debug("turn_runner.model_resolved", ...)``
      payload the harness emits).
    - ``squilla_router_tier``: the value of
      ``turn.metadata.get("routed_tier")`` (same purpose).
    """

    provider: Any
    turn: Any
    effective_runtime_message: str
    final_prompt: str
    cache_breakpoints: list[Any] | None
    request_context_prompt: str | None
    resolved_model: str
    provider_name: str
    session_id_for_log: str | None
    trace_context_session_id: str | None
    prompt_report: PromptReport
    selector_model: str
    squilla_router_tier: Any = None

# ---------------------------------------------------------------------------
# Stage
# ---------------------------------------------------------------------------

class PromptAssemblerStage:
    """Assemble identity prompt + run pre-turn pipeline + finalize prompt.

    Stable boundary: runs ONCE per turn, after ``ProviderAndToolsStage`` and
    before ``AgentBootstrapStage``. Pure with respect to its inputs except
    for:

    - ``prompt_assembler.assemble_prompt`` — synchronous filesystem read for
      workspace files via the bootstrap snapshot cache; idempotent.
    - ``router_context.fetch_router_context`` — async SessionManager
      transcript read; idempotent.
    - ``pipeline_executor.run_pipeline`` — runs the pre-turn pipeline.
      Mutates the cloned selector via ``override_model`` if the squilla
      router routes a different model.
    - ``session_id_resolver.resolve_session_id_for_log`` — async
      SessionManager read.
    - ``memory_fingerprint.memory_mode_fingerprint`` — config method call,
      defensive (port returns ``None`` to mean "skip").
    - ``on_initial_provider_ready`` — optional synchronous observer of the
      already-selected physical deployment; observer failures are logged only.

    Exception model: re-raises any exception from the ports. The harness
    catches it through the existing CancelledError / Exception terminal
    handlers in ``_run_turn``.

    Tool-context observability: the stage does NOT emit any ``TurnHook``
    today. The two ``turn_call_logger.write`` calls and the
    ``log.debug("turn_runner.model_resolved", ...)`` happen at the harness
    side after the stage returns — the harness has the ``trace_context``
    and the ``turn_call_logger`` instance and is the natural caller.
    """

    name = "prompt_assembler_stage"

    def __init__(
        self,
        *,
        prompt_assembler: PromptAssemblerPort,
        pipeline_executor: PipelineExecutionPort,
        router_context: RouterContextPort,
        prompt_config_resolver: PromptConfigResolverPort,
        prompt_report_builder: PromptReportBuilderPort,
        session_id_resolver: SessionIdResolverPort,
        memory_fingerprint: MemoryFingerprintPort,
    ) -> None:
        self._prompt_assembler = prompt_assembler
        self._pipeline_executor = pipeline_executor
        self._router_context = router_context
        self._prompt_config_resolver = prompt_config_resolver
        self._prompt_report_builder = prompt_report_builder
        self._session_id_resolver = session_id_resolver
        self._memory_fingerprint = memory_fingerprint

    async def run(
        self,
        inp: PromptAssemblerStageInput,
    ) -> StageOutcome[PromptAssemblerStageOutput]:
        # Local imports keep the module import-cycle-free.
        from opensquilla.engine.turn_runner.outcome import StageOutcome

        extra_context = inp.extra_prompt_context
        plan_reference_parts: list[str] = []
        reference_keys = {
            "Current Plan Revision", "Approved Plan Proposal", "Previous Plan Progress",
        }
        if extra_context and reference_keys.intersection(extra_context):
            extra_context = dict(extra_context)
            for key in tuple(extra_context):
                if key in reference_keys:
                    plan_reference_parts.append(f"## {key}\n\n{extra_context.pop(key)}")
        prompt_metadata: dict[str, Any] = {}
        authorized_tools = getattr(inp.effective_tool_context, "authorized_tool_names", None)
        persistence_tools = (
            frozenset(authorized_tools) & {"memory_save", "memory_get"}
            if authorized_tools is not None else None
        )
        prompt_options: dict[str, Any] = {}
        if inp.project_rules_snapshot is not None:
            prompt_options["project_rules_snapshot"] = inp.project_rules_snapshot
        if persistence_tools is not None:
            prompt_options["persistence_tools"] = persistence_tools
        base_prompt = self._prompt_assembler.assemble_prompt(
            inp.agent_id,
            inp.tool_defs,
            session_key=inp.session_key,
            semantic_message=inp.semantic_input,
            extra_context=extra_context,
            prompt_metadata=prompt_metadata,
            bootstrap_context_mode=(inp.bootstrap_context_mode),
            fresh_user_session=inp.fresh_user_session,
            workspace_dir=(getattr(inp.effective_tool_context, "workspace_dir", None)),
            webui_rendering=(
                getattr(inp.effective_tool_context, "caller_kind", None) is CallerKind.WEB
            ),
            **prompt_options,
        )
        from opensquilla.engine.collaboration_prompt import with_collaboration_instructions
        from opensquilla.token_estimation import estimate_tokens

        base_prompt = with_collaboration_instructions(base_prompt, inp.effective_tool_context)
        additional_request_context_tokens = (
            estimate_tokens("\n\n".join(plan_reference_parts)) if plan_reference_parts else 0
        )

        # 2. Fetch router context (transcript-driven)
        router_context_kwargs: dict[str, Any] = {
            "exclude_last_user": (
                inp.history_has_persisted_user or inp.persist_input
            ),
            "bound_user_message_id": inp.bound_user_message_id,
            # Capacity is route-dependent (notably max_history_turns for image
            # routes), so only semantic/sticky context is fetched here.  The
            # opaque request below lets _run_pipeline project capacity after
            # routing without putting transcript rows in metadata.
            "include_capacity": False,
        }
        if inp.transcript_snapshot is not None:
            router_context_kwargs["transcript_snapshot"] = inp.transcript_snapshot
        if (
            inp.expected_session_id is not None
            or inp.expected_session_epoch is not None
        ):
            router_context_kwargs["expected_session_id"] = inp.expected_session_id
            router_context_kwargs["expected_session_epoch"] = (
                inp.expected_session_epoch
            )
        router_context = await self._router_context.fetch_router_context(
            inp.session_key,
            **router_context_kwargs,
        )

        raw_history_image_turn_count = router_context.get("history_image_turn_count")
        history_image_turn_count = (
            raw_history_image_turn_count
            if isinstance(raw_history_image_turn_count, int)
            else 0
        )
        raw_vision_sticky_remaining = router_context.get("vision_sticky_remaining")
        vision_sticky_remaining = (
            raw_vision_sticky_remaining
            if isinstance(raw_vision_sticky_remaining, int)
            and not isinstance(raw_vision_sticky_remaining, bool)
            else 0
        )
        raw_turns_since_last_image = router_context.get("turns_since_last_image")
        turns_since_last_image = (
            raw_turns_since_last_image
            if isinstance(raw_turns_since_last_image, int)
            and not isinstance(raw_turns_since_last_image, bool)
            else None
        )
        raw_vision_candidate_turns = router_context.get("vision_candidate_turns")
        vision_candidate_turns = (
            raw_vision_candidate_turns
            if isinstance(raw_vision_candidate_turns, int)
            and not isinstance(raw_vision_candidate_turns, bool)
            else 0
        )
        raw_last_image_turn_text = router_context.get("last_image_turn_text")
        last_image_turn_text = (
            raw_last_image_turn_text
            if isinstance(raw_last_image_turn_text, str)
            else None
        )

        # 3. Run pre-turn pipeline (model routing, skills, prompt cache, etc.)
        routing_hint: str | None = None
        goal_context_value = getattr(
            inp.effective_tool_context,
            "goal_context",
            None,
        )
        if is_goal_owned_main_default_turn(inp.effective_tool_context):
            from opensquilla.session.goals import GoalTurnContext

            goal_context = GoalTurnContext.from_task_detail(goal_context_value)
            if goal_context is not None and goal_context.automatic:
                routing_hint = goal_context.objective_snapshot
        request = RunPipelineRequest(
            runtime_message=inp.runtime_message,
            session_key=inp.session_key,
            provider=inp.provider,
            cloned_selector=inp.cloned_selector,
            tool_defs=inp.tool_defs,
            base_prompt=base_prompt,
            additional_request_context_tokens=additional_request_context_tokens,
            attachments=inp.attachments,
            model=inp.model,
            attachment_materialization=inp.attachment_materialization,
            semantic_message=inp.semantic_input,
            routing_hint=routing_hint,
            ingress_pipeline_steps=inp.ingress_pipeline_steps,
            prev_assistant_text=router_context.get("prev_assistant_text"),
            prev_assistant_usage=router_context.get("prev_assistant_usage"),
            history_user_texts=router_context.get("history_user_texts"),
            model_router_context=router_context,
            history_capacity_estimated_tokens=max(
                0,
                int(router_context.get("history_capacity_estimated_tokens") or 0),
            ),
            history_capacity_message_count=max(
                0,
                int(router_context.get("history_capacity_message_count") or 0),
            ),
            history_capacity_estimate_complete=(
                not inp.attachments
                or router_context.get("history_capacity_estimate_complete") is True
            ),
            history_has_recent_image=bool(router_context.get("history_has_recent_image")),
            history_image_turn_count=history_image_turn_count,
            vision_sticky_remaining=vision_sticky_remaining,
            turns_since_last_image=turns_since_last_image,
            last_image_turn_text=last_image_turn_text,
            vision_candidate_turns=vision_candidate_turns,
            flags_text_override=inp.semantic_input,
            tool_context=inp.effective_tool_context,
            normalization_metadata=inp.normalization_metadata,
            input_provenance=inp.input_provenance,
            skill_catalog=(inp.skill_catalog),
            usage_execution_context=inp.usage_execution_context,
            provider_request_correlation=inp.provider_request_correlation,
            router_history_replay_request=(
                RouterHistoryReplayRequest(
                    exclude_last_user=(
                        inp.history_has_persisted_user or inp.persist_input
                    ),
                    bound_user_message_id=inp.bound_user_message_id,
                    transcript_snapshot=inp.transcript_snapshot,
                    expected_session_id=inp.expected_session_id,
                    expected_session_epoch=inp.expected_session_epoch,
                )
                if inp.attachments
                else None
            ),
            bound_user_message_id=inp.bound_user_message_id,
            transcript_snapshot=inp.transcript_snapshot,
            expected_session_id=inp.expected_session_id,
            expected_session_epoch=inp.expected_session_epoch,
        )
        turn, provider = await self._pipeline_executor.run_pipeline(request)

        # 4. Merge prompt + tool metadata
        turn.metadata.update(prompt_metadata)
        turn.metadata.update(inp.tool_metadata)
        turn.metadata.update(inp.provider_metadata)

        # 5. Memory fingerprint merge (defensive — port returns None to skip)
        fingerprint = self._memory_fingerprint.memory_mode_fingerprint()
        if fingerprint is not None:
            prompt_fingerprint = turn.metadata.get("memory_mode_fingerprint")
            if isinstance(prompt_fingerprint, dict):
                fingerprint.update(
                    {str(k): str(v) for k, v in prompt_fingerprint.items()}
                )
            turn.metadata["memory_mode_fingerprint"] = fingerprint

        # 6. Effective runtime message + selector override / fallback wrap
        effective_runtime_message = getattr(turn, "message", inp.runtime_message)
        if inp.model and inp.cloned_selector is not None:
            from opensquilla.engine.selector_override import (
                apply_model_override,
                assert_session_execution_boundary,
            )

            # The selector's pre-override config IS the session row: it was
            # resolved for this session, and the override below may only swap
            # the model, never the provider pair. Capture the identity before
            # the override so the boundary can catch a drift introduced by a
            # blocked-route veto, an override seam, or a rewrite stage (#2097).
            pre_override_config = getattr(inp.cloned_selector, "current_config", None)
            session_provider_id = str(getattr(pre_override_config, "provider", "") or "")
            prior_route_model = str(
                turn.metadata.get("routed_model") or getattr(turn, "model", "") or ""
            )
            prior_route_provider = str(turn.metadata.get("routed_provider") or "")
            # An explicit model overrides the routed choice, so the turn
            # actually runs inp.model; realign_routed_model keeps telemetry
            # and billing on the model that ran, not the one routing
            # recommended.
            provider = apply_model_override(
                inp.cloned_selector,
                inp.model,
                turn_metadata=turn.metadata,
                realign_routed_model=True,
                explicit_capacity_override=True,
            )
            # Direct-mode boundary: fail loudly when the resolved execution
            # drifts away from the session row — nothing downstream of the
            # chat HTTP call can catch a same-endpoint mismatch (#2097).
            assert_session_execution_boundary(
                turn.metadata,
                session_model=inp.model,
                session_provider=session_provider_id,
            )
            if prior_route_model != turn.metadata.get("executed_model") or (
                prior_route_provider
                and prior_route_provider != turn.metadata.get("executed_provider")
            ):
                # Projection results belong to the previous deployment. The
                # final model's catalog and provider boundary resolve them again.
                for key in (
                    "routed_model_vision_support",
                    "image_input_projection_required",
                    "image_input_mode",
                    "image_input_reason",
                    "router_image_capability_exhausted",
                ):
                    turn.metadata.pop(key, None)
        # 命名等辅助任务只消费首次已选定的物理部署；不能从展示用 model
        # 重建凭据，也不能把 Ensemble 或后续 fallback 当作新的派发入口。
        if inp.on_initial_provider_ready is not None and provider is not None:
            from opensquilla.provider.selector import ProviderConfig
            from opensquilla.provider.types import ChatConfig

            try:
                response_deployment = getattr(provider, "current_response_deployment", None)
                if callable(response_deployment):
                    _, deployment, _ = response_deployment(ChatConfig())
                else:
                    deployment = getattr(inp.cloned_selector, "current_config", None)
                if isinstance(deployment, ProviderConfig):
                    result = inp.on_initial_provider_ready(deployment)
                    if inspect.isawaitable(result):
                        close = getattr(result, "close", None)
                        if callable(close):
                            close()
                        structlog.get_logger().warning(
                            "turn_runner.initial_provider_ready_must_be_synchronous"
                        )
            except Exception as exc:  # auxiliary observers must not fail the turn
                structlog.get_logger().warning(
                    "turn_runner.initial_provider_ready_failed",
                    error_type=type(exc).__name__,
                )
        if inp.cloned_selector is not None:
            # Local import to avoid pulling _SelectorFallbackProvider name
            # into the stage's module-top namespace.
            from opensquilla.engine.runtime import _SelectorFallbackProvider

            provider = _SelectorFallbackProvider(
                provider,
                inp.cloned_selector,
                turn_metadata=turn.metadata,
                image_routing_config=(getattr(turn, "config", None) if not inp.model else None),
                image_routing_session_key=inp.session_key,
            )

        # 7. Resolve final prompt + cache breakpoints
        (
            final_prompt,
            cache_breakpoints,
            request_context_prompt,
        ) = self._prompt_config_resolver.resolve_prompt_config(turn)
        # Proposal text is reference data even when prompt caching is off.
        # Never combine it into the system block that owns collaboration intent.
        if plan_reference_parts:
            request_context_prompt = "\n\n".join(
                [
                    *([request_context_prompt] if request_context_prompt else []),
                    *plan_reference_parts,
                ]
            )

        # 8. Resolve session_id and build prompt report
        session_id_for_log = await self._session_id_resolver.resolve_session_id_for_log(
            inp.session_key
        )
        prompt_report = self._prompt_report_builder.build_prompt_report(
            turn_id=inp.turn_id,
            session_key=inp.session_key,
            session_id=session_id_for_log,
            agent_id=inp.agent_id,
            system_prompt=final_prompt,
            tool_defs=turn.tool_defs,
            metadata=turn.metadata,
            tool_profile=turn.metadata.get("tool_profile"),
        )

        # 9. Resolve model_id from the physical deployment after all overrides.
        selector_model = ""
        if inp.cloned_selector is not None:
            try:
                selector_model = (
                    getattr(inp.cloned_selector.current_config, "model", "") or ""
                )
            except Exception:  # noqa: BLE001 - defensive
                selector_model = ""
        # ``turn.model`` remains the pipeline recommendation. Explicit model
        # overrides and blocked cross-provider routes may execute another
        # deployment, whose identity must also own capabilities and budgets.
        resolved_model = selector_model or inp.model or getattr(turn, "model", None) or ""
        # Turn-call records describe the configured deployment, not the
        # generic adapter family.  A DashScope/DeepSeek deployment runs through
        # OpenAIProvider and a MiniMax deployment may run through
        # AnthropicProvider; attributing those as ``openai`` / ``anthropic``
        # makes cross-provider execution evidence false even when routing was
        # correct.  The cloned selector is authoritative for the active link;
        # direct provider construction falls back to its additive provider_id.
        selector_provider_id = ""
        if inp.cloned_selector is not None:
            selector_provider_id = str(
                getattr(inp.cloned_selector, "active_provider_id", "") or ""
            ).strip()
            if not selector_provider_id:
                try:
                    selector_provider_id = str(
                        getattr(inp.cloned_selector.current_config, "provider", "")
                        or ""
                    ).strip()
                except Exception:  # noqa: BLE001 - telemetry fallback only
                    selector_provider_id = ""
        provider_name = (
            selector_provider_id
            or configured_provider_id(provider)
            or type(provider).__name__
        )

        return StageOutcome.success(
            PromptAssemblerStageOutput(
                provider=provider,
                turn=turn,
                effective_runtime_message=effective_runtime_message,
                final_prompt=final_prompt,
                cache_breakpoints=cache_breakpoints,
                request_context_prompt=request_context_prompt,
                resolved_model=resolved_model,
                provider_name=provider_name,
                session_id_for_log=session_id_for_log,
                trace_context_session_id=session_id_for_log,
                prompt_report=prompt_report,
                selector_model=selector_model,
                squilla_router_tier=turn.metadata.get("routed_tier"),
            )
        )
