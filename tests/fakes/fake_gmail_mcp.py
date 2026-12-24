"""Offline Gmail MCP server for tests and `scripted_agent.py --server fake`: the demo server over a JSON file.

The server itself lives in backend/mcp_proxy/demo_gmail.py (the web app's demo inbox uses it too). This file
stays so the stdio command line in tests and scripts keeps working.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.mcp_proxy.demo_gmail import main  # noqa: E402

if __name__ == "__main__":
    main()
