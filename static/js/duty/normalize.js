/* 值班 API 响应的纯数据归一化（Phase 3 从 duty.js 抽出）。
 * 全部函数只依赖入参，不触碰 DOM / 网络 / 模块状态。
 */

export function str(v) {
  return v == null ? '' : String(v);
}

export function num(v) {
  if (v == null || v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
}

/** 时间戳保留数值类型（数值 epoch 不能被 str() 转成字符串，否则 fmtTime 无法识别）。 */
export function timeVal(v) {
  return typeof v === 'number' && Number.isFinite(v) ? v : str(v);
}

/** 列表信封兼容数组 / {items} / {proposals} / {runs} 四种常见形态。 */
export function normalizeList(raw, key) {
  let items = [];
  if (Array.isArray(raw)) items = raw;
  else if (raw && Array.isArray(raw.items)) items = raw.items;
  else if (raw && key && Array.isArray(raw[key])) items = raw[key];
  return {
    items,
    nextCursor: raw && !Array.isArray(raw) ? (raw.next_cursor ?? raw.cursor ?? null) : null,
    total: raw && !Array.isArray(raw) && raw.total != null ? num(raw.total) : null,
  };
}

export function normalizeDuty(d) {
  const schedule = d && d.schedule;
  return {
    id: str(d && d.id),
    recipe: str(d && d.recipe) || 'unknown',
    enabled: !!(d && d.enabled),
    everEnabled: !!(d && (d.ever_enabled ?? d.everEnabled)),
    scope: typeof (d && d.scope) === 'string' ? d.scope : str(d && d.scope && d.scope.path),
    scopeRequired: d && d.scope_required === true
      ? true
      : (d && d.scope_required === false ? false : null),
    schedule: schedule && typeof schedule === 'object'
      ? schedule
      : (typeof schedule === 'string' ? { kind: schedule } : null),
    limits: d && d.limits && typeof d.limits === 'object' ? d.limits : {},
    configVersion: d && d.config_version != null ? d.config_version : (d && d.configVersion != null ? d.configVersion : 0),
  };
}

export function normalizeRuntime(r) {
  const raw = r && typeof r === 'object' ? r : {};
  return {
    paused: !!(raw.paused || raw.state === 'paused' || raw.status === 'paused'),
    queueDepth: num(raw.queue_depth ?? (raw.queue && raw.queue.depth) ?? raw.queued),
    activeRunId: str((raw.active_run && raw.active_run.run_id) ?? raw.active_run_id ?? raw.running_run_id),
    generation: raw.vault_generation ?? raw.generation ?? null,
    model: str(raw.model ?? raw.model_name ?? (raw.provider && raw.provider.model)),
    aiReady: raw.ai_ready ?? raw.model_ready ?? null,
    note: str(raw.note),
  };
}

export function normalizeOverview(raw) {
  const definitions = Array.isArray(raw && raw.definitions) ? raw.definitions : [];
  return {
    definitions: definitions.map(normalizeDuty),
    runtime: normalizeRuntime(raw && (raw.runtime_state || raw.runtime)),
    pendingCount: raw && raw.pending_count != null ? (num(raw.pending_count) || 0) : null,
  };
}

export function normalizeProposalSummary(p) {
  const ops = p && Array.isArray(p.ops) ? p.ops : null;
  const manifest = p && Array.isArray(p.manifest) ? p.manifest : null;
  return {
    id: str(p && (p.proposal_id ?? p.id)),
    runId: str(p && p.run_id),
    dutyId: str(p && p.duty_id),
    recipe: str(p && p.recipe),
    title: str(p && (p.title ?? p.summary)),
    reason: str(p && p.reason),
    version: p && p.version != null ? p.version : null,
    status: str(p && p.status) || 'pending',
    opsCount: num(p && (p.ops_count ?? (ops ? ops.length : null))),
    filesCount: num(p && (p.files_count ?? (manifest ? manifest.length : null))),
    linksAffected: num(p && (p.links_affected ?? p.affected_links ?? p.links_count)),
    createdAt: str(p && p.created_at),
    expiresAt: str(p && p.expires_at),
    hash: str(p && p.proposal_hash),
  };
}

export function normalizeDiff(d) {
  return {
    op: str(d && (d.op ?? d.type)),
    action: str(d && d.action),
    path: str(d && d.path),
    target: str(d && (d.target ?? d.new_path ?? d.to)),
    before: d && typeof d.before === 'string' ? d.before : null,
    after: d && typeof d.after === 'string' ? d.after : null,
    linksAffected: num(d && (d.links_affected ?? d.affected_links ?? d.rewritten_links)),
    note: str(d && d.note),
  };
}

export function normalizeSource(s) {
  if (typeof s === 'string') return { path: s, title: s, snippet: '', kind: '' };
  return {
    path: str(s && s.path),
    title: str(s && s.title) || str(s && s.path),
    snippet: str(s && (s.snippet ?? s.excerpt)),
    kind: str(s && (s.kind ?? s.role)),
  };
}

export function normalizeManifestEntry(m) {
  return {
    path: str(m && m.path),
    exists: m && typeof m.exists === 'boolean' ? m.exists : null,
    role: str(m && m.role),
    sha256: str(m && (m.raw_sha256 ?? m.sha256)),
    mtime: m && m.mtime != null ? m.mtime : null,
  };
}

export function normalizeProposalDetail(raw) {
  const base = normalizeProposalSummary(raw);
  return {
    ...base,
    diffs: Array.isArray(raw && raw.diffs) ? raw.diffs.map(normalizeDiff) : [],
    sources: Array.isArray(raw && raw.sources) ? raw.sources.map(normalizeSource) : [],
    manifest: Array.isArray(raw && raw.manifest) ? raw.manifest.map(normalizeManifestEntry) : [],
    ops: Array.isArray(raw && raw.ops) ? raw.ops : [],
    versionChanged: !!(raw && (raw.version_changed || raw.stale)) || base.status === 'stale',
    staleReason: str(raw && (raw.stale_reason ?? raw.version_note)),
    baseVersion: raw && raw.base_version != null ? raw.base_version : null,
    currentVersion: raw && raw.current_version != null ? raw.current_version : null,
    policy: raw && raw.policy && typeof raw.policy === 'object' ? raw.policy : {},
    freshness: raw && raw.freshness && typeof raw.freshness === 'object' ? raw.freshness : {},
    limits: raw && raw.limits && typeof raw.limits === 'object' ? raw.limits : {},
    modelUsage: raw && raw.model_usage && typeof raw.model_usage === 'object' ? raw.model_usage : {},
    runStatus: str(raw && raw.run_status),
  };
}

export function normalizeRun(r) {
  const summary = r && r.summary && typeof r.summary === 'object' ? r.summary : {};
  return {
    id: str(r && (r.run_id ?? r.id)),
    dutyId: str(r && r.duty_id),
    recipe: str(r && r.recipe),
    status: str(r && r.status) || 'unknown',
    startedAt: timeVal(r && (r.started ?? r.started_at)),
    endedAt: timeVal(r && (r.ended ?? r.ended_at)),
    errorCode: str(r && r.error_code),
    error: str(r && r.error) || str(summary.reason),
    summary,
    modelUsage: r && r.model_usage != null ? r.model_usage : null,
    opsCount: num(r && r.ops_count),
    proposalId: str(r && r.proposal_id),
    trigger: str(r && r.trigger),
  };
}

export function normalizeApplyItem(it) {
  return {
    path: str(it && (it.path ?? it.result_path)),
    op: str(it && it.op),
    status: str(it && it.status) || 'failed',
    error: str(it && it.error),
  };
}

export function normalizeDecision(raw) {
  const failed = Array.isArray(raw && raw.failed_items) ? raw.failed_items : (Array.isArray(raw && raw.failed) ? raw.failed : []);
  const uncertain = Array.isArray(raw && raw.uncertain_items) ? raw.uncertain_items : (Array.isArray(raw && raw.uncertain) ? raw.uncertain : []);
  return {
    status: str(raw && raw.status),
    applied: num(raw && raw.applied) || 0,
    total: num(raw && (raw.total ?? raw.ops_count)),
    failedCount: num(raw && raw.failed_count) ?? failed.length,
    uncertainCount: num(raw && raw.uncertain_count) ?? uncertain.length,
    message: str(raw && raw.message),
    items: failed.map(normalizeApplyItem).concat(uncertain.map(normalizeApplyItem)),
  };
}

