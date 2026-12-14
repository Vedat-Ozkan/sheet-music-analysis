import ast
import json
import re
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
KEPT = {"usage", "users"}
NOT_STORED = {"application", "audio", "image", "text", "openai", "projects", "subscriptions", "out"}
DAYS = 90


def deletion_rules():
    deploy = (ROOT / "server" / "deploy.sh").read_text()
    lifecycle = re.search(r"cat > /tmp/\$SERVICE-lifecycle\.json <<'EOF'\n(.*?)\nEOF", deploy, re.S)[1]
    return [rule["condition"] for rule in json.loads(lifecycle)["rule"] if rule["action"]["type"] == "Delete"]


def stored_prefixes():
    found = set()
    for source in (ROOT / "server").glob("*.py"):
        for node in ast.walk(ast.parse(source.read_text())):
            if isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[0], ast.Constant):
                node = node.values[0]
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if prefix := re.match(r"([a-z][a-z0-9_-]*)/", node.value):
                    found.add(prefix[1])
    return found - NOT_STORED


def test_every_folder_the_server_stores_in_is_deleted_by_a_rule_or_kept_on_purpose():
    covered = {prefix.rstrip("/") for rule in deletion_rules() for prefix in rule["matchesPrefix"]}
    assert stored_prefixes() - KEPT <= covered, (stored_prefixes() - KEPT) - covered


def test_users_files_are_deleted_after_the_days_the_privacy_page_names():
    [files] = [rule for rule in deletion_rules() if "scores/" in rule["matchesPrefix"]]
    assert files["age"] == DAYS
    assert f"Score files are kept for {DAYS} days from storage" in (ROOT / "site" / "privacy.html").read_text()


def test_no_copy_of_a_users_file_is_kept_here_past_its_days():
    users = ROOT / "tests" / "data" / "users"
    if not users.exists():
        pytest.skip("no copies of users' files on this computer")
    oldest = time.time() - DAYS * 86400
    expired = sorted(str(path.relative_to(users)) for path in users.rglob("*") if path.is_file() and path.stat().st_mtime < oldest)
    assert not expired, f"delete these copies of users' files, older than {DAYS} days: {expired}"
