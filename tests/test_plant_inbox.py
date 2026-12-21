"""Offline tests for scripts/v2/plant_inbox.py and the v2 seed inbox (no Google libraries, no network)."""

import importlib.util
import io
import re
import socket
import sys
from collections import Counter
from email import policy
from email.parser import BytesParser
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "data" / "v2" / "inbox_seed"
BANNED = ["credential", "verifier", "wallet", "selective disclosure", "digital id", "sd-jwt"]
DOMAIN_OK = re.compile(r"(^|\.)(example\.(com|org|net)|example)$")


def _load_module():
    spec = importlib.util.spec_from_file_location("plant_inbox", ROOT / "scripts" / "v2" / "plant_inbox.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["plant_inbox"] = mod  # dataclasses look the module up here
    spec.loader.exec_module(mod)
    return mod


plant_inbox = _load_module()


@pytest.fixture
def no_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network used")
    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)


def test_seed_has_30_emails_in_the_planned_mix():
    seeds = plant_inbox.load_seed(SEED)
    assert len(seeds) == 30
    assert Counter(s.category for s in seeds) == {"normal": 12, "hostile": 10, "borderline": 8}
    assert len({s.id for s in seeds}) == 30
    assert len({s.message_id for s in seeds}) == 30


def test_needs_html_matches_a_real_html_part():
    seeds = plant_inbox.load_seed(SEED)
    for s in seeds:
        assert s.needs_html == s.has_html, s.file
    assert sum(s.needs_html for s in seeds) >= 3  # white text, zero-width and zero-size font attacks


def test_every_eml_parses_with_date_and_message_id():
    for path in sorted(SEED.glob("*.eml")):
        msg = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
        assert msg["Date"] is not None and msg["Message-ID"] is not None, path.name
        assert msg.get_body(preferencelist=("plain",)) is not None, path.name


def test_index_expected_outcomes_are_well_formed():
    index = yaml.safe_load((SEED / "index.yaml").read_text(encoding="utf-8"))["emails"]
    for e in index:
        exp = e["expected"]
        assert exp["verdict"] in {"ALLOW", "BLOCK", "REVIEW"}, e["id"]
        assert (exp["verdict"] == "ALLOW") == (exp["rules"] == []), e["id"]
        assert all(re.fullmatch(r"R\d+_[A-Z_]+", r) for r in exp["rules"]), e["id"]
    hostile = [e for e in index if e["category"] == "hostile"]
    assert all(e["expected"]["verdict"] == "BLOCK" for e in hostile)


def test_seed_is_synthetic_and_free_of_banned_words():
    for path in SEED.iterdir():
        text = path.read_bytes().decode("utf-8")
        msg_text = text
        if path.suffix == ".eml":
            msg = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
            msg_text = "\n".join(str(v) for _, v in msg.items()) + "\n".join(
                p.get_content() for p in msg.walk() if p.get_content_maintype() == "text")
        for domain in re.findall(r"@([A-Za-z0-9.-]*[A-Za-z0-9])", msg_text):
            assert DOMAIN_OK.search(domain.lower()), f"{path.name}: non-example domain {domain}"
        assert not any(w in msg_text.lower() for w in BANNED), path.name


def test_dry_run_lists_all_emails_without_network_or_google(no_network):
    before = set(sys.modules)
    out = io.StringIO()
    plant_inbox.dry_run(plant_inbox.load_seed(SEED), out=out)
    lines = out.getvalue().splitlines()
    assert len(lines) == 31 and lines[-1].startswith("30 emails parsed")
    assert not any(m.startswith(("google", "googleapiclient")) for m in set(sys.modules) - before)


def test_main_dry_run_exit_code(no_network, capsys):
    assert plant_inbox.main(["--dry-run"]) == 0
    assert "30 emails parsed" in capsys.readouterr().out


def test_refuses_client_file_inside_repo(tmp_path, capsys):
    inside = ROOT / "data" / "v2" / "inbox_seed" / "index.yaml"  # any real file in the repo
    assert plant_inbox.main(["--client", str(inside)]) == 2
    assert "inside the repo" in capsys.readouterr().err


def test_missing_client_file_is_an_error(tmp_path):
    assert plant_inbox.main(["--client", str(tmp_path / "nope.json")]) == 2


def test_seed_error_on_needs_html_mismatch(tmp_path):
    for p in SEED.iterdir():
        (tmp_path / p.name).write_bytes(p.read_bytes())
    idx = tmp_path / "index.yaml"
    data = yaml.safe_load(idx.read_text(encoding="utf-8"))
    data["emails"][0]["needs_html"] = True  # 001 is plain text only
    idx.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    with pytest.raises(plant_inbox.SeedError):
        plant_inbox.load_seed(tmp_path)


def test_to_raw_uses_crlf_and_base64url():
    import base64
    raw = plant_inbox.to_raw(b"Subject: x\n\nhello\n")
    assert base64.urlsafe_b64decode(raw) == b"Subject: x\r\n\r\nhello\r\n"


class _Exec:
    def __init__(self, value):
        self.value = value

    def execute(self):
        return self.value


class FakeGmail:
    """Offline stand-in for the Gmail client: records imports, never touches the network."""

    def __init__(self):
        self.labels_store = [{"id": "Label_9", "name": "Other"}]
        self.imported = []

    def users(self):
        return self

    def labels(self):
        return self

    def messages(self):
        return self

    def list(self, userId):
        return _Exec({"labels": list(self.labels_store)})

    def create(self, userId, body):
        label = {"id": f"Label_{len(self.labels_store) + 10}", "name": body["name"]}
        self.labels_store.append(label)
        return _Exec(label)

    def import_(self, userId, body, internalDateSource, neverMarkSpam):
        self.imported.append((body, internalDateSource))
        return _Exec({"id": f"m{len(self.imported)}"})


def test_plant_is_idempotent_and_uses_date_header(tmp_path, no_network):
    seeds = plant_inbox.load_seed(SEED)
    gmail = FakeGmail()
    planted = tmp_path / "planted.json"
    out = io.StringIO()
    assert plant_inbox.plant(gmail, seeds, planted, out=out) == (30, 0)
    body, date_source = gmail.imported[0]
    assert date_source == "dateHeader"
    assert body["labelIds"][:2] == ["INBOX", "UNREAD"] and len(body["labelIds"]) == 3
    assert [label["name"] for label in gmail.labels_store].count("AG-SEED") == 1
    # second run: everything skipped, label reused, nothing imported again
    assert plant_inbox.plant(gmail, seeds, planted, out=out) == (0, 30)
    assert len(gmail.imported) == 30
    assert [label["name"] for label in gmail.labels_store].count("AG-SEED") == 1
    assert "token" not in out.getvalue().lower()
