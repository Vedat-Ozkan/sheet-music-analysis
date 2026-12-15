import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).parent.parent


def deploy(tmp_path, *stage, **env):
    called = tmp_path / "called"
    for tool in ("git", "gcloud"):
        stub = tmp_path / tool
        stub.write_text(f'#!/bin/sh\necho {tool} "$@" >> {called}\nexit 1\n')
        stub.chmod(0o755)
    clean = {key: value for key, value in os.environ.items() if key not in ("CAREFUL_READING", "SCAN_READER")}
    run = subprocess.run(["bash", str(ROOT / "server/deploy.sh"), "sheet-music-analysis", *stage], capture_output=True, text=True,
                         env={**clean, "PATH": f"{tmp_path}:{clean['PATH']}", **env})
    return run, called.read_text() if called.exists() else ""


def test_a_production_deploy_that_does_not_name_where_the_careful_reading_is_offered_stops_before_anything_runs(tmp_path):
    run, called = deploy(tmp_path)
    assert run.returncode == 1 and "CAREFUL_READING" in run.stderr
    assert called == ""


def test_a_production_deploy_that_switches_the_careful_reading_off_on_purpose_goes_on(tmp_path):
    run, called = deploy(tmp_path, CAREFUL_READING="")
    assert called.startswith("git ")


def test_a_mistyped_scan_reader_stops_a_staging_deploy_before_anything_runs(tmp_path):
    run, called = deploy(tmp_path, "staging", SCAN_READER="Homr")
    assert run.returncode == 1 and "SCAN_READER" in run.stderr
    assert called == ""


def test_a_staging_deploy_with_homr_goes_on(tmp_path):
    run, called = deploy(tmp_path, "staging", SCAN_READER="homr")
    assert called.startswith("gcloud ")
