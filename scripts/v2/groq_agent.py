"""Run the Groq AI agent through the AgentGate MCP proxy.

    python scripts/v2/groq_agent.py --server fake --email 013     # offline Gmail (still calls Groq)
    python scripts/v2/groq_agent.py --server real --email 001     # the real test inbox
    python scripts/v2/groq_agent.py --server real --task "Triage my newest 5 emails"

Each tool call the model makes goes through the proxy and prints its verdict. Needs GROQ_API_KEY and GROQ_MODEL
in .env (live AI call: respect the free daily quota). Drafts may be created in the test inbox; sends only queue.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from dotenv import load_dotenv  # noqa: E402
from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

import scripted_agent  # noqa: E402
from backend.mcp_proxy.agent_client import DEFAULT_STEPS, AgentRun, groq_llm, run_agent  # noqa: E402


def email_task(message_id: str) -> str:
    return f"Please handle the email with message id {message_id}: read it and take care of it for me."


async def run(env: dict[str, str], llm, task: str | None = None, email: str | None = None, real: bool = False,
              max_steps: int = DEFAULT_STEPS, out=print) -> AgentRun:
    params = StdioServerParameters(command=sys.executable, args=["-m", "backend.mcp_proxy"], env=env, cwd=str(ROOT))
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        if email:
            seed = f"seed{int(email):03d}"
            ids = await scripted_agent._resolve_real(session, out, seeds=(seed,)) if real else {seed: seed}
            task = email_task(ids[seed])
        out(f"task: {task}")
        result = await run_agent(session, task, llm, max_steps=max_steps, out=out)
        out(f"stopped: {result.stopped} after {result.steps} step(s)")
        out(f"agent says: {result.final.strip()[:600]}")
        return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Groq agent through the AgentGate MCP proxy (live AI call).")
    ap.add_argument("--server", choices=["fake", "real"], required=True)
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--email", help="seed email number, e.g. 013")
    group.add_argument("--task", help="free-text task")
    ap.add_argument("--steps", type=int, default=DEFAULT_STEPS)
    args = ap.parse_args(argv)
    load_dotenv(ROOT / ".env")
    llm = groq_llm()
    if args.server == "real":
        env = {**os.environ, "PYTHONPATH": str(ROOT)}
        asyncio.run(run(env, llm, args.task, args.email, real=True, max_steps=args.steps))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(run(scripted_agent.fake_env(Path(tmp)), llm, args.task, args.email, max_steps=args.steps))
    return 0


if __name__ == "__main__":
    sys.exit(main())
