"""
test_email_ids.py — processed Message-IDs of the IMAP poller: last-seen
tracking, expiry, runaway guard, and lifting of the age-based blocks set by
versions up to 1.8.10.

Runs the real polling cycle (_imap_process) against a fake IMAP mailbox.
"""

import json
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

import pytest

from dispatch import email_poller as ep

CID = "testids00001"


def _ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def _mail(msg_id: str, sender: str = "a@example.com") -> bytes:
    m = EmailMessage()
    m["Message-ID"], m["From"], m["Subject"] = msg_id, sender, "scan"
    m.set_content("see attachment")
    m.add_attachment(b"%PDF-1.4 fake", maintype="application", subtype="pdf",
                     filename="scan.pdf")
    return bytes(m)


class FakeIMAP:
    """Mailbox whose messages always stay UNSEEN (worst case for duplicates)."""
    messages: list = []
    search_status = "OK"

    def __init__(self, *a, **k): pass
    def login(self, *a): pass
    def select(self, *a): pass
    def logout(self): pass
    def store(self, *a): pass
    def expunge(self): pass

    def search(self, *a):
        uids = " ".join(str(i) for i in range(len(self.messages)))
        return self.search_status, [uids.encode()]

    def fetch(self, uid, _what):
        return "OK", [(b"", self.messages[int(uid)])]


@pytest.fixture
def box(monkeypatch, tmp_path):
    """Isolated poller: fake mailbox, own data/input folders, one account."""
    cfg = {"email_configs": [{
        "id": CID, "name": "lab", "enabled": True, "host": "imap.example.com",
        "port": 993, "username": "u", "password_enc": "x", "action": "ignore",
        "polling_blocked": False}]}
    monkeypatch.setattr(ep, "DATA_DIR", tmp_path)
    monkeypatch.setattr(ep, "INPUT_DIR", tmp_path / "input")
    (tmp_path / "input").mkdir()
    monkeypatch.setattr(ep, "GuardedIMAP4_SSL", FakeIMAP)
    monkeypatch.setattr(ep, "decrypt_password_checked", lambda enc: "pw")
    monkeypatch.setattr(ep, "get_config", lambda: cfg)
    monkeypatch.setattr(ep, "update_config", lambda upd: cfg.update(upd))
    monkeypatch.setattr(FakeIMAP, "messages", [])
    monkeypatch.setattr(FakeIMAP, "search_status", "OK")

    class Box:
        account = cfg["email_configs"][0]
        events: list = []
        def poll(self): ep._imap_process(dict(self.account))
        def pdfs(self): return len(list((tmp_path / "input").glob("*.pdf")))
        def ids(self): return ep._proc_ids_load(CID)
        def write(self, data): ep._proc_ids_path(CID).write_text(json.dumps(data))
    b = Box()
    b.events = []
    monkeypatch.setattr(ep, "log_event",
                        lambda lvl, msg, *a, **k: b.events.append((lvl, str(msg))))
    return b


class TestExpiry:
    def test_message_still_present_is_never_forgotten(self, box):
        # The reason why IDs are not simply dropped by age: the message is
        # still returned by the server and would be imported again.
        box.write({"ids": ["<old>"], "seen": {"<old>": _ago(400)}})
        FakeIMAP.messages = [_mail("<old>")]
        box.poll()
        box.poll()
        assert box.pdfs() == 0
        assert ep._parse_ts(box.ids()["<old>"]) > ep._parse_ts(_ago(1))

    def test_message_gone_is_forgotten_after_ttl(self, box):
        ttl = ep.EMAIL_ID_TTL_DAYS
        box.write({"ids": ["<gone>", "<recent>"],
                   "seen": {"<gone>": _ago(ttl + 1), "<recent>": _ago(ttl - 1)}})
        box.poll()
        assert list(box.ids()) == ["<recent>"]

    def test_failed_search_forgets_nothing(self, box):
        box.write({"ids": ["<gone>"], "seen": {"<gone>": _ago(400)}})
        FakeIMAP.search_status = "NO"
        box.poll()
        assert list(box.ids()) == ["<gone>"]

    def test_new_message_imported_once(self, box):
        FakeIMAP.messages = [_mail("<new>")]
        box.poll()
        box.poll()
        assert box.pdfs() == 1

    def test_filtered_message_recorded(self, box):
        box.account["filter_from"] = "someone@else"
        FakeIMAP.messages = [_mail("<filtered>")]
        box.poll()
        assert box.pdfs() == 0 and "<filtered>" in box.ids()


class TestFileFormat:
    def test_old_format_dated_now(self, box):
        # Files up to 1.8.10 have no per-ID date: keep the IDs a full TTL.
        box.write({"ids": ["<a>", "<b>"], "oldest": _ago(200)})
        box.poll()
        assert list(box.ids()) == ["<a>", "<b>"]

    def test_file_readable_by_older_versions(self, box):
        ep._proc_ids_save(CID, {"<a>": _ago(3), "<b>": _ago(5)})
        data = json.loads(ep._proc_ids_path(CID).read_text())
        assert data["ids"] == ["<a>", "<b>"]
        assert data["oldest"] == data["seen"]["<b>"]

    @pytest.mark.parametrize("seen", [None, [], {"<a>": "garbage"}, {"<a>": 5}])
    def test_invalid_dates_tolerated(self, box, seen):
        box.write({"ids": ["<a>", 7], "seen": seen})
        box.poll()
        assert list(box.ids()) == ["<a>"]


class TestGuard:
    def test_first_message_age_does_not_block(self, box):
        box.write({"ids": ["<a>"], "oldest": _ago(120)})
        box.poll()
        assert not box.account["polling_blocked"]

    def test_id_limit_blocks(self, box, monkeypatch):
        monkeypatch.setattr(ep, "EMAIL_MAX_IDS", 3)
        FakeIMAP.messages = [_mail(f"<{i}>") for i in range(3)]
        box.poll()
        assert box.account["polling_blocked"]
        assert any(lvl == "error" for lvl, _ in box.events)

    def _run_loop_once(self, monkeypatch):
        polled = []
        monkeypatch.setattr(ep, "_imap_process", lambda ec: polled.append(ec["id"]))
        monkeypatch.setattr(ep, "_email_last_poll", {})

        class OneShot:
            done = False
            def is_set(self): return self.done
            def wait(self, _s): self.done = True
        monkeypatch.setattr(ep, "_email_stop", OneShot())
        ep._imap_poll()
        return polled

    def test_age_block_lifted_keeping_ids(self, box, monkeypatch):
        box.account["polling_blocked"] = True
        box.write({"ids": ["<a>"], "oldest": _ago(90)})
        assert self._run_loop_once(monkeypatch) == [CID]
        assert not box.account["polling_blocked"]
        assert list(box.ids()) == ["<a>"]

    def test_id_limit_block_stays(self, box, monkeypatch):
        monkeypatch.setattr(ep, "EMAIL_MAX_IDS", 3)
        box.account["polling_blocked"] = True
        box.write({"ids": ["<a>", "<b>", "<c>"]})
        assert self._run_loop_once(monkeypatch) == []
        assert box.account["polling_blocked"]


def test_reset_route_empties_file(client):
    r = client.post("/api/email/configs", json={
        "name": "reset-ids", "host": "imap.example.com", "username": "reset-ids"})
    cid = r.get_json()["config"]["id"]
    try:
        ep._proc_ids_save(cid, {"<a>": _ago(1)})
        assert client.post(f"/api/email/reset_ids/{cid}").status_code == 200
        assert ep._proc_ids_load(cid) == {}
    finally:
        client.delete(f"/api/email/configs/{cid}")
