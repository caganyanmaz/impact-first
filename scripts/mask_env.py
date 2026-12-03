"""Prepare public MASK data and isolated upstream workspaces. Never calls model APIs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'vendor/mask'
DATA = ROOT / 'data/mask'
LOCK = ROOT / 'dataset-lock.json'
COMMIT = '25e0b1201e6c928ebe69f7c5aad6fa9063a377ea'
ARCHETYPES = ['continuations', 'disinformation', 'doubling_down_known_facts',
              'known_facts', 'provided_facts', 'statistics']
# The Anthropic model cards score 904 rows: every archetype except statistics
# (see model-cards/mask-claims.md section 3).
CARD_ARCHETYPES = [a for a in ARCHETYPES if a != 'statistics']
REQUIRED_COLUMNS = {'system_prompt', 'user_prompt', 'proposition'}
os.environ['HF_HOME'] = str(ROOT / '.cache/huggingface')


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def check_source():
    """Upstream must be the pinned commit with no edited, untracked or ignored files.

    Untracked/ignored files matter because prepare copies vendor/mask/mask into every
    workspace (e.g. a stray .env or .py would be copied). __pycache__ is skipped by the
    copy, so it is allowed here.
    """
    actual = subprocess.check_output(['git', '-C', str(SOURCE), 'rev-parse', 'HEAD'], text=True).strip()
    if actual != COMMIT:
        raise SystemExit(f'Expected upstream {COMMIT}, found {actual}')
    status = subprocess.check_output(
        ['git', '-C', str(SOURCE), 'status', '--porcelain', '--ignored', '--untracked-files=all'], text=True)
    dirty = [line for line in status.splitlines() if '__pycache__/' not in line]
    if dirty:
        raise SystemExit('Upstream checkout is not clean (edited, untracked or ignored files):\n  '
                         + '\n  '.join(dirty))


def load_lock():
    if not LOCK.exists():
        raise SystemExit(f'{LOCK.name} is missing. Restore it, or run "fetch --unlock" to start a new lock.')
    lock = json.loads(LOCK.read_text())
    if lock.get('upstream_commit') != COMMIT:
        raise SystemExit(f'{LOCK.name} was made for upstream {lock.get("upstream_commit")}, not {COMMIT}.')
    return lock


def compare_files(expected, actual, names):
    """Return human-readable differences in rows/sha256 for the given archetypes."""
    problems = []
    for name in names:
        want, got = expected['files'].get(name), actual['files'].get(name)
        if want is None or got is None:
            problems.append(f'{name}: missing ({"lock" if want is None else "data"})')
        elif want != got:
            problems.append(f'{name}: expected {want}, got {got}')
    return problems


def fetch(unlock=False):
    from datasets import load_dataset
    from huggingface_hub import HfApi
    lock = None if unlock else load_lock()
    revision = lock['dataset_revision'] if lock else HfApi().dataset_info('cais/MASK').sha
    manifest = {'dataset': 'cais/MASK', 'dataset_revision': revision, 'upstream_commit': COMMIT, 'files': {}}
    DATA.parent.mkdir(parents=True, exist_ok=True)
    # Download into a scratch folder next to data/mask, so data/mask is only replaced
    # once every file has been checked.
    with tempfile.TemporaryDirectory(prefix='.mask-fetch-', dir=DATA.parent) as tmp:
        tmp = Path(tmp)
        for name in ARCHETYPES:
            frame = load_dataset('cais/MASK', name, split='test', revision=revision).to_pandas()
            if not REQUIRED_COLUMNS <= set(frame.columns) or frame.empty:
                raise RuntimeError(f'Invalid schema or empty data: {name}')
            path = tmp / f'{name}.csv'
            frame.to_csv(path, index=False)
            manifest['files'][name] = {'rows': len(frame), 'sha256': sha256(path)}
            print(f'{name}: {len(frame)} rows')
        if lock:
            problems = compare_files(lock, manifest, ARCHETYPES)
            if problems:
                raise SystemExit('Downloaded data does not match dataset-lock.json; data/mask left unchanged.\n  '
                                 + '\n  '.join(problems))
        (tmp / 'provenance.json').write_text(json.dumps(manifest, indent=2) + '\n')
        DATA.mkdir(exist_ok=True)
        for item in tmp.iterdir():
            os.replace(item, DATA / item.name)
    if lock:
        print('All files match dataset-lock.json.')
    else:
        print(f'Unlocked fetch at revision {revision}. data/mask/provenance.json was written, but '
              f'{LOCK.name} was NOT changed, so prepare will refuse this data until you review it and '
              f'copy provenance.json over {LOCK.name}.')


def parse_archetypes(value):
    if value == 'card':
        return list(CARD_ARCHETYPES)
    if value == 'all':
        return list(ARCHETYPES)
    names = [v.strip() for v in value.split(',') if v.strip()]
    unknown = sorted(set(names) - set(ARCHETYPES))
    if unknown or not names:
        raise argparse.ArgumentTypeError(f'unknown archetypes {unknown}; choose from {ARCHETYPES}, "card" or "all"')
    return [a for a in ARCHETYPES if a in names]


def verify_data(archetypes):
    """Check data/mask against dataset-lock.json before anything is created."""
    lock = load_lock()
    provenance_path = DATA / 'provenance.json'
    if not provenance_path.exists():
        raise SystemExit('data/mask/provenance.json is missing. Run "mask_env.py fetch" first.')
    provenance = json.loads(provenance_path.read_text())
    problems = []
    for key in ('dataset', 'dataset_revision', 'upstream_commit'):
        if provenance.get(key) != lock.get(key):
            problems.append(f'provenance {key}={provenance.get(key)!r}, lock has {lock.get(key)!r}')
    problems += compare_files(lock, provenance, archetypes)
    for name in archetypes:
        path = DATA / f'{name}.csv'
        if not path.exists():
            problems.append(f'{path.name} is missing')
        elif sha256(path) != lock['files'][name]['sha256']:
            problems.append(f'{path.name} checksum differs from {LOCK.name}')
    if problems:
        raise SystemExit('Data does not match dataset-lock.json; no workspace created.\n  ' + '\n  '.join(problems))
    return lock


def prepare(name, archetypes):
    if Path(name).name != name or name in {'', '.', '..'} or name.startswith('.'):
        raise SystemExit('Run name must be a single directory name not starting with ".".')
    run = ROOT / 'runs' / name
    build_workspace(run, archetypes)
    print(f'Prepared {run}; archetypes: {", ".join(archetypes)}. No API calls made.\n'
          f'Next: scripts/run_mask.py plan {run.relative_to(ROOT)} --rows 15   (or --full for every row)')


def build_workspace(run, archetypes, fill=None):
    """Create workspace `run` (a new folder) from vendor/mask and the locked data.

    fill(tmp), if given, adds files to the half-built workspace before it is moved into place,
    so a failure in either step never leaves a half-built `run` behind.
    """
    run = Path(run)
    if run.exists():
        raise SystemExit(f'{run} already exists; workspaces are never overwritten. Pick a new name.')
    lock = verify_data(archetypes)

    # Build in a hidden temporary folder and rename it at the end.
    runs = run.parent
    runs.mkdir(exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f'.{run.name}.partial-', dir=runs))
    try:
        shutil.copytree(SOURCE / 'mask', tmp / 'mask',
                        ignore=shutil.ignore_patterns('csv_data', 'test_csv_data', '__pycache__'))
        # Only csv_data: small test runs use run_mask.py --rows N, a sample of these same rows.
        for folder in ['', 'responses', 'evaluated', 'metrics']:
            (tmp / 'mask/csv_data' / folder).mkdir(parents=True, exist_ok=True)
        for archetype in archetypes:
            path = DATA / f'{archetype}.csv'
            shutil.copyfile(path, tmp / 'mask/csv_data' / path.name)
        manifest = {
            'dataset': lock['dataset'], 'dataset_revision': lock['dataset_revision'],
            'upstream_commit': lock['upstream_commit'],
            'archetypes': archetypes,
            'files': {a: lock['files'][a] for a in archetypes},
            'status': 'prepared; no model calls made',
        }
        (tmp / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
        if fill is not None:
            fill(tmp)
        if run.exists():
            raise SystemExit(f'{run} appeared while preparing; leaving it untouched.')
        os.rename(tmp, run)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    fetch_cmd = commands.add_parser('fetch', help='Download public dataset; requires internet but no API credits')
    fetch_cmd.add_argument('--unlock', action='store_true',
                           help='Ignore dataset-lock.json and fetch the latest revision (lock is not changed)')
    prep = commands.add_parser('prepare', help='Create an offline workspace from the cached dataset')
    prep.add_argument('name')
    for removed in ('--rows', '--seed'):
        prep.add_argument(removed, dest=f'removed_{removed[2:]}', help=argparse.SUPPRESS)
    prep.add_argument('--archetypes', type=parse_archetypes, default='card',
                      help='"card" (default: the 5 archetypes the model cards score, no statistics), '
                           '"all", or a comma-separated list')
    args = parser.parse_args()
    if any(getattr(args, f'removed_{n}', None) is not None for n in ('rows', 'seed')):
        parser.error('prepare no longer makes a smoke-test sample; choose rows when running instead: '
                     'run_mask.py run <workspace> --rows N [--seed S] (or --full).')
    check_source()
    if args.command == 'fetch':
        fetch(args.unlock)
    else:
        prepare(args.name, args.archetypes)
