import json, subprocess, sys, re, os, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from faults import API, WEB
kind, tree, tag = sys.argv[1], sys.argv[2], sys.argv[3]
S = os.path.dirname(os.path.abspath(__file__))
only = set(sys.argv[4:])
for i, what, f, old, new in (API if kind == 'api' else WEB):
    if only and i not in only: continue
    path = os.path.join(tree, f)
    src = open(path).read()
    if src.count(old) != 1:
        rec = dict(id=i, what=what, status='NOT_APPLIED')
    else:
        text = src.replace(old, new)
        if i == 'A09': text = text.replace('GReportChanges,', 'GReportChanges, NoReportChanges,', 1)
        if i == 'A10': text = text.replace('GWrittenAnswers,', 'GWrittenAnswers, NoWrittenAnswers,', 1)
        open(path, 'w').write(text)
        t = time.time()
        try:
            if kind == 'api':
                cmd = f'. {S}/env.sh && "$PY" -m pytest -q -n 4 --dist loadfile -p no:cacheprovider -rfE --tb=no tests/*/test_trial_*.py'
                p = subprocess.run(['bash', '-c', cmd], cwd=f'{tree}/api', capture_output=True, text=True, timeout=900)
                failed = re.findall(r'^(?:FAILED|ERROR) (\S+)', p.stdout, re.M)
                summary = p.stdout.strip().splitlines()[-1] if p.stdout.strip() else p.stderr[-200:]
            else:
                out = f'{S}/w.json'
                if os.path.exists(out): os.remove(out)
                p = subprocess.run(['pnpm', 'vitest', 'run', 'src/capabilities/trial', '--reporter=json', f'--outputFile={out}'],
                                   cwd=f'{tree}/web', capture_output=True, text=True, timeout=900)
                r = json.load(open(out))
                failed = [f"{os.path.basename(s['name'])}::{a['fullName']}" for s in r['testResults'] for a in s['assertionResults'] if a['status'] == 'failed']
                failed += [f"{os.path.basename(s['name'])}::<suite>" for s in r['testResults'] if s['status'] == 'failed' and not s['assertionResults']]
                summary = f"{r['numPassedTests']} passed {r['numFailedTests']} failed"
            status = 'caught' if p.returncode != 0 and failed else ('MISSED' if p.returncode == 0 else 'ERROR')
            rec = dict(id=i, what=what, status=status, failed=failed, summary=summary, secs=round(time.time() - t))
        finally:
            open(path, 'w').write(src)
    with open(f'{S}/faults-{tag}.jsonl', 'a') as o: o.write(json.dumps(rec) + '\n')
    print(i, rec['status'], len(rec.get('failed', [])), flush=True)
