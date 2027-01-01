"""OpenAI Responses API provider path.

This provider intentionally stays separate from the OpenAI-compatible Chat
Completions provider because Responses uses item-shaped input/output and native
state protocols that should evolve independently.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import httpx
import structlog

from opensquilla.env import trust_env as _trust_env
from opensquilla.secrets import clean_header_secret

from .candidate_artifact import (
    CandidateArtifactBuilder,
    CandidateArtifactLimitError,
    strip_candidate_tool_identity,
)
from .error_redaction import (
    redact_upstream_error_code,
    redact_upstream_error_text,
    redacted_httpx_error,
)
from .failures import (
    CONNECTION_FAILED_CODE,
    is_connection_failure,
    retry_after_from_headers,
    safe_http_status,
    structured_provider_error_code,
)
from .openai import _http_error_body_text, _resolve_llm_proxy, _versioned_api_url
from .protocol import (
    ProviderConnectionConfig,
    ProviderMetadata,
    ProviderModelListingResponseError,
)
from .recovery_origin import transport_recovery_origin
from .request_proof import (
    RESPONSES_REQUEST_ENVELOPE,
    ProviderRequestBudgetExceededError,
    project_final_request_payload,
    prove_provider_payload_from_env,
    provider_request_character_budget,
    provider_request_token_budget,
)
from .stream_assembly import ToolStreamAccumulator, ToolStreamProtocolError
from .tool_argument_rejection import rejected_tool_arguments_error
from .trace_recorder import LLMTraceRecorder
from .types import (
    ChatConfig,
    ContentBlockImage,
    ContentBlockText,
    ContentBlockToolResult,
    ContentBlockToolUse,
    DoneEvent,
    ErrorEvent,
    Message,
    ModelInfo,
    ProviderFinalRequestProjection,
    RejectedToolArguments,
    StreamEvent,
    TextDeltaEvent,
    ToolArgumentRejection,
    ToolDefinition,
    ToolUseStartEvent,
)

_OPENAI_RESPONSES_BASE = "https://api.openai.com/v1"

log = structlog.get_logger(__name__)


def _responses_tool(tool: ToolDefinition) -> dict[str, Any]:
    return {
        "type": "function",
        "name": tool.name,
        "description": tool.description,
        "parameters": tool.input_schema.model_dump(exclude_none=True, by_alias=True),
    }


def _responses_tool_output(content: str | list[Any]) -> str:
    if isinstance(content, str):
        return content
    return json.dumps(content, ensure_ascii=False)


def _responses_message_item(role: str, content: list[dict[str, Any]]) -> dict[str, Any]:
    return {"type": "message", "role": role, "content": content}


def _responses_input(
    messages: list[Message],
    *,
    logical_index_map: dict[int, int] | None = None,
    emit_warnings: bool = True,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for message_index, message in enumerate(messages):
        if logical_index_map is not None:
            logical_index_map[message_index] = len(items)
        if isinstance(message.content, str):
            items.append({"role": message.role, "content": message.content})
            continue

        pending_content: list[dict[str, Any]] = []

        def flush_pending_message() -> None:
            if pending_content:
                items.append(_responses_message_item(message.role, list(pending_content)))
                pending_content.clear()

        for block in message.content:
            if isinstance(block, ContentBlockText):
                content_type = "output_text" if message.role == "assistant" else "input_text"
                pending_content.append({"type": content_type, "text": block.text})
            elif isinstance(block, ContentBlockImage):
                # input_image is only valid on user/system input, not assistant
                # output. Drop (with a warning) on assistant turns rather than
                # emit an invalid part.
                if message.role == "assistant":
                    if emit_warnings:
                        log.warning(
                            "openai_responses.dropped_assistant_image",
                            note="input_image is not valid on assistant output",
                        )
                    continue
                if block.source_type == "url":
                    image_url = block.data
                else:
                    image_url = f"data:{block.media_type};base64,{block.data}"
                pending_content.append({"type": "input_image", "image_url": image_url})
            elif isinstance(block, ContentBlockToolUse):
                flush_pending_message()
                items.append(
                    {
                        "type": "function_call",
                        "call_id": block.id,
                        "name": block.name,
                        "arguments": json.dumps(block.input, ensure_ascii=False),
                    }
                )
            elif isinstance(block, ContentBlockToolResult):
                flush_pending_message()
                items.append(
                    {
                        "type": "function_call_output",
                        "call_id": block.tool_use_id,
                        "output": _responses_tool_output(block.content),
                    }
                )
        flush_pending_message()
    return items


def _usage_fields(usage: Any) -> tuple[int, int, int, int]:
    if not isinstance(usage, dict):
        return 0, 0, 0, 0
    input_tokens = int(usage.get("input_tokens") or 0)
    output_tokens = int(usage.get("output_tokens") or 0)
    input_details = usage.get("input_tokens_details")
    cached_tokens = (
        int(input_details.get("cached_tokens") or 0) if isinstance(input_details, dict) else 0
    )
    output_details = usage.get("output_tokens_details")
    reasoning_tokens = (
        int(output_details.get("reasoning_tokens") or 0) if isinstance(output_details, dict) else 0
    )
    return input_tokens, output_tokens, reasoning_tokens, cached_tokens


def _candidate_field_has_content(value: object | None) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, dict | list | tuple):
        return bool(value)
    return True


def _candidate_malformed_function_call(
    item: dict[str, Any],
) -> dict[str, object] | None:
    """Retain malformed function-call data only when non-structural content remains."""

    sanitized = strip_candidate_tool_identity(item)
    if not isinstance(sanitized, dict):
        return None
    residual = dict(sanitized)
    for field in ("type", "status", "name", "arguments"):
        residual.pop(field, None)
    if not residual:
        return None
    return {"malformed_function_call": sanitized}


class OpenAIResponsesProvider:
    """OpenAI native Responses API provider.

    The initial implementation supports text and function-call event mapping
    with stateless requests (`store: false`). Provider-native compaction/item
    replay is added in later continuity work.
    """

    final_request_admission_guaranteed = True
    provider_name = "openai_responses"

    def __init__(
        self,
        api_key: str,
        model: str = "gpt-5.4",
        base_url: str = _OPENAI_RESPONSES_BASE,
        org_id: str | None = None,
        proxy: str | None = None,
        provider_id: str | None = None,
    ) -> None:
        self._api_key = clean_header_secret(api_key, label="LLM API key")
        self._model = model
        self._base_url = base_url.rstrip("/")
        self._org_id = org_id
        self._proxy = _resolve_llm_proxy(proxy)
        self.provider_id = (provider_id or self.provider_name).strip()

    @property
    def model(self) -> str:
        return self._model

    def disable_provider_state_replay(self) -> None:
        """Keep the cross-provider replay contract explicit for this adapter.

        Responses requests are already stateless (``store: false``) and do not
        replay provider-native response ids, so no mutable state is required.
        """

    def provider_metadata(self) -> ProviderMetadata:
        return ProviderMetadata(
            provider_name=self.provider_name,
            provider_kind="openai_responses",
            model=self._model,
            base_url=self._base_url,
            provider_id=self.provider_id,
        )

    def provider_connection_config(self) -> ProviderConnectionConfig:
        return ProviderConnectionConfig(
            provider_kind="openai_responses",
            model=self._model,
            api_key=self._api_key,
            base_url=self._base_url,
        )

    def _api_url(self, path: str) -> str:
        return _versioned_api_url(self._base_url, path)

    def _build_payload(
        self,
        input_items: list[dict[str, Any]],
        tools: list[ToolDefinition] | None,
        config: ChatConfig,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self._model,
            "input": input_items,
            "max_output_tokens": config.max_tokens,
            "store": False,
        }
        if config.output_json_schema is not None:
            payload["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": "structured_output",
                    "strict": config.output_json_schema_strict,
                    "schema": config.output_json_schema,
                }
            }
        if config.system:
            payload["instructions"] = config.system
        if config.temperature is not None:
            payload["temperature"] = config.temperature
        if config.stop_sequences:
            payload["stop"] = config.stop_sequences
        if tools:
            payload["tools"] = [_responses_tool(tool) for tool in tools]
            payload["tool_choice"] = config.tool_choice or "auto"
        return payload

    def project_final_request(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None = None,
        config: ChatConfig | None = None,
        *,
        message_limit: int | None = None,
    ) -> ProviderFinalRequestProjection:
        """Project the exact Responses payload without transport or shaping."""

        cfg = config or ChatConfig()
        logical_index_map: dict[int, int] = {}
        input_items = _responses_input(
            messages,
            logical_index_map=logical_index_map,
            emit_warnings=False,
        )
        wire_active_user_index = (
            logical_index_map.get(cfg.active_user_message_index)
            if cfg.active_user_message_index is not None
            else None
        )
        payload = self._build_payload(input_items, tools, cfg)
        return project_final_request_payload(
            payload,
            projection_adapter="openai_responses",
            proof_budget=provider_request_character_budget(payload, cfg),
            token_budget=provider_request_token_budget(payload, cfg),
            status_projection_mode="content_envelope",
            envelope_shape=RESPONSES_REQUEST_ENVELOPE,
            active_user_message_index=wire_active_user_index,
            message_limit=message_limit,
        )

    def chat(
        self,
        messages: list[Message],
        tools: list[ToolDefinition] | None = None,
        config: ChatConfig | None = None,
    ) -> AsyncIterator[StreamEvent]:
        cfg = config or ChatConfig()
        logical_index_map: dict[int, int] = {}
        input_items = _responses_input(
            messages,
            logical_index_map=logical_index_map,
        )
        wire_active_user_index = (
            logical_index_map.get(cfg.active_user_message_index)
            if cfg.active_user_message_index is not None
            else None
        )
        if wire_active_user_index != cfg.active_user_message_index:
            cfg = cfg.model_copy(
                update={"active_user_message_index": wire_active_user_index}
            )
        return self.chat_items(
            input_items,
            tools=tools,
            config=cfg,
        )

    def chat_items(
        self,
        input_items: list[dict[str, Any]],
        tools: list[ToolDefinition] | None = None,
        config: ChatConfig | None = None,
    ) -> AsyncIterator[StreamEvent]:
        """Stream a Responses request from canonical Responses input items."""

        return self._complete_items(input_items, tools=tools, config=config or ChatConfig())

    async def _complete_items(
        self,
        input_items: list[dict[str, Any]],
        *,
        tools: list[ToolDefinition] | None,
        config: ChatConfig,
    ) -> AsyncIterator[StreamEvent]:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self._org_id:
            headers["OpenAI-Organization"] = self._org_id

        payload = self._build_payload(input_items, tools, config)

        from opensquilla.engine.context_budget import coordinate_provider_context_budget

        budget_decision = coordinate_provider_context_budget(
            payload,
            projection_adapter="openai_responses",
            proof_budget=provider_request_character_budget(payload, config),
            token_budget=provider_request_token_budget(payload, config),
            status_projection_mode="content_envelope",
            envelope_shape=RESPONSES_REQUEST_ENVELOPE,
            active_user_message_index=config.active_user_message_index,
        )
        if budget_decision.action == "budget_limited":
            proof = budget_decision.proof or {}
            log.warning("provider.request_budget_exhausted", **proof)
            yield ErrorEvent(
                message=json.dumps(proof, ensure_ascii=False, sort_keys=True),
                code="provider_request_budget_exhausted",
            )
            return
        if budget_decision.action == "invalid_request":
            log.warning("provider.request_serialization_failed")
            yield ErrorEvent(
                message="Provider request could not be serialized.",
                code="provider_internal",
            )
            return
        payload = budget_decision.payload or payload
        if budget_decision.proof is not None:
            log.info("provider.request_proof", **budget_decision.proof)
        try:
            prove_provider_payload_from_env(
                payload,
                token_budget=provider_request_token_budget(payload, config),
                projection_adapter="openai_responses",
                status_projection_mode="content_envelope",
                envelope_shape=RESPONSES_REQUEST_ENVELOPE,
                active_user_message_index=config.active_user_message_index,
            )
        except ProviderRequestBudgetExceededError as exc:
            log.warning("provider.request_budget_exhausted", **exc.proof)
            yield ErrorEvent(
                message=json.dumps(exc.proof, ensure_ascii=False, sort_keys=True),
                code="provider_request_budget_exhausted",
            )
            return

        endpoint = self._api_url("/v1/responses")
        trace = LLMTraceRecorder(
            provider="openai_responses",
            model=self._model,
            base_url=self._base_url,
            endpoint=endpoint,
            stream=False,
        )
        trace.record_request(
            payload=payload,
            headers=headers,
            metadata={
                "timeout_seconds": config.timeout,
                "tools_count": len(tools or []),
                "request_proof": budget_decision.proof,
            },
        )

        try:
            async with httpx.AsyncClient(
                timeout=config.timeout,
                trust_env=_trust_env(),
                proxy=self._proxy,
            ) as client:
                response = await client.post(
                    endpoint,
                    headers=headers,
                    json=payload,
                )
        except httpx.TimeoutException as exc:
            code = CONNECTION_FAILED_CODE if is_connection_failure(exc) else "timeout"
            message = redact_upstream_error_text(
                f"Request timed out: {str(exc) or repr(exc)}",
                api_key=self._api_key,
                max_len=2000,
            )
            trace.record_error(code=code, message=message)
            yield ErrorEvent(
                message=message, code=code, recovery_origin=transport_recovery_origin(exc),
            )
            return
        except httpx.RequestError as exc:
            code = CONNECTION_FAILED_CODE if is_connection_failure(exc) else "request_error"
            message = redact_upstream_error_text(
                f"Request error: {str(exc) or repr(exc)}",
                api_key=self._api_key,
                max_len=2000,
            )
            trace.record_error(code=code, message=message)
            yield ErrorEvent(
                message=message, code=code, recovery_origin=transport_recovery_origin(exc),
            )
            return

        if response.status_code != 200:
            detail = _http_error_body_text(response.text)
            message = f"OpenAI Responses API error {response.status_code}"
            if detail:
                message = f"{message}: {detail}"
            message = redact_upstream_error_text(
                message,
                api_key=self._api_key,
                max_len=2000,
            )
            response_body = redact_upstream_error_text(
                response.text,
                api_key=self._api_key,
                max_len=4000,
            )
            trace.record_error(
                code=str(response.status_code),
                message=message,
                status_code=response.status_code,
                response_body=response_body,
            )
            yield ErrorEvent(
                message=message,
                code=str(response.status_code),
                http_status=safe_http_status(response.status_code),
                provider_code=structured_provider_error_code(response.text),
                retry_after_s=retry_after_from_headers(
                    response.status_code,
                    getattr(response, "headers", None),
                ),
            )
            return

        try:
            data = response.json()
        except json.JSONDecodeError:
            response_body = redact_upstream_error_text(
                response.text,
                api_key=self._api_key,
                max_len=4000,
            )
            trace.record_error(
                code="invalid_json",
                message="Invalid JSON response from OpenAI Responses API",
                response_body=response_body,
            )
            yield ErrorEvent(
                message="Invalid JSON response from OpenAI Responses API",
                code="invalid_json",
            )
            return

        if not isinstance(data, dict):
            message = "Invalid response object from OpenAI Responses API"
            trace.record_error(
                code="invalid_response",
                message=message,
                response_body=redact_upstream_error_text(
                    response.text,
                    api_key=self._api_key,
                    max_len=4000,
                ),
            )
            yield ErrorEvent(message=message, code="invalid_response")
            return

        response_status = data.get("status")
        incomplete_details = data.get("incomplete_details")
        truncated_by_length = (
            response_status == "incomplete"
            and isinstance(incomplete_details, dict)
            and incomplete_details.get("reason") == "max_output_tokens"
        )
        response_completed = response_status == "completed"

        raw_output_items = data.get("output")
        if response_completed and not isinstance(raw_output_items, list):
            message = "OpenAI Responses API completed response has invalid output"
            trace.record_error(
                code="invalid_response",
                message=message,
                response_body=redact_upstream_error_text(
                    response.text,
                    api_key=self._api_key,
                    max_len=4000,
                ),
                metadata={"response_status": response_status},
            )
            yield ErrorEvent(message=message, code="invalid_response")
            return
        output_items = raw_output_items if isinstance(raw_output_items, list) else []
        candidate_artifact = (
            CandidateArtifactBuilder()
            if config.candidate_output_mode == "inert_artifact"
            else None
        )
        parsed_tool_arguments: dict[
            int,
            tuple[str, str, str, str, dict[str, Any]],
        ] = {}
        recognized_tool_starts: dict[int, list[ToolUseStartEvent]] = {}
        recognized_tools_acc = ToolStreamAccumulator()
        validated_message_text: dict[int, list[str]] = {}
        invalid_tool_call_count = 0
        rejected_argument_indexes: set[int] = set()
        rejection_call_identities: dict[int, tuple[str, str]] = {}
        rejection_identity_keys: set[str] = set()
        rejection_protocol_invalid = False
        invalid_output_shape = False
        for item_index, item in enumerate(output_items):
            if not isinstance(item, dict):
                invalid_output_shape = True
                continue
            item_type = item.get("type")
            if item_type == "message":
                content = item.get("content")
                if not isinstance(content, list):
                    invalid_output_shape = True
                    continue
                rendered_parts: list[str] = []
                for part in content:
                    if not isinstance(part, dict):
                        invalid_output_shape = True
                        continue
                    part_type = part.get("type")
                    if part_type == "output_text":
                        text = part.get("text")
                        if not isinstance(text, str):
                            invalid_output_shape = True
                        elif text:
                            rendered_parts.append(text)
                    elif part_type == "refusal":
                        refusal = part.get("refusal")
                        if not isinstance(refusal, str):
                            invalid_output_shape = True
                        elif refusal:
                            # Refusal is terminal assistant content, not a tool.
                            rendered_parts.append(refusal)
                    else:
                        invalid_output_shape = True
                validated_message_text[item_index] = rendered_parts
                continue
            if item_type != "function_call":
                # Unknown but well-shaped output item types are provider state
                # that this adapter does not need to surface.
                continue
            if candidate_artifact is not None and (
                response_completed or truncated_by_length
            ):
                candidate_name = item.get("name")
                candidate_arguments = item.get("arguments")
                if (
                    not _candidate_field_has_content(candidate_name)
                    and not _candidate_field_has_content(candidate_arguments)
                ):
                    candidate_arguments = _candidate_malformed_function_call(item)
                try:
                    if truncated_by_length:
                        candidate_artifact.append_or_start(
                            item_index,
                            name_fragment=candidate_name,
                            arguments_fragment=candidate_arguments,
                        )
                    else:
                        candidate_artifact.observe_call(
                            item_index,
                            name_text=candidate_name,
                            arguments=candidate_arguments,
                        )
                except CandidateArtifactLimitError as exc:
                    message = "OpenAI Responses candidate artifact exceeded safety limits"
                    trace.record_error(
                        code="candidate_artifact_limit_exceeded",
                        message=message,
                        metadata={
                            "operation": exc.operation,
                            "reason": exc.reason,
                            "limit": exc.limit,
                            "observed": exc.observed,
                        },
                    )
                    log.warning(
                        "provider.candidate_artifact_limit",
                        provider=self.provider_name,
                        model=self._model,
                        operation=exc.operation,
                        reason=exc.reason,
                        limit=exc.limit,
                        observed=exc.observed,
                    )
                    yield ErrorEvent(
                        message=message,
                        code="candidate_artifact_limit_exceeded",
                    )
                    return
                continue
            if not response_completed:
                continue
            if item.get("status") not in (None, "completed"):
                rejection_protocol_invalid = True
            raw_call_id = item.get("call_id")
            raw_item_id = item.get("id")
            if raw_call_id is None and raw_item_id is None:
                # A locally generated identity cannot establish the provider's
                # complete rejected batch, even if normal compatibility allows it.
                rejection_protocol_invalid = True
            if (
                raw_call_id is not None
                and (not isinstance(raw_call_id, str) or not raw_call_id.strip())
            ) or (
                raw_item_id is not None
                and (not isinstance(raw_item_id, str) or not raw_item_id.strip())
            ):
                invalid_tool_call_count += 1
                continue
            tool_name = item.get("name")
            if not isinstance(tool_name, str) or not tool_name.strip():
                invalid_tool_call_count += 1
                continue
            call_id = raw_call_id or raw_item_id or f"call_{uuid4().hex[:12]}"
            key = raw_item_id or call_id
            if key in rejection_identity_keys:
                rejection_protocol_invalid = True
            rejection_identity_keys.add(key)
            try:
                recognized_tool_starts[item_index] = [
                    event
                    for event in recognized_tools_acc.start(
                        key,
                        tool_use_id=call_id,
                        tool_name=tool_name,
                    )
                    if isinstance(event, ToolUseStartEvent)
                ]
            except ToolStreamProtocolError:
                # An invalid or oversized identity is not executable enough to
                # reserve. Keep it on the terminal incomplete-call path without
                # exposing a synthetic lifecycle.
                invalid_tool_call_count += 1
                continue
            rejection_call_identities[item_index] = (call_id, tool_name)
            raw_arguments = item.get("arguments")
            if raw_arguments is None:
                rejection_protocol_invalid = True
                raw_arguments = ""
            if not isinstance(raw_arguments, str):
                invalid_tool_call_count += 1
                rejection_protocol_invalid = True
                continue
            try:
                # Enforce raw argument and batch bounds before a rejection
                # proof; malformed JSON must not bypass the stream limits.
                recognized_tools_acc.append(key, raw_arguments)
            except ToolStreamProtocolError:
                invalid_tool_call_count += 1
                rejection_protocol_invalid = True
                continue
            try:
                arguments = (
                    json.loads(
                        raw_arguments,
                        parse_constant=lambda value: (_ for _ in ()).throw(
                            ValueError(value)
                        ),
                    )
                    if raw_arguments.strip()
                    else {}
                )
            except (
                json.JSONDecodeError,
                RecursionError,
                TypeError,
                ValueError,
            ):
                invalid_tool_call_count += 1
                rejected_argument_indexes.add(item_index)
                continue
            if not isinstance(arguments, dict):
                invalid_tool_call_count += 1
                rejected_argument_indexes.add(item_index)
                continue
            try:
                json.dumps(arguments, allow_nan=False)
            except (RecursionError, TypeError, ValueError):
                invalid_tool_call_count += 1
                rejected_argument_indexes.add(item_index)
                continue
            parsed_tool_arguments[item_index] = (
                call_id,
                key,
                tool_name,
                raw_arguments,
                arguments,
            )

        if invalid_output_shape:
            message = "OpenAI Responses API response has malformed output items"
            trace.record_error(
                code="invalid_response",
                message=message,
                metadata={"response_status": response_status},
            )
            yield ErrorEvent(message=message, code="invalid_response")
            return
        if response_completed and "error" in data and data["error"] is not None:
            message = "OpenAI Responses API completed response contains an error"
            trace.record_error(code="invalid_response", message=message)
            yield ErrorEvent(message=message, code="invalid_response")
            return
        if response_completed and invalid_tool_call_count:
            message = "OpenAI Responses API response ended with an incomplete tool call"
            trace.record_error(
                code="incomplete_tool_call",
                message=message,
                metadata={"invalid_tool_calls": invalid_tool_call_count},
            )
            for item_index in range(len(output_items)):
                for text in validated_message_text.get(item_index, []):
                    yield TextDeltaEvent(text=text)
                for start_event in recognized_tool_starts.get(item_index, []):
                    yield start_event
            if (
                rejected_argument_indexes
                and len(rejected_argument_indexes) == invalid_tool_call_count
                and not rejection_protocol_invalid
                and data.get("incomplete_details") is None
            ):
                input_tokens, output_tokens, reasoning_tokens, cached_tokens = _usage_fields(
                    data.get("usage")
                )
                yield rejected_tool_arguments_error(
                    ToolArgumentRejection(
                        calls=tuple(
                            RejectedToolArguments(
                                tool_call_id=call_id,
                                tool_name=name,
                                reason=(
                                    "invalid_json" if index in rejected_argument_indexes
                                    else "batch_not_executed"
                                ),
                            )
                            for index, (call_id, name) in rejection_call_identities.items()
                        ),
                        terminal_reason="completed",
                    ),
                    usage=(
                        DoneEvent(
                            input_tokens=input_tokens,
                            output_tokens=output_tokens,
                            reasoning_tokens=reasoning_tokens,
                            cached_tokens=cached_tokens,
                            model=data.get("model") or self._model,
                            provider=self.provider_id,
                        )
                        if isinstance(data.get("usage"), dict) and any(
                            type(data["usage"].get(key)) is int and data["usage"][key] >= 0
                            for key in ("input_tokens", "output_tokens")
                        ) else None
                    ),
                )
            else:
                yield ErrorEvent(message=message, code="incomplete_tool_call")
            return

        tools_acc = ToolStreamAccumulator()
        prepared_tool_events: dict[int, list[StreamEvent]] = {}
        assistant_text_parts: list[str] = []
        trace_tool_calls: list[dict[str, Any]] = []
        if response_completed:
            try:
                for item_index, (
                    call_id,
                    key,
                    tool_name,
                    arguments_text,
                    arguments,
                ) in parsed_tool_arguments.items():
                    events = tools_acc.start(
                        key,
                        tool_use_id=call_id,
                        tool_name=tool_name,
                    )
                    if arguments_text:
                        events.extend(tools_acc.append(key, arguments_text))
                    events.extend(tools_acc.finish_with_arguments(key, arguments))
                    prepared_tool_events[item_index] = events
                    trace_tool_calls.append(
                        {
                            "id": call_id,
                            "name": tool_name,
                            "arguments_raw": arguments_text,
                            "arguments_json_valid": True,
                            "arguments": arguments,
                        }
                    )
            except ToolStreamProtocolError as exc:
                message = "OpenAI Responses API returned an invalid tool lifecycle"
                trace.record_error(
                    code="incomplete_tool_call",
                    message=message,
                    metadata={"reason": exc.reason},
                )
                for item_index in range(len(output_items)):
                    for text in validated_message_text.get(item_index, []):
                        yield TextDeltaEvent(text=text)
                yield ErrorEvent(message=message, code="incomplete_tool_call")
                return

        emitted_tool = bool(prepared_tool_events)
        for item_index, item in enumerate(output_items):
            for text in validated_message_text.get(item_index, []):
                assistant_text_parts.append(text)
                yield TextDeltaEvent(text=text)
            for tool_event in prepared_tool_events.get(item_index, []):
                yield tool_event

        input_tokens, output_tokens, reasoning_tokens, cached_tokens = _usage_fields(
            data.get("usage")
        )
        actual_model = data.get("model") or self._model

        # A token-capped response is deliberately non-executable: keep partial
        # text and the length stop reason so the turn loop can request a
        # continuation, but never expose a partial function call as a tool.
        if truncated_by_length:
            stop_reason = "length"
        elif not response_completed:
            error = data.get("error")
            if response_status == "failed":
                code = (
                    str(error.get("code") or "response_failed")
                    if isinstance(error, dict)
                    else "response_failed"
                )
                message = (
                    str(error.get("message") or "OpenAI Responses API response failed")
                    if isinstance(error, dict)
                    else "OpenAI Responses API response failed"
                )
                message = redact_upstream_error_text(
                    message,
                    api_key=self._api_key,
                    max_len=2000,
                )
            elif response_status == "cancelled":
                code = "response_cancelled"
                message = "OpenAI Responses API response was cancelled"
            elif response_status == "incomplete":
                code = "response_incomplete"
                reason = (
                    incomplete_details.get("reason")
                    if isinstance(incomplete_details, dict)
                    else None
                )
                message = f"OpenAI Responses API response was incomplete: {reason or 'unknown'}"
            else:
                code = "invalid_response_status"
                status = response_status if isinstance(response_status, str) else "missing"
                message = f"OpenAI Responses API returned invalid status: {status}"
            code = redact_upstream_error_code(
                code,
                api_key=self._api_key,
            )
            message = redact_upstream_error_text(
                message,
                api_key=self._api_key,
                max_len=2000,
            )
            trace.record_error(
                code=code,
                message=message,
                response_body=redact_upstream_error_text(
                    response.text,
                    api_key=self._api_key,
                    max_len=4000,
                ),
                metadata={"response_status": response_status},
            )
            yield ErrorEvent(message=message, code=code)
            return
        elif invalid_tool_call_count:
            message = "OpenAI Responses API response ended with an incomplete tool call"
            trace.record_error(
                code="incomplete_tool_call",
                message=message,
                metadata={"invalid_tool_calls": invalid_tool_call_count},
            )
            yield ErrorEvent(message=message, code="incomplete_tool_call")
            return
        elif emitted_tool or (
            candidate_artifact is not None and candidate_artifact.has_calls
        ):
            stop_reason = "tool_use"
        else:
            stop_reason = "end_turn"
        if candidate_artifact is not None and candidate_artifact.has_calls:
            artifact_text = candidate_artifact.render_text()
            if artifact_text:
                assistant_text_parts.append(artifact_text)
                yield TextDeltaEvent(text=artifact_text)
            log.info(
                "provider.candidate_artifact",
                provider=self.provider_name,
                model=self._model,
                call_count=candidate_artifact.call_count,
                event_count=candidate_artifact.event_count,
                char_count=candidate_artifact.char_count,
                issue_codes=list(candidate_artifact.issue_codes),
                truncated=False,
            )
        trace.record_response(
            response=data,
            usage={
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "reasoning_tokens": reasoning_tokens,
                "cached_tokens": cached_tokens,
            },
            stop_reason=stop_reason,
            actual_model=actual_model,
            assistant_text="".join(assistant_text_parts),
            tool_calls=trace_tool_calls,
            response_ids=[str(data["id"])] if data.get("id") else [],
        )
        yield DoneEvent(
            stop_reason=stop_reason,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            reasoning_tokens=reasoning_tokens,
            cached_tokens=cached_tokens,
            model=actual_model,
            provider=self.provider_id,
        )

    async def list_models(self, *, raise_on_error: bool = False) -> list[ModelInfo]:
        """List available models.

        By default any auth/transport failure degrades to an empty list (the
        historical contract every runtime caller relies on). Pass
        ``raise_on_error=True`` to surface the underlying exception instead,
        so callers that must distinguish a wrong key from an empty catalog
        (e.g. onboarding discovery) can classify it.
        """
        headers = {"Authorization": f"Bearer {self._api_key}"}
        try:
            async with httpx.AsyncClient(
                timeout=30,
                trust_env=_trust_env(),
                proxy=self._proxy,
            ) as client:
                response = await client.get(self._api_url("/v1/models"), headers=headers)
        except httpx.HTTPError as exc:
            if raise_on_error:
                raise redacted_httpx_error(exc, api_key=self._api_key) from None
            return []

        if response.status_code != 200:
            if raise_on_error:
                # 4xx/5xx raise a classifiable HTTPStatusError; an unexpected
                # non-200 success shape still degrades to the empty list.
                try:
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    raise redacted_httpx_error(exc, api_key=self._api_key) from None
            return []
        try:
            data = response.json()
        except json.JSONDecodeError:
            if raise_on_error:
                raise ProviderModelListingResponseError(
                    "Provider model catalog response could not be parsed",
                    status_code=response.status_code,
                ) from None
            return []

        if (
            not isinstance(data, dict)
            or data.get("error")
            or not isinstance(data.get("data", []), list)
        ):
            if raise_on_error:
                raise ProviderModelListingResponseError(
                    "Provider model catalog response had an unexpected shape",
                    status_code=response.status_code,
                )
            return []

        models: list[ModelInfo] = []
        for raw in data.get("data", []):
            model_id = raw.get("id") if isinstance(raw, dict) else None
            if isinstance(model_id, str):
                models.append(
                    ModelInfo(
                        provider=self.provider_id,
                        model_id=model_id,
                        display_name=raw.get("name") or model_id,
                    )
                )
        return models

    async def compact_window(
        self,
        input_items: list[dict[str, Any]],
        *,
        config: ChatConfig | None = None,
    ) -> dict[str, Any]:
        """Call `/responses/compact` and return the raw compact response.

        The returned `output` is an opaque canonical context window. Callers
        must store and later replay it without pruning or inspecting internals.
        """

        cfg = config or ChatConfig()
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self._org_id:
            headers["OpenAI-Organization"] = self._org_id
        endpoint = self._api_url("/v1/responses/compact")
        payload = {"model": self._model, "input": input_items}

        from opensquilla.engine.context_budget import coordinate_provider_context_budget

        budget_decision = coordinate_provider_context_budget(
            payload,
            projection_adapter="openai_responses_compact",
            proof_budget=provider_request_character_budget(payload, cfg),
            token_budget=provider_request_token_budget(payload, cfg),
            status_projection_mode="content_envelope",
            envelope_shape=RESPONSES_REQUEST_ENVELOPE,
            active_user_message_index=cfg.active_user_message_index,
        )
        if budget_decision.action == "budget_limited":
            raise ProviderRequestBudgetExceededError(budget_decision.proof or {})
        if budget_decision.action == "invalid_request":
            raise ValueError("provider_request_serialization_failed")
        if cfg.provider_request_max_chars <= 0:
            raise ValueError("provider_request_budget_unbound")
        payload = budget_decision.payload or payload
        prove_provider_payload_from_env(
            payload,
            token_budget=provider_request_token_budget(payload, cfg),
            projection_adapter="openai_responses_compact",
            status_projection_mode="content_envelope",
            envelope_shape=RESPONSES_REQUEST_ENVELOPE,
            active_user_message_index=cfg.active_user_message_index,
        )

        trace = LLMTraceRecorder(
            provider="openai_responses",
            model=self._model,
            base_url=self._base_url,
            endpoint=endpoint,
            stream=False,
        )
        trace.record_request(
            payload=payload,
            headers=headers,
            metadata={
                "timeout_seconds": cfg.timeout,
                "operation": "compact_window",
                "request_proof": budget_decision.proof,
            },
        )

        try:
            async with httpx.AsyncClient(
                timeout=cfg.timeout,
                trust_env=_trust_env(),
                proxy=self._proxy,
            ) as client:
                response = await client.post(
                    endpoint,
                    headers=headers,
                    json=payload,
                )
        except httpx.TimeoutException as exc:
            message = redact_upstream_error_text(
                f"Request timed out: {str(exc) or repr(exc)}",
                api_key=self._api_key,
                max_len=2000,
            )
            trace.record_error(
                code="timeout",
                message=message,
                metadata={"operation": "compact_window"},
            )
            raise redacted_httpx_error(exc, api_key=self._api_key) from None
        except httpx.RequestError as exc:
            message = redact_upstream_error_text(
                f"Request error: {str(exc) or repr(exc)}",
                api_key=self._api_key,
                max_len=2000,
            )
            trace.record_error(
                code="request_error",
                message=message,
                metadata={"operation": "compact_window"},
            )
            raise redacted_httpx_error(exc, api_key=self._api_key) from None

        if response.status_code != 200:
            detail = _http_error_body_text(response.text)
            message = f"OpenAI Responses compact API error {response.status_code}"
            if detail:
                message = f"{message}: {detail}"
            message = redact_upstream_error_text(
                message,
                api_key=self._api_key,
                max_len=2000,
            )
            trace.record_error(
                code=str(response.status_code),
                message=message,
                status_code=response.status_code,
                response_body=redact_upstream_error_text(
                    response.text,
                    api_key=self._api_key,
                    max_len=4000,
                ),
                metadata={"operation": "compact_window"},
            )
            raise RuntimeError(message)

        try:
            data = response.json()
        except json.JSONDecodeError as exc:
            trace.record_error(
                code="invalid_json",
                message="Invalid JSON response from OpenAI Responses compact API",
                response_body=redact_upstream_error_text(
                    response.text,
                    api_key=self._api_key,
                    max_len=4000,
                ),
                metadata={"operation": "compact_window"},
            )
            raise RuntimeError("Invalid JSON response from OpenAI Responses compact API") from exc
        if not isinstance(data, dict):
            trace.record_error(
                code="invalid_shape",
                message="Invalid response shape from OpenAI Responses compact API",
                metadata={"operation": "compact_window"},
            )
            raise RuntimeError("Invalid response shape from OpenAI Responses compact API")
        trace.record_response(
            response=data,
            actual_model=data.get("model") or self._model,
            response_ids=[str(data["id"])] if data.get("id") else [],
            metadata={"operation": "compact_window"},
        )
        return data
