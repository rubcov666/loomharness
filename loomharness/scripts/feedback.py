"""Keep owner messages and reconcile their requirements before closing work."""

import hashlib
import json
import os
from pathlib import Path
import re
import sys
from uuid import uuid4

import hk
from evidence import Evidence


AUDIT_AREAS = ("normal", "boundary", "alternatives", "recovery")
BROAD_REQUEST = re.compile(
    r"\b(?:проверь(?:те)?|разбери(?:те)?|проанализируй(?:те)?|check|audit|verify|inspect|review)\b"
    r".{0,35}\b(?:вс(?:[её]х?|ю)|кажд\w*|полностью|all|everything|every)\b|\bвс[её] проблемы\b", re.I
)
SYNTHETIC = re.compile(r"^LoomHarness [\d.]+ workflow\.")
DIRECTIVE = (r"(?:add|show|test|check|verify|audit|keep|retain|remove|fix|explain|measure|record|preserve|"
             r"добав\w*|покаж\w*|провер\w*|свер\w*|удал\w*|исправ\w*|остав\w*|сохрани\w*|замер\w*|"
             r"давай|убери\w*|забирают\s+ли)\b")
PART_BREAK = re.compile(
    r"\n+|(?<=[.!?;])\s+|,?\s+(?=(?:and|и)\s+" + DIRECTIVE + r"|and also\b|а так\s*же\b)"
    r"|,\s+(?=" + DIRECTIVE + r")", re.I
)


def parts(message):
    return [text for value in PART_BREAK.split(message) if (text := value.strip(" ,\t\r"))] or [message]


def arguments(commands):
    parser = commands.add_parser("notes", help="reconcile user feedback and audit coverage")
    parser.add_argument("--session", default=hk.session_id())
    parser.add_argument("--transcript", type=Path, help="local Codex rollout to synchronize")
    actions = parser.add_subparsers(dest="action", required=True)
    waiting = actions.add_parser("list", help="read a short page of outstanding notes")
    waiting.add_argument("--after", type=int, default=0)
    waiting.add_argument("--limit", type=int, default=8, choices=range(1, 21), metavar="1..20")
    waiting.add_argument("--all", action="store_true", help="include reviewed notes")
    actions.add_parser("show").add_argument("id", type=int)
    add = actions.add_parser("add", help="capture a user message on clients without prompt hooks")
    add.add_argument("message", help="verbatim user text, or - for stdin")
    add.add_argument("--source", required=True, help="original message identifier")
    add.add_argument("--broad", action="store_true", help="require coverage of audit cases")
    actions.add_parser("review", help="record a batch of requirements and evidence").add_argument("file", type=Path)
    close = actions.add_parser("check", help="check the relevant notes before reporting completion")
    close.add_argument("ids", type=int, nargs="*", help="note IDs for this task, or all notes")


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS owner_feedback (
        id INTEGER PRIMARY KEY, session TEXT NOT NULL, source TEXT NOT NULL, turn TEXT NOT NULL,
        message TEXT NOT NULL, broad INTEGER NOT NULL, review TEXT, UNIQUE(session,source))""")
    db.execute("""CREATE TABLE IF NOT EXISTS feedback_rollouts (
        session TEXT PRIMARY KEY, path TEXT NOT NULL, device INTEGER NOT NULL, inode INTEGER NOT NULL,
        offset INTEGER NOT NULL) WITHOUT ROWID""")


def capture(db, session, message, *, turn="", source=None, broad=False):
    message = message.strip()
    if not message or SYNTHETIC.match(message) or message.casefold().strip("`") in {"loomharness on", "loomharness off"}:
        return False
    if not source:
        # A new prompt is a new occurrence even when the host has no turn ID.
        source = f"hook:{uuid4().hex}"
    audit = bool(broad or BROAD_REQUEST.search(message))
    inserted = db.execute("""INSERT OR IGNORE INTO owner_feedback(session,source,turn,message,broad) VALUES(?,?,?,?,?)""",
                          (session, source, turn, message, audit)).rowcount
    return bool(inserted and audit)


def capture_rollout(db, session, turn, message, source):
    if db.execute("SELECT 1 FROM owner_feedback WHERE session=? AND source=?", (session, source)).fetchone():
        return
    content = " ".join(message.split())
    old_key = f"{turn}:{hashlib.sha256(content.encode('utf-8')).hexdigest()}"
    candidates = db.execute("""SELECT id,message FROM owner_feedback WHERE session=?
        AND (source=? OR ((turn=? OR turn='') AND source GLOB 'hook:*')) ORDER BY id""", (session, old_key, turn))
    for note_id, saved in candidates:
        if " ".join(saved.split()) == content:
            db.execute("UPDATE owner_feedback SET source=?,turn=? WHERE id=?", (source, turn, note_id))
            return
    capture(db, session, message, turn=turn, source=source)


def sync_rollout(db, session, path=None):
    cursor_id = "events:" + session
    old = db.execute("SELECT path,device,inode,offset FROM feedback_rollouts WHERE session=?", (cursor_id,)).fetchone()
    if path is None and old and Path(old[0]).is_file():
        path = Path(old[0])
    if path is None and not old:
        legacy = db.execute("SELECT path FROM feedback_rollouts WHERE session=?", (session,)).fetchone()
        if legacy and Path(legacy[0]).is_file():
            path = Path(legacy[0])  # Re-read once to recover occurrences merged by older versions.
    if path is None:
        home = hk.profile_home().parent
        path = hk.load("team_usage")["rollout_paths"](home, (session,)).get(session)
    if path is None:
        return False
    path = path.resolve()
    with path.open("rb") as src:
        stat = os.fstat(src.fileno())
        key = (str(path), stat.st_dev, stat.st_ino)
        if old and old[:3] == key and old[3] <= stat.st_size:
            src.seek(old[3])
        first = src.tell()
        end = first
        while raw := src.readline():
            if not raw.endswith(b"\n"):
                break
            offset, end = end, src.tell()
            if b'"UserMessage"' not in raw:
                continue
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(event, dict) or event.get("type") != "event_msg":
                continue
            payload = event.get("payload")
            if not isinstance(payload, dict) or payload.get("type") != "item_completed":
                continue
            item = payload.get("item")
            if (not isinstance(item, dict) or item.get("type") != "UserMessage"
                    or payload.get("thread_id", session) != session):
                continue
            content = item.get("content")
            if isinstance(content, list):
                message = "\n".join(part["text"] for part in content
                                    if isinstance(part, dict) and isinstance(part.get("text"), str))
                item_id = item.get("id")
                source = f"event:{item_id}" if isinstance(item_id, str) and item_id else f"rollout:{stat.st_dev}:{stat.st_ino}:{offset}"
                capture_rollout(db, session, payload.get("turn_id") or "", message, source)
        if not old or old[:3] != key or old[3] != end:
            db.execute("INSERT OR REPLACE INTO feedback_rollouts VALUES(?,?,?,?,?)", (cursor_id, *key, end))
        return True


def require(condition, message):
    if not condition:
        raise ValueError(message)


def has_text(value):
    return isinstance(value, str) and bool(value.strip())


def validate_result(value, allowed, proof):
    require(isinstance(value, dict) and value.get("status") in allowed,
            "Each result needs a valid status and a short evidence reference or reason.")
    if value["status"] == "verified":
        proof.verify(value.get("evidence"))
    else:
        require(has_text(value.get("evidence")), "Give a reason for an unresolved or contextual item.")


def item_key(item):
    return item.get("part", 1), item.get("key", " ".join(item["request"].casefold().split()))


def missing_parts(message, review):
    count = len(parts(message))
    if count == 1 and review.get("dismissed"):
        return []
    covered = {item.get("part", 1 if count == 1 else None) for item in review.get("items", [])}
    return [part for part in range(1, count + 1) if part not in covered]


def save_reviews(db, session, rows, proof):
    require(isinstance(rows, list) and rows, "Provide a nonempty array of feedback reviews.")
    seen = set()
    for row in rows:
        require(isinstance(row, dict) and type(row.get("id")) is int and row["id"] not in seen,
                "Each review needs a distinct integer note ID.")
        note_id = row["id"]
        seen.add(note_id)
        note = db.execute("SELECT message,review,broad FROM owner_feedback WHERE session=? AND id=?",
                          (session, note_id)).fetchone()
        require(note, f"Unknown note {note_id} in this chat.")
        count = len(parts(note[0]))
        previous = json.loads(note[1]) if note[1] else {}
        items = row.get("items")
        audit = row.get("audit", {})
        require(isinstance(audit, dict) and audit.keys() <= set(AUDIT_AREAS), "Unknown audit area.")
        if has_text(row.get("dismissed")):
            require(count == 1 and not note[2] and not items and not audit and not previous.get("items"),
                    "Review each part separately. Use context with a reason where a part has no requirement.")
        else:
            require(isinstance(items, list) and (items or audit), "List the reviewed parts or audit results.")
            merged = {}
            unassigned = previous.get("previous_items", []).copy()
            for item in previous.get("items", []):
                if "part" in item or count == 1:
                    merged[item_key(item)] = item
                else:
                    unassigned.append(item)
            new_keys = set()
            for item in items:
                validate_result(item, ("verified", "open", "deferred", "context"), proof)
                require(has_text(item.get("request")), "Each item needs the user's requirement.")
                part = item.get("part", 1 if count == 1 else None)
                require(type(part) is int and 1 <= part <= count, f"Use an explicit part from notes show {note_id}.")
                require("key" not in item or has_text(item["key"]), "A requirement key must be nonempty text.")
                item["part"] = part
                key = item_key(item)
                require(key not in new_keys, "Review each requirement key once in a batch.")
                new_keys.add(key)
                merged[key] = item
            for area, result in audit.items():
                validate_result(result, ("verified", "open") if area == "normal" else ("verified", "open", "na"), proof)
            row = dict(id=note_id, items=list(merged.values()), audit={**previous.get("audit", {}), **audit})
            if unassigned:
                row["previous_items"] = unassigned
        db.execute("UPDATE owner_feedback SET review=? WHERE session=? AND id=?",
                   (json.dumps(row, ensure_ascii=False, separators=(",", ":")), session, note_id))


def check(db, session, ids=(), *, turn=None, proof=None):
    if proof is None:
        proof = Evidence(Path.cwd())
    rows = db.execute("SELECT id,broad,message,review FROM owner_feedback WHERE session=? AND (? IS NULL OR turn=?) ORDER BY id",
                      (session, turn, turn))
    selected = set(ids)
    pending, opened, missing, uncovered, invalid = [], [], {}, {}, {}
    seen = set()
    for note_id, broad, message, saved in rows:
        if selected and note_id not in selected:
            continue
        seen.add(note_id)
        if saved is None:
            pending.append(note_id)
            continue
        review = json.loads(saved)
        gaps = missing_parts(message, review)
        if gaps:
            uncovered[note_id] = gaps
        if review.get("dismissed") and not gaps and not broad:
            continue
        audit = review.get("audit", {})
        if broad or audit:
            absent = [area for area in AUDIT_AREAS if area not in audit]
            if absent:
                missing[note_id] = absent
        items = review.get("items", [])
        if any(item["status"] in ("open", "deferred") for item in items) or any(
                item["status"] == "open" for item in audit.values()):
            opened.append(note_id)
        for item in (*items, *audit.values()):
            if item["status"] == "verified":
                try:
                    proof.verify(item.get("evidence"))
                except ValueError as error:
                    invalid.setdefault(note_id, str(error)[:200])
    require(not (selected - seen), "A requested note does not belong to this chat.")
    state = "needs_review" if pending or missing or uncovered or invalid else "open" if opened else "ready" if seen else "empty"
    return {"state": state, "total": len(seen), "pending": pending[:8], "pending_count": len(pending),
            "open": opened[:8], "open_count": len(opened), "missing_audit": dict(list(missing.items())[:8]),
            **({"missing_parts": dict(list(uncovered.items())[:8])} if uncovered else {}),
            **({"invalid_evidence": dict(list(invalid.items())[:8])} if invalid else {})}


def stop_needs_review(db, session, turn, proof=None):
    if not turn:
        row = db.execute("SELECT id,broad,message FROM owner_feedback WHERE session=? ORDER BY id DESC LIMIT 1",
                         (session,)).fetchone()
        return bool(row and (row[1] or len(parts(row[2])) > 1)
                    and check(db, session, (row[0],), proof=proof)["state"] == "needs_review")
    messages = db.execute("SELECT broad,message FROM owner_feedback WHERE session=? AND turn=?", (session, turn)).fetchall()
    substantive = len(messages) > 1 or any(broad or len(parts(message)) > 1 for broad, message in messages)
    return substantive and check(db, session, turn=turn, proof=proof)["state"] == "needs_review"


def run(db, args, root):
    require(has_text(args.session), "Supply the current chat's session ID.")
    db.execute("BEGIN IMMEDIATE")
    schema(db)
    session = args.session
    synced = sync_rollout(db, session, args.transcript)
    if args.action == "add":
        require(has_text(args.source), "Reference the original user message.")
        message = sys.stdin.read() if args.message == "-" else args.message
        capture(db, session, message, source="manual:" + args.source, broad=args.broad)
    if args.action == "list":
        page = []
        rows = db.execute("SELECT id,message,broad,review FROM owner_feedback WHERE session=? AND id>? ORDER BY id",
                          (session, args.after))
        for note_id, message, broad, saved in rows:
            gaps = missing_parts(message, json.loads(saved)) if saved else []
            if not args.all and saved and not gaps:
                continue
            if len(page) == args.limit:
                return {"notes": page, "after": page[-1]["id"], "synced": synced}
            count = len(parts(message))
            page.append({"id": note_id, "text": message[:240], **({"audit": True} if broad else {}),
                         **({"parts": count} if count > 1 else {}), **({"reviewed": True} if saved and not gaps else {})})
        return {"notes": page, "after": None, "synced": synced}
    if args.action == "show":
        row = db.execute("SELECT message,broad,review FROM owner_feedback WHERE session=? AND id=?",
                         (session, args.id)).fetchone()
        require(row, f"Unknown note {args.id} in this chat.")
        sections = parts(row[0])
        return {"id": args.id, "text": row[0], "audit": bool(row[1]), "review": json.loads(row[2]) if row[2] else None,
                **({"parts": [{"part": index, "text": text} for index, text in enumerate(sections, 1)]}
                   if len(sections) > 1 else {})}
    proof = Evidence(root, exclude=(args.file,) if args.action == "review" and str(args.file) != "-" else ())
    if args.action == "review":
        data = sys.stdin.read() if str(args.file) == "-" else args.file.read_text(encoding="utf-8-sig")
        save_reviews(db, session, json.loads(data), proof)
    return {**check(db, session, getattr(args, "ids", ()), proof=proof), "synced": synced}
