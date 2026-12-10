"""Transport-neutral scheduled-job use cases."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import NotRequired, Protocol, TypedDict


@dataclass(frozen=True, slots=True)
class CronListQuery:
    agent_id: str | None = None


@dataclass(frozen=True, slots=True)
class CronJobTarget:
    job_id: str


@dataclass(frozen=True, slots=True)
class CronRunQuery:
    job_id: str
    limit: int = 20


class CronJobMutationValues(TypedDict, total=False):
    """Explicit cron mutation fields after Gateway alias validation."""

    name: str
    schedule: Mapping[str, object]
    expression: str
    tz: str
    timezone: str
    text: str
    prompt: str
    message: str
    payloadKind: str
    requiresDesktopBrowser: bool
    agentId: str
    workspaceId: str
    workspace_id: str
    templateId: str
    template_id: str
    sessionTarget: str
    targetSessionKey: str
    target_session_key: str
    originSessionKey: str
    sessionKey: str
    session_key: str
    delivery: Mapping[str, object]
    enabled: bool
    timeout: int | float
    wakeMode: str
    wake_mode: str
    toolPolicy: Mapping[str, object]
    tool_policy: Mapping[str, object]
    jitterSeconds: int | float
    staggerSeconds: int | float
    exact: bool
    idempotencyKey: str
    idempotency_key: str


@dataclass(frozen=True, slots=True)
class CronJobMutation:
    values: CronJobMutationValues
    job_id: str | None = None


@dataclass(frozen=True, slots=True)
class CronTopic:
    job_id: str | None = None


class CronJobProjection(TypedDict):
    id: str
    name: NotRequired[str]
    agentId: NotRequired[str]
    enabled: NotRequired[bool]
    schedule: NotRequired[Mapping[str, object]]
    payload: NotRequired[Mapping[str, object]]
    delivery: NotRequired[Mapping[str, object]]


class CronJobIdentityResult(TypedDict):
    id: str


class CronRunProjection(TypedDict, total=False):
    id: str
    runId: str
    jobId: str
    status: str
    startedAt: str
    finishedAt: str | None


class CronSubscriptionResult(TypedDict):
    ok: bool
    topic: NotRequired[str]
    error: NotRequired[str]


class CronSchedulerPort(Protocol):
    async def list_jobs(self, query: CronListQuery) -> Sequence[CronJobProjection]: ...

    async def get_job(self, target: CronJobTarget) -> CronJobProjection: ...

    async def create_job(self, command: CronJobMutation) -> CronJobIdentityResult: ...

    async def update_job(self, command: CronJobMutation) -> CronJobIdentityResult: ...

    async def remove_job(self, target: CronJobTarget) -> None: ...

    async def run_job(self, target: CronJobTarget) -> CronRunProjection: ...

    async def list_runs(self, query: CronRunQuery) -> Sequence[CronRunProjection]: ...


class CronSubscriptionPort(Protocol):
    async def subscribe(self, topic: CronTopic) -> CronSubscriptionResult: ...

    async def unsubscribe(self, topic: CronTopic) -> CronSubscriptionResult: ...


class CronScheduler:
    def __init__(self, port: CronSchedulerPort) -> None:
        self._port = port

    async def list_jobs(self, query: CronListQuery) -> Sequence[CronJobProjection]:
        agent_id = self._optional_text(query.agent_id)
        return await self._port.list_jobs(CronListQuery(agent_id))

    async def get_job(self, job_id: str) -> CronJobProjection:
        return await self._port.get_job(CronJobTarget(self._job_id(job_id)))

    async def create_job(self, command: CronJobMutation) -> CronJobIdentityResult:
        if not isinstance(command.values, Mapping):
            raise ValueError("cron job input must be an object")
        return await self._port.create_job(command)

    async def update_job(self, command: CronJobMutation) -> CronJobIdentityResult:
        return await self._port.update_job(
            CronJobMutation(command.values, self._job_id(command.job_id))
        )

    async def remove_job(self, job_id: str) -> None:
        await self._port.remove_job(CronJobTarget(self._job_id(job_id)))

    async def run_job(self, job_id: str) -> CronRunProjection:
        return await self._port.run_job(CronJobTarget(self._job_id(job_id)))

    async def list_runs(self, query: CronRunQuery) -> Sequence[CronRunProjection]:
        if query.limit < 1:
            raise ValueError("limit must be positive")
        return await self._port.list_runs(CronRunQuery(self._job_id(query.job_id), query.limit))

    @staticmethod
    def _job_id(value: str | None) -> str:
        job_id = value.strip() if isinstance(value, str) else ""
        if not job_id:
            raise ValueError("cron job id required")
        return job_id

    @staticmethod
    def _optional_text(value: str | None) -> str | None:
        text = value.strip() if isinstance(value, str) else ""
        return text or None


class CronSubscriptions:
    def __init__(self, port: CronSubscriptionPort) -> None:
        self._port = port

    async def subscribe(self, job_id: str | None = None) -> CronSubscriptionResult:
        return await self._port.subscribe(CronTopic(self._optional_job_id(job_id)))

    async def unsubscribe(self, job_id: str | None = None) -> CronSubscriptionResult:
        return await self._port.unsubscribe(CronTopic(self._optional_job_id(job_id)))

    @staticmethod
    def _optional_job_id(value: str | None) -> str | None:
        text = value.strip() if isinstance(value, str) else ""
        return text or None


__all__ = [
    "CronJobMutation",
    "CronJobMutationValues",
    "CronJobTarget",
    "CronListQuery",
    "CronRunQuery",
    "CronScheduler",
    "CronSchedulerPort",
    "CronSubscriptionPort",
    "CronSubscriptions",
    "CronTopic",
]
