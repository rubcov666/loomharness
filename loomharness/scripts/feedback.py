"""Keep owner messages and reconcile their requirements before closing work."""

import hashlib
import json
from pathlib import Path
import re
import sys

import hk


AUDIT_AREAS = ("normal", "boundary", "alternatives", "recovery")
BROAD_REQUEST = re.compile(
    r"\b(?:проверь(?:те)?|разбери(?:те)?|проанализируй(?:те)?|check|audit|verify|inspect|review)\b"
    r".{0,35}\b(?:вс(?:[её]х?|ю)|кажд\w*|полностью|all|everything|every)\b|\bвс[её] проблемы\b", re.I
)
SYNTHETIC = re.compile(r"^LoomHarness [\d.]+ workflow\.")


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
        digest = hashlib.sha256(" ".join(message.split()).encode("utf-8")).hexdigest()
        source = f"{turn}:{digest}"
    audit = bool(broad or BROAD_REQUEST.search(message))
    inserted = db.execute("""INSERT OR IGNORE INTO owner_feedback(session,source,turn,message,broad) VALUES(?,?,?,?,?)""",
                          (session, source, turn, message, audit)).rowcount
    return bool(inserted and audit)


def sync_rollout(db, session, path=None):
    old = db.execute("SELECT path,device,inode,offset FROM feedback_rollouts WHERE session=?", (session,)).fetchone()
    if path is None and old and Path(old[0]).is_file():
        path = Path(old[0])
    if path is None:
        home = hk.profile_home().parent
        path = hk.load("team_usage")["rollout_paths"](home, (session,)).get(session)
    if path is None:
        return False
    path = path.resolve()
    with path.open("rb") as src:
        stat = path.stat()
        key = (str(path), stat.st_dev, stat.st_ino)
        if old and old[:3] == key and old[3] <= stat.st_size:
            src.seek(old[3])
        first = src.tell()
        end = first
        while raw := src.readline():
            if not raw.endswith(b"\n"):
                break
            end = src.tell()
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
                capture(db, session, message, turn=payload.get("turn_id") or "")
        if not old or old[:3] != key or old[3] != end:
            db.execute("INSERT OR REPLACE INTO feedback_rollouts VALUES(?,?,?,?,?)", (session, *key, end))
        return True


def require(condition, message):
    if not condition:
        raise ValueError(message)


def has_text(value):
    return isinstance(value, str) and bool(value.strip())


def validate_result(value, allowed):
    require(isinstance(value, dict) and value.get("status") in allowed and has_text(value.get("evidence")),
            "Each result needs a valid status and a short evidence reference or reason.")


def save_reviews(db, session, rows):
    require(isinstance(rows, list) and rows, "Provide a nonempty array of feedback reviews.")
    seen = set()
    for row in rows:
        require(isinstance(row, dict) and type(row.get("id")) is int and row["id"] not in seen,
                "Each review needs a distinct integer note ID.")
        note_id = row["id"]
        seen.add(note_id)
        require(db.execute("SELECT 1 FROM owner_feedback WHERE session=? AND id=?", (session, note_id)).fetchone(),
                f"Unknown note {note_id} in this chat.")
        items = row.get("items")
        audit = row.get("audit", {})
        require(isinstance(audit, dict) and audit.keys() <= set(AUDIT_AREAS), "Unknown audit area.")
        if has_text(row.get("dismissed")):
            require(not items and not audit, "A dismissed note cannot have unresolved work.")
        else:
            require(isinstance(items, list) and items, "List each actionable request or give a dismissal reason.")
            for item in items:
                validate_result(item, ("verified", "open", "deferred"))
                require(has_text(item.get("request")), "Each item needs the user's requirement.")
            for area, result in audit.items():
                validate_result(result, ("verified", "open") if area == "normal" else ("verified", "open", "na"))
        db.execute("UPDATE owner_feedback SET review=? WHERE session=? AND id=?",
                   (json.dumps(row, ensure_ascii=False, separators=(",", ":")), session, note_id))


def check(db, session, ids=(), *, turn=None):
    rows = db.execute("SELECT id,broad,review FROM owner_feedback WHERE session=? AND (? IS NULL OR turn=?) ORDER BY id",
                      (session, turn, turn))
    selected = set(ids)
    pending, opened, missing = [], [], {}
    seen = set()
    for note_id, broad, saved in rows:
        if selected and note_id not in selected:
            continue
        seen.add(note_id)
        if saved is None:
            pending.append(note_id)
            continue
        review = json.loads(saved)
        if review.get("dismissed"):
            continue
        audit = review.get("audit", {})
        if broad or audit:
            absent = [area for area in AUDIT_AREAS if area not in audit]
            if absent:
                missing[note_id] = absent
        if any(item["status"] != "verified" for item in review["items"]) or any(
                item["status"] == "open" for item in audit.values()):
            opened.append(note_id)
    require(not (selected - seen), "A requested note does not belong to this chat.")
    state = "needs_review" if pending or missing else "open" if opened else "ready" if seen else "empty"
    return {"state": state, "total": len(seen), "pending": pending[:8], "pending_count": len(pending),
            "open": opened[:8], "open_count": len(opened), "missing_audit": dict(list(missing.items())[:8])}


def stop_needs_review(db, session, turn):
    if not turn:
        row = db.execute("SELECT id,broad FROM owner_feedback WHERE session=? ORDER BY id DESC LIMIT 1",
                         (session,)).fetchone()
        return bool(row and row[1] and check(db, session, (row[0],))["state"] == "needs_review")
    count, broad = db.execute("SELECT count(*),coalesce(max(broad),0) FROM owner_feedback WHERE session=? AND turn=?",
                              (session, turn)).fetchone()
    return bool((broad or count > 1) and check(db, session, turn=turn)["state"] == "needs_review")


def run(db, args):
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
        rows = db.execute("""SELECT id,message,broad,review FROM owner_feedback WHERE session=? AND id>?
            AND (? OR review IS NULL) ORDER BY id LIMIT ?""", (session, args.after, args.all, args.limit + 1)).fetchall()
        page = [{"id": note_id, "text": message[:240], **({"audit": True} if broad else {}),
                 **({"reviewed": True} if review else {})} for note_id, message, broad, review in rows[:args.limit]]
        return {"notes": page, "after": page[-1]["id"] if len(rows) > args.limit else None, "synced": synced}
    if args.action == "show":
        row = db.execute("SELECT message,broad,review FROM owner_feedback WHERE session=? AND id=?",
                         (session, args.id)).fetchone()
        require(row, f"Unknown note {args.id} in this chat.")
        return {"id": args.id, "text": row[0], "audit": bool(row[1]), "review": json.loads(row[2]) if row[2] else None}
    if args.action == "review":
        data = sys.stdin.read() if str(args.file) == "-" else args.file.read_text(encoding="utf-8-sig")
        save_reviews(db, session, json.loads(data))
    return {**check(db, session, getattr(args, "ids", ())), "synced": synced}
