import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


def deploy(tmp_path, *stage, **env):
    called = tmp_path / "called"
    for tool in ("git", "gcloud"):
        stub = tmp_path / tool
        stub.write_text(f'#!/bin/sh\necho {tool} "$@" >> {called}\nexit 1\n')
        stub.chmod(0o755)
    clean = {key: value for key, value in os.environ.items() if key not in ("CAREFUL_READING", "SCAN_READER", "ASK_FOR_FEEDBACK")}
    run = subprocess.run(["bash", str(ROOT / "server/deploy.sh"), "sheet-music-analysis", *stage], capture_output=True, text=True,
                         env={**clean, "PATH": f"{tmp_path}:{clean['PATH']}", **env})
    return run, called.read_text() if called.exists() else ""


def test_a_production_deploy_that_does_not_name_where_the_careful_reading_is_offered_stops_before_anything_runs(tmp_path):
    run, called = deploy(tmp_path)
    assert run.returncode == 1 and "CAREFUL_READING" in run.stderr
    assert called == ""


def test_a_production_deploy_that_switches_the_careful_reading_off_on_purpose_goes_on(tmp_path):
    run, called = deploy(tmp_path, CAREFUL_READING="", SCAN_READER="", ASK_FOR_FEEDBACK="")
    assert called.startswith("git ")


def test_a_production_deploy_that_does_not_name_the_reader_of_scans_stops_before_anything_runs(tmp_path):
    run, called = deploy(tmp_path, CAREFUL_READING="")
    assert run.returncode == 1 and "SCAN_READER" in run.stderr
    assert called == ""


def test_a_production_deploy_that_does_not_say_whether_to_ask_for_feedback_stops_before_anything_runs(tmp_path):
    run, called = deploy(tmp_path, CAREFUL_READING="", SCAN_READER="")
    assert run.returncode == 1 and "ASK_FOR_FEEDBACK" in run.stderr
    assert called == ""


def test_a_mistyped_scan_reader_stops_a_staging_deploy_before_anything_runs(tmp_path):
    run, called = deploy(tmp_path, "staging", SCAN_READER="Homr")
    assert run.returncode == 1 and "SCAN_READER" in run.stderr
    assert called == ""


def test_a_staging_deploy_with_homr_goes_on(tmp_path):
    run, called = deploy(tmp_path, "staging", SCAN_READER="homr")
    assert called.startswith("gcloud ")


def released(tmp_path, *stage, **env):
    called = tmp_path / "called"
    for tool in ("git", "gcloud", "gh"):
        (tmp_path / tool).write_text(f'''#!/bin/sh
echo {tool} "$@" >> {called}
case "$*" in
  "rev-parse --show-toplevel") echo {ROOT} ;;
  "rev-parse HEAD"|"rev-parse origin/main"|"rev-list"*) echo c0mm1t ;;
  "repo view"*) echo owner/repo ;;
  "run list"*) echo 1 c0mm1t ;;
  "run view"*) echo true ;;
  "secrets versions list"*) echo 7 ;;
esac
''')
        (tmp_path / tool).chmod(0o755)
    clean = {key: value for key, value in os.environ.items() if key not in ("CAREFUL_READING", "SCAN_READER", "ASK_FOR_FEEDBACK")}
    run = subprocess.run(["bash", str(ROOT / "server/deploy.sh"), "sheet-music-analysis", *stage], capture_output=True, text=True,
                         env={**clean, "PATH": f"{tmp_path}:{clean['PATH']}", "CAREFUL_READING": "", "ASK_FOR_FEEDBACK": "", **env})
    assert run.returncode == 0, run.stderr
    return run.stdout, called.read_text().splitlines()


@pytest.mark.parametrize("stage", [(), ("staging",)], ids=["production", "staging"])
@pytest.mark.parametrize("reader", ["homr", ""], ids=["homr", "ours"])
def test_homr_is_built_checked_and_switched_on_only_when_the_deploy_names_it(tmp_path, stage, reader):
    said, called = released(tmp_path, *stage, SCAN_READER=reader)
    builds = [line for line in called if line.startswith("gcloud builds submit")]
    deploys = [line for line in called if line.startswith("gcloud run deploy")]
    assert builds and all(line.endswith(f"_SCAN_READER={reader}") for line in builds)
    assert len(deploys) == 1 and f"@SCAN_READER={reader}" in deploys[0] and "/tree/c0mm1t@" in deploys[0]
    assert said.startswith(f"Deploying to {stage[0] if stage else 'production'}: scans will be read by {reader or 'our reader'}\n")
    assert f"Scans are read by {reader or 'our reader'}" in said


def test_naming_homr_does_not_skip_the_checks_of_a_production_deploy(tmp_path):
    run, called = deploy(tmp_path, SCAN_READER="homr")
    assert run.returncode == 1 and "CAREFUL_READING" in run.stderr and called == ""
    run, called = deploy(tmp_path, SCAN_READER="homr", CAREFUL_READING="", ASK_FOR_FEEDBACK="")
    assert run.returncode == 1 and called == "git fetch -q origin main\n"
