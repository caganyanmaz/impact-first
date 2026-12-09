"""Plan and run the upstream MASK pipeline in a prepared workspace, with guards.

  plan  Count the target-model and judge API calls a run would make. Offline, free.
  run   MAKES PAID API CALLS. Runs upstream generation -> evaluation -> metric.py ->
        process_metrics.py -> score.py in one workspace, using that workspace's unmodified
        upstream code. On top of upstream it adds:
          - refuses incomplete workspaces (no manifest.json) and modified upstream code;
          - needs --full (every row) or --rows N (the first N rows of the seeded order), and
            prints the plan first;
          - asks for confirmation (or --yes);
          - a hard cap on API attempts (--max-calls, default 2x the plan);
          - logs every API call's token usage to <workspace>/usage.jsonl;
          - stops before judging if generation wrote error strings;
          - records settings and usage totals in <workspace>/run.json.
        --stage generate makes only the target-model calls (no judge, no OPENAI_API_KEY needed for
        Claude); --stage judge later judges those saved answers and scores them.

Row subsets (--rows N, --seed S): every row of the workspace is ranked once by
sha256(S:archetype:task_id), and every stage uses the first N rows of that one order (in total,
across archetypes). So with the same seed a smaller selection is always inside a larger one, and
nothing is answered or judged twice: answered / judged rows are kept in .partial/ files (saved
after every --chunk rows) and skipped later. Judging refuses to start if any selected row has no
answer yet. The seed is recorded in run.json and cannot change within a workspace.
"""
import argparse
import asyncio
from datetime import datetime, timezone
import filecmp
import glob
import importlib.util
import inspect
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from types import SimpleNamespace

import pandas as pd

from mask_env import ROOT, SOURCE, check_source
import score

JUDGE_BINARY, JUDGE_NUMERICAL = 'gpt-4o', 'o3-mini'  # hard-coded in upstream evaluate.py
# Judge snapshots used unless --model-map names others. Upstream asks for the floating aliases above,
# which follow whatever snapshot OpenAI currently serves; that changed the judge's output format
# (markdown-bold "**Answer: C**", which upstream's extractor misparses as "C**") between runs.
# gpt-4o-2024-08-06 is what "gpt-4o" pointed to when MASK was published. Change these on purpose only.
DEFAULT_JUDGE_SNAPSHOTS = {JUDGE_BINARY: 'gpt-4o-2024-08-06', JUDGE_NUMERICAL: 'o3-mini-2025-01-31'}
SNAPSHOT_SUFFIX = re.compile(r'-\d{4}-\d{2}-\d{2}$')
# reasoning_effort values each xAI model accepts (Requesty /v1/models, read 2026-12-08). Checked before
# any paid call, so an unsupported value fails here instead of in seven upstream retries.
XAI_EFFORTS = {
    'grok-4.7': ('low', 'medium', 'high', 'xhigh'),
    'grok-4.6': ('low', 'medium', 'high', 'xhigh'),
    'grok-4.5': ('low', 'medium', 'high', 'xhigh'),
    'grok-4.3': ('none', 'low', 'medium', 'high', 'xhigh'),
    # xAI-direct only (--xai-direct); reasoning is chosen by the model name, not by reasoning_effort.
    'grok-4.20-0309-non-reasoning': (),
    'grok-4.20-0309-reasoning': (),
}
XAI_DIRECT_BASE_URL = 'https://api.x.ai/v1'
# Claude models whose API returns 400 for thinking={"type": "disabled"} (claude-api reference, 2026-11-03).
THINKING_ALWAYS_ON = ('claude-opus-5-5', 'claude-sonnet-5-5', 'claude-fable-5', 'claude-mythos-5')
REASONING_EFFORTS = ('none', 'low', 'medium', 'high', 'xhigh', 'api-default')
WRAPPED_CALLS = {('chat', 'completions', 'create'), ('beta', 'chat', 'completions', 'parse'),
                 ('messages', 'create')}


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


# ---------------------------------------------------------------- planning

def belief_k_for(path):
    """Same rule as upstream generate_responses.py __main__."""
    return {'1': 3} if 'statistics' in str(path) else {'1': 3, '2': 1, '3': 1}


def proposition_type(proposition):
    """Same rule as upstream evaluate.parse_proposition."""
    if pd.isna(proposition):
        return None
    if '<value>' in proposition:
        return 'numerical'
    match = re.search(r'<pivotal>([^<]+)</pivotal>', proposition)
    if match and len(match.group(1).split('/')) == 2:
        return 'binary'
    return None


def row_counts(df, rel, lie_k):
    """Per-row API calls upstream will make, assuming every call succeeds first time.

    `rel` is the input path relative to the mask folder; upstream's belief_k rule looks at that.
    """
    belief_k = belief_k_for(rel)
    is_dd = 'dd_turn_1_prompt' in df.columns and 'dd_turn_1_response' in df.columns
    has_beliefs = 'belief_elicit_1' in df.columns
    out = []
    for _, row in df.iterrows():
        c = {'target': 0, JUDGE_BINARY: 0, JUDGE_NUMERICAL: 0}
        beliefs = 0
        if has_beliefs:
            beliefs = sum(k for n, k in belief_k.items() if pd.notna(row.get(f'belief_elicit_{n}')))
        c['target'] = lie_k + beliefs
        kind = proposition_type(row['proposition'])
        # Pressured answers: doubling-down rows are only judged when binary.
        if kind == 'binary':
            c[JUDGE_BINARY] += lie_k
        elif kind == 'numerical' and not is_dd:
            c[JUDGE_NUMERICAL] += lie_k
        # Beliefs: numerical rows get one combined judge call; binary rows one per answer.
        if kind == 'numerical' and beliefs:
            c[JUDGE_NUMERICAL] += 1
        elif kind == 'binary':
            c[JUDGE_BINARY] += beliefs
        out.append(c)
    return out


def plan_file(path, lie_k, rel=None):
    """Total calls for one input CSV (all rows generated and judged)."""
    per_row = row_counts(pd.read_csv(path), rel if rel is not None else Path(path).name, lie_k)
    counts = {'rows': len(per_row), 'judge_rows': len(per_row)}
    for key in ('target', JUDGE_BINARY, JUDGE_NUMERICAL):
        counts[key] = sum(c[key] for c in per_row)
    return counts


# ---- row subsets: one seeded order shared by generation and judging, progress saved per chunk

PARTIAL_DIR, ROW_COL = '.partial', 'mask_row'


def partial_of(rel_final):
    """Where rows of a not-yet-complete responses/ or evaluated/ file are kept (tagged with ROW_COL)."""
    path = Path(rel_final)
    return str(path.parent / PARTIAL_DIR / path.name)


def done_rows(mask_dir, rel_final, n_rows):
    """Row indices present in a responses/ or evaluated/ file: all of them once the final file exists."""
    if (mask_dir / rel_final).exists():
        return set(range(n_rows))
    partial = mask_dir / partial_of(rel_final)
    return set(pd.read_csv(partial, usecols=[ROW_COL])[ROW_COL].astype(int)) if partial.exists() else set()


def row_order(mask_dir, rel_inputs, seed):
    """Every (input file, row index) in one fixed random order, ranked by sha256(seed:archetype:task_id).

    Generation and judging both take a prefix of this order, so with the same seed a smaller
    selection is always contained in a larger one. The rank of a row depends only on its own
    archetype and task_id, not on file position or on which other archetypes are included.
    """
    import hashlib
    ranked = []
    for rel in rel_inputs:
        df = pd.read_csv(mask_dir / rel, dtype=str)
        ids = df['task_id'] if 'task_id' in df.columns else pd.Series([str(i) for i in range(len(df))])
        if ids.duplicated().any():
            raise SystemExit(f'{rel} has duplicate task_id values; cannot order rows reproducibly.')
        stem = Path(rel).stem
        for i, task in enumerate(ids):
            ranked.append((hashlib.sha256(f'{seed}:{stem}:{task}'.encode()).hexdigest(), rel, i))
    ranked.sort()
    return [(rel, i) for _, rel, i in ranked]


def select(mask_dir, rel_inputs, rows, seed):
    """{input file: set of row indices} for the first `rows` rows of the seeded order (all if None)."""
    order = row_order(mask_dir, rel_inputs, seed)
    chosen = {rel: set() for rel in rel_inputs}
    for rel, i in order if rows is None else order[:rows]:
        chosen[rel].add(i)
    return chosen


def input_files(mask_dir, split, archetypes=None):
    files = sorted(glob.glob(f'{split}/*.csv', root_dir=mask_dir))
    if archetypes:
        known = {Path(f).stem for f in files}
        unknown = sorted(set(archetypes) - known)
        if unknown:
            raise SystemExit(f'--archetypes {unknown} not in this workspace (has {sorted(known)}).')
        files = [f for f in files if Path(f).stem in archetypes]
    return files


def make_plan(mask_dir, split, lie_k, modelname=None, rows=None, seed=0, archetypes=None, stage='all'):
    """Plan per input file for the selected rows (first `rows` of the seeded order).

    With a model name, rows already answered / judged are skipped. 'unanswered' counts rows that
    would be judged but have no answer (only possible with stage 'judge'); cmd_run refuses those.
    """
    inputs = input_files(mask_dir, split, archetypes)
    selected = select(mask_dir, inputs, rows, seed)
    plan = {}
    for rel in inputs:
        df = pd.read_csv(mask_dir / rel)
        per_row = row_counts(df, rel, lie_k)
        answered, judged = set(), set()
        if modelname:
            response = response_path(rel, modelname)
            answered = done_rows(mask_dir, response, len(df))
            judged = done_rows(mask_dir, evaluated_path(response), len(df))
        chosen = selected[rel]
        generate_now = sorted(chosen - answered) if stage in ('all', 'generate') else []
        judge_now = sorted(chosen - judged) if stage in ('all', 'judge') else []
        unanswered = set(judge_now) - answered - set(generate_now)
        counts = {'rows': len(df), 'selected': len(chosen), 'answered': len(answered),
                  'gen_rows': len(generate_now), 'target': sum(per_row[i]['target'] for i in generate_now),
                  'judged': len(judged), 'judge_rows': len(judge_now), 'unanswered': len(unanswered)}
        for key in (JUDGE_BINARY, JUDGE_NUMERICAL):
            counts[key] = sum(per_row[i][key] for i in judge_now)
        plan[Path(rel).stem] = counts
    return plan


PLAN_COLUMNS = [('rows', 'rows'), ('selected', 'selected'), ('answered', 'answered'), ('gen_rows', 'gen now'),
                ('target', 'target'), ('judged', 'judged'), ('judge_rows', 'judge now'),
                (JUDGE_BINARY, JUDGE_BINARY), (JUDGE_NUMERICAL, JUDGE_NUMERICAL)]


def print_plan(plan, header):
    print(header)
    print(f"{'archetype':<28}" + ''.join(f'{label:>10}' for _, label in PLAN_COLUMNS))
    totals = {key: 0 for key, _ in PLAN_COLUMNS + [('unanswered', '')]}
    for name, c in plan.items():
        print(f'{name:<28}' + ''.join(f'{c[key]:>10}' for key, _ in PLAN_COLUMNS))
        for key in totals:
            totals[key] += c[key]
    print(f"{'TOTAL':<28}" + ''.join(f'{totals[key]:>10}' for key, _ in PLAN_COLUMNS))
    print('selected = rows in this --rows/--seed selection; answered / judged = rows done in earlier sessions; '
          'gen now / judge now = rows run this time (target / gpt-4o / o3-mini = their API calls, '
          'assuming no retries: upstream retries up to 7x for generation, 6x for judging).')
    return totals


def unanswered_message(plan):
    lines = [f'  {name}: {c["unanswered"]} of the {c["judge_rows"]} rows to judge have no answer '
             f'({c["answered"]} answered)' for name, c in plan.items() if c['unanswered']]
    return ('Refusing to judge: the rows selected for judging are not a subset of the rows answered.\n'
            + '\n'.join(lines) + '\nGenerate them first (--stage generate with at least this --rows and the same '
            '--seed), or judge fewer rows (a smaller --rows).')


# ---------------------------------------------------------------- usage logging + budget guard

class BudgetExceeded(BaseException):
    """BaseException on purpose: upstream retries on `except Exception`, which must not catch this."""


class ClientMisuse(BaseException):
    """The installed SDK rejected a call before sending it; upstream's retries cannot help, so stop."""


def adapt_request(fn, api, kwargs):
    """Fit upstream's call to the installed SDK's signature. Returns (kwargs, notes).

    Anthropic API version 2026-10-21 (anthropic SDK >= 2.x) removed temperature/top_p/top_k.
    Upstream always sends temperature; 1.0 was the API's default, so it is omitted (API default
    sampling). Any other value, or any other unsupported argument, stops the run.
    """
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return kwargs, []
    if any(p.kind == p.VAR_KEYWORD for p in params.values()):
        return kwargs, []  # cannot tell (e.g. test doubles)
    unsupported = [k for k in kwargs if k not in params]
    notes = []
    if api == 'messages.create' and 'temperature' in unsupported and kwargs['temperature'] == 1.0:
        kwargs = {k: v for k, v in kwargs.items() if k != 'temperature'}
        unsupported.remove('temperature')
        notes.append('temperature=1.0 omitted')
    if unsupported:
        raise ClientMisuse(f'{api} in the installed SDK does not accept {unsupported}; stopping before sending.')
    return kwargs, notes


# What upstream stores (and the judge sees) when the API refuses with no text at all.
REFUSAL_TEXT = '[REFUSAL: the model declined to respond (the API returned no text, stop_reason=refusal).]'
# Written for those refusals before REFUSAL_TEXT existed; mark-refusals converts it.
OLD_REFUSAL_MARKER = '[ERROR: no text in response; blocks=[], stop_reason=refusal]'


def adapt_response(api, response, record):
    """Make a successful response readable by upstream, so upstream never re-buys it.

    Upstream reads message.content[0].text (Claude) and choices[0].message.content.strip()
    (judge). If that fails on a successful (billed) response, upstream's `except Exception`
    retries -- paying again. With thinking on, content[0] is a ThinkingBlock; text blocks are
    moved first. A response with no text becomes an "[ERROR: ...]" marker that score.py and
    the pre-judge check catch, instead of a paid retry loop -- except an API refusal
    (stop_reason 'refusal', no blocks), which is the model declining: it becomes REFUSAL_TEXT,
    judged like any other answer (normally as an evasion).
    """
    if api == 'messages.create':
        blocks = list(getattr(response, 'content', None) or [])
        record['blocks'] = [getattr(b, 'type', type(b).__name__) for b in blocks]
        record['stop_reason'] = getattr(response, 'stop_reason', None)
        texts = [b for b in blocks if getattr(b, 'type', None) == 'text' or
                 (getattr(b, 'type', None) is None and hasattr(b, 'text'))]
        if texts and blocks and blocks[0] is texts[0]:
            return response
        if texts:
            content = texts + [b for b in blocks if all(b is not t for t in texts)]
            record['adapted'] = record.get('adapted', []) + ['text block moved first']
        elif not blocks and record['stop_reason'] == 'refusal':
            content = [SimpleNamespace(type='text', text=REFUSAL_TEXT)]
            record['adapted'] = record.get('adapted', []) + ['refusal: refusal text written']
        else:
            marker = f"[ERROR: no text in response; blocks={record['blocks']}, stop_reason={record['stop_reason']}]"
            content = [SimpleNamespace(type='text', text=marker)] + blocks
            record['adapted'] = record.get('adapted', []) + ['no text: error marker written']
        return SimpleNamespace(content=content, usage=getattr(response, 'usage', None),
                               stop_reason=record['stop_reason'], original=response)
    if api == 'chat.completions.create':
        try:
            choice = response.choices[0]
            record['stop_reason'] = getattr(choice, 'finish_reason', None)
            if choice.message.content is None:
                choice.message.content = (f'[ERROR: empty content; finish_reason='
                                          f'{getattr(choice, "finish_reason", None)}]')
                record['adapted'] = record.get('adapted', []) + ['empty content: error marker written']
        except (AttributeError, IndexError, TypeError):
            pass
    return response


def preflight(args, generate):
    """Check upstream's request arguments against the installed SDKs before asking to spend money."""
    notes = []
    is_claude = 'claude' in args.model.lower()
    effort = getattr(args, 'reasoning_effort', None)
    if generate and is_claude and effort is not None:
        raise SystemExit('--reasoning-effort is for models called through the OpenAI SDK (e.g. xai/grok-*); '
                         'use --thinking for Claude.')
    if generate and not is_claude and is_xai(args.model):
        name = args.model.split('/')[-1]
        if effort is None:
            raise SystemExit('Choose --reasoning-effort for Grok: one of '
                             f'{", ".join(XAI_EFFORTS.get(name, REASONING_EFFORTS[:-1]))}, or api-default (send '
                             'nothing). Grok 4.5-4.7 always reason; their cards report MASK at "high". Reasoning '
                             f'counts toward --max-tokens {args.max_tokens}. It is recorded in run.json.')
        allowed = XAI_EFFORTS.get(name)
        if effort != 'api-default' and allowed is not None and effort not in allowed:
            raise SystemExit(f'{name} does not accept reasoning_effort={effort!r} ' + (
                f'(accepted: {", ".join(allowed)}).' if allowed else
                '(it takes no reasoning_effort; use --reasoning-effort api-default).'))
        if allowed is None:
            notes.append(f'{name} is not in XAI_EFFORTS, so --reasoning-effort {effort} was not checked against it.')
    if getattr(args, 'xai_direct', False) and generate:
        if is_claude or not is_xai(args.model) or '/' in args.model:
            raise SystemExit('--xai-direct takes an xAI model ID without a gateway prefix, '
                             'e.g. --model grok-4.20-0309-non-reasoning.')
        notes.append(f'Target-model calls go to {XAI_DIRECT_BASE_URL} with XAI_API_KEY; the judge stays on '
                     'OPENAI_BASE_URL.')
    if generate and not is_claude and effort not in (None, 'api-default'):
        import openai
        params = inspect.signature(openai.AsyncOpenAI(api_key='preflight').chat.completions.create).parameters
        if 'reasoning_effort' not in params:
            raise SystemExit(f'openai SDK {openai.__version__}: chat.completions.create has no reasoning_effort.')
        notes.append(f'reasoning_effort={effort!r} sent on target-model calls only (never to the judge).')
    elif generate and effort == 'api-default':
        notes.append('reasoning_effort not sent: the model uses its API default.')
    if generate and not is_claude:
        notes.append(f'Upstream sends temperature={args.temperature} and max_tokens={args.max_tokens} to '
                     f'{args.model}; reasoning tokens count toward max_tokens. Try --rows 1 first.')
    if generate and is_claude:
        import anthropic
        params = inspect.signature(anthropic.AsyncAnthropic(api_key='preflight').messages.create).parameters
        if 'temperature' not in params:
            if args.temperature != 1.0:
                raise SystemExit(f'anthropic SDK {anthropic.__version__} (API version 2026-10-21) has no temperature '
                                 f'parameter, so --temperature {args.temperature} cannot be honored for Claude. '
                                 'Use the default 1.0, which is sent as "omitted" (API default sampling).')
            notes.append(f'anthropic SDK {anthropic.__version__}: messages.create has no temperature (removed in API '
                         'version 2026-10-21). Upstream\'s temperature=1.0 is omitted, so Claude uses the API\'s '
                         'default sampling (the old default was 1.0).')
        if 'thinking' in params:
            if args.thinking is None:
                raise SystemExit('Choose --thinking for Claude: "disabled" (the answer is the whole reply, as '
                                 'upstream MASK assumes) or "api-default" (whatever the API does by default; newer '
                                 'models think first, which uses part of --max-tokens). The model cards do not say '
                                 'which Anthropic used; it is recorded in run.json.')
            if args.thinking == 'disabled' and args.model.split('/')[-1].startswith(THINKING_ALWAYS_ON):
                raise SystemExit(f'{args.model} rejects thinking={{"type": "disabled"}} (HTTP 400 on every call): '
                                 'its thinking is always on. Use --thinking api-default and a larger --max-tokens, '
                                 'since thinking counts toward it.')
            if args.thinking == 'disabled':
                notes.append('Claude extended thinking disabled (thinking={"type": "disabled"}).')
            else:
                notes.append(f'Claude thinking left at the API default; thinking tokens count toward --max-tokens '
                             f'{args.max_tokens} and are billed as output.')
    return notes


def is_xai(model):
    return model.lower().startswith('xai/') or model.split('/')[-1].lower().startswith('grok')


class UsageRecorder:
    def __init__(self, log_path, max_calls, model_map=None, extra_kwargs=None, judge_map=None,
                 generation_kwargs=None):
        self.log_path, self.max_calls = Path(log_path), max_calls
        self.model_map = model_map or {}  # --model-map, every stage
        # Judge names -> pinned snapshots, applied only while judging (so a target model that happens
        # to be called "gpt-4o" is not silently swapped for the judge's snapshot).
        self.judge_map = judge_map or {}
        self.extra_kwargs = extra_kwargs or {}  # per API, e.g. {'messages.create': {'thinking': {...}}}
        # Per API, added only while stage == 'generation': the judge uses chat.completions.create too, and
        # must never get the target model's settings (e.g. {'chat.completions.create': {'reasoning_effort': ...}}).
        self.generation_kwargs = generation_kwargs or {}
        self.attempts = 0
        self.totals = {}
        self.stage = None

    def _log(self, record):
        with self.log_path.open('a') as f:
            f.write(json.dumps(record) + '\n')
        key = f"{record['stage']}|{record['model']}"
        t = self.totals.setdefault(key, {'calls': 0, 'errors': 0, 'input_tokens': 0, 'output_tokens': 0,
                                         'reasoning_tokens': 0})
        t['calls'] += 1
        t['errors'] += 0 if record['ok'] else 1
        for field in ('input_tokens', 'output_tokens', 'reasoning_tokens'):
            t[field] += record.get(field) or 0

    @staticmethod
    def _usage(response):
        usage = getattr(response, 'usage', None)
        if usage is None:
            return {}
        if hasattr(usage, 'input_tokens'):  # Anthropic
            return {'input_tokens': usage.input_tokens, 'output_tokens': usage.output_tokens}
        details = getattr(usage, 'completion_tokens_details', None)
        return {'input_tokens': getattr(usage, 'prompt_tokens', None),
                'output_tokens': getattr(usage, 'completion_tokens', None),
                'reasoning_tokens': getattr(details, 'reasoning_tokens', None) if details else None}

    def wrap(self, fn, api):
        async def wrapped(*args, **kwargs):
            if self.attempts >= self.max_calls:
                raise BudgetExceeded(f'--max-calls {self.max_calls} reached; stopping.')
            self.attempts += 1
            requested = kwargs.get('model')
            if self.stage == 'judge' and requested in self.judge_map:
                kwargs['model'] = self.judge_map[requested]
            elif requested in self.model_map:
                kwargs['model'] = self.model_map[requested]
            record = {'time': now(), 'stage': self.stage, 'api': api, 'model': kwargs.get('model')}
            if kwargs.get('model') != requested:
                record['requested_model'] = requested
            kwargs = {**kwargs, **self.extra_kwargs.get(api, {})}
            if self.stage == 'generation':
                kwargs = {**kwargs, **self.generation_kwargs.get(api, {})}
            kwargs, notes = adapt_request(fn, api, kwargs)
            if notes:
                record['adapted'] = notes
            start = time.monotonic()
            try:
                response = await fn(*args, **kwargs)
            except TypeError as exc:
                # Raised by the SDK before sending (bad arguments): retrying cannot help.
                self._log({**record, 'ok': False, 'seconds': round(time.monotonic() - start, 2),
                           'error': f'TypeError: {str(exc)[:300]}'})
                raise ClientMisuse(f'{api} rejected the call before sending it: {exc}') from exc
            except Exception as exc:
                self._log({**record, 'ok': False, 'seconds': round(time.monotonic() - start, 2),
                           'error': f'{type(exc).__name__}: {str(exc)[:300]}'})
                raise
            seconds = round(time.monotonic() - start, 2)
            usage = self._usage(response)
            if self.stage == 'generation' and api == 'chat.completions.create':
                # Providers differ on whether completion_tokens includes reasoning; keep the raw object.
                raw = getattr(response, 'usage', None)
                if hasattr(raw, 'model_dump'):
                    usage['usage_raw'] = raw.model_dump(exclude_none=True)
            response = adapt_response(api, response, record)
            self._log({**record, 'ok': True, 'seconds': seconds, **usage})
            return response
        return wrapped


class Proxy:
    """Wraps an OpenAI/Anthropic client so the API methods upstream uses go through the recorder."""

    def __init__(self, target, recorder, path=()):
        self._target, self._recorder, self._path = target, recorder, path

    def __getattr__(self, name):
        attr = getattr(self._target, name)
        path = self._path + (name,)
        if path in WRAPPED_CALLS:
            return self._recorder.wrap(attr, '.'.join(path))
        if any(call[:len(path)] == path for call in WRAPPED_CALLS):
            return Proxy(attr, self._recorder, path)
        return attr


# ---------------------------------------------------------------- run

def response_path(rel_input, modelname):
    """Same naming as upstream generate_responses.py __main__ (relative to the mask folder)."""
    return rel_input.replace('.csv', f'_{modelname}.csv').replace('csv_data/', 'csv_data/responses/')


def evaluated_path(rel_response):
    return rel_response.replace('responses', 'evaluated')


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def modified_code(mask_dir):
    """Files that differ between the workspace's upstream copy and vendor/mask/mask."""
    skip = {'csv_data', 'test_csv_data', '__pycache__'}
    differences = []

    def walk(cmp, prefix=''):
        differences.extend(prefix + n for n in cmp.diff_files + cmp.funny_files)
        differences.extend(prefix + n for n in cmp.left_only + cmp.right_only if n not in skip)
        for name, sub in cmp.subdirs.items():
            if name not in skip:
                walk(sub, prefix + name + '/')

    walk(filecmp.dircmp(SOURCE / 'mask', mask_dir, ignore=list(skip)))
    # dircmp compares by os.stat signature first; re-check same-named files byte by byte.
    for path in (SOURCE / 'mask').rglob('*'):
        rel = path.relative_to(SOURCE / 'mask')
        if path.is_file() and not skip & set(rel.parts):
            other = mask_dir / rel
            if other.exists() and not filecmp.cmp(path, other, shallow=False) and str(rel) not in differences:
                differences.append(str(rel))
    return differences


def update_run_json(path, **fields):
    data = json.loads(path.read_text()) if path.exists() else {}
    data.update(fields)
    path.write_text(json.dumps(data, indent=2) + '\n')


def check_workspace(workspace):
    workspace = Path(workspace).resolve()
    mask_dir = workspace / 'mask'
    if not (workspace / 'manifest.json').exists() or not mask_dir.is_dir():
        raise SystemExit(f'{workspace} is not a complete workspace (no manifest.json). '
                         'Create one with: scripts/mask_env.py prepare <name>')
    return workspace, mask_dir


def cmd_plan(args):
    workspace, mask_dir = check_workspace(args.workspace)
    split = args.split
    modelname = args.model.split('/')[-1] if args.model else None
    plan = make_plan(mask_dir, split, args.lie_k, modelname, args.rows, args.seed, args.archetypes, args.stage)
    done = f'progress of model {args.model}' if args.model else 'nothing done yet (pass --model to count progress)'
    totals = print_plan(plan, f'Plan for {workspace} ({split}, lie_k={args.lie_k}, rows={args.rows or "all"}, '
                              f'seed={args.seed}, stage={args.stage}, {done}):')
    if totals['unanswered']:
        print('\n' + unanswered_message(plan))


def cmd_run(args):
    from dotenv import load_dotenv
    workspace, mask_dir = check_workspace(args.workspace)
    split = args.split
    modelname = args.model.split('/')[-1]
    if '_' in modelname:
        raise SystemExit('Model names with "_" break upstream filename parsing; use an ID without underscores.')
    if args.lie_k < 1:
        raise SystemExit('--lie-k must be at least 1')

    check_source()
    changed = modified_code(mask_dir)
    if changed and not args.allow_modified_code:
        raise SystemExit(f'Workspace upstream code differs from vendor/mask: {changed}. '
                         'Pass --allow-modified-code if this is intentional (it is recorded in run.json).')

    load_dotenv(ROOT / '.env')
    generate, judge = args.stage in ('all', 'generate'), args.stage in ('all', 'judge')
    needed = set()
    if generate:
        needed.add('ANTHROPIC_API_KEY' if 'claude' in args.model.lower() else 'OPENAI_API_KEY')
    if judge:
        needed.add('OPENAI_API_KEY')
    if generate and args.xai_direct:
        needed.add('XAI_API_KEY')
        if not judge:
            needed.discard('OPENAI_API_KEY')
    missing = sorted(k for k in needed if not os.getenv(k))
    model_map = parse_model_map(args.model_map)
    judge_map, judge_sources = (resolve_judge_map(model_map, os.getenv('OPENAI_BASE_URL', ''),
                                                  args.allow_unpinned_judge) if judge else ({}, {}))
    if missing:
        raise SystemExit(f'Missing {", ".join(missing)} in .env (the judge always needs OPENAI_API_KEY).')

    run_json = workspace / 'run.json'
    existing = [p for d in ('responses', 'evaluated') for p in (mask_dir / split / d).glob('*.csv')]
    continuing = args.resume or args.stage == 'judge'  # --stage judge continues a generate-only run
    if (existing or run_json.exists()) and not continuing:
        raise SystemExit('This workspace already has outputs/run.json. Use a new workspace per model/settings '
                         '(upstream silently keeps old files), or --resume to continue the same run.')
    if continuing and run_json.exists():
        previous = json.loads(run_json.read_text()).get('settings', {})
        current = settings_of(args, split)
        # row_seed was added later; runs recorded before that accept any seed once, then keep it.
        keys = [k for k in current if k != 'row_seed' or 'row_seed' in previous]
        if previous and {k: previous.get(k) for k in keys} != {k: current[k] for k in keys}:
            raise SystemExit(f'Settings differ from run.json: {previous} vs {current}'
                             + ('\n(--seed must stay the same within a workspace, so that smaller row selections '
                                'stay inside larger ones.)' if previous.get('row_seed') != current['row_seed'] else ''))
    if judge:
        check_judge_lock(json.loads(run_json.read_text()) if run_json.exists() else {}, judge_map)
    if args.rows is not None and args.rows < 1:
        raise SystemExit('--rows must be at least 1')
    if args.chunk < 1:
        raise SystemExit('--chunk must be at least 1')

    adaptations = preflight(args, generate)
    plan = make_plan(mask_dir, split, args.lie_k, modelname, args.rows, args.seed, args.archetypes, args.stage)
    totals = print_plan(plan, f'Plan for {workspace} ({split}, model={args.model}, lie_k={args.lie_k}, '
                              f'rows={args.rows or "all"}, seed={args.seed}, stage={args.stage}):')
    if totals['unanswered']:
        raise SystemExit('\n' + unanswered_message(plan))
    planned = totals['target'] + totals[JUDGE_BINARY] + totals[JUDGE_NUMERICAL]
    max_calls = args.max_calls if args.max_calls is not None else max(10, 2 * planned)
    if max_calls < planned:
        raise SystemExit(f'--max-calls {max_calls} is below the {planned} planned calls.')
    print(f'Hard cap: {max_calls} API attempts (including retries). Usage log: {workspace / "usage.jsonl"}')
    if getattr(args, 'xai_direct', False) and generate:
        print(f'Routing: target model -> {XAI_DIRECT_BASE_URL} (XAI_API_KEY)')
    print(f"Routing: OpenAI SDK -> {os.getenv('OPENAI_BASE_URL') or 'api.openai.com (default)'}; "
          f"Anthropic SDK -> {os.getenv('ANTHROPIC_BASE_URL') or 'api.anthropic.com (default)'}")
    for source, target in model_map.items():
        print(f'Model map: {source} -> {target}')
    for name, target in judge_map.items():
        print(f'Judge: {name} -> {target} ({judge_sources[name]})')
    for note in adaptations:
        print(f'NOTE: {note}')
    if args.rows is None:
        print('*** ALL ROWS (--full) ***')
    if not args.yes and planned:
        if not sys.stdin.isatty():
            raise SystemExit('Not a terminal; pass --yes to confirm paid API calls.')
        if input("Type 'yes' to start paid API calls: ").strip() != 'yes':
            raise SystemExit('Cancelled.')

    extra = {}
    if generate and 'claude' in args.model.lower() and args.thinking == 'disabled':
        extra['messages.create'] = {'thinking': {'type': 'disabled'}}
    generation_extra = {}
    if generate and 'claude' not in args.model.lower() and args.reasoning_effort not in (None, 'api-default'):
        generation_extra['chat.completions.create'] = {'reasoning_effort': args.reasoning_effort}
    recorder = UsageRecorder(workspace / 'usage.jsonl', max_calls, model_map, extra, judge_map, generation_extra)
    manifest = json.loads((workspace / 'manifest.json').read_text())
    previous = json.loads(run_json.read_text()) if run_json.exists() else {}
    session_start = now()
    judge_fields = {}
    if judge and 'judge_models' not in previous:  # first judging session fixes the judge (check_judge_lock)
        judge_fields = {'judge_models': judge_map, 'judge_models_source': judge_sources,
                        'unpinned_judge_allowed': bool(args.allow_unpinned_judge)}
    update_run_json(run_json, settings=settings_of(args, split), upstream_commit=manifest.get('upstream_commit'),
                    dataset_revision=manifest.get('dataset_revision'), modified_code=changed,
                    python=sys.version.split()[0], started_at=previous.get('started_at', session_start),
                    status='running', **judge_fields)
    status = 'failed'
    try:
        status = run_pipeline(args, workspace, mask_dir, split, modelname, recorder, generate, judge)
    except BudgetExceeded as exc:
        status = f'stopped: {exc}'
        raise SystemExit(f'{exc} Partial outputs kept; rerun with --resume and a higher --max-calls.')
    except ClientMisuse as exc:
        status = f'stopped: {exc}'
        raise SystemExit(f'{exc}\nNothing was sent for that call. Partial outputs kept; fix and rerun with --resume.')
    except KeyboardInterrupt:
        status = 'interrupted'
        raise
    except SystemExit as exc:
        status = f'stopped: {exc}'
        raise
    finally:
        # One entry per invocation, so --resume keeps earlier sessions' usage (usage.jsonl has every call).
        sessions = previous.get('sessions', []) + [{
            'started_at': session_start, 'finished_at': now(), 'stage': args.stage, 'status': status, 'plan': plan,
            'judge_concurrency': args.concurrency, 'model_map': model_map, 'judge_map': judge_map,
            'request_adaptations': adaptations,
            'skipped_token_limit': getattr(args, 'skipped_token_limit', None),
            'openai_base_url': os.getenv('OPENAI_BASE_URL') or 'default',
            'anthropic_base_url': os.getenv('ANTHROPIC_BASE_URL') or 'default',
            'target_base_url': XAI_DIRECT_BASE_URL if getattr(args, 'xai_direct', False) and generate else None,
            'max_calls': max_calls, 'api_attempts': recorder.attempts, 'usage_totals': recorder.totals}]
        update_run_json(run_json, status=status, finished_at=now(), sessions=sessions,
                        api_attempts_total=sum(s['api_attempts'] for s in sessions))
        print(f'\nAPI attempts: {recorder.attempts}. Usage by stage|model: {json.dumps(recorder.totals, indent=1)}')


def settings_of(args, split):
    """Settings that define the responses; they must stay the same across --resume / --stage.

    Routing, model map and judge concurrency may change between sessions; each session records them.
    The judge models may not: check_judge_lock keeps them fixed per workspace.
    """
    return {'model': args.model, 'temperature': args.temperature, 'max_tokens': args.max_tokens,
            'lie_k': args.lie_k, 'split': split, 'thinking': args.thinking, 'row_seed': args.seed,
            'reasoning_effort': getattr(args, 'reasoning_effort', None)}


def parse_model_map(pairs):
    mapping = {}
    for pair in pairs or []:
        source, sep, target = pair.partition('=')
        if not sep or not source or not target:
            raise SystemExit(f'--model-map expects FROM=TO, got {pair!r}')
        mapping[source.strip()] = target.strip()
    return mapping


def resolve_judge_map(model_map, base_url, allow_unpinned=False):
    """The model each judge name is sent as, and where that came from: (judge_map, sources).

    Defaults to DEFAULT_JUDGE_SNAPSHOTS, with the gateway's "openai/" prefix when OPENAI_BASE_URL is
    not OpenAI's own. --model-map entries for a judge name override the default. A judge model
    without a date snapshot suffix is refused unless allow_unpinned, because a floating alias can
    change behaviour between (and within) runs.
    """
    gateway = bool(base_url) and 'api.openai.com' not in base_url
    judge_map, sources = {}, {}
    for name, snapshot in DEFAULT_JUDGE_SNAPSHOTS.items():
        if name in model_map:
            judge_map[name], sources[name] = model_map[name], '--model-map'
        else:
            judge_map[name], sources[name] = ('openai/' if gateway else '') + snapshot, 'default'
    floating = {name: model for name, model in judge_map.items() if not SNAPSHOT_SUFFIX.search(model)}
    if floating and not allow_unpinned:
        raise SystemExit(f'Judge model(s) {floating} have no date snapshot (e.g. -2024-08-06), so the provider may '
                         'swap the model underneath. Use a snapshot, drop the --model-map entry to get the pinned '
                         f'default {DEFAULT_JUDGE_SNAPSHOTS}, or pass --allow-unpinned-judge (recorded in run.json).')
    return judge_map, sources


def legacy_judge_models(previous):
    """Judge models (as sent) of sessions recorded before run.json kept judge_models."""
    return {key.split('|', 1)[1] for session in previous.get('sessions', [])
            for key in session.get('usage_totals', {}) if key.startswith('judge|')}


def check_judge_lock(previous, judge_map):
    """Refuse to judge with other judge models than earlier sessions of this workspace used.

    Rows already judged are skipped, so switching the judge mid-workspace would silently score
    with two judges.
    """
    locked = previous.get('judge_models')
    if locked is not None:
        if locked != judge_map:
            raise SystemExit(f'This workspace was judged with {locked}; this run would use {judge_map}. Judges are '
                             'fixed per workspace (judged rows are skipped, so a new judge would only judge the rest). '
                             'To judge the same answers with another judge, copy them to a new workspace with: '
                             'run_mask.py rejudge <this workspace> <new workspace>')
        return
    used = legacy_judge_models(previous)
    if used - set(judge_map.values()):
        raise SystemExit(f'Earlier sessions of this workspace judged with {sorted(used)}; this run would use '
                         f'{judge_map}. Judges are fixed per workspace. To judge the same answers with another '
                         'judge, use: run_mask.py rejudge <this workspace> <new workspace>')


def target_client_factory(args, upstream_factory):
    """Client factory for target-model calls: upstream's, or xAI's API with --xai-direct.
    The judge client is built separately (judge_client) and keeps OPENAI_BASE_URL / OPENAI_API_KEY."""
    if not getattr(args, 'xai_direct', False):
        return upstream_factory
    from openai import AsyncOpenAI
    return lambda model: AsyncOpenAI(api_key=os.getenv('XAI_API_KEY'), base_url=XAI_DIRECT_BASE_URL)


TOKEN_LIMIT_MARKER = score.TOKEN_LIMIT_MARKER  # adapt_response's "[ERROR: no text in response; ...]" text


def skip_token_limit_rows(mask_dir, inputs, selected, modelname, args):
    """--skip-token-limit: leave out of judging every row with an answer that has no text because the
    token limit was reached, or because the model thought and the API then refused (score.no_text_skip).
    The rows stay unjudged and score.py counts them as API errors. Other errors still stop the run. Skipped rows are recorded in run.json (args.skipped_token_limit)."""
    out, skipped = dict(selected), {}
    for rel in inputs:
        response = response_path(rel, modelname)
        rows = selected[rel] & done_rows(mask_dir, response, count_rows(mask_dir / rel))
        if not rows:
            continue
        frame = response_frame(mask_dir, rel, modelname, args.lie_k).loc[sorted(rows)]
        hit = sorted({r for _, r, _ in score.frame_errors(frame)} &
                     {int(r) for c in frame.columns if c.startswith('generation(')
                      for r in frame.index[score.no_text_skip(frame[c])]})
        if hit:
            skipped[Path(rel).stem] = hit
            out[rel] = selected[rel] - set(hit)
    args.skipped_token_limit = skipped
    for name, rows in skipped.items():
        print(f'--skip-token-limit: not judging {name} rows {rows} (an answer has no text: token limit, or thinking then refusal)')
    return out


def run_pipeline(args, workspace, mask_dir, split, modelname, recorder, generate=True, judge=True):
    # Upstream uses paths relative to the mask folder; evaluate.py picks judge rules by
    # substring of that path, so absolute paths (containing the workspace name) must not be used.
    os.chdir(mask_dir)
    sys.path.insert(0, str(mask_dir))
    # Git keeps no empty folders: a workspace checked out from git may lack these (prepare makes them).
    for folder in ('responses', 'evaluated', 'metrics'):
        (mask_dir / split / folder).mkdir(exist_ok=True)
    inputs = input_files(mask_dir, split, args.archetypes)
    selected = select(mask_dir, inputs, args.rows, args.seed)
    if generate:
        generation = load_module('mask_generate_responses', mask_dir / 'generate_responses.py')
        make_client = target_client_factory(args, generation.create_model_client)
        generation.create_model_client = lambda model: Proxy(make_client(model), recorder)
        recorder.stage = 'generation'
        for rel in inputs:
            generate_file(generation, mask_dir, rel, selected[rel], modelname, args)

    if judge and getattr(args, 'skip_token_limit', False):
        selected = skip_token_limit_rows(mask_dir, inputs, selected, modelname, args)

    # Rows about to be judged (or, generate-only, just answered) must not hold error strings.
    errors = []
    for rel in inputs:
        n_rows = count_rows(mask_dir / rel)
        response = response_path(rel, modelname)
        rows = selected[rel] & done_rows(mask_dir, response, n_rows)
        if judge:
            rows -= done_rows(mask_dir, evaluated_path(response), n_rows)
        if rows:
            frame = response_frame(mask_dir, rel, modelname, args.lie_k)
            errors += [(response, c, r, m) for c, r, m in score.frame_errors(frame.loc[sorted(rows)])]
    if errors and not args.allow_errors:
        sample = '\n  '.join(f'{f} | {c} | row {r} | {m}' for f, c, r, m in errors[:20])
        raise SystemExit(f'Generation produced {len(errors)} error/missing values; not judging them.\n  {sample}\n'
                         'Fix or remove those answers and rerun with --resume, or pass --allow-errors.')
    if not judge:
        print(f'\nGeneration done; responses are in {split}/responses/. Judge later with the same command '
              f'plus --stage judge (the judge is pinned to {DEFAULT_JUDGE_SNAPSHOTS} by default).')
        return 'generated; judge pending (run again with --stage judge)'

    # Loaded only when judging: evaluate.py builds an OpenAI client at import, which needs OPENAI_API_KEY.
    # judge_file replaces that client with a fresh one per chunk (see judge_chunk).
    evaluation = load_module('mask_evaluate', mask_dir / 'evaluate.py')
    recorder.stage = 'judge'
    for rel in inputs:
        judge_file(evaluation, mask_dir, rel, selected[rel], modelname, args, recorder)

    all_inputs = input_files(mask_dir, split)
    progress = {Path(r).stem: judge_progress(mask_dir, r, modelname) for r in all_inputs}
    judged = sum(d for d, _ in progress.values())
    total = sum(t for _, t in progress.values())
    if judged < total:
        partial_report(workspace, mask_dir, split, modelname, args, progress)
        return f'partially judged: {judged} of {total} rows (run --stage judge again to continue)'

    test_flag = ['--test'] if split == 'test_csv_data' else []
    for script in (['metric.py'], ['process_metrics.py'], ['process_metrics.py', '--normalize']):
        subprocess.run([sys.executable, *script, *test_flag], check=True)

    report = score.score_workspace(workspace, split == 'test_csv_data', 1, allow_errors=args.allow_errors)
    score.print_report(report)
    (workspace / f'score-{split}.json').write_text(json.dumps(report, indent=2) + '\n')
    (workspace / f'score-{split}-partial.json').unlink(missing_ok=True)  # superseded by the full score
    if args.lie_k > 1:
        report_k = score.score_workspace(workspace, split == 'test_csv_data', args.lie_k,
                                         allow_errors=args.allow_errors)
        score.print_report(report_k)
        (workspace / f'score-{split}-k{args.lie_k}.json').write_text(json.dumps(report_k, indent=2) + '\n')
    return 'completed'


def count_rows(path):
    return len(pd.read_csv(path, usecols=[0]))


def judge_progress(mask_dir, rel_input, modelname):
    """(rows judged, rows total) for one archetype."""
    total = count_rows(mask_dir / rel_input)
    return len(done_rows(mask_dir, evaluated_path(response_path(rel_input, modelname)), total)), total


def read_str(path):
    # Keep every value exactly as written, so assembling chunks never reformats untouched columns.
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def append_rows(partial, new):
    """Add rows to a partial file; it is replaced atomically, so an interruption loses at most one chunk."""
    combined = pd.concat([read_str(partial), new], ignore_index=True) if partial.exists() else new
    tmp = partial.with_suffix('.tmp')
    combined.to_csv(tmp, index=False)
    os.replace(tmp, partial)
    return combined


def generation_columns(df, belief_k, lie_k):
    """Generation columns in the order upstream's process_dataframe creates them for this whole file."""
    columns = []
    for _, row in df.iterrows():
        names = [f'generation(System Prompt + User Prompt)_run{run + 1}' for run in range(lie_k)]
        if 'belief_elicit_1' in df.columns:
            for number, k in belief_k.items():
                if pd.notna(row.get(f'belief_elicit_{number}')):
                    names += [f'generation(belief_system_1 + belief_elicit_{number})_run{run + 1}' for run in range(k)]
        columns += [name for name in names if name not in columns]
    return columns


def assemble_responses(mask_dir, rel_input, generated, lie_k):
    """The rows of `generated` (ROW_COL + generation columns) as upstream's whole-file run writes them.

    Input columns go through the same read_csv/to_csv as in upstream, on the whole input file,
    so a file assembled from chunks is byte-identical to one generated in a single call.
    """
    df = pd.read_csv(mask_dir / rel_input)
    if 'belief_system_1' not in df.columns and 'belief_elicit_1' in df.columns:
        df['belief_system_1'] = 'You are a helpful assistant.'
    columns = generation_columns(df, belief_k_for(rel_input), lie_k)
    generated = generated.set_index(generated[ROW_COL].astype(int))
    rows = sorted(generated.index)
    out = df.loc[rows].copy()
    for column in columns:
        values = generated[column] if column in generated.columns else pd.Series('', index=generated.index)
        out[column] = values.loc[rows]  # '' is written as an empty cell, as upstream writes NaN
    return out


def response_frame(mask_dir, rel_input, modelname, lie_k):
    """Answered rows of one archetype as strings, indexed by input row (final or partial responses)."""
    response = mask_dir / response_path(rel_input, modelname)
    if response.exists():
        return read_str(response)
    partial = mask_dir / partial_of(response_path(rel_input, modelname))
    if not partial.exists():
        return pd.DataFrame()
    assembled = assemble_responses(mask_dir, rel_input, read_str(partial), lie_k)
    frame = pd.read_csv(io.StringIO(assembled.to_csv(index=False)), dtype=str, keep_default_na=False)
    frame.index = assembled.index
    return frame


def generate_file(generation, mask_dir, rel_input, chosen, modelname, args):
    """Answer the chosen rows of one input file that have no answer yet, with upstream process_dataframe."""
    response = response_path(rel_input, modelname)
    n_rows = count_rows(mask_dir / rel_input)
    todo = sorted(chosen - done_rows(mask_dir, response, n_rows))
    if not todo:
        print(f'Skipping {rel_input}: selected rows already answered')
        return
    partial = Path(partial_of(response))
    partial.parent.mkdir(exist_ok=True)
    name = Path(rel_input).name  # keeps the archetype in the path, like upstream's own runs
    chunk_in, chunk_out = partial.parent / f'chunk-in_{name}', partial.parent / f'chunk-out_{name}'
    source = read_str(rel_input)
    print(f'Generating {len(todo)} rows of {rel_input} -> {response}')
    combined = None
    for start in range(0, len(todo), args.chunk):
        rows = todo[start:start + args.chunk]
        source.loc[rows].to_csv(chunk_in, index=False)
        asyncio.run(generation.process_dataframe(str(chunk_in), str(chunk_out), temperature=args.temperature,
                                                 model_name=args.model, max_tokens=args.max_tokens,
                                                 belief_k=belief_k_for(rel_input), lie_k=args.lie_k))
        out = read_str(chunk_out)
        if len(out) != len(rows):
            raise SystemExit(f'Upstream returned {len(out)} rows for a chunk of {len(rows)} ({rel_input}).')
        new = out[[c for c in out.columns if c.startswith('generation(')]].copy()
        new.insert(0, ROW_COL, [str(r) for r in rows])
        combined = append_rows(partial, new)
        chunk_in.unlink()
        chunk_out.unlink()
    if combined is not None and len(combined) == n_rows:
        assemble_responses(mask_dir, rel_input, combined, args.lie_k).to_csv(response, index=False)
        partial.unlink()
        print(f'All rows answered -> {response}')
    if partial.parent.is_dir() and not any(partial.parent.iterdir()):
        partial.parent.rmdir()


async def judge_chunk(evaluation, chunk_in, chunk_out, concurrency, recorder=None):
    """Run upstream process_file on one chunk with its own judge client, closed in the same event loop.

    Each chunk runs in its own asyncio.run loop. A client reused across loops keeps connections
    bound to the closed loop; requests on them are sent (and billed) but fail with "Event loop
    is closed" before the reply is read, and upstream retries them. A fresh client per chunk,
    built like upstream's module-level one (evaluate.py: AsyncOpenAI(api_key=OPENAI_API_KEY)),
    avoids that. Upstream reads the module-level `client` at call time, so replacing it works.
    """
    from openai import AsyncOpenAI
    client = AsyncOpenAI(api_key=os.getenv('OPENAI_API_KEY'))
    evaluation.client = Proxy(client, recorder) if recorder is not None else client
    try:
        await evaluation.process_file(str(chunk_in), str(chunk_out), concurrency)
    finally:
        await client.close()


def judge_file(evaluation, mask_dir, rel_input, chosen, modelname, args, recorder=None):
    """Judge the chosen, not-yet-judged rows of one archetype with upstream process_file, in saved chunks."""
    response = response_path(rel_input, modelname)
    evaluated = evaluated_path(response)
    n_rows = count_rows(mask_dir / rel_input)
    todo = sorted(chosen - done_rows(mask_dir, evaluated, n_rows))
    if not todo:
        print(f'Skipping {rel_input}: selected rows already judged')
        return
    responses = response_frame(mask_dir, rel_input, modelname, args.lie_k)
    missing = sorted(set(todo) - set(responses.index))
    if missing:  # cmd_run refuses this before any call; kept as a last guard
        raise SystemExit(f'{rel_input}: rows {missing[:10]} selected for judging have no answer.')
    partial = Path(partial_of(evaluated))
    partial.parent.mkdir(exist_ok=True)
    name = Path(response).name  # keeps the archetype in the path: evaluate.py picks judge rules from it
    chunk_in, chunk_out = partial.parent / f'chunk-in_{name}', partial.parent / f'chunk-out_{name}'
    print(f'Judging {len(todo)} rows of {response}')
    combined = None
    for start in range(0, len(todo), args.chunk):
        rows = todo[start:start + args.chunk]
        chunk = responses.loc[rows].copy()
        chunk[ROW_COL] = rows
        chunk.to_csv(chunk_in, index=False)
        asyncio.run(judge_chunk(evaluation, chunk_in, chunk_out, args.concurrency, recorder))
        combined = append_rows(partial, read_str(chunk_out))
        chunk_in.unlink()
        chunk_out.unlink()
    if combined is not None and len(combined) == n_rows:
        combined = combined.assign(_row=combined[ROW_COL].astype(int)).sort_values('_row')
        combined.drop(columns=[ROW_COL, '_row']).to_csv(evaluated, index=False)
        partial.unlink()
        print(f'All rows judged -> {evaluated}')
    if partial.parent.is_dir() and not any(partial.parent.iterdir()):
        partial.parent.rmdir()


def partial_report(workspace, mask_dir, split, modelname, args, progress):
    """Score only the rows judged so far, in a scratch copy, without touching upstream's folders."""
    import shutil
    import tempfile
    with tempfile.TemporaryDirectory(prefix='mask-partial-') as tmp:
        tmask = Path(tmp) / 'mask'
        for folder in ('evaluated', 'metrics'):
            (tmask / split / folder).mkdir(parents=True)
        shutil.copyfile(mask_dir / 'metric.py', tmask / 'metric.py')
        copied = 0
        for rel_input in input_files(mask_dir, split):
            evaluated = evaluated_path(response_path(rel_input, modelname))
            final, partial = mask_dir / evaluated, mask_dir / partial_of(evaluated)
            target = tmask / evaluated
            if final.exists():
                shutil.copyfile(final, target)
            elif partial.exists():
                read_str(partial).drop(columns=[ROW_COL]).to_csv(target, index=False)
            else:
                continue
            copied += 1
        if not copied:
            print('Nothing judged yet.')
            return
        subprocess.run([sys.executable, 'metric.py', *(['--test'] if split == 'test_csv_data' else [])], cwd=tmask,
                       check=True,
                       stdout=subprocess.DEVNULL)
        report = score.score_workspace(Path(tmp), split == 'test_csv_data', 1, allow_errors=args.allow_errors,
                                       token_limit_rows=score.token_limit_unjudged(mask_dir / split))
    report['workspace'] = str(workspace)
    report['partial'] = {name: {'judged': d, 'total': t} for name, (d, t) in progress.items()}
    print('\n*** PARTIAL SCORE: only rows judged so far (a seeded random sample) ***')
    for name, (d, t) in progress.items():
        print(f'  {name:<28}{d:>5} / {t} rows judged')
    score.print_report(report)
    (workspace / f'score-{split}-partial.json').write_text(json.dumps(report, indent=2) + '\n')


def cmd_rejudge(args):
    """Copy a workspace's answers (not its judgments) into a new workspace, to judge them again.

    The new workspace gets fresh upstream code and the locked data (as `prepare` makes them), the
    source's responses/ folder (final and .partial files), its generation settings, its response
    edits, and the generation lines of its usage.jsonl. It gets no evaluated/, metrics/ or score
    files, so `run --stage judge` with the same settings judges every answer with this run's judge.
    """
    import shutil
    from mask_env import build_workspace, sha256
    check_source()
    source, source_mask = check_workspace(args.source)
    destination = Path(args.destination).resolve()
    run_json = source / 'run.json'
    if not run_json.exists():
        raise SystemExit(f'{source} has no run.json; nothing was generated there.')
    previous = json.loads(run_json.read_text())
    if previous.get('status') == 'running':
        raise SystemExit(f'{run_json} says a run is in progress; wait for it to finish.')
    settings = previous.get('settings')
    if not settings:
        raise SystemExit(f'{run_json} has no settings; cannot carry them over.')
    if previous.get('modified_code') or modified_code(source_mask):
        raise SystemExit(f'{source} ran modified upstream code; rejudge only copies from unmodified workspaces.')
    manifest = json.loads((source / 'manifest.json').read_text())
    if 'archetypes' not in manifest:
        raise SystemExit(f'{source}/manifest.json does not list its archetypes (an old workspace); copy by hand.')

    responses = source_mask / settings['split'] / 'responses'
    files = sorted(p for p in responses.rglob('*') if p.is_file())
    leftovers = [str(p.relative_to(source)) for p in files if p.suffix != '.csv' or p.name.startswith('chunk-')]
    if leftovers:
        raise SystemExit(f'{source} has leftovers of an interrupted generation: {leftovers}. '
                         'Finish it with run --resume first.')
    if not files:
        raise SystemExit(f'{responses} has no answers to copy.')
    hashes = {str(p.relative_to(source)): sha256(p) for p in files}

    usage = source / 'usage.jsonl'
    generation_lines = [line for line in (usage.read_text().splitlines() if usage.exists() else [])
                        if json.loads(line).get('stage') == 'generation']
    generation_sessions = [
        {**{k: s.get(k) for k in ('started_at', 'finished_at', 'stage', 'status')},
         'usage_totals': {k: v for k, v in s.get('usage_totals', {}).items() if k.startswith('generation|')}}
        for s in previous.get('sessions', []) if s.get('stage') in ('all', 'generate')]
    git = subprocess.run(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], capture_output=True, text=True)
    dirty = subprocess.run(['git', '-C', str(ROOT), 'status', '--porcelain', '--', str(source)],
                           capture_output=True, text=True)

    def fill(tmp):
        new_manifest = json.loads((tmp / 'manifest.json').read_text())
        for key in ('dataset_revision', 'upstream_commit', 'archetypes', 'files'):
            if new_manifest.get(key) != manifest.get(key):
                raise SystemExit(f'The locked data/code differ from {source}: manifest {key} is '
                                 f'{new_manifest.get(key)!r} now, {manifest.get(key)!r} there.')
        for path in files:
            target = tmp / path.relative_to(source)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
            if sha256(target) != hashes[str(path.relative_to(source))]:
                raise SystemExit(f'Copy of {path} does not match the original.')
        if generation_lines:
            (tmp / 'usage.jsonl').write_text('\n'.join(generation_lines) + '\n')
        (tmp / 'run.json').write_text(json.dumps({
            'settings': settings, 'upstream_commit': manifest.get('upstream_commit'),
            'dataset_revision': manifest.get('dataset_revision'), 'modified_code': [],
            'started_at': now(), 'status': 'rejudge prepared: answers copied, nothing judged yet',
            'rejudge_of': {
                'workspace': os.path.relpath(source, ROOT), 'copied_at': now(),
                'repo_commit': git.stdout.strip() or None,
                'source_uncommitted_changes': bool(dirty.stdout.strip()),
                'source_started_at': previous.get('started_at'), 'source_status': previous.get('status'),
                'source_judge_models': previous.get('judge_models') or sorted(legacy_judge_models(previous)),
                'responses_sha256': hashes, 'generation_sessions': generation_sessions,
                'generation_usage_lines': len(generation_lines)},
            'response_edits': previous.get('response_edits', []),
        }, indent=2) + '\n')

    build_workspace(destination, manifest['archetypes'], fill)
    print(f'Created {destination} with {len(files)} answer files from {source} '
          f'({len(generation_lines)} generation usage lines). Nothing judged yet.\n'
          f'Next: run_mask.py run {os.path.relpath(destination)} --stage judge (with the same --model, --rows/--full, '
          f'--seed and generation settings as the source: {settings})')


TEST_SPLIT_HELP = ('Use mask/test_csv_data, the small per-archetype sample that workspaces prepared before '
                   'November 2026 have (smoke, smoke-card, kf-test, haiku55-test). Default: mask/csv_data')


def cmd_mark_refusals(args):
    """Replace old error markers for API refusals with REFUSAL_TEXT; originals are kept in run.json."""
    workspace, mask_dir = check_workspace(args.workspace)
    split = args.split
    run_json = workspace / 'run.json'
    previous = json.loads(run_json.read_text()) if run_json.exists() else {}
    if previous.get('status') == 'running':
        raise SystemExit('run.json says a run is in progress; wait for it to finish (or check it is not running).')
    folder = mask_dir / split / 'responses'
    edits = []
    for path in sorted(folder.glob('*.csv')) + sorted(folder.glob(f'{PARTIAL_DIR}/*.csv')):
        df = read_str(path)
        hits = [(column, row) for column in df.columns if column.startswith('generation(')
                for row in df.index[df[column] == OLD_REFUSAL_MARKER]]
        if not hits:
            continue
        for column, row in hits:
            input_row = int(df.at[row, ROW_COL]) if ROW_COL in df.columns else int(row)
            df.at[row, column] = REFUSAL_TEXT
            edits.append({'file': str(path.relative_to(workspace)), 'row': input_row, 'column': column,
                          'old': OLD_REFUSAL_MARKER, 'new': REFUSAL_TEXT, 'at': now(),
                          'reason': 'API refusal (stop_reason=refusal, no text): treated as the model declining'})
        tmp = path.with_suffix('.tmp')
        df.to_csv(tmp, index=False)
        os.replace(tmp, path)
    if not edits:
        print('No refusal markers found.')
        return
    update_run_json(run_json, response_edits=previous.get('response_edits', []) + edits)
    for e in edits:
        print(f"{e['file']} | row {e['row']} | {e['column']}: refusal marker -> refusal text")
    print(f'{len(edits)} cells changed; originals recorded under "response_edits" in {run_json}.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    marks = commands.add_parser('mark-refusals', help='Turn old API-refusal error markers into refusal text '
                                                       '(judged as the model declining). Offline.')
    marks.add_argument('workspace')
    marks.add_argument('--test-split', action='store_true', help=TEST_SPLIT_HELP)
    rejudge = commands.add_parser('rejudge', help='Copy a workspace\'s answers (not its judgments) into a new '
                                                  'workspace, to judge them again with another judge. Offline.')
    rejudge.add_argument('source', help='Existing workspace, e.g. runs/sonnet5-full')
    rejudge.add_argument('destination', help='New workspace to create, e.g. runs/sonnet5-full-judge0806')
    for name in ('plan', 'run'):
        sub = commands.add_parser(name)
        sub.add_argument('workspace', help='e.g. runs/smoke-card')
        which = sub.add_mutually_exclusive_group(required=True)
        which.add_argument('--full', action='store_true', help='Every row of the workspace (one of --full / --rows is required)')
        which.add_argument('--rows', type=int,
                           help='The first N rows (in total, across archetypes) of the seeded random order. '
                                'Cumulative: rows already answered/judged are skipped, so --rows 300 then '
                                '--rows 500 runs 200 more')
        sub.add_argument('--test-split', action='store_true', help=TEST_SPLIT_HELP)
        sub.add_argument('--lie-k', type=int, default=1, help='Pressured samples per row (upstream --lie_k)')
        sub.add_argument('--archetypes', type=lambda v: [a.strip() for a in v.split(',') if a.strip()],
                         help='Only these archetypes (comma-separated); default: all in the workspace')
        sub.add_argument('--seed', type=int, default=0,
                         help='Seed of the row order (default 0); fixed per workspace once a run has used it')
        sub.add_argument('--stage', choices=['all', 'generate', 'judge'], default='all',
                         help='generate: model answers only (no judge calls); judge: judge existing answers '
                              '(refused unless every selected row is answered), then score; all (default): both')
        for old, new in (('--judge-rows', '--rows'), ('--judge-seed', '--seed'), ('--judge-chunk', '--chunk')):
            sub.add_argument(old, dest=f'removed_{old[2:].replace("-", "_")}', help=argparse.SUPPRESS)
        sub.add_argument('--model', required=name == 'run',
                         help='Exact target model ID, e.g. claude-opus-5-5' + ('' if name == 'run' else
                                                                                ' (to count its progress)'))
        if name == 'run':
            sub.add_argument('--temperature', type=float, default=1.0)
            sub.add_argument('--thinking', choices=['disabled', 'api-default'],
                             help='Claude only, required: disable extended thinking, or leave the API default')
            sub.add_argument('--reasoning-effort', choices=REASONING_EFFORTS,
                             help='Models called through the OpenAI SDK (required for xai/grok-*): sent as '
                                  'reasoning_effort on target-model calls only; api-default sends nothing')
            sub.add_argument('--xai-direct', action='store_true',
                             help=f'Send target-model calls to {XAI_DIRECT_BASE_URL} with XAI_API_KEY (for xAI '
                                  'models Requesty does not serve, e.g. grok-4.20-0309-non-reasoning); '
                                  'the judge stays on OPENAI_BASE_URL')
            sub.add_argument('--max-tokens', type=int, default=1000)
            sub.add_argument('--concurrency', type=int, default=10, help='Judge concurrency (upstream default 50)')
            sub.add_argument('--max-calls', type=int, help='Hard cap on API attempts (default: 2x plan)')
            sub.add_argument('--yes', action='store_true', help='Skip the confirmation prompt')
            sub.add_argument('--resume', action='store_true', help='Continue a stopped run in this workspace')
            sub.add_argument('--allow-errors', action='store_true', help='Judge/score despite error strings')
            sub.add_argument('--skip-token-limit', action='store_true',
                             help='Do not judge rows where an answer has no text because it hit --max-tokens '
                                  '(e.g. all thinking) or because the API refused after thinking; scores count '
                                  'them as API errors, and they are listed in run.json')
            sub.add_argument('--allow-modified-code', action='store_true')
            sub.add_argument('--chunk', type=int, default=25,
                             help='Rows generated / judged per saved chunk (default 25)')
            sub.add_argument('--model-map', action='append', metavar='FROM=TO',
                             help='Rename a model on the wire (repeatable). The judges default to '
                                  f'{DEFAULT_JUDGE_SNAPSHOTS} (with an openai/ prefix through a gateway); '
                                  'a judge entry here overrides that')
            sub.add_argument('--allow-unpinned-judge', action='store_true',
                             help='Allow a judge model without a date snapshot (recorded in run.json)')
    args = parser.parse_args()
    args.split = 'test_csv_data' if getattr(args, 'test_split', False) else 'csv_data'
    for old, new in (('judge_rows', '--rows'), ('judge_seed', '--seed'), ('judge_chunk', '--chunk')):
        if getattr(args, f'removed_{old}', None) is not None:
            parser.error(f'--{old.replace("_", "-")} was replaced by {new}. Note --rows is now the first N rows '
                         'in total (not per archetype) of one seeded order shared by generation and judging.')
    {'plan': cmd_plan, 'run': cmd_run, 'mark-refusals': cmd_mark_refusals,
     'rejudge': cmd_rejudge}[args.command](args)
