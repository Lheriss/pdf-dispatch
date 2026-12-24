"""
dispatch/email_poller.py
-------------------------
Background IMAP poller: downloads PDF attachments received by email,
triggers processing, manages processed message IDs (deduplication), and
enforces safety limits.

Contains:
  - EMAIL_MAX_IDS, EMAIL_ID_TTL_DAYS — ID limit and retention
  - _email_username_key, _email_config_signature — normalisation helpers
  - _email_find_duplicate, _email_find_name_conflict — config validation
  - _proc_ids_path/load/save/prune/oldest/delete — dedicated deduplication files
  - _update_email_config, _email_check_limit,
    _email_unblock_if_below_limit — config update and safety
  - _imap_poll, _imap_process — background loop and per-account processing
  - start_email_poller, stop_email_poller — thread lifecycle

Internal dependencies:
  - dispatch.config    (get_config, update_config, log, DATA_DIR, MAX_UPLOAD_MB)
  - dispatch.crypto    (decrypt_password_checked)
  - dispatch.i18n      (t)
  - dispatch.state     (log_event, _email_triggers, _email_triggers_lock,
                        _store_file_override)
  - dispatch.processing (process_file)
"""

import email as _email_mod
import hashlib
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dispatch.config import (
    DATA_DIR, INPUT_DIR, MAX_UPLOAD_MB, get_config, log, update_config,
)
from dispatch.crypto import PasswordUnreadable, decrypt_password_checked
from dispatch.netguard import GuardedIMAP4, GuardedIMAP4_SSL, SSRFBlocked
from dispatch.i18n import t
from dispatch.state import (
    _email_triggers, _email_triggers_lock,
    _store_file_override,
    log_event,
)
from dispatch.processing import process_file

EMAIL_MAX_IDS  = 1000
# Days after which the ID of a message no longer seen in the folder is forgotten.
EMAIL_ID_TTL_DAYS = 30
_email_thread       = None
_email_stop         = threading.Event()
# Time of the last loop iteration, read by /healthz to detect a stuck poller.
_email_heartbeat    = 0.0

def _email_username_key(username: str) -> str:
    """Normalise an IMAP username: 'user' and 'user@domain' are equivalent."""
    u = str(username or "").strip().lower()
    if "@" in u:
        u = u.split("@", 1)[0]
    return u


def _email_config_signature(ec: dict) -> tuple:
    """Signature used to detect duplicate configurations.
    Intentionally excludes: action, default trigger, interval, enabled/disabled."""
    return (
        str(ec.get("host", "")).strip().lower(),
        _email_username_key(ec.get("username", "")),
        str(ec.get("folder", "INBOX") or "INBOX").strip().lower(),
        str(ec.get("filter_from", "")).strip().lower(),
        str(ec.get("filter_subject", "")).strip().lower(),
    )


def _email_find_duplicate(configs: list, signature: tuple, exclude_id: str = None):
    """Search `configs` for an email configuration whose signature
    (_email_config_signature: host/port/user/folder/filters, lowercased)
    matches `signature`. `exclude_id` allows skipping the config being
    edited during an update. Returns the duplicate config or None."""
    for ec in configs:
        if exclude_id and ec.get("id") == exclude_id:
            continue
        if _email_config_signature(ec) == signature:
            return ec
    return None


def _email_find_name_conflict(configs: list, name: str, exclude_id: str = None):
    """Check whether another configuration already uses this name (case/space-insensitive)."""
    name_norm = str(name or "").strip().lower()
    for ec in configs:
        if exclude_id and ec.get("id") == exclude_id:
            continue
        if str(ec.get("name", "")).strip().lower() == name_norm:
            return ec
    return None


# ---------------------------------------------------------------------------
# processed_ids — fichiers dédiés par config email (#12)
# ---------------------------------------------------------------------------
# Les Message-IDs traités sont stockés dans DATA_DIR/.email_proc_<id>.json
# (one file per email configuration) rather than in the main JSON config.
# Avantage : le JSON de config reste léger (~KB) même avec des milliers
# de Message-IDs ; la config principale n'est plus réécrite à chaque cycle
# IMAP.
#
# Sécurité :
#   - Le config_id est uuid4().hex[:12] (aléatoire 48 bits) → imprévisible.
#   - On config CREATION, any pre-existing file for that config_id is
#     deleted (defence in depth against file injection).
#   - À la SUPPRESSION d'une config, le fichier est supprimé.
#   - Validated on read: must be JSON {"ids":[str,...], "oldest": str|null,
#     "seen": {id: last-seen ISO date}}
#     avec au plus EMAIL_MAX_IDS + 100 entrées.  Fichier corrompu → reset.
# ---------------------------------------------------------------------------

def _proc_ids_path(config_id: str) -> Path:
    """Path to the dedicated processed-IDs file for an email config."""
    return DATA_DIR / f".email_proc_{config_id}.json"


def _now_iso() -> str:
    """Current UTC time, ISO 8601."""
    return datetime.now(timezone.utc).isoformat()


def _parse_ts(value) -> datetime | None:
    """Parse an ISO 8601 timestamp (naive = UTC). None if missing or invalid."""
    try:
        ts = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def _proc_ids_load(config_id: str) -> dict[str, str]:
    """Load processed IDs from the dedicated file for *config_id*.

    Returns {message_id: last_seen_iso}, in processing order; {} if the file
    doesn't exist yet (new email config). IDs without a valid last-seen date
    (files written before last-seen tracking) are dated now, so they are kept
    for a full EMAIL_ID_TTL_DAYS rather than forgotten too early.
    """
    p = _proc_ids_path(config_id)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("expected dict")
        ids  = data.get("ids", [])
        seen = data.get("seen", {})
        # Validate: list of strings, bounded size
        if not isinstance(ids, list):
            raise ValueError("ids must be a list")
        if not isinstance(seen, dict):
            seen = {}
        now = _now_iso()
        return {x[:1000]: (seen.get(x) if _parse_ts(seen.get(x)) else now)
                for x in [i for i in ids if isinstance(i, str)][:EMAIL_MAX_IDS + 100]}
    except FileNotFoundError:
        return {}
    except Exception as e:
        log.warning(f"processed_ids file for {config_id} is corrupt ({e}), resetting")
        try: p.unlink(missing_ok=True)
        except Exception: pass
        return {}


def _proc_ids_oldest(processed: dict[str, str]) -> str | None:
    """Oldest last-seen date among the processed IDs (None if there are none)."""
    return min(processed.values(), key=_parse_ts, default=None)


def _proc_ids_prune(processed: dict[str, str]) -> dict[str, str]:
    """Drop the IDs whose message was last seen EMAIL_ID_TTL_DAYS ago or more.

    Must only be called after a complete polling cycle, once the messages
    still in the folder have had their last-seen date refreshed: a message
    that keeps coming back is then never forgotten, hence never imported
    twice."""
    limit = datetime.now(timezone.utc) - timedelta(days=EMAIL_ID_TTL_DAYS)
    return {i: ts for i, ts in processed.items() if _parse_ts(ts) > limit}


def _proc_ids_save(config_id: str, processed: dict[str, str]) -> None:
    """Atomically save processed IDs to the dedicated file.

    "ids" and "oldest" keep the format of earlier versions, so that going back
    to one does not lose the list; "seen" holds the last-seen dates."""
    p   = _proc_ids_path(config_id)
    tmp = p.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps({"ids": list(processed),
                                   "oldest": _proc_ids_oldest(processed),
                                   "seen": processed},
                                  ensure_ascii=False),
                       encoding="utf-8")
        tmp.replace(p)
    except Exception as e:
        log.warning(f"Could not save processed_ids for {config_id}: {e}")


def _proc_ids_delete(config_id: str) -> None:
    """Delete the dedicated processed-IDs file when an email config is removed."""
    p = _proc_ids_path(config_id)
    try:
        p.unlink(missing_ok=True)
        # Remove any leftover .tmp from an interrupted write
        p.with_suffix(".tmp").unlink(missing_ok=True)
    except Exception as e:
        log.warning(f"Could not delete processed_ids file for {config_id}: {e}")


def _update_email_config(config_id: str, updates: dict):
    """Apply `updates` (top-level dict.update) to the email configuration with
    id `config_id` and persist the result. Used by IMAP retrieval to update
    processed_ids/processed_ids_oldest/polling_blocked in the course of a
    retrieval cycle. Returns the full list of email configurations after the
    update (unchanged if `config_id` is not found)."""
    cfg     = get_config()
    configs = cfg.get("email_configs", [])
    for ec in configs:
        if ec.get("id") == config_id:
            ec.update(updates)
            break
    update_config({"email_configs": configs})
    return configs


def _email_check_limit(email_cfg: dict) -> bool:
    """Runaway guard for the IMAP retrieval of a given email configuration.

    Retrieval is blocked when EMAIL_MAX_IDS Message-IDs are retained in
    `processed_ids`. IDs of messages no longer seen are forgotten after
    EMAIL_ID_TTL_DAYS (_proc_ids_prune), so reaching the limit means an
    abnormal volume: messages piling up in the folder without ever being
    deleted or marked, or a filter that is too broad. Dropping IDs silently
    at that point could import the same messages again, so the decision is
    left to the user.

    If the limit is reached and the configuration is not already marked
    `polling_blocked`, logs the event (log.email_blocked) and persists
    `polling_blocked: True` via _update_email_config — retrieval for this
    configuration is then skipped (_imap_poll) until the user clicks
    "Reset IDs" in the interface.

    Returns True if retrieval should be blocked for this configuration."""
    count = len(email_cfg.get("processed_ids", []))
    if count < EMAIL_MAX_IDS:
        return False
    if not email_cfg.get("polling_blocked"):
        name   = email_cfg.get("name", "?")
        reason = t("log.email_limit_ids", count=count, limit=EMAIL_MAX_IDS)
        log.error(f"Email polling [{name}] blocked — {count} Message-IDs stored "
                  f"(limit: {EMAIL_MAX_IDS}). Use the Reset IDs button in the "
                  "email configuration.")
        log_event("error", t("log.email_blocked", name=name, reason=reason))
        _update_email_config(email_cfg.get("id"), {"polling_blocked": True})
    return True


def _email_unblock_if_below_limit(email_cfg: dict) -> bool:
    """Lift `polling_blocked` when the ID limit is not actually reached.

    Versions up to 1.8.10 also blocked an account 90 days after its first
    processed message, whatever its activity: those blocks are lifted here,
    without losing the processed IDs. Returns True if the block was lifted."""
    if len(_proc_ids_load(email_cfg.get("id", ""))) >= EMAIL_MAX_IDS:
        return False
    _update_email_config(email_cfg.get("id"), {"polling_blocked": False})
    email_cfg["polling_blocked"] = False
    log_event("info", t("log.email_unblocked", name=email_cfg.get("name", "?")))
    return True


_email_last_poll = {}  # {config_id: unix timestamp of last poll}


def _imap_poll():
    """Background loop run by the "imap-poller" thread (started by start_email_poller).

    Every 30 seconds (_email_stop.wait(30)), iterates over enabled email
    configurations and calls _imap_process for each one whose poll_interval
    (in minutes, minimum 60 s) has elapsed since the last pass
    (_email_last_poll).

    A configuration marked polling_blocked (see _email_check_limit) is
    skipped with an error log until the user resets its processed IDs via
    the web interface, unless the ID limit is not actually reached
    (_email_unblock_if_below_limit). Any exception raised by _imap_process is caught and
    logged without interrupting the loop or affecting other configurations.

    Stops when _email_stop is set (stop_email_poller, called by
    _restart_watcher on an email configuration change)."""
    global _email_heartbeat
    while not _email_stop.is_set():
        _email_heartbeat = time.time()
        cfg     = get_config()
        configs = cfg.get("email_configs", [])
        now     = time.time()
        for ec in configs:
            if not ec.get("enabled"):
                continue
            cid      = ec.get("id")
            interval = max(60, ec.get("poll_interval", 5) * 60)
            last     = _email_last_poll.get(cid, 0)
            if now - last < interval:
                continue
            _email_last_poll[cid] = now
            if ec.get("polling_blocked") and not _email_unblock_if_below_limit(ec):
                log_event("error", t("log.email_polling_disabled", name=ec.get("name", "?")))
                continue
            try:
                _imap_process(ec)
            except Exception as e:
                log_event("error", t("log.email_polling_error", name=ec.get("name", "?"), message=e))
        _email_stop.wait(30)


def _imap_process(email_cfg: dict):
    """Run one IMAP polling cycle for the given email configuration.

    Connects to the server (IMAP4_SSL or plain IMAP4; verify_ssl controls
    certificate validation), iterates over ALL messages in the configured
    folder (default: INBOX), and for each message whose Message-ID (or a
    fallback header hash) is not yet in processed_ids:

      1. applies the optional filter_from / filter_subject filters
         (substring, case-insensitive). A message that does not match is
         skipped but NOT marked as processed (it will be re-examined on
         the next cycle).
      2. extracts all PDF attachments (MIME type application/pdf or filename
         ending in .pdf), writes them to /data/input/ with a sanitised name
         (non-alphanumeric characters replaced, numeric suffix on collision).
      3. if default_trigger is set, registers a filename → trigger mapping
         in _email_triggers (read by process_file for PDFs received by email
         that contain no barcode).
      4. applies the configured action: "read" (sets \\Seen), "delete"
         (sets \\Deleted then expunges), "ignore" (no IMAP action).
      5. records the Message-ID with the current date as last-seen date.

    An already processed message still returned by the search has its
    last-seen date refreshed. At the end of the cycle, IDs not seen for
    EMAIL_ID_TTL_DAYS are forgotten (_proc_ids_prune).

    After a complete cycle, persists
    processed_ids / processed_ids_oldest via _update_email_config, then
    calls _email_check_limit to detect safety-limit breaches.

    Does not raise on connection/search errors (logged; returns silently).
    Per-message exceptions are not caught here — an exception aborts the
    cycle for that configuration and is caught by the caller _imap_poll."""
    import ssl as _ssl
    from email.header import decode_header as _dec_hdr

    cid         = email_cfg.get("id", "")
    name        = email_cfg.get("name", "?")
    host        = email_cfg.get("host", "")
    port        = int(email_cfg.get("port", 993))
    username    = email_cfg.get("username", "")
    try:
        password = decrypt_password_checked(email_cfg.get("password_enc", ""))
    except PasswordUnreadable as exc:
        # Not "incomplete configuration": say why the password is unusable.
        log_event("error", t("log.email_password_unreadable",
                             name=email_cfg.get("name", "?"), reason=exc))
        return
    folder      = email_cfg.get("folder", "INBOX")
    verify_ssl  = email_cfg.get("verify_ssl", True)
    use_ssl     = email_cfg.get("use_ssl", True)  # False = plain IMAP (no TLS)
    action      = email_cfg.get("action", "read")
    f_from      = email_cfg.get("filter_from", "").lower().strip()
    f_subj      = email_cfg.get("filter_subject", "").lower().strip()
    def_trigger = email_cfg.get("default_trigger")
    processed   = _proc_ids_load(cid)   # {message_id: last_seen_iso}

    if not host or not username or not password:
        log_event("warning", t("log.email_config_incomplete", name=name))
        return

    log_event("info", t("log.email_polling_start", name=name, username=username, host=host, port=port, folder=folder), verbose=True)

    ctx = _ssl.create_default_context()
    if not verify_ssl:
        ctx.check_hostname = False
        ctx.verify_mode    = _ssl.CERT_NONE

    # Use the username as-is — some servers expect user@domain, others just user
    login_user = username
    # Guarded IMAP classes apply the SSRF policy (dispatch/netguard.py) to
    # the real polling connection, not only to the connection test.
    try:
        if use_ssl:
            M = GuardedIMAP4_SSL(host, port, ssl_context=ctx, timeout=15)
        else:
            M = GuardedIMAP4(host, port)
            try: M.socket().settimeout(15)
            except Exception: pass
        M.login(login_user, password)
    except SSRFBlocked as e:
        log_event("error", f"📧 [{name}] IMAP SSRF blocked (SSRF_PROTECTION=block): {e}")
        return
    except Exception as e:
        log_event("error", t("log.email_connection_failed", name=name, message=e))
        return

    try:
        M.select(folder)
        status, data = M.search(None, "UNSEEN")
        if status != "OK":
            log_event("warning", t("log.email_search_failed", name=name), verbose=True)
            return

        uids    = data[0].split()
        found   = 0
        saved   = 0
        skipped = 0

        for uid in uids:
            _, msg_data = M.fetch(uid, "(RFC822)")
            raw = msg_data[0][1]
            msg = _email_mod.message_from_bytes(raw)
            msg_id = msg.get("Message-ID", "").strip()
            if not msg_id:
                msg_id = hashlib.md5(raw[:200]).hexdigest()

            if msg_id in processed:
                processed[msg_id] = _now_iso()   # still there: do not forget it
                skipped += 1
                continue

            from_addr = msg.get("From", "").lower()
            subject   = ""
            raw_subj  = msg.get("Subject", "")
            for part, enc in _dec_hdr(raw_subj):
                if isinstance(part, bytes):
                    subject += part.decode(enc or "utf-8", errors="replace")
                else:
                    subject += part
            subject = subject.lower()

            if f_from and f_from not in from_addr:
                # Mark as processed to avoid re-downloading on every poll cycle.
                # The email intentionally filtered; processed_ids prevents it
                # from being re-fetched (critical when action="ignore" or IMAP
                # "UNSEEN" search is used, since the server flag is never set).
                processed[msg_id] = _now_iso()
                skipped += 1
                continue
            if f_subj and f_subj not in subject:
                processed[msg_id] = _now_iso()
                skipped += 1
                continue

            pdfs_found = 0
            for part in msg.walk():
                ct    = part.get_content_type()
                fname = part.get_filename()
                if ct == "application/pdf" or (fname and fname.lower().endswith(".pdf")):
                    payload = part.get_payload(decode=True)
                    if not payload:
                        continue
                    safe_name = re.sub(r"[^\w\-. ]", "_", fname or "email.pdf")
                    if not safe_name.lower().endswith(".pdf"):
                        safe_name += ".pdf"
                    dest = INPUT_DIR / safe_name
                    ctr = 1
                    while dest.exists():
                        dest = INPUT_DIR / (Path(safe_name).stem + "_" + str(ctr).zfill(3) + ".pdf")
                        ctr += 1
                    # Size guard before writing to disk
                    _att_mb = len(payload) / (1024 * 1024)
                    if _att_mb > MAX_UPLOAD_MB:
                        log_event("warning",
                            t("log.file_too_large",
                              filename=safe_name,
                              size_mb=f"{_att_mb:.1f}",
                              max_mb=str(MAX_UPLOAD_MB)))
                        continue
                    # Populate trigger BEFORE writing the file so the watchdog
                    # can never fire on_created before _email_triggers is set.
                    if def_trigger:
                        with _email_triggers_lock:
                            _email_triggers[dest.name] = def_trigger
                    try:
                        dest.write_bytes(payload)
                    except Exception:
                        # Write failed — remove the pre-populated trigger to
                        # avoid a dangling entry for a file that never appeared.
                        if def_trigger:
                            with _email_triggers_lock:
                                _email_triggers.pop(dest.name, None)
                        raise
                    try: os.chmod(dest, 0o664)
                    except: pass
                    log_event("info", t("log.email_pdf_received", name=name, sender=msg.get("From","?"), filename=safe_name))
                    pdfs_found += 1
                    saved += 1

            if pdfs_found == 0:
                log_event("info", t("log.email_no_pdf", name=name, sender=msg.get("From","?")), verbose=True)

            found += 1
            if action == "read":
                M.store(uid, "+FLAGS", "\\Seen")
            elif action == "delete":
                M.store(uid, "+FLAGS", "\\Deleted")
                M.expunge()

            processed[msg_id] = _now_iso()

        _poll_verbose = (found == 0 and saved == 0)
        log_event("info", t("log.email_polling_done", name=name, found=found, saved=saved, skipped=skipped), verbose=_poll_verbose)

    finally:
        try: M.logout()
        except: pass

    # Save processed IDs to dedicated file (not into the main config JSON)
    processed = _proc_ids_prune(processed)
    _proc_ids_save(cid, processed)
    # Update in-memory config cache so api_state / _email_check_limit see fresh data
    updates = {
        "processed_ids":        list(processed),
        "processed_ids_oldest": _proc_ids_oldest(processed),
    }
    _update_email_config(cid, updates)
    _email_check_limit({**email_cfg, **updates})


def start_email_poller():
    """Demarre (ou redemarre) le thread de releve IMAP _imap_poll en arriere-
    plan. Appelee au demarrage de l'application et apres tout changement de
    configuration email (via _restart_watcher)."""
    global _email_thread, _email_stop
    _email_stop.clear()
    _email_thread = threading.Thread(target=_imap_poll, daemon=True, name="imap-poller")
    _email_thread.start()
    log.info("IMAP poller thread started.")


def stop_email_poller():
    """Signal the _imap_poll thread to stop after the current cycle.

    Sets the _email_stop Event, which is awaited by _email_stop.wait(30)
    inside the polling loop."""
    _email_stop.set()

