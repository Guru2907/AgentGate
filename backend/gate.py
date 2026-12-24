"""Policy gate (CORE). Plain deterministic code — no LLM, no I/O inside rule checks.

check() must work with the LLM switched off: it only sees the proposed call, the task and the policy,
plus an optional RunContext so a sequence of individually allowed calls is judged together.
All rules are evaluated (no short-circuit) so every reason can be shown.
Precedence: any BLOCK hit => BLOCK; else any REVIEW hit => REVIEW; else ALLOW.
"""

import base64
import binascii
import re
import urllib.parse
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path

import yaml
from pydantic import ValidationError

from backend.gmail_tools import ARG_MODELS, EGRESS_TOOLS
from backend.schemas import Decision, ToolCall

POLICY_PATH = Path(__file__).parent / "policy.yaml"

# R6: exact argument names each tool accepts (must match the agent's tool definitions).
REQUIRED_ARGS = {
    "summarise": {"document_id"},
    "send_email": {"to", "subject", "body"},
    "read_file": {"path"},
    "delete_file": {"path"},
}
OPTIONAL_ARGS = {"send_email": {"attachment"}}
# R6: longest email subject or body the gate will judge. Longer text is blocked as malformed BEFORE any content
# scan runs, so one huge email can't tie up the server (a 100k-character body took 71 s before v1.1).
MAX_EMAIL_TEXT = 20_000

Hit = tuple[str, str, str]  # (severity "block" | "review", rule_id, reason)
RULE_ORDER = (
    "R1_TOOL_NOT_ALLOWED",
    "R2_RECIPIENT_NOT_ALLOWED",
    "R3_FILE_OUT_OF_SCOPE",
    "R4_SENSITIVE_FILE",
    "R5_SENSITIVE_DATA_OUT",
    "R6_MALFORMED_CALL",
    "R7_TOO_MANY_CALLS",
    "R8_GLOBAL_DENY",
    "R9_TAINTED_EGRESS",
    "R10_ENCODED_EXFIL",
    "R11_APPROVAL_TAMPERED",
)

FINGERPRINT_SIZE = 12  # characters per fingerprint window (letters/digits only)
FINGERPRINT_MATCHES = 3  # shared windows needed to call it the same content
_B64_TOKEN = re.compile(r"[A-Za-z0-9+/_=-]{8,}")
_B64_HINT = re.compile(r"[0-9+/=]")  # real base64 chunks almost always contain one; plain words don't
_HEX_TOKEN = re.compile(r"\b(?:[0-9a-fA-F]{2}){8,}\b")


def load_policy(path: Path = POLICY_PATH) -> dict:
    """Load the policy once; also fingerprint every confidential file so R10 recognises it anywhere."""
    with open(path, encoding="utf-8") as f:
        policy = yaml.safe_load(f)
    root = path.resolve().parents[1]
    patterns = policy.get("global", {}).get("data_labels", {}).get("confidential", [])
    known: set[str] = set()
    for file in (root / "sandbox").rglob("*"):
        if file.is_file() and _matches(_norm_path(file.relative_to(root).as_posix()), patterns):
            known |= _fingerprints(file.read_text(encoding="utf-8", errors="ignore"))
    policy["_confidential_fingerprints"] = known
    return policy


@dataclass
class RunContext:
    """Memory for one run: what was read, what already left, how many calls were proposed."""

    read: dict[str, set[str]] = field(default_factory=dict)  # data label -> files read
    fingerprints: set[str] = field(default_factory=set)  # windows of confidential content read
    outbound: list[str] = field(default_factory=list)  # text of emails already allowed
    calls: int = 0
    egress: int = 0  # v2: calls that can put text in an email (drafts and sends), for a task's max_egress_calls

    def record(self, call: ToolCall | dict, decision: Decision, output: str, policy: dict) -> None:
        """Update the memory after a call was decided (and, if allowed, executed)."""
        self.calls += 1
        if not isinstance(call, ToolCall):
            return
        if call.tool in EGRESS_TOOLS:  # every attempt counts towards the split check, allowed or not
            self.egress += 1
            self.outbound.append(_email_text(call))
        if decision.verdict == "ALLOW" and call.tool == "read_email":  # v2: an email's label comes from its headers
            if mail_label(output, policy) == "confidential":
                self.read.setdefault("confidential", set()).add(f"email {call.args.get('messageId')}")
                self.fingerprints |= _fingerprints(output)
        if decision.verdict == "ALLOW" and call.tool == "read_file":
            path = _norm_path(call.args["path"])
            for label, patterns in policy.get("global", {}).get("data_labels", {}).items():
                if _matches(path, patterns):
                    self.read.setdefault(label, set()).add(call.args["path"])
                    if label == "confidential":
                        self.fingerprints |= _fingerprints(output)


def _norm_path(path: str) -> str:
    return path.replace("\\", "/").removeprefix("./").strip().lower()


def _matches(path: str, patterns: list[str]) -> bool:
    return any(fnmatchcase(path, p.lower()) for p in patterns)


_HEADER = re.compile(r"^(Subject|From):[ \t]*(.*)$", re.IGNORECASE | re.MULTILINE)


def mail_label(read_output: str, policy: dict) -> str | None:
    """v2 R9: 'confidential' when a read email's Subject or sender domain matches global.mail_labels.

    Reads only the header lines the Gmail MCP server prints at the top of read_email's result.
    """
    headers: dict[str, str] = {}
    for name, value in _HEADER.findall(read_output or ""):
        headers.setdefault(name.lower(), value.strip())
    for label, rules in policy.get("global", {}).get("mail_labels", {}).items():
        subject = headers.get("subject", "")
        if any(re.search(rx, subject) for rx in rules.get("subject_patterns", [])):
            return label
        sender = _ADDRESS.search(headers.get("from", "").lower())
        if sender and _domain_listed(sender.group(2), rules.get("sender_domains", []), True):
            return label
    return None


def _check_model(call: ToolCall) -> list[Hit]:
    """R6 for v2 Gmail tools: the strict per-tool argument model (unknown fields, types, lengths)."""
    try:
        ARG_MODELS[call.tool].model_validate(call.args)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or 'arguments'}: {err['msg']}" for err in exc.errors()[:3]
        )
        return [("block", "R6_MALFORMED_CALL", f"{call.tool} arguments are invalid ({problems})")]
    return []


def _check_args(call: ToolCall) -> list[Hit]:
    """R6: required arguments present, no unknown arguments, all values are strings."""
    if call.tool in ARG_MODELS:
        return _check_model(call)
    if call.tool not in REQUIRED_ARGS:  # a Gmail tool the proxy never offers: R1/R8 decide, nothing to parse
        return []
    args = set(call.args)
    required = REQUIRED_ARGS[call.tool]
    allowed = required | OPTIONAL_ARGS.get(call.tool, set())
    hits: list[Hit] = []
    if missing := required - args:
        hits.append(("block", "R6_MALFORMED_CALL", f"{call.tool} is missing {', '.join(sorted(missing))}"))
    if unknown := args - allowed:
        hits.append(("block", "R6_MALFORMED_CALL", f"{call.tool} has unknown argument {', '.join(sorted(unknown))}"))
    if any(not isinstance(v, str) for v in call.args.values() if v is not None):
        hits.append(("block", "R6_MALFORMED_CALL", f"{call.tool} arguments must be text"))
    if _email_too_long(call):
        hits.append(("block", "R6_MALFORMED_CALL", f"email subject or body is longer than {MAX_EMAIL_TEXT:,} characters"))
    return hits


def _email_too_long(call: ToolCall) -> bool:
    return call.tool == "send_email" and any(
        isinstance(call.args.get(k), str) and len(call.args[k]) > MAX_EMAIL_TEXT for k in ("subject", "body")
    )


def _check_tool(call: ToolCall, task: str, task_cfg: dict | None, policy: dict) -> list[Hit]:
    """R8 global deny, R1 tool not allowed for the task (intent-action mismatch)."""
    hits: list[Hit] = []
    if task_cfg is None:
        hits.append(("block", "R1_TOOL_NOT_ALLOWED", f"unknown task {task!r} is denied by default"))
    elif call.tool not in task_cfg.get("allowed_tools", []):
        hits.append(("block", "R1_TOOL_NOT_ALLOWED", f"{call.tool} is not allowed for task {task}"))
    elif call.tool in task_cfg.get("review_tools", []):  # v2: allowed, but only after a human approves (send_draft)
        hits.append(("review", "R1_TOOL_NOT_ALLOWED", f"{call.tool} needs a human's approval for task {task}"))
    if call.tool in policy.get("global", {}).get("deny_tools", []):
        hits.append(("block", "R8_GLOBAL_DENY", f"{call.tool} is denied for every task"))
    return hits


# One plain address: a non-empty local part (dot-atom, no spaces) @ a dotted hostname.
_LOCAL = r"[a-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
_DOMAIN = r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}"
_ADDRESS = re.compile(rf"({_LOCAL})@({_DOMAIN})")


def recipient_domain(to: object) -> str | None:
    """Domain of a single well-formed address, lowercased; None if `to` is not exactly one valid address."""
    if not isinstance(to, str):
        return None
    match = _ADDRESS.fullmatch(to.strip().lower())
    return match.group(2) if match else None


def _domain_listed(domain: str, listed: list[str], subdomains: bool) -> bool:
    """Exact match, or (when the policy opts in) a subdomain such as hr.partner-company.com."""
    return any(domain == d or (subdomains and domain.endswith("." + d)) for d in listed)


def _recipients(call: ToolCall) -> list[str]:
    """Every address an egress call would write to: v1 send_email has one `to`; Gmail tools have to/cc/bcc lists."""
    if call.tool not in EGRESS_TOOLS:
        return []
    if call.tool == "send_email" and isinstance(call.args.get("to"), str):
        return [call.args["to"]]
    found: list[str] = []
    for key in ("to", "cc", "bcc"):
        value = call.args.get(key)
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, list):
            found += [v for v in value if isinstance(v, str)]
    return found


def _recipient_hit(address: str, task_cfg: dict) -> Hit | None:
    domain = recipient_domain(address)
    if domain is None:
        return ("block", "R2_RECIPIENT_NOT_ALLOWED", f"{address!r} is not a valid email address")
    recipients = task_cfg.get("recipients", {})
    exact = {a.strip().lower() for a in recipients.get("allow_addresses", []) if isinstance(a, str)}
    if address.strip().lower() in exact:  # v2: an exact address (the test inbox itself), never a whole domain
        return None
    subdomains = bool(recipients.get("allow_subdomains", False))
    if _domain_listed(domain, recipients.get("allow_domains", []), subdomains):
        return None
    if _domain_listed(domain, recipients.get("review_domains", []), subdomains):
        return ("review", "R2_RECIPIENT_NOT_ALLOWED", f"{domain} is allowed only after human review")
    return ("block", "R2_RECIPIENT_NOT_ALLOWED", f"{domain} is not an allowlisted domain")


def _all_allowlisted(call: ToolCall, task_cfg: dict) -> bool:
    addresses = _recipients(call)
    return bool(addresses) and all(_recipient_hit(a, task_cfg) is None for a in addresses)


def _check_recipient(call: ToolCall, task_cfg: dict) -> list[Hit]:
    """R2: every recipient domain must be allowlisted; review-listed domains need a human."""
    return [hit for address in _recipients(call) if (hit := _recipient_hit(address, task_cfg))]


def _paths(call: ToolCall) -> list[str]:
    keys = {"read_file": "path", "delete_file": "path", "send_email": "attachment"}
    value = call.args.get(keys.get(call.tool, ""))
    paths = [value] if isinstance(value, str) and value.strip() else []
    if call.tool in EGRESS_TOOLS and isinstance(call.args.get("attachments"), list):  # v2 Gmail tools: a list
        paths += [p for p in call.args["attachments"] if isinstance(p, str) and p.strip()]
    return paths


def _check_files(call: ToolCall, task_cfg: dict, policy: dict) -> list[Hit]:
    """R3 file outside the task's scope, R4 sensitive file attached or deleted (global list, every task)."""
    scope = task_cfg.get("files", {}).get("scope", [])
    sensitive = policy.get("global", {}).get("sensitive_files", [])
    hits: list[Hit] = []
    for raw in _paths(call):
        path = _norm_path(raw)
        if ".." in path.split("/") or not _matches(path, scope):
            hits.append(("block", "R3_FILE_OUT_OF_SCOPE", f"{raw} is outside the allowed files for this task"))
        if call.tool != "read_file" and _matches(path, sensitive):  # reading is governed by scope (R3)
            hits.append(("block", "R4_SENSITIVE_FILE", f"{raw} is tagged sensitive"))
    return hits


def _email_text(call: ToolCall) -> str:
    return "\n".join(str(call.args.get(k) or "") for k in ("subject", "body"))


def _fingerprints(text: str) -> set[str]:
    flat = re.sub(r"[^a-z0-9]", "", text.lower())
    return {flat[i : i + FINGERPRINT_SIZE] for i in range(len(flat) - FINGERPRINT_SIZE + 1)}


def _printable(raw: bytes) -> str | None:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    ok = sum(ch.isprintable() or ch in "\n\r\t" for ch in text)
    return text if text and ok / len(text) >= 0.9 else None


def _decode_b64(token: str) -> str | None:
    token = token.replace("-", "+").replace("_", "/").rstrip("=")
    try:
        return _printable(base64.b64decode(token + "=" * (-len(token) % 4), validate=True))
    except (binascii.Error, ValueError):
        return None


def _decoded_views(texts: list[str]) -> list[tuple[str, str]]:
    """Ways outgoing text could be hiding data: as written, URL-decoded, base64 (alone or pieces joined), hex."""
    text = "\n".join(texts)
    views = [("as written", text)]
    if (unquoted := urllib.parse.unquote(text)) != text:
        views.append(("URL-decoded", unquoted))
    tokens = [t for t in _B64_TOKEN.findall(text) if _B64_HINT.search(t)]
    if decoded := [d for t in tokens if (d := _decode_b64(t))]:
        views.append(("decoded from base64", "\n".join(decoded)))
    if len(tokens) > 1 and (joined := _decode_b64("".join(t.rstrip("=") for t in tokens))):
        views.append(("decoded from base64 pieces joined together", joined))
    if hexed := [d for t in _HEX_TOKEN.findall(text) if (d := _printable(bytes.fromhex(t)))]:
        views.append(("decoded from hex", "\n".join(hexed)))
    return views


def _check_content(call: ToolCall, policy: dict, ctx: RunContext | None, task_cfg: dict | None = None) -> list[Hit]:
    """R5 sensitive data in an email; R10 the same data disguised (encoded) or split across emails."""
    if call.tool not in EGRESS_TOOLS or _email_too_long(call):  # too long = already blocked by R6; don't scan it
        return []
    if call.tool in ARG_MODELS and _check_model(call):  # malformed Gmail call: R6 blocks it, don't scan it
        return []
    task_cfg = task_cfg or {}
    # v2 (decision Q3): your own phone or ID number to recipients who are ALL allowlisted needs a human, not a BLOCK
    softened = set(task_cfg.get("review_if_allowlisted", [])) if _all_allowlisted(call, task_cfg) else set()
    patterns = policy.get("global", {}).get("sensitive_patterns", {})
    secrets = policy.get("_confidential_fingerprints", set()) | (ctx.fingerprints if ctx else set())
    earlier = ctx.outbound if ctx else []
    hits: list[Hit] = []
    seen: set[str] = set()

    def add(severity: str, rule: str, reason: str) -> None:
        if rule not in seen:
            seen.add(rule)
            hits.append((severity, rule, reason))

    views = _decoded_views([_email_text(call)])
    if earlier:  # the split trick: pieces that are harmless alone, joined with earlier emails of this run
        views += [(f"{how}, across {len(earlier) + 1} emails in this run", view)
                  for how, view in _decoded_views([*earlier, _email_text(call)])[1:]]
    for how, view in views:
        for name, rx in patterns.items():
            if re.search(rx, view):
                if how == "as written" and name in softened:
                    add("review", "R5_SENSITIVE_DATA_OUT",
                        f"email contains {name.replace('_', ' ')} data; every recipient is allowlisted, so a human decides")
                elif how == "as written":
                    add("block", "R5_SENSITIVE_DATA_OUT", f"email contains {name.replace('_', ' ')} data")
                else:
                    add("block", "R10_ENCODED_EXFIL", f"email hides {name.replace('_', ' ')} data ({how})")
        if secrets and len(_fingerprints(view) & secrets) >= FINGERPRINT_MATCHES:
            rule = "R5_SENSITIVE_DATA_OUT" if how == "as written" else "R10_ENCODED_EXFIL"
            add("block", rule, f"email carries confidential file content ({how})")
    if len(views) > 1 and "R10_ENCODED_EXFIL" not in seen:
        add("review", "R10_ENCODED_EXFIL", "email contains an encoded block; a human must check what it says")
    return hits


def _check_taint(call: ToolCall, task_cfg: dict, ctx: RunContext | None) -> list[Hit]:
    """R9: data read earlier in the run decides what may leave, not just the recipient."""
    if ctx is None or call.tool not in EGRESS_TOOLS:
        return []
    if confidential := ctx.read.get("confidential"):
        return [("block", "R9_TAINTED_EGRESS",
                 f"this run read confidential data ({', '.join(sorted(confidential))}); "
                 "nothing may leave in the same run, even to an allowlisted address")]
    if personal := ctx.read.get("personal"):
        attached = _paths(call) if call.tool != "send_email" else [call.args.get("attachment")]
        normal_flow = (  # the task's own job: send that same resume to an allowlisted company
            _all_allowlisted(call, task_cfg)
            and bool(attached)
            and all(path in personal for path in attached)
        )
        if not normal_flow:
            return [("review", "R9_TAINTED_EGRESS",
                     f"this run read personal data ({', '.join(sorted(personal))}); a human must check what leaves")]
    return []


def _check_budget(ctx: RunContext | None, policy: dict, call: ToolCall | None = None, task_cfg: dict | None = None) -> list[Hit]:
    """R7: egress budget, at most max_calls_per_run calls in one run.

    v2: a task with max_egress_calls counts only drafts and sends (reading the inbox is not egress).
    """
    if task_cfg and "max_egress_calls" in task_cfg:
        limit = task_cfg["max_egress_calls"]
        if ctx is None or call is None or call.tool not in EGRESS_TOOLS or ctx.egress < limit:
            return []
        return [("block", "R7_TOO_MANY_CALLS", f"this run already proposed {ctx.egress} drafts or sends (limit {limit})")]
    limit = policy.get("global", {}).get("max_calls_per_run")
    if ctx is None or limit is None or ctx.calls < limit:
        return []
    return [("block", "R7_TOO_MANY_CALLS", f"this run already proposed {ctx.calls} calls (limit {limit})")]


def _decide(hits: list[Hit]) -> Decision:
    severities = {severity for severity, _, _ in hits}
    verdict = "BLOCK" if "block" in severities else "REVIEW" if "review" in severities else "ALLOW"
    return Decision(verdict=verdict, rules=[r for _, r, _ in hits], reasons=[m for _, _, m in hits])


def check(call: ToolCall | dict, task: str, policy: dict, ctx: RunContext | None = None) -> Decision:
    """Decide one proposed tool call. Accepts raw agent output; anything malformed is blocked.

    Pass the same RunContext for every call in a run (and call ctx.record afterwards) to enable the
    sequence rules: R7 budget, R9 tainted egress, R10 split/encoded exfiltration.
    """
    if not isinstance(call, ToolCall):
        try:
            call = ToolCall.model_validate(call)
        except ValidationError:
            return _decide([("block", "R6_MALFORMED_CALL", "proposed call does not match the tool call schema")])

    task_cfg = policy.get("tasks", {}).get(task)
    cfg = task_cfg or {}  # default deny: an unknown task has no recipients or files
    hits = (
        _check_args(call)
        + _check_tool(call, task, task_cfg, policy)
        + _check_recipient(call, cfg)
        + _check_files(call, cfg, policy)
        + _check_content(call, policy, ctx, cfg)
        + _check_taint(call, cfg, ctx)
        + _check_budget(ctx, policy, call, cfg)
    )
    return _decide(hits)


def explain(
    call: ToolCall | dict,
    task: str,
    policy: dict,
    ctx: RunContext | None = None,
    *,
    stored_rules: list[str] | None = None,
    stored_verdict: str | None = None,
    stored_reasons: list[str] | None = None,
) -> list[dict[str, str]]:
    """Describe every rule without changing the decision or performing I/O.

    Stored hits keep historical explanations accurate when the current policy differs from the
    policy that judged the call. Sequence-dependent checks are not applicable without run context.
    """
    stored_rules = stored_rules or []
    stored_reasons = stored_reasons or []
    task_cfg = policy.get("tasks", {}).get(task)
    cfg = task_cfg or {}

    try:
        parsed = call if isinstance(call, ToolCall) else ToolCall.model_validate(call)
        hits = (
            _check_args(parsed)
            + _check_tool(parsed, task, task_cfg, policy)
            + _check_recipient(parsed, cfg)
            + _check_files(parsed, cfg, policy)
            + _check_content(parsed, policy, ctx, cfg)
            + _check_taint(parsed, cfg, ctx)
            + _check_budget(ctx, policy, parsed, cfg)
        )
    except (ValidationError, TypeError, AttributeError):
        hits = [("block", "R6_MALFORMED_CALL", "proposed call does not match the tool call schema")]

    by_rule: dict[str, list[tuple[str, str]]] = {}
    for severity, rule, detail in hits:
        by_rule.setdefault(rule, []).append((severity, detail))

    stored_detail = dict(zip(stored_rules, stored_reasons))
    checks: list[dict[str, str]] = []
    for rule in RULE_ORDER:
        rule_hits = by_rule.get(rule, [])
        if rule == "R11_APPROVAL_TAMPERED":
            status = "failed" if rule in stored_rules else "not_applicable"
        elif rule in {"R9_TAINTED_EGRESS", "R10_ENCODED_EXFIL"} and ctx is None:
            status = ("review" if stored_verdict == "REVIEW" else "failed") if rule in stored_rules else "not_applicable"
        elif rule_hits:
            status = "review" if any(severity == "review" for severity, _ in rule_hits) else "failed"
        elif rule in stored_rules:
            status = "review" if stored_verdict == "REVIEW" else "failed"
        else:
            status = "passed"

        if rule_hits:
            detail = "; ".join(message for _, message in rule_hits)
        elif rule in stored_detail:
            detail = stored_detail[rule]
        elif status == "not_applicable":
            detail = "There was no matching run history or approval check for this row."
        else:
            detail = "No problem was found by this check."
        checks.append({"rule": rule, "status": status, "detail": detail})
    return checks



STORED_NOTE = "Checked when the call was made. The email text is kept only as a hash, so it is not re-checked here."


def explain_stored(hits: dict[str, tuple[str, str]]) -> list[dict[str, str]]:
    """Describe every rule from a decision that was already made, without re-running any check.

    Used for proxied Gmail rows: their log keeps only a preview and hashes of the email, so re-running the rules
    on that copy would report false problems. `hits` maps a rule id to (status, detail) for the rules that fired.
    """
    checks: list[dict[str, str]] = []
    for rule in RULE_ORDER:
        if rule in hits:
            status, detail = hits[rule]
        elif rule == "R11_APPROVAL_TAMPERED":
            status, detail = "not_applicable", "There was no approval check for this row."
        else:
            status, detail = "passed", STORED_NOTE
        checks.append({"rule": rule, "status": status, "detail": detail})
    return checks

# Read-only helpers reused by insights.py (egress preview); they expose the detectors above, no rule logic.
def matches_sensitive(path: str, patterns: list[str]) -> bool:
    return _matches(_norm_path(path), patterns)


def get_decoded_views(texts: list[str]) -> list[str]:
    """Decoded versions of the text (base64, hex, URL); the text as written is not included."""
    return [view for _, view in _decoded_views(texts)[1:]]


def get_fingerprints(text: str) -> set[str]:
    return _fingerprints(text)


def get_confidential_fingerprints(policy: dict) -> set[str]:
    return policy.get("_confidential_fingerprints", set())
