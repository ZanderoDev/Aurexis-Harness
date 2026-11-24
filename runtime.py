"""Bounded observe/act/audit loop. Evidence is conditional, not certification."""
from __future__ import annotations
import asyncio
import hashlib
import json
import os
import shlex
import time
import taskbridge


def successful(results):
    return bool(results) and all(
        not r.get('error') and r.get('exit_code', 0) == 0
        and not r.get('timed_out') and not r.get('status', '').startswith('skipped')
        for r in results)


def _any_action_succeeded(results):
    return any(
        isinstance(r, dict)
        and not r.get('error') and r.get('exit_code', 0) == 0
        and not r.get('timed_out') and not str(r.get('status', '')).startswith('skipped')
        for r in (results or []))


def _crop_iou(a, b):
    if not (isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and len(a) == 4 and len(b) == 4):
        return 0.0
    inter_w = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    inter_h = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = inter_w * inter_h
    if inter <= 0:
        return 0.0
    area_a = max(0, a[2] - a[0]) * max(0, a[3] - a[1])
    area_b = max(0, b[2] - b[0]) * max(0, b[3] - b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def _normalize_outputs(outputs):
    """Strip volatile metadata (e.g. mtime_ns) so only content/size/existence changes count."""
    normalized = []
    for row in (outputs or []):
        if not isinstance(row, dict):
            continue
        item = {k: row[k] for k in ('path', 'size', 'sha256', 'regular', 'missing') if k in row}
        normalized.append(item)
    normalized.sort(key=lambda r: str(r.get('path', '')))
    return normalized


class ProgressTracker:
    """Heuristic cost guard, not proof that model-authored facts are correct."""
    def __init__(self, warn_after=6, stop_after=12, max_repeated=4, max_soft_resets=4, max_visual_resets=4):
        self.warn_after = max(2, int(warn_after))
        raw_stop = int(stop_after)
        self.stop_enabled = raw_stop > 0
        self.stop_after = max(self.warn_after + 1, raw_stop) if self.stop_enabled else 0
        self.max_repeated = max(3, int(max_repeated))
        self.max_soft_resets = max(1, int(max_soft_resets))
        self.max_visual_resets = max(1, int(max_visual_resets))
        self.initialized = False
        self.previous_observation = None
        self.seen_soft_signatures = set()
        self.seen_output_signatures = set()
        self.max_completed_checks = 0
        self.seen_visuals = set()
        self.seen_pages = set()
        self.seen_crops_by_page = {}
        self.stagnant = 0
        self.repeated = 0
        self.soft_resets_since_hard = 0
        self.visual_resets_since_hard = 0
        self.turns_since_hard = 0
        self.hard_stop_after = self.stop_after + self.max_soft_resets

    def observe(self, plan, results, snapshot, outputs):
        snapshot = snapshot if isinstance(snapshot, dict) else {}
        completed = [item for item in snapshot.get('checklist', [])
                     if isinstance(item, dict) and (item.get('completed') is True
                     or str(item.get('status', '')).lower() in ('done', 'complete', 'completed', 'pass'))]
        completed_count = max(len(completed), int(snapshot.get('checklist_completed_count') or 0))
        norm_outputs = _normalize_outputs(outputs)
        outputs_sig = hashlib.sha256(json.dumps(norm_outputs, sort_keys=True, default=str).encode()).hexdigest()
        soft_payload = {'facts': snapshot.get('facts', {}), 'constraints': snapshot.get('constraints', {})}
        soft_sig = hashlib.sha256(json.dumps(soft_payload, sort_keys=True, default=str).encode()).hexdigest()

        new_visual = False
        new_page = False
        observations = []
        for row in (results or []):
            if not isinstance(row, dict):
                continue
            visuals = ([row['visual_input']] if isinstance(row.get('visual_input'), dict) else [])
            visuals += [v for v in row.get('visual_inputs', []) if isinstance(v, dict)]
            visual_sigs = []
            for visual in visuals:
                sig = {k: visual.get(k) for k in ('source', 'source_sha256', 'page', 'crop')}
                visual_sigs.append(sig)
                if row.get('error'):
                    continue
                key = json.dumps(sig, sort_keys=True)
                page_key = (visual.get('source_sha256') or visual.get('source'), visual.get('page', 1))
                crop = visual.get('crop')
                prior_crops = self.seen_crops_by_page.get(page_key, [])
                high_overlap = (
                    isinstance(crop, (list, tuple)) and len(crop) == 4
                    and any(_crop_iou(crop, prev) > 0.85 for prev in prior_crops)
                )
                if page_key not in self.seen_pages:
                    self.seen_pages.add(page_key)
                    new_page = True
                if key not in self.seen_visuals and not high_overlap:
                    self.seen_visuals.add(key)
                    if isinstance(crop, (list, tuple)) and len(crop) == 4:
                        self.seen_crops_by_page[page_key] = prior_crops + [list(crop)]
                    new_visual = True
            obs = {k: row[k] for k in ('kind', 'error', 'exit_code', 'output', 'content', 'path') if k in row}
            if visual_sigs:
                obs['visuals'] = visual_sigs
            observations.append(obs)
        observation = hashlib.sha256(json.dumps(observations, sort_keys=True, default=str).encode()).hexdigest()

        if not self.initialized:
            self.initialized = True
            self.seen_soft_signatures.add(soft_sig)
            self.seen_output_signatures.add(outputs_sig)
            self.max_completed_checks = completed_count
            self.previous_observation = observation
            return {'stagnant_turns': 0, 'repeated_observation_turns': 0,
                    'soft_resets_since_hard': 0, 'turns_since_hard': 0, 'warning': None, 'stop': False}

        has_real_output = any(not r.get('missing') and r.get('size', 0) > 0 for r in norm_outputs)
        outputs_changed = has_real_output and (outputs_sig not in self.seen_output_signatures)
        completed_grew = completed_count > self.max_completed_checks
        hard_changed = outputs_changed or completed_grew

        soft_changed = soft_sig not in self.seen_soft_signatures
        self.seen_soft_signatures.add(soft_sig)
        self.seen_output_signatures.add(outputs_sig)
        if completed_grew:
            self.max_completed_checks = completed_count

        progress_reset = False
        if hard_changed:
            self.soft_resets_since_hard = 0
            self.visual_resets_since_hard = 0
            self.turns_since_hard = 0
            progress_reset = True
        elif new_page:
            # Reading a never-before-seen document page is bounded by total page count, not infinite crop space.
            progress_reset = True
        else:
            self.turns_since_hard += 1
            if new_visual and self.visual_resets_since_hard < self.max_visual_resets and self.soft_resets_since_hard < self.max_soft_resets:
                self.visual_resets_since_hard += 1
                self.soft_resets_since_hard += 1
                progress_reset = True
            elif soft_changed and self.soft_resets_since_hard < self.max_soft_resets:
                self.soft_resets_since_hard += 1
                progress_reset = True

        self.stagnant = 0 if progress_reset else self.stagnant + 1
        self.repeated = self.repeated + 1 if (not progress_reset and observation == self.previous_observation) else 0
        self.previous_observation = observation

        warning = None
        if self.stagnant >= self.warn_after or self.repeated >= 3 or self.turns_since_hard >= self.warn_after + self.max_soft_resets:
            warning = ('No verified output-file content changes or new completed requirements for several turns '
                       '(or repeated identical observations). STOP repeating view_image crops on already-read sheets or searching '
                       'for absent specifications. Record any genuinely missing external contract as an explicit '
                       'unresolved limitation in state_patch.constraints, immediately write and run a supported '
                       'baseline deliverable on disk, then audit it independently.')
        should_stop = self.stop_enabled and (
            self.stagnant >= self.stop_after
            or self.repeated >= self.max_repeated
            or self.turns_since_hard >= self.hard_stop_after
        )
        return {'stagnant_turns': self.stagnant, 'repeated_observation_turns': self.repeated,
                'soft_resets_since_hard': self.soft_resets_since_hard,
                'turns_since_hard': self.turns_since_hard,
                'warning': warning, 'stop': should_stop}


def audit_diagnostics(audit, required):
    report = audit.get('report') or {}
    rows = report.get('checks', []) if isinstance(report, dict) else []
    rows = rows if isinstance(rows, list) else []
    ids = [name for row in rows if isinstance(row, dict) and isinstance(name := row.get('id'), str)]
    return {'missing_ids': sorted(set(required) - set(ids)),
            'unexpected_ids': sorted(set(ids) - set(required)),
            'duplicate_ids': sorted({name for name in ids if ids.count(name) > 1}),
            'nonpassing_ids': [row.get('id') for row in rows if isinstance(row, dict)
                               and (row.get('status') != 'pass' or not row.get('evidence'))],
            'note': 'Diagnostics only: all original audit and integrity gates remain required.'}


def incomplete_final(session, reason):
    previous = str(getattr(session, 'final_message', '') or '').strip()
    message = 'INCOMPLETE: ' + reason + '. Completion audit has not passed.'
    if previous:
        message += '\nLast model report (not a completion certificate): ' + previous
    session.final_message = message
    return message


OUTPUT_PROGRESS_SCRIPT = r'''
import hashlib,json,os,stat,sys
paths=json.loads(sys.argv[1])
workdir=sys.argv[2] if len(sys.argv)>2 else ''
targets=list(paths)
if not targets and workdir and os.path.isdir(workdir):
    skip={'.git','__pycache__','.venv','node_modules','tests','verifier','graders','artifacts','reference_solutions'}
    found=[]
    for base,dirs,names in os.walk(workdir):
        dirs[:]=[d for d in sorted(dirs) if d not in skip]
        for name in sorted(names):
            low=name.lower()
            if name.startswith('.') or low.endswith(('.tmp','.bak','.log','.pyc')) or low.startswith(('tmp_','scratch_')):
                continue
            p=os.path.join(base,name)
            if not os.path.islink(p) and os.path.isfile(p):
                found.append(p)
            if len(found)>=20:
                break
        if len(found)>=20:
            break
    targets=found
rows=[]
for path in targets[:20]:
    try:
        s=os.stat(path,follow_symlinks=False)
        is_reg=stat.S_ISREG(s.st_mode)
        digest=None
        if is_reg and s.st_size<=104857600:
            h=hashlib.sha256()
            with open(path,'rb') as f:
                for b in iter(lambda:f.read(1048576),b''): h.update(b)
            digest=h.hexdigest()
        rows.append({'path':path,'size':s.st_size,'sha256':digest,'regular':is_reg})
    except OSError:
        rows.append({'path':path,'missing':True})
print(json.dumps(rows,sort_keys=True))
'''


async def output_progress(session, paths):
    workdir = str(getattr(session, 'workdir', '') or '')
    if not paths and not workdir:
        return []
    if not hasattr(session, 'exec'):
        return []
    try:
        command = (
            'python3 -c ' + shlex.quote(OUTPUT_PROGRESS_SCRIPT)
            + ' ' + shlex.quote(json.dumps(paths[:20]))
            + ' ' + shlex.quote(workdir)
        )
        result = await session.exec(command, timeout_sec=10)
        if result.get('exit_code') == 0 and not result.get('truncated'):
            rows = json.loads(result.get('output', ''))
            return rows if isinstance(rows, list) else []
    except (asyncio.CancelledError, taskbridge.Cancelled):
        raise
    except Exception:
        pass
    return []


def audit_passes(report, required):
    if not isinstance(report, dict) or not required:
        return False
    rows = report.get('checks')
    if not isinstance(rows, list):
        return False
    ids = [r.get('id') for r in rows if isinstance(r, dict)]
    return (all(isinstance(x, str) for x in ids)
            and len(ids) == len(rows) == len(set(ids))
            and set(ids) == set(required)
            and all(r.get('status') == 'pass' and r.get('evidence') for r in rows))


INTEGRITY_SCRIPT = r'''
import hashlib,json,os,sys,zipfile
paths=json.loads(sys.argv[1]); rows=[]
for p in paths:
    r={'path':p,'ok':False}
    try:
        if os.path.islink(p) or not os.path.isfile(p): raise ValueError('not a regular non-symlink file')
        size=os.path.getsize(p)
        if size == 0: raise ValueError('empty file')
        if size > 1073741824: raise ValueError('deliverable exceeds 1 GiB')
        h=hashlib.sha256()
        with open(p,'rb') as f:
            for b in iter(lambda:f.read(1048576),b''): h.update(b)
        if p.lower().endswith(('.zip','.xlsx','.xlsm','.docx','.pptx')):
            with zipfile.ZipFile(p) as z:
                bad=z.testzip()
                if bad: raise ValueError('bad archive member: '+bad)
        r.update(ok=True,size=size,sha256=h.hexdigest())
    except Exception as e: r['error']=str(e)
    rows.append(r)
print(json.dumps({'files':rows,'ok':bool(rows) and all(r['ok'] for r in rows)}))
'''


def audit_nonfailing_indeterminate(report, required):
    if not isinstance(report, dict) or not required:
        return False
    rows = report.get('checks')
    if not isinstance(rows, list):
        return False
    ids = [r.get('id') for r in rows if isinstance(r, dict)]
    if not (all(isinstance(x, str) for x in ids)
            and len(ids) == len(rows) == len(set(ids))
            and set(ids) == set(required)):
        return False
    statuses = [r.get('status') for r in rows]
    return (all(s in ('pass', 'indeterminate') and r.get('evidence') for s, r in zip(statuses, rows))
            and 'indeterminate' in statuses)


def _indeterminate_signature(audit):
    """Stable signature for non-failing indeterminate audits: ignores volatile evidence text (e.g. timings)."""
    files = sorted(
        (
            (f.get('path'), f.get('size'), f.get('sha256'))
            for f in ((audit.get('files') or {}).get('files') or [])
            if isinstance(f, dict)
        ),
        key=lambda x: str(x[0]),
    )
    checks = sorted(
        (
            (c.get('id'), c.get('status'))
            for c in ((audit.get('report') or {}).get('checks') or [])
            if isinstance(c, dict)
        ),
        key=lambda x: str(x[0]),
    )
    return hashlib.sha256(
        json.dumps({'files': files, 'checks': checks}, sort_keys=True).encode()
    ).hexdigest()


async def integrity(session, paths, timeout_sec=60):
    if not paths:
        return {'ok': False, 'error': 'No declared deliverable paths'}
    cmd = 'python3 -c ' + shlex.quote(INTEGRITY_SCRIPT) + ' ' + shlex.quote(json.dumps(paths))
    result = await session.exec(cmd, timeout_sec=max(10, min(60, int(timeout_sec))))
    if result.get('exit_code') != 0 or result.get('timed_out') or result.get('truncated'):
        return {'ok': False, 'error': 'Integrity probe failed'}
    try:
        return json.loads(result.get('output', ''))
    except ValueError:
        return {'ok': False, 'error': 'Invalid integrity probe response'}


def _extract_audit_json(output):
    text = (output or '').strip()
    if not text:
        return {}
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    # DockerExecutor folds stderr into stdout (2>&1); scan lines from bottom for JSON object
    for line in reversed(text.splitlines()):
        s = line.strip()
        if s.startswith('{') and s.endswith('}'):
            try:
                obj = json.loads(s)
                if isinstance(obj, dict) and 'checks' in obj:
                    return obj
            except ValueError:
                continue
    # Fallback: decode last balanced JSON object containing "checks"
    dec = json.JSONDecoder()
    for idx in range(len(text) - 1, -1, -1):
        if text[idx] == '{':
            try:
                obj, _ = dec.raw_decode(text[idx:])
                if isinstance(obj, dict) and 'checks' in obj:
                    return obj
            except ValueError:
                continue
    return {}


async def run_audit(session, command, required, paths, timeout_sec=120):
    """Audit observes actual artifacts; reject a script that changes them."""
    total_budget = max(30, min(240, int(timeout_sec)))
    probe_timeout = max(10, min(60, total_budget // 4))
    cmd_timeout = max(15, min(120, total_budget - 2 * probe_timeout))
    before = await integrity(session, paths, timeout_sec=probe_timeout)
    if not before.get('ok'):
        return {'ok': False, 'integrity': before}
    if not isinstance(command, str) or not command.strip() or not required:
        return {'ok': False, 'error': 'Missing audit command or requirement register'}
    wrapped = f"cd -- {shlex.quote(session.workdir)} && {command}"
    result = await session.exec(wrapped, timeout_sec=cmd_timeout)
    after = await integrity(session, paths, timeout_sec=probe_timeout)
    report = _extract_audit_json(result.get('output', ''))
    failure_reasons = []
    if not successful([result]):
        failure_reasons.append(
            f"audit_command_failed(exit_code={result.get('exit_code')}, error={result.get('error')}, timed_out={result.get('timed_out')})"
        )
    if result.get('truncated'):
        failure_reasons.append('audit_output_truncated')
    if before != after:
        failure_reasons.append('deliverable_modified_by_audit_command')
    if not report:
        failure_reasons.append('missing_or_invalid_audit_json')
    base_ok = successful([result]) and not result.get('truncated') and before == after
    ok = base_ok and audit_passes(report, required)
    indet = (not ok) and base_ok and audit_nonfailing_indeterminate(report, required)
    out = {'ok': ok, 'nonfailing_indeterminate': indet, 'report': report, 'files': after,
           'scope': 'Conditional on model-authored requirements and audit correctness'}
    if failure_reasons:
        out['failure_reasons'] = failure_reasons
    return out


def _merge_deliverable_paths(existing, declared, last_outputs, workdir, resolver):
    """Preserve existing on-disk deliverables monotonically while allowing missing typo paths to be corrected."""
    resolved = [resolver(workdir, p) for p in declared if isinstance(p, str) and p.strip()]
    if not resolved:
        return existing
    missing_paths = {row.get('path') for row in (last_outputs or []) if isinstance(row, dict) and row.get('missing')}
    kept = [p for p in existing if p not in missing_paths]
    return sorted(set(kept + resolved))



def _build_awareness_signal(turn, started, left, reserve, paths, actual_outputs, progress_status, turns_with_outputs):
    """Non-stopping self-awareness & precision reflection signal for unbounded-turn runs."""
    elapsed = max(0.0, time.monotonic() - started)
    has_nonempty_output = any(not r.get('missing') and r.get('size', 0) > 0 for r in (actual_outputs or []))
    notes = []
    mode = 'normal'

    if left is not None and left <= max(reserve * 4, 900):
        mode = 'convergence_priority'
        notes.append(
            f'Time-convergence notice: ~{int(left)}s left (elapsed {int(elapsed)}s). '
            'Stop low-value exploration, lock a verified G=1 baseline deliverable on disk, and run audit_command.'
        )

    if not has_nonempty_output and turn >= 20 and (turn == 20 or turn % 15 == 0 or turn == 50):
        mode = 'milestone_reflection' if mode == 'normal' else mode
        notes.append(
            f'Self-awareness checkpoint (turn {turn}, elapsed {int(elapsed)}s): no non-empty deliverable file on disk yet. '
            'You are NOT being stopped — take a deliberate pause in phase_summary to verify: '
            '(1) whether any critical project file/email/revision is still unread, '
            '(2) whether your current approach is converging, and '
            '(3) the smallest concrete step to write and verify a G=1 baseline deliverable.'
        )
    elif has_nonempty_output and turns_with_outputs >= 10 and turns_with_outputs % 10 == 0:
        notes.append(
            f'Precision checkpoint (turn {turn}): deliverables have existed on disk for {turns_with_outputs} turns without a passing audit. '
            'Run constraint_gate / audit_command to verify G=1 before further optimization.'
        )

    if progress_status.get('warning'):
        notes.append(progress_status['warning'])

    return {
        'turn': turn,
        'unbounded_turn_mode': True,
        'mode': mode,
        'elapsed_sec': round(elapsed, 1),
        'remaining_sec': int(left) if left is not None else None,
        'has_deliverable_on_disk': has_nonempty_output,
        'notes': notes,
    }



def _compact_history_item(item, idx):
    brief_res = []
    for r in (item.get('results') or []):
        if not isinstance(r, dict):
            continue
        b = {'kind': r.get('kind')}
        if r.get('path'):
            b['path'] = r['path']
        if r.get('purpose'):
            b['purpose'] = str(r['purpose'])[:120]
        if r.get('exit_code') is not None:
            b['exit_code'] = r['exit_code']
        if r.get('error'):
            b['error'] = str(r['error'])[:200]
        brief_res.append(b)
    compact_item = {
        'turn': item.get('turn', idx),
        'summary': item.get('summary'),
        'actions_brief': brief_res,
    }
    if item.get('audit'):
        compact_item['audit_ok'] = bool(item['audit'].get('ok'))
    return compact_item


def _format_context_history(history, full_recent=12, max_chars=160000):
    """Preserves full detail for recent rounds AND compact summaries for ALL earlier rounds (turn 0..N).
    If serialized size exceeds max_chars, compacts older full rounds down to 4 before dropping early summaries."""
    if not history:
        return []
    total = len(history)

    def _build(keep_full):
        split = max(0, total - keep_full)
        return [
            item if idx >= split else _compact_history_item(item, idx)
            for idx, item in enumerate(history)
        ]

    keep = max(4, int(full_recent))
    out = _build(keep)
    while keep > 4 and len(json.dumps(out, ensure_ascii=False, default=str)) > max_chars:
        keep -= 2
        out = _build(max(4, keep))
    while len(out) > 4 and len(json.dumps(out, ensure_ascii=False, default=str)) > max_chars:
        out.pop(0)
    return out


def _select_thinking_effort(turn, awareness, has_visuals, had_errors, near_commit):
    """Optional adaptive thinking_level for Gemini 3.8 Flash when ADAPTIVE_THINKING=1."""
    if str(os.getenv('ADAPTIVE_THINKING', '0')).strip().lower() not in ('1', 'true', 'yes', 'on'):
        return None
    mode = (awareness or {}).get('mode', 'normal')
    if turn == 0 or has_visuals or had_errors or near_commit or mode != 'normal':
        return 'high'
    return 'medium'


def _parse_max_turns(raw_val):
    """Returns None for unbounded turns (0 / empty / unlimited), or a positive int cap."""
    text = str(raw_val or '').strip().lower()
    if not text or text in ('0', 'none', 'unlimited', 'inf'):
        return None
    val = int(text)
    return None if val <= 0 else val


async def solve(session, api):
    started = time.monotonic()
    session.final_message = 'Work started; no deliverable has yet been verified.'
    session._final_is_summary = True
    max_turns = _parse_max_turns(os.getenv('MAX_AGENT_TURNS', '0'))
    reserve = max(30, int(os.getenv('COMMIT_RESERVE_SEC', '120')))
    raw_mfa = int(os.getenv('MAX_FAILED_AUDITS', '0'))
    max_failed_audits = None if raw_mfa <= 0 else max(2, raw_mfa)
    raw_miaf = int(os.getenv('MAX_IDENTICAL_AUDIT_FAILURES', '0'))
    max_identical_audit_failures = None if raw_miaf <= 0 else max(2, raw_miaf)
    raw_mfas = int(os.getenv('MAX_FAILED_ACTION_STREAK', '0'))
    max_failed_action_streak = None if raw_mfas <= 0 else max(3, raw_mfas)
    history, paths, required = [], [], []
    last_actual_outputs = []
    no_progress, all_failed_streak, last_indet_sig = 0, 0, None
    failed_audits, identical_audit_streak, last_failed_audit_sig = 0, 0, None
    turns_with_outputs = 0
    last_audit_command = None
    truncation_streak = 0
    tracker = ProgressTracker(
        int(os.getenv('STALL_WARN_TURNS', '8')),
        int(os.getenv('STALL_STOP_TURNS', '0')),
        int(os.getenv('STALL_REPEAT_STOP_TURNS', '4')),
        int(os.getenv('STALL_MAX_SOFT_RESETS', '10')),
        int(os.getenv('STALL_MAX_VISUAL_RESETS', '10')),
    )
    progress_status = {}
    try:
        manifest = await api.build_manifest(session)
        catalog, clients = await api.discover_mcp(session)
        executor = api.StreamExecutor(session)
        ledger_path = f'/tmp/edt_state_{id(session)}_{os.getpid()}.json'
        ledger = api.PersistentStateLedger(ledger_path)
        prefix = api.make_prefix(session, manifest, catalog, cache_mark=executor.cache_mark)
        turn = 0
        while max_turns is None or turn < max_turns:
            left = session.time_left()
            if left is not None and left <= reserve:
                break
            awareness = _build_awareness_signal(
                turn, started, left, reserve, paths, last_actual_outputs, progress_status, turns_with_outputs
            )
            full_recent = max(3, int(os.getenv('RECENT_ROUNDS_FULL', '12')))
            max_hist_chars = max(20000, int(os.getenv('MAX_HISTORY_CHARS', '160000')))
            non_retryable_cls = getattr(api, '_NonRetryableModelError', None)
            has_pending_vis = bool(getattr(session, '_pending_visual_inputs', None))
            had_prev_err = bool(history and any(
                isinstance(r, dict) and (r.get('error') or r.get('exit_code') not in (None, 0))
                for r in (history[-1].get('results') or [])
            ))
            near_commit = bool(paths and turns_with_outputs > 0)
            effort_override = _select_thinking_effort(turn, awareness, has_pending_vis, had_prev_err, near_commit)
            phase_kwargs = {'reserve_sec': reserve, 'started_monotonic': started, 'state_ledger': ledger}
            if effort_override is not None:
                phase_kwargs['effort_override'] = effort_override
            try:
                plan = await api.phase_call(
                    executor, prefix, 'observe_act_verify',
                    {'turn': turn, 'recent_rounds': _format_context_history(history, full_recent=full_recent, max_chars=max_hist_chars),
                     'progress_guard': progress_status,
                     'awareness_signal': awareness,
                     'deliverable_paths': paths, 'required_check_ids': required,
                     'instruction': 'Advance the checklist using observations. Read unknown inputs before computing. '
                     'For drawings/scans use view_image to send actual pixels, not ASCII/OCR detours. '
                     'Record source-backed extracted values in state_patch and declare output paths early. '
                     'Batch only actions whose inputs are already known. Do not repeat successful discovery. '
                     'When ready, supply audit_command: a read-only independent script printing ONLY JSON '
                     '{"checks":[{"id":"...","status":"pass|fail|indeterminate","evidence":"..."}]}. '
                     'Declare required_check_ids covering ALL task requirements, not only easy checks. '
                     'Readiness never substitutes for executing and observing the audit.'},
                    **phase_kwargs)
                truncation_streak = 0
            except Exception as phase_exc:
                if non_retryable_cls is not None and isinstance(phase_exc, non_retryable_cls):
                    truncation_streak += 1
                    await session.log(f'Turn {turn} model output truncated ({truncation_streak}/3): {phase_exc}')
                    if truncation_streak >= 3:
                        raise
                    history.append({
                        'turn': turn,
                        'summary': 'Previous response was truncated at max_completion_tokens; split large scripts/files into smaller <file_write> chunks and keep JSON concise.',
                        'results': [{'kind': 'model_output', 'error': str(phase_exc)}],
                    })
                    turn += 1
                    continue
                raise
            declared = plan.get('deliverable_paths')
            if isinstance(declared, list):
                paths = _merge_deliverable_paths(
                    paths, declared, last_actual_outputs, session.workdir, api.resolve_container_path
                )
            checks = plan.get('required_check_ids')
            if isinstance(checks, list):
                required = sorted(set(required + [x for x in checks if isinstance(x, str) and x.strip()]))
            results = await api.run_actions(session, clients, plan.get('actions') or [],
                                            label=f'turn_{turn}', reserve_sec=reserve)
            ledger.record_round(f'turn_{turn}', plan, results)
            actual_outputs = await output_progress(session, paths)
            last_actual_outputs = actual_outputs
            if any(not r.get('missing') and r.get('size', 0) > 0 for r in actual_outputs):
                turns_with_outputs += 1
            else:
                turns_with_outputs = 0
            if isinstance(plan.get('audit_command'), str) and plan.get('audit_command').strip():
                last_audit_command = plan.get('audit_command').strip()
            snap_fn = getattr(api, 'snapshot_lkg', None)
            if callable(snap_fn) and (not results or successful(results)) and paths and actual_outputs and all(
                not r.get('missing') and r.get('size', 0) > 0 for r in actual_outputs
            ):
                await snap_fn(session, paths)
            progress_status = tracker.observe(plan, results, ledger.compact_snapshot(), actual_outputs)
            ledger.patch({'progress_guard': progress_status})
            if progress_status.get('warning'):
                await session.log('Progress guard: ' + progress_status['warning'])
            item = {'turn': turn, 'summary': plan.get('phase_summary'), 'results': results,
                    'progress_guard': progress_status}
            history.append(item)
            if plan.get('ready_to_commit') and results and not successful(results):
                item['audit'] = {
                    'ok': False,
                    'error': 'Skipped audit: one or more actions in this turn failed; resolve action errors before committing.',
                }
                ledger.patch({'last_audit': {'turn': turn, **item['audit']}})
            if plan.get('ready_to_commit') and (not results or successful(results)):
                left = session.time_left()
                if left is None or left > reserve + 30:
                    audit_budget = 240 if left is None else min(240, max(30, int(left - reserve)))
                    audit_cmd = plan.get('audit_command') or last_audit_command
                    audit = await run_audit(
                        session, audit_cmd, required, paths, timeout_sec=audit_budget
                    )
                    item['audit'] = audit
                    if not audit['ok']:
                        audit['diagnostics'] = audit_diagnostics(audit, required)
                        await session.log('Audit not passed: ' + json.dumps(audit['diagnostics'], sort_keys=True))
                    ledger.patch({'last_audit': {
                        'turn': turn,
                        'ok': bool(audit.get('ok')),
                        'nonfailing_indeterminate': bool(audit.get('nonfailing_indeterminate')),
                        'error': audit.get('error'),
                        'failure_reasons': audit.get('failure_reasons'),
                        'diagnostics': audit.get('diagnostics'),
                    }})
                    if audit['ok']:
                        await session.log('Integrity and declared audit passed; not external certification.')
                        return session.final_message
                    if audit.get('nonfailing_indeterminate'):
                        indet_sig = _indeterminate_signature(audit)
                        if indet_sig == last_indet_sig:
                            await session.log('Consecutive identical non-failing indeterminate audit; stopping cleanly.')
                            return incomplete_final(session, 'Consecutive indeterminate audits; no verified completion')
                        last_indet_sig = indet_sig
                    else:
                        last_indet_sig = None
                    failed_audits += 1
                    fail_sig = hashlib.sha256(json.dumps({
                        'diagnostics': audit.get('diagnostics'),
                        'error': audit.get('error'),
                        'integrity': audit.get('integrity'),
                    }, sort_keys=True, default=str).encode()).hexdigest()
                    if fail_sig == last_failed_audit_sig:
                        identical_audit_streak += 1
                    else:
                        identical_audit_streak = 1
                        last_failed_audit_sig = fail_sig
                    if ((max_failed_audits is not None and failed_audits >= max_failed_audits) or (max_identical_audit_failures is not None and identical_audit_streak >= max_identical_audit_failures)):
                        await session.log('Stopping after repeated audit failures; preserving partial deliverables.')
                        return incomplete_final(session, 'Repeated audit failures exceeded budget')
                else:
                    item['audit'] = {'ok': False, 'error': 'Skipped audit: remaining time below reserve+30s'}
            no_progress = no_progress + 1 if not results else 0
            all_failed_streak = all_failed_streak + 1 if (results and not _any_action_succeeded(results)) else 0
            if (progress_status['stop'] or (tracker.stop_enabled and no_progress >= 3) or (max_failed_action_streak is not None and all_failed_streak >= max_failed_action_streak)):
                await session.log('Stopping unproductive work; preserving partial deliverables, not claiming completion.')
                return incomplete_final(session, 'Repeated work without verified progress')
            turn += 1
        await session.log('Stopped at turn/time budget; completion audit not passed.')
        return incomplete_final(session, 'Stopped at turn/time budget')
    except (asyncio.CancelledError, api.taskbridge.Cancelled):
        return incomplete_final(session, 'Task cancelled; partial deliverables preserved')
    except Exception as exc:
        await session.log(f'Preserving partial work after {type(exc).__name__}: {exc}')
        return incomplete_final(session, f'Stopped after {type(exc).__name__}: {exc}')
    finally:
        restore_fn = getattr(api, 'restore_lkg_if_missing', None)
        if callable(restore_fn) and paths:
            try:
                await restore_fn(session, paths)
            except Exception:
                pass
        try:
            if 'ledger_path' in locals() and os.path.exists(ledger_path):
                os.unlink(ledger_path)
        except OSError:
            pass
