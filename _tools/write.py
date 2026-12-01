#!/usr/bin/env python3
"""An MCP server so agents can work on the drafts and the library in this checkout.

    python3 _tools/write.py --mcp        (registered in .mcp.json)

Writing itself happens at tomcritchlow.com/write and capture at tomcritchlow.com/save; both commit
straight to GitHub. This server works on the files in this folder instead: agents can read, create
and edit drafts in wiki/drafts/, search the library, and save links and quotes into _library/.
It never commits or pushes, so what an agent changes reaches the site only when it is committed.
The file work lives in _tools/write/core.py and the protocol in _tools/write/mcp.py.
"""
import os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'write'))

if __name__ == '__main__':
    if '--mcp' not in sys.argv:
        sys.exit('The writing app now lives at https://tomcritchlow.com/write. This script only runs the MCP server: python3 _tools/write.py --mcp')
    import mcp
    mcp.serve()
