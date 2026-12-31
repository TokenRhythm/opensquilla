CREATE TABLE activation_permits (
    permit_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL UNIQUE,
    session_key TEXT NOT NULL,
    session_id TEXT NOT NULL,
    session_epoch INTEGER NOT NULL,
    authorization_revision INTEGER NOT NULL,
    permission_fingerprint TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('active', 'released', 'expired')),
    created_at INTEGER NOT NULL,
    expires_at INTEGER,
    activated_at INTEGER,
    released_at INTEGER,
    schema_version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE artifact_office_materializations (
        document_id TEXT PRIMARY KEY,
        operation_id TEXT NOT NULL UNIQUE,
        session_key TEXT NOT NULL,
        session_id TEXT NOT NULL,
        workspace TEXT NOT NULL,
        expected_revision_id TEXT NOT NULL,
        plan_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('prepared', 'applied')),
        result_revision_id TEXT,
        FOREIGN KEY (document_id) REFERENCES artifact_documents(document_id) ON DELETE CASCADE
    );
CREATE TABLE artifact_working_files (
        document_id TEXT PRIMARY KEY REFERENCES artifact_documents(document_id) ON DELETE CASCADE,
        workspace TEXT NOT NULL,
        relative_root TEXT NOT NULL,
        entrypoint TEXT NOT NULL,
        base_revision_id TEXT NOT NULL REFERENCES artifact_revisions(revision_id)
    );
CREATE TABLE artifact_working_source_versions (
            revision_id TEXT PRIMARY KEY REFERENCES artifact_revisions(revision_id)
                ON DELETE CASCADE,
            document_id TEXT NOT NULL REFERENCES artifact_working_files(document_id)
                ON DELETE CASCADE,
            relative_root TEXT NOT NULL,
            entrypoint TEXT NOT NULL,
            bundle_mode TEXT NOT NULL CHECK(bundle_mode IN ('auto', 'none', 'directory')),
            bundle_root TEXT
        );
CREATE TABLE artifact_working_sources (
            document_id TEXT PRIMARY KEY REFERENCES artifact_working_files(document_id)
                ON DELETE CASCADE,
            session_key TEXT NOT NULL,
            session_id TEXT NOT NULL,
            workspace TEXT NOT NULL,
            source_path TEXT NOT NULL,
            bundle_mode TEXT NOT NULL CHECK(bundle_mode IN ('auto', 'none', 'directory')),
            bundle_root TEXT,
            UNIQUE(session_key, session_id, workspace, source_path)
        );
CREATE TABLE compacted_transcript_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    session_key TEXT NOT NULL,
    compaction_id TEXT,
    compaction_index INTEGER,
    original_entry_id INTEGER,
    message_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT,
    -- Nullable for legacy rows until the post-ready metadata backfill runs.
    content_byte_length INTEGER,
    content_revision INTEGER NOT NULL DEFAULT 0,
    tool_calls TEXT,
    tool_call_id TEXT,
    reasoning_content TEXT,
    assistant_replay TEXT,
    turn_usage TEXT,
    turn_context TEXT,
    created_at INTEGER NOT NULL,
    token_count INTEGER,
    provenance_kind TEXT,
    provenance_origin_session_id TEXT,
    provenance_source_session_key TEXT,
    provenance_source_channel TEXT,
    provenance_source_tool TEXT,
    archived_at INTEGER NOT NULL,
    schema_version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE memory_durable_receipts (
    receipt_id TEXT PRIMARY KEY,
    session_key TEXT NOT NULL,
    session_id TEXT NOT NULL,
    turn_id TEXT,
    scope TEXT NOT NULL,
    source_path TEXT,
    content_hash TEXT,
    coverage_turn_id TEXT,
    coverage_hash TEXT,
    coverage_entry_count INTEGER,
    idempotency_key TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL,
    reason TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    schema_version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE plan_presentation_receipts (
        session_key TEXT NOT NULL,
        session_id TEXT NOT NULL,
        session_epoch INTEGER NOT NULL CHECK (session_epoch >= 0),
        client_request_id TEXT NOT NULL,
        request_json TEXT NOT NULL,
        result_json TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        PRIMARY KEY (session_id, session_epoch, client_request_id)
    );
CREATE TABLE plan_presentations (
        session_key TEXT NOT NULL,
        session_id TEXT NOT NULL,
        session_epoch INTEGER NOT NULL CHECK (session_epoch >= 0),
        revision_id TEXT NOT NULL,
        dismissed INTEGER NOT NULL CHECK (dismissed IN (0, 1)),
        state_revision INTEGER NOT NULL CHECK (state_revision >= 1),
        updated_at INTEGER NOT NULL,
        PRIMARY KEY (session_id, session_epoch, revision_id)
    );
CREATE TABLE "retired_meta_skill_run_steps" (
        run_id              TEXT NOT NULL
                              REFERENCES "retired_meta_skill_runs"(run_id) ON DELETE CASCADE,
        step_id             TEXT NOT NULL,
        step_kind           TEXT NOT NULL
                              CHECK(step_kind IN ('agent', 'llm_classify', 'llm_chat', 'tool_call', 'skill_exec', 'user_input')),
        declared_skill      TEXT NOT NULL,
        effective_skill     TEXT NOT NULL,
        status              TEXT NOT NULL
                              CHECK(status IN ('running','ok','failed','substituted')),
        started_at_ms       INTEGER NOT NULL,
        ended_at_ms         INTEGER,
        rendered_inputs_json TEXT NOT NULL,
        output_text         TEXT,
        error               TEXT,
        substitute_step_id  TEXT,
        truncated_fields    TEXT NOT NULL DEFAULT '', usage_json TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (run_id, step_id)
    );
CREATE TABLE "retired_meta_skill_runs" (
        run_id                 TEXT PRIMARY KEY,
        meta_skill_name        TEXT NOT NULL,
        meta_skill_digest      TEXT NOT NULL,
        plan_snapshot_json     TEXT NOT NULL,
        triggered_by           TEXT NOT NULL
                                 CHECK(triggered_by IN (
                                     'hard_takeover', 'soft_meta_invoke', 'auto_cron', 'auto_dream', 'manual_command'
                                 )),
        session_key            TEXT,
        turn_id                TEXT,
        owner_pid              INTEGER,
        status                 TEXT NOT NULL
                                 CHECK(status IN ('running', 'ok', 'failed', 'cancelled', 'awaiting_user', 'expired')),
        started_at_ms          INTEGER NOT NULL,
        ended_at_ms            INTEGER,
        inputs_json            TEXT NOT NULL,
        final_text             TEXT,
        failed_step_id         TEXT,
        error                  TEXT,
        truncated_fields       TEXT NOT NULL DEFAULT '',
        awaiting_step_id       TEXT,
        awaiting_schema_json   TEXT,
        awaiting_since         REAL,
        awaiting_filled_json   TEXT,
        step_outputs_json      TEXT,
        parse_failure_count    INTEGER NOT NULL DEFAULT 0
    );
CREATE TABLE runtime_preferences (
    preference_key TEXT PRIMARY KEY,
    preference_value TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE session_context_states (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    session_key TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT 'portable',
    model TEXT,
    state_kind TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    covered_through_id INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    expires_at INTEGER,
    portable INTEGER NOT NULL DEFAULT 0,
    cacheable INTEGER NOT NULL DEFAULT 0,
    valid INTEGER NOT NULL DEFAULT 1,
    invalid_reason TEXT,
    schema_version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE session_goals (
    session_key TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    session_epoch INTEGER NOT NULL DEFAULT 0 CHECK (session_epoch >= 0),
    goal_id TEXT NOT NULL UNIQUE,
    objective TEXT NOT NULL CHECK (length(objective) BETWEEN 1 AND 4000),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'paused', 'blocked', 'usage_limited', 'complete')),
    state_revision INTEGER NOT NULL DEFAULT 1 CHECK (state_revision >= 1),
    objective_revision INTEGER NOT NULL DEFAULT 1 CHECK (objective_revision >= 1),
    progress_revision INTEGER NOT NULL DEFAULT 0 CHECK (progress_revision >= 0),
    progress_json TEXT,
    continuation_seq INTEGER NOT NULL DEFAULT 0 CHECK (continuation_seq >= 0),
    active_task_id TEXT,
    terminal_task_id TEXT,
    turns_started INTEGER NOT NULL DEFAULT 0 CHECK (turns_started >= 0),
    turns_settled INTEGER NOT NULL DEFAULT 0 CHECK (turns_settled >= 0),
    window_turns_started INTEGER NOT NULL DEFAULT 0 CHECK (window_turns_started >= 0),
    active_time_ms INTEGER NOT NULL DEFAULT 0 CHECK (active_time_ms >= 0),
    window_active_time_ms INTEGER NOT NULL DEFAULT 0 CHECK (window_active_time_ms >= 0),
    input_tokens INTEGER NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
    output_tokens INTEGER NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
    reasoning_tokens INTEGER NOT NULL DEFAULT 0 CHECK (reasoning_tokens >= 0),
    cache_read_tokens INTEGER NOT NULL DEFAULT 0 CHECK (cache_read_tokens >= 0),
    cache_write_tokens INTEGER NOT NULL DEFAULT 0 CHECK (cache_write_tokens >= 0),
    total_tokens INTEGER NOT NULL DEFAULT 0 CHECK (total_tokens >= 0),
    pause_reason TEXT,
    blocked_reason TEXT,
    terminal_reason TEXT,
    created_at_ms INTEGER NOT NULL,
    updated_at_ms INTEGER NOT NULL,
    finished_at_ms INTEGER,
    schema_version INTEGER NOT NULL DEFAULT 1 CHECK (schema_version >= 1), source_user_message_id TEXT, token_budget INTEGER CHECK (token_budget IS NULL OR token_budget > 0), budget_tokens_used INTEGER NOT NULL DEFAULT 0, usage_accounting_version INTEGER NOT NULL DEFAULT 0, usage_coverage TEXT NOT NULL DEFAULT 'partial_history', usage_accounting_started_at_ms INTEGER, background INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (session_key) REFERENCES sessions(session_key) ON DELETE CASCADE
);
CREATE TABLE session_read_recovery_receipts (
    recovery_id TEXT PRIMARY KEY,
    session_key TEXT NOT NULL,
    session_id TEXT NOT NULL,
    session_epoch INTEGER NOT NULL,
    connection_epoch TEXT NOT NULL,
    subscription_epoch TEXT NOT NULL,
    stream_generation TEXT NOT NULL,
    base_seq INTEGER NOT NULL,
    target_seq INTEGER NOT NULL,
    consumed_through_seq INTEGER NOT NULL,
    status TEXT NOT NULL,
    proof_id TEXT,
    proof_json TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    schema_version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE session_summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    session_key TEXT NOT NULL,
    compaction_index INTEGER NOT NULL DEFAULT 0,
    compaction_id TEXT,
    trigger_reason TEXT,
    summary_text TEXT NOT NULL,
    summary_payload TEXT,
    summary_format TEXT NOT NULL DEFAULT 'text',
    summary_source TEXT NOT NULL DEFAULT 'unknown',
    coverage_status TEXT NOT NULL DEFAULT 'unknown',
    missing_obligations TEXT,
    critical_carry_forward TEXT,
    tokens_before INTEGER,
    tokens_after INTEGER,
    removed_count INTEGER NOT NULL DEFAULT 0,
    kept_count INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    covered_through_id INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    schema_version INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE sessions (
    session_key TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    started_at INTEGER,
    ended_at INTEGER,
    runtime_ms INTEGER,
    last_channel TEXT,
    last_to TEXT,
    last_account_id TEXT,
    last_thread_id TEXT,
    delivery_context TEXT,
    model TEXT,
    model_provider TEXT,
    provider_override TEXT,
    model_override TEXT,
    auth_profile_override TEXT,
    auth_profile_override_source TEXT,
    context_tokens INTEGER,
    model_routing_mode TEXT,
    model_routing_revision INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens_fresh INTEGER NOT NULL DEFAULT 0,
    estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
    total_cost_usd REAL NOT NULL DEFAULT 0.0,
    billed_cost_usd REAL NOT NULL DEFAULT 0.0,
    estimated_cost_component_usd REAL NOT NULL DEFAULT 0.0,
    cost_source TEXT NOT NULL DEFAULT 'none',
    missing_cost_entries INTEGER NOT NULL DEFAULT 0,
    cache_read INTEGER NOT NULL DEFAULT 0,
    cache_write INTEGER NOT NULL DEFAULT 0,
    compaction_count INTEGER NOT NULL DEFAULT 0,
    session_file TEXT,
    spawned_by TEXT,
    parent_session_key TEXT,
    forked_from_parent INTEGER NOT NULL DEFAULT 0,
    spawn_depth INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'running',
    chat_type TEXT NOT NULL DEFAULT 'unknown',
    thinking_level TEXT,
    fast_mode INTEGER NOT NULL DEFAULT 0,
    verbose_level TEXT,
    reasoning_level TEXT,
    send_policy TEXT NOT NULL DEFAULT 'allow',
    queue_mode TEXT NOT NULL DEFAULT 'steer',
    collaboration_mode TEXT NOT NULL DEFAULT 'default',
    collaboration_revision INTEGER NOT NULL DEFAULT 0,
    active_plan_revision_id TEXT,
    label TEXT,
    display_name TEXT,
    derived_title TEXT,
    channel TEXT,
    group_id TEXT,
    subject TEXT,
    origin TEXT,
    workspace_id TEXT,
    execution_workspace TEXT,
    agent_id TEXT NOT NULL DEFAULT 'main',
    schema_version INTEGER NOT NULL DEFAULT 1,
    epoch INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE transcript_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    session_key TEXT NOT NULL,
    message_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT,
    -- Nullable for legacy rows until the post-ready metadata backfill runs.
    content_byte_length INTEGER,
    -- Incremented by the content update trigger to fence same-length changes.
    content_revision INTEGER NOT NULL DEFAULT 0,
    tool_calls TEXT,
    tool_call_id TEXT,
    reasoning_content TEXT,
    assistant_replay TEXT,
    turn_usage TEXT,
    turn_context TEXT,
    created_at INTEGER NOT NULL,
    token_count INTEGER,
    provenance_kind TEXT,
    provenance_origin_session_id TEXT,
    provenance_source_session_key TEXT,
    provenance_source_channel TEXT,
    provenance_source_tool TEXT,
    schema_version INTEGER NOT NULL DEFAULT 1
);
CREATE VIRTUAL TABLE transcript_fts
USING fts5(content, content=transcript_entries, content_rowid=id);
CREATE TABLE usage_accounting_state (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL);
CREATE TABLE usage_attribution_owners (
        session_id TEXT NOT NULL, session_epoch INTEGER NOT NULL,
        task_group_id TEXT NOT NULL, root_session_id TEXT NOT NULL,
        root_session_epoch INTEGER NOT NULL,
        parent_session_id TEXT, parent_session_epoch INTEGER,
        session_kind TEXT NOT NULL, branch_kind TEXT NOT NULL,
        title TEXT NOT NULL, attribution_status TEXT NOT NULL,
        PRIMARY KEY (session_id, session_epoch)
    );
CREATE TABLE usage_attribution_runs (
        execution_id TEXT PRIMARY KEY, session_id TEXT NOT NULL,
        session_epoch INTEGER NOT NULL, task_group_id TEXT NOT NULL,
        parent_execution_id TEXT, relation TEXT NOT NULL,
        attribution_status TEXT NOT NULL
    );
CREATE TABLE usage_events (
    event_id                    TEXT PRIMARY KEY,
    execution_id                TEXT NOT NULL,
    call_index                  INTEGER NOT NULL CHECK (call_index >= 0),
    turn_id                     TEXT,
    agent_run_id                TEXT,
    parent_turn_id              TEXT,
    session_id                  TEXT NOT NULL,
    session_epoch               INTEGER NOT NULL DEFAULT 0 CHECK (session_epoch >= 0),
    agent_id                    TEXT NOT NULL DEFAULT 'main',
    run_kind                    TEXT NOT NULL DEFAULT 'default',
    provider                    TEXT,
    model                       TEXT,
    started_at_ms               INTEGER NOT NULL CHECK (started_at_ms >= 0),
    completed_at_ms             INTEGER,
    status                      TEXT NOT NULL DEFAULT 'started'
                                CHECK (status IN ('started', 'finalized', 'unknown')),
    input_tokens                INTEGER NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
    output_tokens               INTEGER NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
    reasoning_tokens            INTEGER NOT NULL DEFAULT 0 CHECK (reasoning_tokens >= 0),
    cache_read_tokens           INTEGER NOT NULL DEFAULT 0 CHECK (cache_read_tokens >= 0),
    cache_write_tokens          INTEGER NOT NULL DEFAULT 0 CHECK (cache_write_tokens >= 0),
    total_tokens                INTEGER NOT NULL DEFAULT 0 CHECK (total_tokens >= 0),
    cost_nanos                  INTEGER NOT NULL DEFAULT 0 CHECK (cost_nanos >= 0),
    billed_cost_nanos           INTEGER NOT NULL DEFAULT 0 CHECK (billed_cost_nanos >= 0),
    estimated_cost_nanos        INTEGER NOT NULL DEFAULT 0 CHECK (estimated_cost_nanos >= 0),
    cost_source                 TEXT NOT NULL DEFAULT 'none',
    estimate_basis              TEXT,
    price_source                TEXT,
    coverage_status             TEXT NOT NULL DEFAULT 'pending',
    missing_cost_entries        INTEGER NOT NULL DEFAULT 0
                                CHECK (missing_cost_entries >= 0),
    unknown_reason              TEXT,
    origin                      TEXT NOT NULL,
    schema_version              INTEGER NOT NULL DEFAULT 1, root_turn_id TEXT, goal_id TEXT,
    UNIQUE (execution_id, call_index),
    CHECK (completed_at_ms IS NULL OR completed_at_ms >= started_at_ms),
    CHECK (cost_nanos = billed_cost_nanos + estimated_cost_nanos)
);
CREATE TABLE usage_item_metering (
        event_id TEXT NOT NULL, ordinal INTEGER NOT NULL,
        meters_json TEXT NOT NULL, price_snapshot_id TEXT,
        token_usage_known INTEGER NOT NULL CHECK(token_usage_known IN (0,1)),
        PRIMARY KEY(event_id, ordinal),
        FOREIGN KEY(event_id,ordinal) REFERENCES usage_event_items(event_id,ordinal)
            ON DELETE CASCADE,
        FOREIGN KEY(price_snapshot_id) REFERENCES usage_price_snapshots(snapshot_id));
CREATE TABLE usage_meter_observations (
        event_id TEXT NOT NULL, ordinal INTEGER NOT NULL, revision_id TEXT NOT NULL,
        meters_json TEXT NOT NULL, PRIMARY KEY(event_id,ordinal,revision_id),
        FOREIGN KEY(event_id,ordinal,revision_id)
            REFERENCES usage_settlement_revisions(event_id,ordinal,revision_id)
            ON DELETE CASCADE);
CREATE TABLE usage_price_snapshots (
        snapshot_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL);
CREATE TABLE usage_settlement_revisions (
        event_id TEXT NOT NULL, ordinal INTEGER NOT NULL, revision_id TEXT NOT NULL,
        revision_no INTEGER NOT NULL CHECK(revision_no > 0), payload_json TEXT NOT NULL,
        PRIMARY KEY(event_id,ordinal,revision_id), UNIQUE(event_id,ordinal,revision_no),
        FOREIGN KEY(event_id,ordinal) REFERENCES usage_event_items(event_id,ordinal)
            ON DELETE CASCADE);
CREATE INDEX idx_activation_permits_state
ON activation_permits(state, created_at)
;
CREATE INDEX idx_compacted_transcript_session_compaction
ON compacted_transcript_entries(session_id, compaction_id)
;
CREATE INDEX idx_compacted_transcript_session_cursor
ON compacted_transcript_entries(session_id, created_at, original_entry_id, id)
;
CREATE INDEX idx_compacted_transcript_session_id
ON compacted_transcript_entries(session_id)
;
CREATE INDEX idx_compacted_transcript_session_key
ON compacted_transcript_entries(session_key)
;
CREATE INDEX idx_compacted_transcript_session_message
ON compacted_transcript_entries(session_id, message_id, created_at, original_entry_id, id)
;
CREATE INDEX idx_compacted_transcript_title_candidates
ON compacted_transcript_entries(
    session_id, role, content_byte_length, created_at, original_entry_id, id
)
;
CREATE INDEX idx_context_states_key_valid
ON session_context_states(session_key, valid, state_kind, provider)
;
CREATE INDEX idx_context_states_session_id
ON session_context_states(session_id)
;
CREATE INDEX idx_memory_durable_receipts_coverage ON memory_durable_receipts(session_key, session_id, scope, status, coverage_turn_id, coverage_hash, coverage_entry_count);
CREATE INDEX idx_memory_durable_receipts_session ON memory_durable_receipts(session_key, status, created_at);
CREATE INDEX idx_meta_run_steps_status ON "retired_meta_skill_run_steps"(status);
CREATE INDEX idx_meta_runs_name_started ON "retired_meta_skill_runs"(meta_skill_name, started_at_ms DESC);
CREATE INDEX idx_meta_runs_session ON "retired_meta_skill_runs"(session_key, started_at_ms DESC);
CREATE INDEX idx_meta_runs_started ON "retired_meta_skill_runs"(started_at_ms DESC);
CREATE INDEX idx_meta_runs_status_started ON "retired_meta_skill_runs"(status, started_at_ms DESC);
CREATE UNIQUE INDEX idx_session_goals_active_task
    ON session_goals(active_task_id)
    WHERE active_task_id IS NOT NULL
    ;
CREATE INDEX idx_session_goals_status
    ON session_goals(status, updated_at_ms)
    ;
CREATE INDEX idx_session_read_recovery_receipts_session
ON session_read_recovery_receipts(session_key, session_epoch, updated_at)
;
CREATE INDEX idx_sessions_updated_at ON sessions(updated_at);
CREATE INDEX idx_sessions_workspace_id ON sessions(workspace_id)
;
CREATE INDEX idx_summaries_session_id ON session_summaries(session_id);
CREATE INDEX idx_transcript_session_cursor
ON transcript_entries(session_id, created_at, id)
;
CREATE INDEX idx_transcript_session_id ON transcript_entries(session_id);
CREATE INDEX idx_transcript_session_key ON transcript_entries(session_key);
CREATE INDEX idx_transcript_session_message
ON transcript_entries(session_id, message_id, created_at, id)
;
CREATE INDEX idx_transcript_title_candidates
ON transcript_entries(session_id, role, content_byte_length, created_at, id)
;
CREATE INDEX idx_usage_attribution_runs_group
        ON usage_attribution_runs(task_group_id, execution_id);
CREATE INDEX idx_usage_events_agent_completed ON usage_events(agent_id, completed_at_ms, event_id);
CREATE INDEX idx_usage_events_completed ON usage_events(completed_at_ms, event_id);
CREATE INDEX idx_usage_events_goal ON usage_events(goal_id) WHERE goal_id IS NOT NULL;
CREATE INDEX idx_usage_events_session_completed ON usage_events(session_id, completed_at_ms, event_id);
CREATE INDEX idx_usage_events_status_completed ON usage_events(status, completed_at_ms, event_id);
CREATE INDEX idx_usage_events_status_started ON usage_events(status, started_at_ms, event_id);
CREATE UNIQUE INDEX uq_one_awaiting_per_session ON "retired_meta_skill_runs"(session_key) WHERE status = 'awaiting_user';
CREATE TRIGGER prevent_epoch_rollback
BEFORE UPDATE OF epoch ON sessions
WHEN NEW.epoch < OLD.epoch
BEGIN
    SELECT RAISE(ABORT, 'epoch can only increase');
END;
CREATE TRIGGER transcript_fts_ad AFTER DELETE ON transcript_entries BEGIN
    INSERT INTO transcript_fts(transcript_fts, rowid, content)
    VALUES ('delete', old.id, old.content);
END;
CREATE TRIGGER transcript_fts_ai AFTER INSERT ON transcript_entries BEGIN
    INSERT INTO transcript_fts(rowid, content) VALUES (new.id, new.content);
END;
CREATE TRIGGER transcript_fts_au
AFTER UPDATE OF content, id ON transcript_entries
WHEN OLD.id IS NOT NEW.id OR OLD.content IS NOT NEW.content
BEGIN
    INSERT INTO transcript_fts(transcript_fts, rowid, content)
    VALUES ('delete', old.id, old.content);
    INSERT INTO transcript_fts(rowid, content) VALUES (new.id, new.content);
END;
CREATE TRIGGER trg_compacted_transcript_entries_content_revision
                AFTER UPDATE OF content ON compacted_transcript_entries
                WHEN NOT (NEW.content IS OLD.content)
                BEGIN
                    UPDATE compacted_transcript_entries
                    SET content_revision = OLD.content_revision + 1
                    WHERE id = NEW.id;
                END;
CREATE TRIGGER trg_compacted_transcript_entries_details_revision
                AFTER UPDATE OF reasoning_content, tool_calls, turn_context ON compacted_transcript_entries
                WHEN NOT (NEW.reasoning_content IS OLD.reasoning_content)
                  OR NOT (NEW.tool_calls IS OLD.tool_calls)
                  OR NOT (NEW.turn_context IS OLD.turn_context)
                BEGIN
                    UPDATE compacted_transcript_entries
                    SET content_revision = OLD.content_revision + 1
                    WHERE id = NEW.id;
                END;
CREATE TRIGGER trg_transcript_entries_content_revision
                AFTER UPDATE OF content ON transcript_entries
                WHEN NOT (NEW.content IS OLD.content)
                BEGIN
                    UPDATE transcript_entries
                    SET content_revision = OLD.content_revision + 1
                    WHERE id = NEW.id;
                END;
CREATE TRIGGER trg_transcript_entries_details_revision
                AFTER UPDATE OF reasoning_content, tool_calls, turn_context ON transcript_entries
                WHEN NOT (NEW.reasoning_content IS OLD.reasoning_content)
                  OR NOT (NEW.tool_calls IS OLD.tool_calls)
                  OR NOT (NEW.turn_context IS OLD.turn_context)
                BEGIN
                    UPDATE transcript_entries
                    SET content_revision = OLD.content_revision + 1
                    WHERE id = NEW.id;
                END;
CREATE TRIGGER usage_revision_usage_attribution_owners_delete
        AFTER DELETE ON usage_attribution_owners BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_attribution_owners_insert
        AFTER INSERT ON usage_attribution_owners BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_attribution_owners_update
        AFTER UPDATE ON usage_attribution_owners BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_attribution_runs_delete
        AFTER DELETE ON usage_attribution_runs BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_attribution_runs_insert
        AFTER INSERT ON usage_attribution_runs BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_attribution_runs_update
        AFTER UPDATE ON usage_attribution_runs BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_billing_receipt_state_delete
        AFTER DELETE ON usage_billing_receipt_state BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_billing_receipt_state_insert
        AFTER INSERT ON usage_billing_receipt_state BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_billing_receipt_state_update
        AFTER UPDATE ON usage_billing_receipt_state BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_event_items_delete
        AFTER DELETE ON usage_event_items BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_event_items_insert
        AFTER INSERT ON usage_event_items BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_event_items_update
        AFTER UPDATE ON usage_event_items BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_events_delete
        AFTER DELETE ON usage_events BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_events_insert
        AFTER INSERT ON usage_events BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_events_update
        AFTER UPDATE ON usage_events BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_item_billing_receipts_delete
        AFTER DELETE ON usage_item_billing_receipts BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_item_billing_receipts_insert
        AFTER INSERT ON usage_item_billing_receipts BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_item_billing_receipts_update
        AFTER UPDATE ON usage_item_billing_receipts BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_item_metering_delete
        AFTER DELETE ON usage_item_metering BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_item_metering_insert
        AFTER INSERT ON usage_item_metering BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_item_metering_update
        AFTER UPDATE ON usage_item_metering BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_ledger_state_delete
        AFTER DELETE ON usage_ledger_state BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_ledger_state_insert
        AFTER INSERT ON usage_ledger_state BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_ledger_state_update
        AFTER UPDATE ON usage_ledger_state BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_legacy_baselines_delete
        AFTER DELETE ON usage_legacy_baselines BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_legacy_baselines_insert
        AFTER INSERT ON usage_legacy_baselines BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_legacy_baselines_update
        AFTER UPDATE ON usage_legacy_baselines BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_meter_observations_delete
        AFTER DELETE ON usage_meter_observations BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_meter_observations_insert
        AFTER INSERT ON usage_meter_observations BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_meter_observations_update
        AFTER UPDATE ON usage_meter_observations BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_settlement_revisions_delete
        AFTER DELETE ON usage_settlement_revisions BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_settlement_revisions_insert
        AFTER INSERT ON usage_settlement_revisions BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
CREATE TRIGGER usage_revision_usage_settlement_revisions_update
        AFTER UPDATE ON usage_settlement_revisions BEGIN
        UPDATE usage_accounting_state SET revision=revision+1 WHERE singleton=1;
        END;
