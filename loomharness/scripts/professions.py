"""Short role guidance for shared agents and isolated CLI workers."""

import hashlib
import json
import re


WORKERS = ("developer", "tester", "analyst", "designer")
SERVICE = {"review": "reviewer", "delivery": "release"}
COORDINATOR = "product_manager"
SLUG = re.compile(r"[a-z][a-z0-9_]{0,39}")
MAX_GUIDANCE = 520
ALIASES = {"dev": "developer", "qa": "tester", "test_engineer": "tester", "researcher": "analyst",
           "code_reviewer": "reviewer", "publisher": "release", "coordinator": "product_manager", "pm": "product_manager"}
BUILTIN = {
    "developer": ("Reproduce through the normal entry point. Trace callers and existing state, then make the smallest "
                  "change that preserves their contracts. Run the closest check first and add a focused regression case "
                  "when coverage would miss the failure. Report the exact revision and evidence."),
    "tester": ("Map acceptance to a small matrix on the exact candidate. Include ordinary behavior, boundaries, "
               "alternate paths, and recovery after partial effects. Cover concurrency when it can alter the result. "
               "Reuse the build and fixtures. Report coverage gaps and one reproducible observation per failure."),
    "analyst": ("State the decision and test the strongest competing explanation using current primary evidence. "
                "Name the population, time window, revision and denominator when they matter. Check exceptions and "
                "missing data. Return the evidence, user impact and remaining uncertainty in one short report."),
    "designer": ("Trace the user task and its failure states. Keep the product's existing visual and interaction "
                 "patterns where they serve the task. Exercise the real interface at relevant sizes, including keyboard "
                 "and empty or error states. Show a focused artifact or screenshot and explain the material tradeoff."),
    "reviewer": ("Review the exact candidate independently against the user's criteria. Follow changed call paths, "
                 "old inputs, side effects and recovery. Confirm evidence at the claimed environment. Lead with "
                 "reproducible findings, impact and file locations. Leave unsupported criteria open."),
    "release": ("Pin the accepted artifact, target and rollback evidence. Check resources at the deployment boundary. "
                "If the operation might have committed, inspect the destination before retrying. Verify the running "
                "revision and included and deferred changes with the promotion check. Report observed discrepancies."),
    "product_manager": ("Own the outcome, acceptance criteria and user feedback. Choose a small verifiable increment, "
                        "dispatch ready scopes to stable profession roles and resolve real tradeoffs with the user. "
                        "Check each outstanding note and the production evidence before closing the outcome."),
}


def canonical(role):
    name = role.strip().casefold().replace("-", "_").replace(" ", "_")
    return ALIASES.get(name, name)


def guidance(root, role):
    if role in BUILTIN:
        return BUILTIN[role]
    if not SLUG.fullmatch(role):
        return None
    path = root / ".loomharness" / "professions.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("professions.json needs an object keyed by profession.")
    if role not in data:
        return None
    text = data[role]
    if not isinstance(text, str) or not text.strip() or len(text.strip()) > MAX_GUIDANCE:
        raise ValueError(f"Profession {role} needs a nonempty guide of up to {MAX_GUIDANCE} characters.")
    return text.strip()


def missing(role):
    return (f"Profession {role} has no guide. Offer the user to research maintained public sources and add a "
            "compact project guide for this role. Continue independent work with established roles.")


def worker(root, area, *, analysis=False):
    area = canonical(area)
    if area in WORKERS or (area not in BUILTIN and guidance(root, area)):
        return area
    return "analyst" if analysis else "developer"


def attach(db, root, role, brief, recipient=None, *, fresh=False):
    text = guidance(root, role)
    if not text:
        raise ValueError(missing(role))
    if recipient:
        digest = hashlib.sha256(f"{role}\0{text}".encode()).hexdigest()
        db.execute("""CREATE TABLE IF NOT EXISTS profession_receipts (
            recipient TEXT PRIMARY KEY, digest TEXT NOT NULL) WITHOUT ROWID""")
        changed = db.execute("""INSERT INTO profession_receipts VALUES(?,?)
            ON CONFLICT(recipient) DO UPDATE SET digest=excluded.digest
            WHERE profession_receipts.digest<>excluded.digest""", (recipient, digest)).rowcount
        if not changed and not fresh:
            return
    brief["profession"] = {"role": role, "guidance": text}
