#!/usr/bin/env node
// print the doc lines that contain bare (possibly ambiguous) citations, with section context
import fs from 'node:fs';
const doc = fs.readFileSync(process.argv[2] || 'analysis/70-cross-module-flows.md', 'utf8').split(/\r?\n/);
const bases = ['runtime.py','manager.py','agent.py','config.py','app.py','registry.py','websocket.py','main.ts','protocol.py','rpc.ts','jobs.py','orchestrator.py','service.py','errors.py','store.py','engine.py','artifacts.py','schema.py','pyproject.toml','hatch_build.py','loader.py','repository.py','handlers.py','timer.py','contracts.py','contracts/gateway_transport.py','stream_consumer_stage.py','turn_finalizer_stage.py','agent_bootstrap_stage.py','persistence.py','parser.py','stagger.py','delivery.py','heartbeat.py','heartbeat_loop.py','types.py','dispatch.py','finalize.py','visibility.py','chain.py','governance.py','escalation.py','elevation.py','integration.py','mutation_attempts.py','html_anchors.py','lifecycle.py','policy.py','heuristic.py','failures.py','pricing.py','selector.py','anthropic.py','openai.py','squilla_router.py','prompt_cache.py','router_decision_record.py','router_decision_writer.py','usage_accounting.py','usage_ledger.py','cost_rollup.py','storage.py','compaction.py','compaction_lifecycle.py','cache_break_monitor.py','prompt_cache_keepalive.py','event_bridge.py','rpc_chat.py','rpc_sessions.py','rpc_approvals.py','rpc_doctor.py','rpc_sandbox.py','task_runtime.py','turn_ingress.py','channel_dispatch.py','delivery_store.py','approval_queue.py','approval_rpc.py','run_context.py','operation_runtime.py','command_policy.py','file_policy.py','run_mode.py','tools/types.py','boot.py','control_ui.py','config_store.py','paths.py','env.py','migrator.py','transaction.py','session_merge.py','cleanup.py','config_patch.py','locking.py','models.py','engine.py','errors.py','seams.txt','leaf_imports.txt','lfs_check.txt','map_facts.txt','import_graph.txt','module_stats.md','artifact_preview.py','artifact_mutation_recovery.py','artifacts.py','document_editing.py','document_browser.py','artifact_editing.py','tool_results.py','shell.py','filesystem.py','patch.py','code_exec.py','admin.py','sessions.py','plan_control.py','router_control.py','meta_tools.py','submit_tool.py','memory_dream_handler.py','dream_handler.py','reaper.py','ops.py','jobs.py'];
const set = new Set(bases);
const re = /(?:^|[^A-Za-z0-9_./-])([A-Za-z0-9_-]+\.(?:py|ts|tsx|vue|mjs|toml|md|yaml|rb)):\d+/g;
let sec = '';
doc.forEach((line, i) => {
  if (line.startsWith('## ') || line.startsWith('### ')) sec = line.trim();
  let m; re.lastIndex = 0;
  const found = [];
  while ((m = re.exec(line))) if (set.has(m[1])) found.push(m[1]);
  if (found.length) {
    console.log(`--- L${i + 1} [${sec}] bare=${[...new Set(found)].join(',')}`);
    console.log(line.slice(0, 300));
  }
});
