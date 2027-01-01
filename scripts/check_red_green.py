#!/usr/bin/env python3
"""CI check: every feat commit must answer a test commit whose tests failed until it.

For each 'feat(...)' commit in BASE..HEAD (oldest first):
  - it answers the test commit named in a `Tests: <sha>` line of its message; without one, its parent when that is
    a 'test(...)' commit; else the nearest earlier 'test(...)' commit of the same scope on the branch (slices worked side by side
    put other commits in between);
  - the test files changed in that test commit must FAIL at the feat's own parent
    and PASS at the feat commit.
API test files run with pytest under the interpreter running this script (CI runs it
via `poetry -P api run`, so the api dependencies are present); web test files with vitest.
Each commit's tests run against the database as that commit's migrations build it: when the
`supabase/` tree differs from the last one loaded, the local Supabase is reset from the commit's
worktree (and reset back to HEAD at the end). Set RED_GREEN_DB_RESET=0 to skip the resets.
Resets and tests use the current checkout's own Supabase project: its supabase/config.toml (which
may carry local, uncommitted port changes) is copied into each temporary worktree, and the tests
get TEST_DATABASE_* for its database port (unless they are already set).
Usage: check_red_green.py <base_ref>
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TEST_PREFIXES = ("api/tests/", "web/")
DEFAULT_DB_PORT = "55322"
MAIN_PROJECT = "avodeck"  # the committed project_id: the main checkout's local database
DB_ROLES = {
    "TEST_DATABASE_ADMIN_URL": "postgres:postgres",
    "TEST_DATABASE_URL": "app_api:app_api_local",
    "TEST_DATABASE_URL_DIRECT": "app_worker:app_worker_local",
}  # the local-only role passwords set in supabase/seed.sql
WEB_TEST_RE = re.compile(r"\.(test|spec)\.tsx?$")
# Feat commits already on main whose check fails for a reason fixed later; pushed history is not rewritten.
EXCUSED = {
    "c2c9fd5e9a87439c6b0b0cc83cb9ff807457419d": "slice/f-obligations-check (#518): built before the read column (#512) and the open-obligations query (#515) its tests need, so the check could only answer not_run; ce380ac3 finished it once they were in, with every assertion unchanged, history kept (no force push)",
    "7289e27a9cfb4911cac21023507ba452e8797dd5": "slice/f-screening-appendix (#519): its tests record a read with page_reads.source_version_id, which #512 adds and which was merged in later; they pass on the branch head, history kept (no force push)",
    "a9b259f5f6707716c4de76371ed9575bf610b96c": "slice/f-screening-appendix (#519): its tests record a read with page_reads.source_version_id, which #512 adds and which was merged in later; they pass on the branch head, history kept (no force push)",
    "7dab8d5894a991ab1d8af616e489ea53d2fee3bb": "slice/f-screening-appendix (#519): its tests record a read with page_reads.source_version_id, which #512 adds and which was merged in later; they pass on the branch head, history kept (no force push)",
    "c64a1f99646c0bbf6f17e7333d0496483162af4b": "slice/0-lane-run (#498): its test expected a recall figure for clinical actions, which the 18-page subset holds none of, so no code could give it; 15f76d0e dropped that expectation, history kept (no force push)",
    "5d9d2fd2a9dee57342bd9f6e06080ad6b9a3a844": "slice/0-miss-profile (#485): the command that runs the profile was committed after the test commit it names was already green (c4f949d5 made it pass), so it had no failing test of its own; 1242a7ee then added the recorded run's tests, history kept (no force push)",
    "1271ec21ccc81c50d290d3f471e10825f7b68f12": "slice/a-lane-router (#487): one seeded test set a daily token limit too low for the 50 admissions it asserts, so no code could pass it; f3bccc03 raises the limit only, with every assertion unchanged, history kept (no force push)",
    "d86e863622b8a3a33605e11e87c71590ea63a57b": "slice/0-scan-wake (#484): one test read a log record's args, which the app's own log filter clears (app/core/logs.py), so it fails beside tests that set that filter up; b85cb468 checks the line's text instead and passes on the branch head, history kept (no force push)",
    "146ccc5095ea2f9f8809a3edb9f37e81586fd80d": "slice/a-stage-timings (#481): the test's fake context failed every transaction, including the job's own, so no code could pass it; this commit makes it fail only the timing write, with the assertions unchanged, history kept (no force push)",
    "7cc95e6ea84725a9e913769f1087ce794ccd355f": "slice/a-issue-contract (#514): one test in 4d93c5b9 (an entry with no words, job started again) asked for not_read where P1a's brief has not_eligible; P1a was merged later and the test was corrected, as strict, in 3ac77c0c; it passes on the branch head, history kept (no force push)",
    "8d338121d7f37cf0581026a656952a25743632e2": "slice/a-issue-contract (#514): one test in 8cbfe7c3 (an entry with no words, job started again) asked for not_read where P1a's brief has not_eligible; P1a was merged later and the test was corrected, as strict, in 3ac77c0c; it passes on the branch head, history kept (no force push)",
    "b9344856f77e05812d3e0079c549b4398c307e34": "slice/b-version-reads (#512): one test in 6429e0c9 asked for the rule this package reverses (corrected in 2dd77b60) and one needed P1a's purge order, merged later; both pass on the branch head, history kept (no force push)",
    "e72ac9f0dc5e99cea8159a2bf03b2dd5ad6f4a1d": "fix/focus-second-pass: the new table focus_settings joined the purge order in a later foundation commit (ffec9b00, migration 9014), so one purge-order test from 4cee70ad fails at this commit; it passes on the branch head (#343), history kept (no force push)",
    "53fe8ae096566634d71a6fc362bad7f213a763fb": "slice/b-transcript-files: built in parallel with the layout and the Word and PDF builders; its Word-section and PDF-picture tests needed those merged, and pass on the branch head (#211), history kept (no force push)",
    "eb0607eb043e2752791913f0c64df5f2a9550973": "design/d-understand: migration 0402 lacked `reset role` until 90e38b0, so the database at this commit cannot be built; the branch head was tested as a whole (3470 passed), history kept (no force push)",
    "fc6c91f0bcc31bd15e37aaa4988d4a53ff656398": "design/d-understand: migration 0402 lacked `reset role` until 90e38b0, so the database at this commit cannot be built; the branch head was tested as a whole (3470 passed), history kept (no force push)",
    "d5d03f6aac9221d13537591e79dfa0172b17549a": "design/d-understand: migration 0402 lacked `reset role` until 90e38b0, so the database at this commit cannot be built; the branch head was tested as a whole (3470 passed), history kept (no force push)",
    "5800e7e21f51336670e20f711294c4cc3f34b57f": "design/a-pipeline: commit split put tests ahead of the code; content tested as a whole, history kept (no force push)",
    "4e7f45f7e1c5d396ee5e9ca04e69346be179250e": "design/a-pipeline: commit split put tests ahead of the code; content tested as a whole, history kept (no force push)",
    "bdfae2c0fb7a37804edbe60f91f074b3838f71f8": "design/a-pipeline: commit split put tests ahead of the code; content tested as a whole, history kept (no force push)",
    "2697618939377f51f7efed553baa18c17d544231": "design/a-pipeline: commit split put tests ahead of the code; content tested as a whole, history kept (no force push)",
    "d6784a1789899552f84afb7a2078e9b2bfdeba7e": "test-order bug in its test commit, fixed in cac27bd",
    "afccc4c1103afff340f007237cf7fb04e17dd375": "slice/0-support-lookup-session-mfa: its test setup moved a case draft to served, which the database refuses; fixed in afa9f59, history kept (no force push)",
    "6fc50eebecae5efbf8c4180196287c95b3a454ee": "slice/0-server-side-search: the cron entry point's feat follows a docs commit; its test commit came before that, history kept (no force push)",
    "c4bbd65353f9724a49a8266ac4a391d4b5948bd3": "slice/c-server-side-rules: server feat and screen feat both follow one test commit; branch head tested as a whole in #143, history kept (no force push)",
    "90d1211cf513fcb13b9d1a11b15bb89f02426194": "slice/d-server-side-rules: server feat and screen feat both follow one test commit; branch head tested as a whole in #143, history kept (no force push)",
    "9b672a82d72da8326dab326162b89ae7ec63b398": "slice/b-server-side-rules: server feat and screen feat both follow one test commit; branch head tested as a whole in #143, history kept (no force push)",
    "bee843b6361fc31900aff8b4e2011a3ca13f735c": "fix/safety-group-1: the word-per-line date-of-birth tests in 870730f9 pass only after 9627b9a1; branch head tested as a whole, history kept (no force push)",
    "fb186aa3df5d4bce72dc4dc4023abb2da79b4cc5": "feat/records-transcript: 0215 redefined close_stale_exports before 0802 creates it, so the database at this commit cannot be built; fixed by 0805 in 48a1df0f, history kept (no force push)",
    "7866441c790a11a5c467262f8aa25cf02631952d": "feat/records-transcript: 0215 redefined close_stale_exports before 0802 creates it, so the database at this commit cannot be built; fixed by 0805 in 48a1df0f, history kept (no force push)",
    "d448bd97773827b69f3fa66c5c8fc55c9253e8eb": "feat/records-transcript: transcript review fixes followed a test commit for a different change; the test file pass on this commit (16 passed), history kept (no force push)",
    "282b451a2c7a370ac1b2f3b0f2e08bbc17f969ee": "feat/embedder: the links floor test in 1097d950 failed here (recall 0.26, the spike 4(a) miss); fixed by the wider links pool in 9ff576a5, branch head tested as a whole, history kept (no force push)",
    "3c3b9653c94ce089fd977e51faa3cf34ef062425": "feat/embedder: image and CI model-cache wiring covered by 1097d950's tests, no test commit of its own; history kept (no force push)",
    "5a67267d770e14c474cc89695dff1e7c8e0de916": "feat/embedder: links ground-truth data only, covered by 1097d950's tests; history kept (no force push)",
    "f7b3c6bf883d1eec1b3e2d930fe114e685f2c5d8": "fix/upload-hardening: the audit assertion for a repeat claim arrived in this same commit (test_foundation_uploads.py, 7 lines) rather than one before it; it fails without the code beside it, history kept (no force push)",
    "71034143077e6c0093017c756cf9abbf2bab79b0": "docs/audit-15-background-processing: BG-11 and BG-16 test commits (2dc2cb9f, c550d053) were both made before their two feats, so each feat follows the other's tests; branch head tested as a whole, history kept (no force push)",
    "ff04f7edf9e07b36eb808b615c5ac59f6380b728": "docs/audit-15-background-processing: BG-11 and BG-16 test commits (2dc2cb9f, c550d053) were both made before their two feats, so each feat follows the other's tests; branch head tested as a whole, history kept (no force push)",
    "0b514238e81bc0a6f013d420a0be8c5b59852fb9": "feat/focus-user-choice: migration 0087 at 0b514238 cannot be built from zero (it spliced the purge order before `case_subject_keys` exists); fixed in fd339be3, with test 38add328; the branch head was tested as a whole, history kept (no force push)",
    "b1ef7a4a60c81d2dd4db20948160485f5cd26d71": "feat/focus-user-choice: built on top of migration 0087 as it was at 0b514238 (before fd339be3), so the database at this commit cannot be built; the branch head was tested as a whole, history kept (no force push)",
    "e5df6e949aaa636373ab4c372cc3452049bab54d": "feat/focus-user-choice: built on top of migration 0087 as it was at 0b514238 (before fd339be3), so the database at this commit cannot be built; the branch head was tested as a whole, history kept (no force push)",
    "3c8f5c6ee85cb7a7460dd93cda261689b36fadd1": "feat/focus-user-choice: its test commit 146af598 also holds the tests for the next commit (b4a97a2a), so they are not all green until then; branch head tested as a whole, history kept (no force push)",
    "b4a97a2aa2e0ac1bc6d9142e9c615a352ab4b4f8": "feat/focus-user-choice: follows 3c8f5c6e rather than a test commit; its tests are in 146af598, two commits before; branch head tested as a whole, history kept (no force push)",
    "c4fb3b2f99c34de7f8e4f9dddd4d0ed4b32b68fb": "fix/reaudit-2026-12-23: three slices worked in parallel, so this pipeline feat follows the setup test commit fed7a6cb (made green by 698d74a6) and not its own (4711dce4, three commits before); branch head tested as a whole (#398, every test step passed), history kept (no force push)",
    "6e362cac8c0abe9b6f33dd65fd4dc5f450a2914d": "feat/focus-union-routes: slices worked side by side on one branch, so this feat does not directly follow its own test commit (329cfba0, whose tests were run red there and green here), history kept (no force push)",
    "981d8a2f84e4076bc4141873f22b634fe1ae8c2d": "feat/focus-union-routes: slices worked side by side on one branch, so this feat does not directly follow its own test commit (4850cd3c, whose tests were run red there and green here but for one; one of them, results always shown, passes only from the next feat, 2ce5c7af), history kept (no force push)",
    "2ce5c7af0e7b778e239ac070b10020afb24faeff": "feat/focus-union-routes: slices worked side by side on one branch, so this feat does not directly follow its own test commit (4850cd3c, whose tests were run red there and green here), history kept (no force push)",
    "412dc28804eb08fae32a77cfab4c80c3a0765b27": "feat/focus-union-routes: slices worked side by side on one branch, so this feat does not directly follow its own test commit (fd2706b2, whose tests were run red there and green here but for one; one of them, the purge of the new tables, passes only from the next feat, b6f0f21b), history kept (no force push)",
    "b6f0f21bcd459c6475adb3ec5474cf79b26fe726": "feat/focus-union-routes: slices worked side by side on one branch, so this feat does not directly follow its own test commit (f0d3de27, whose tests were run red there and green here), history kept (no force push)",
    "58fe258124844ad6a06276a682ac9811c902cc7a": "feat/focus-union-routes: slices worked side by side on one branch, so this feat does not directly follow its own test commit (2755a932, whose tests were run red there and green here), history kept (no force push)",
    "58b95ad1ccc36b264b369293bd46c1d55a920df6": "feat/focus-union-routes: slices worked side by side on one branch, so this feat does not directly follow its own test commit (9cef6177, whose tests were run red there and green here), history kept (no force push)",
    "028a5d798796a89cdfdc54af4f2030a19e502ebd": "feat/focus-union-routes: slices worked side by side on one branch, so this feat does not directly follow its own test commit (7b298d15, whose tests were run red there and green here), history kept (no force push)",
    "ead9e8cbfef0f35c5c8195704a5e0a78587d3137": "feat/focus-union-routes: slices worked side by side on one branch, so this feat does not directly follow its own test commit (373438ee, whose tests were run red there and green here), history kept (no force push)",
    "d6eb9dfa5dc84e226ac3d78aca41df12076888d9": "feat/focus-union-routes: slices worked side by side on one branch, so this feat does not directly follow its own test commit (7e09678e, whose tests were run red there and green here), history kept (no force push)",
    "0325bf625c6e46f083e25b3e05c25697e899361d": "feat/focus-union-routes: slices worked side by side on one branch, so this feat does not directly follow its own test commit (cd69f37d, whose tests were run red there and green here), history kept (no force push)",
    "36c525eeb5ea609060c7c8bf13ea37c25da024b2": "feat/focus-union-routes: slices worked side by side on one branch, so this feat does not directly follow its own test commit (635375c9, whose tests were run red there and green here), history kept (no force push)",
    "29e872cdb1eaca9a2503d17459adf86ce8cadacd": "feat/focus-union-routes: slices worked side by side on one branch, so this feat does not directly follow its own test commit (1ff21b2c, whose tests were run red there and green here), history kept (no force push)",
    "7abc7a7c661bf088578c0b874127d01720954612": "feat/focus-union-routes: slices worked side by side on one branch, so this feat does not directly follow its own test commit (2a28c541, whose tests were run red there and green here), history kept (no force push)",
    "86157ce28e8f381b8aac872b2240bb7b83ee0ea3": "feat/focus-union-routes: slices worked side by side on one branch, so this feat does not directly follow its own test commit (0685155b, whose tests were run red there and green here), history kept (no force push)",
    "24350a9e667f50090011286e2a8bf1ac9d56245e": "feat/focus-union-routes: slices worked side by side on one branch, so this feat does not directly follow its own test commit (efa44f0f, whose tests were run red there and green here), history kept (no force push)",
    "e9625f7e5bb12df3a33529f59d551846d0c7cb7c": "feat/focus-union-routes: slices worked side by side on one branch, so this feat does not directly follow its own test commit (f2997424, whose tests were run red there and green here), history kept (no force push)",
    "3b3e26f49bcaf73cac82e229c9c25e9b8cc683b8": "feat/focus-union-routes: slices worked side by side on one branch, so this feat does not directly follow its own test commit (aa99a095, whose tests were run red there and green here), history kept (no force push)",
    "7c0be75fa7db8449e475d564ff5bfe76b8569983": "feat/focus-union-routes: slices worked side by side on one branch, so this feat does not directly follow its own test commit (97fc65c8, whose tests were run red there and green here), history kept (no force push)",
    "a8e9706b6482250d1332333496b40cf2abde5467": "feat/focus-union-routes: a foundation change made for the reader slice, whose failing tests came first in its own commit 01928b3a; run red there; the sample-size test passes here and all of them pass only from the reader's own feat, d322d7f6, history kept (no force push)",
    "9d7382940c13ab04657a758f8acc7f15127386ab": "feat/focus-union-routes: a foundation change made for the pipeline slice, whose failing tests came first in its own commit e6ac629b; run red there and green here, history kept (no force push)",
    "2d5fc16d9c0cead3ea09957ea080ecba6fd6e350": "feat/focus-union-routes: two foundation test commits (18bfea02, 6f552f77) were made before their two feats, so this feat follows the other's tests; its own tests from 18bfea02 pass here and 6f552f77's pass at 8622ec04, branch head tested as a whole (#400), history kept (no force push)",
    "f4e7b889b8b9dca3b09f61fbff4b324b3f47eb9b": "feat/focus-union-routes: server feat (1403d317) and screen feat both follow one test commit (d04f60b4); branch head tested as a whole (#400), history kept (no force push)",
}


def git(*args: str, cwd: str | None = None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def changed_tests(sha: str) -> list[str]:
    files = git("diff-tree", "--no-commit-id", "--name-only", "--diff-filter=d", "-r", sha).splitlines()
    return [f for f in files if f.startswith(TEST_PREFIXES) and not f.endswith((".json", ".md"))
            and (f.startswith("api/") or WEB_TEST_RE.search(f))]


def root_db_port(root: str) -> str:
    """The database port of the current checkout's local Supabase project."""
    try:
        out = subprocess.run(["supabase", "status", "-o", "env"], cwd=root, capture_output=True, text=True,
                             check=False).stdout
    except OSError:
        return DEFAULT_DB_PORT
    match = re.search(r'^DB_URL="?postgresql://[^@]+@[^:/]+:(\d+)/', out, re.MULTILINE)
    return match.group(1) if match else DEFAULT_DB_PORT


def use_checkout_config(root: str, workdir: str) -> None:
    """Point the temporary worktree at the checkout's own project (its config.toml may differ from HEAD's)."""
    src = os.path.join(root, "supabase", "config.toml")
    if os.path.exists(src):
        os.makedirs(os.path.join(workdir, "supabase"), exist_ok=True)
        shutil.copyfile(src, os.path.join(workdir, "supabase", "config.toml"))


def use_root_supabase_config(root: str, workdir: str) -> None:
    """The temporary worktree checks out the committed config (the main project); use the caller's own."""
    use_checkout_config(root, workdir)


def project_id(workdir: str) -> str:
    text = (Path(workdir) / "supabase" / "config.toml").read_text()
    m = re.search(r'^project_id\s*=\s*"([^"]+)"', text, re.MULTILINE)
    return m.group(1) if m else ""


def assert_same_project(root: str, workdir: str) -> None:
    if project_id(root) != project_id(workdir):
        sys.exit(f"Refusing to reset: project_id {project_id(workdir)!r} in the temporary worktree "
                 f"differs from {project_id(root)!r} in the invoking checkout.")


def assert_own_project(root: str) -> None:
    """A linked worktree on the committed project_id shares the main checkout's database; never reset it."""
    if (Path(root) / ".git").is_file() and project_id(root) == MAIN_PROJECT:
        sys.exit(f"Refusing to reset: this worktree uses the main checkout's project {MAIN_PROJECT!r}. "
                 "Give it its own project_id and ports in supabase/config.toml first.")


def test_env(root: str, base: dict[str, str], port: str | None = None) -> dict[str, str]:
    """The environment for a commit's api tests: the checkout's database, never an inherited PACKS_DIR."""
    # An inherited PACKS_DIR (e.g. from scripts/local_api_env.sh) points at the current
    # checkout's packs, not this commit's; drop it so each commit tests its own packs.
    env = {k: v for k, v in base.items() if k != "PACKS_DIR"}
    if not all(env.get(name) for name in DB_ROLES):
        port = port or root_db_port(root)
        for name, cred in DB_ROLES.items():
            env[name] = env.get(name) or f"postgresql://{cred}@127.0.0.1:{port}/postgres"
    return env


test_env.__test__ = False  # type: ignore[attr-defined]  # not a pytest test when imported


_loaded_db: list[str] = []  # tree hash of the supabase/ folder the local database was last reset from


def reset_db(sha: str, workdir: str, root: str) -> None:
    if os.environ.get("RED_GREEN_DB_RESET") == "0" or not shutil.which("supabase"):
        return
    tree = git("rev-parse", f"{sha}:supabase")
    if _loaded_db and _loaded_db[-1] == tree:
        return
    assert_own_project(root)
    use_checkout_config(root, workdir)
    assert_same_project(root, workdir)
    subprocess.run(["supabase", "db", "reset", "--workdir", workdir], check=True, capture_output=True)
    _loaded_db.append(tree)


def pytest_argv(root: str, files: list[str]) -> list[str]:
    """pytest for a commit's api tests, without the invoking checkout's api/ on sys.path.

    The editable install's .pth adds that folder, and `tests` is a namespace package, so a helper the
    commit does not have yet would be imported from the checkout and a red test would pass.
    """
    drop = os.path.realpath(os.path.join(root, "api"))
    code = ("import os, sys; "
            f"sys.path[:] = [p for p in sys.path if os.path.realpath(p or '.') != {drop!r}]; "
            "import pytest; sys.exit(pytest.main(sys.argv[1:]))")
    return [sys.executable, "-c", code, "-q", *files]


def run_tests(sha: str, files: list[str]) -> bool:
    root = git("rev-parse", "--show-toplevel")
    with tempfile.TemporaryDirectory() as tmp:
        git("worktree", "add", "--detach", tmp, sha)
        try:
            ok = True
            reset_db(sha, tmp, root)
            py = [f for f in files if f.startswith("api/") and f.endswith(".py")]
            ts = [f for f in files if f.startswith("web/")]
            if py:
                env = test_env(root, dict(os.environ))
                ok &= subprocess.run(pytest_argv(root, [f.removeprefix("api/") for f in py]),
                                     cwd=f"{tmp}/api", env=env, check=False).returncode == 0
            if ts:
                unit = [f.removeprefix("web/") for f in ts if not f.startswith("web/e2e/")]
                if unit:
                    subprocess.run(["pnpm", "install", "--frozen-lockfile"], cwd=f"{tmp}/web", check=True)
                    ok &= subprocess.run(["pnpm", "vitest", "run", *unit], cwd=f"{tmp}/web",
                                         check=False).returncode == 0
            return ok
        finally:
            git("worktree", "remove", "--force", tmp)


def feat_pairs(base: str) -> list[tuple[str, str | None]]:
    """Each feat commit in base..HEAD with its parent (merged branches interleave in rev-list order)."""
    pairs: list[tuple[str, str | None]] = []
    for line in git("rev-list", "--reverse", "--parents", f"{base}..HEAD").splitlines():
        sha, *parents = line.split()
        if git("log", "-1", "--format=%s", sha).startswith("feat"):
            pairs.append((sha, parents[0] if len(parents) == 1 else None))
    return pairs


def test_commit_for(feat: str, base: str) -> str | None:
    """The test commit a feat answers (see the top of this file), or None."""
    parents = git("log", "-1", "--format=%P", feat).split()
    if len(parents) != 1:
        return None
    parent = parents[0]
    earlier = [line.split(" ", 1) for line in
               git("log", "--topo-order", "--no-merges", "--format=%H %s", f"{base}..{parent}").splitlines()]
    tests = [(sha, subject) for sha, subject in earlier if subject.startswith("test")]
    named = re.search(r"^Tests:\s*([0-9a-f]{7,40})\s*$", git("log", "-1", "--format=%b", feat), re.MULTILINE)
    if named:
        return next((sha for sha, _ in tests if sha.startswith(named.group(1))), None)
    if git("log", "-1", "--format=%s", parent).startswith("test"):
        return parent
    scope = re.match(r"feat\(([^)]+)\)", git("log", "-1", "--format=%s", feat))
    if not scope:
        return None
    return next((sha for sha, subject in tests if subject.startswith(f"test({scope.group(1)})")), None)


test_commit_for.__test__ = False  # type: ignore[attr-defined]  # not a pytest test when imported


def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else "origin/main"
    pairs = feat_pairs(base)
    failures = []
    for sha, prev in pairs:
        if sha in EXCUSED:
            print(f"{sha[:8]} skipped: {EXCUSED[sha]}")
            continue
        msg = git("log", "-1", "--format=%s", sha)
        answered = test_commit_for(sha, base)
        if not prev or not answered:
            failures.append(f"{sha[:8]} '{msg}' is not preceded by a test commit of its own "
                            "(name it with a 'Tests: <sha>' line)")
            continue
        tests = changed_tests(answered)
        if not tests:
            failures.append(f"{answered[:8]} adds no test files")
            continue
        if run_tests(prev, tests):
            failures.append(f"{sha[:8]}: the tests from {answered[:8]} already passed before it (not red)")
        if not run_tests(sha, tests):
            failures.append(f"{sha[:8]}: the tests from {answered[:8]} do not pass at it (not green)")
    if _loaded_db:
        root = git("rev-parse", "--show-toplevel")
        if _loaded_db[-1] != git("rev-parse", "HEAD:supabase"):
            subprocess.run(["supabase", "db", "reset", "--workdir", root], check=True, capture_output=True)
    if failures:
        print("Red-then-green check failed:\n- " + "\n- ".join(failures))
        return 1
    print(f"Red-then-green check passed for {len(pairs)} feat commits.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
