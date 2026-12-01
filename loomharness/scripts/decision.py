"""Pause a material change until the user selects an option."""

import json
import os
from pathlib import Path
import secrets

import hk


def arguments(commands):
    parser = commands.add_parser("decision", help="record or resolve a scoped owner decision")
    parser.add_argument("--session", default=hk.session_id(),
                        help="session ID when not supplied by the host")
    actions = parser.add_subparsers(dest="action", required=True)
    hold = actions.add_parser("hold")
    hold.add_argument("question")
    hold.add_argument("--scope", type=Path, action="append", required=True, help="affected file or directory")
    hold.add_argument("--options", nargs="+", required=True)
    hold.add_argument("--recommend", required=True)
    resolve = actions.add_parser("resolve")
    resolve.add_argument("id")
    resolve.add_argument("selection", help="the user's selected option, or cancel")
    resolve.add_argument("--authority", required=True, help="reference to the user's explicit reply")
    actions.add_parser("status")


def scope_key(root):
    return os.path.normcase(str(root))


def exists(db):
    return db is not None and db.execute("SELECT 1 FROM sqlite_master WHERE name='decision_holds'").fetchone()


def handle(db, root, args):
    if not args.session or not args.session.strip():
        raise ValueError("Supply the current chat's session ID.")
    if args.action != "status":
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS decision_holds (
            root TEXT, session TEXT, id TEXT NOT NULL, question TEXT NOT NULL, scopes TEXT NOT NULL,
            options TEXT NOT NULL, recommended TEXT NOT NULL, selection TEXT, authority TEXT,
            PRIMARY KEY(root,session)) WITHOUT ROWID""")
    key = (scope_key(root), args.session)
    previous = db.execute("""SELECT id,question,scopes,options,recommended,selection FROM decision_holds
        WHERE root=? AND session=?""", key).fetchone() if exists(db) else None
    if args.action == "hold":
        options = [option.strip() for option in args.options]
        folded = {option.casefold() for option in options}
        if not (2 <= len(options) == len(folded) <= 3 and "" not in folded and "cancel" not in folded
                and args.recommend in options and args.question.strip()):
            raise ValueError("Give a question, two or three distinct options and one recommendation.")
        paths = {(Path.cwd() / path).resolve() for path in args.scope}
        if any(not path.is_relative_to(root) for path in paths):
            raise ValueError("Decision scopes must be inside the enabled project.")
        scopes = sorted({scope_key(path.relative_to(root)) for path in paths})
        proposed = (args.question.strip(), json.dumps(scopes), json.dumps(options), args.recommend)
        if previous and previous[5] is None:
            if previous[1:5] != proposed:
                raise ValueError("This chat already has a pending decision. Inspect its status first.")
            return {"id": previous[0], "state": "pending"}
        hold_id = secrets.token_hex(5)
        db.execute("INSERT OR REPLACE INTO decision_holds VALUES(?,?,?,?,?,?,?,NULL,NULL)",
                   (*key, hold_id, *proposed))
        return {"id": hold_id, "state": "pending"}
    if args.action == "resolve":
        if not previous or args.id != previous[0] or not args.authority.strip():
            raise ValueError("Supply the current decision ID and the user's explicit reply.")
        if args.selection != "cancel" and args.selection not in json.loads(previous[3]):
            raise ValueError("Select one of the recorded options or cancel.")
        if previous[5] not in (None, args.selection):
            raise ValueError("The user decision is already recorded.")
        db.execute("""UPDATE decision_holds SET selection=?,authority=? WHERE root=? AND session=?
            AND selection IS NULL""", (args.selection, args.authority, *key))
        return {"id": args.id, "state": "resolved", "selection": args.selection}
    if not previous:
        return {"state": "none"}
    hold_id, question, scopes, options, recommended, selection = previous
    return {"id": hold_id, "state": "pending" if selection is None else "resolved", "question": question,
            "scope": json.loads(scopes), "options": json.loads(options), "recommend": recommended,
            "selection": selection}


def blocking_hold(db, root, targets):
    if not targets or not exists(db):
        return None
    paths = [Path(scope_key(target.resolve())) for target in targets]
    for hold_id, scopes in db.execute("SELECT id,scopes FROM decision_holds WHERE root=? AND selection IS NULL",
                                     (scope_key(root),)):
        if any(path.is_relative_to(Path(scope_key(root / scope))) for scope in json.loads(scopes) for path in paths):
            return hold_id
    return None
