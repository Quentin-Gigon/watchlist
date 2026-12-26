import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from .support import ROOT

META = "io.modelcontextprotocol/"


class Stdio(unittest.TestCase):
    """The real program, talked to the way Claude Desktop does."""

    def start(self, *options, command=(sys.executable, "-m", "watchlist"), cwd=ROOT):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = {k: v for k, v in os.environ.items() if not k.startswith("WATCHLIST_")}
        env["WATCHLIST_DATA"] = str(Path(folder.name) / "data")
        # A system that does not use UTF-8 must not matter.
        env.update(PYTHONIOENCODING="latin-1", PYTHONUTF8="0", LC_ALL="C")
        process = subprocess.Popen(
            [*command, *options, "mcp"],
            cwd=str(cwd),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        def end():
            if process.poll() is None:
                process.kill()
            process.communicate()

        self.addCleanup(end)
        return process

    def send(self, process, *messages):
        for message in messages:
            process.stdin.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")
        process.stdin.flush()

    def receive(self, process):
        return json.loads(process.stdout.readline().decode("utf-8"))

    def test_a_conversation(self):
        process = self.start("--demo")
        self.send(
            process,
            {
                "jsonrpc": "2.0",
                "id": 0,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "t", "version": "1"},
                },
            },
        )
        self.assertEqual(self.receive(process)["result"]["protocolVersion"], "2025-06-18")
        self.send(
            process,
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "add_title", "arguments": {"title": "Amélie “à Zürich” 映画", "by_hand": True}},
            },
        )
        answer = self.receive(process)
        self.assertEqual(answer["id"], 1)
        self.assertIn("Amélie “à Zürich” 映画", answer["result"]["content"][0]["text"])
        meta = {META + "protocolVersion": "2026-07-28", META + "clientCapabilities": {}}
        self.send(process, {"jsonrpc": "2.0", "id": "new", "method": "server/discover", "params": {"_meta": meta}})
        self.assertIn("2026-07-28", self.receive(process)["result"]["supportedVersions"])
        process.stdin.write(b"not json\n\n")
        self.send(process, {"jsonrpc": "2.0", "id": 9, "method": "ping"})
        replies = [self.receive(process), self.receive(process)]
        self.assertEqual(sorted(r.get("error", {}).get("code", 0) for r in replies), [-32700, 0])
        rest, errors = process.communicate(timeout=20)
        self.assertEqual((process.returncode, rest, errors), (0, b"", b""))

    def test_it_ends_when_the_client_goes(self):
        process = self.start()
        self.send(process, {"jsonrpc": "2.0", "id": 1, "method": "ping"})
        self.assertEqual(self.receive(process)["result"], {})
        started = time.monotonic()
        process.communicate(timeout=20)
        self.assertEqual(process.returncode, 0)
        self.assertLess(time.monotonic() - started, 10)

    def test_from_any_folder(self):
        with tempfile.TemporaryDirectory() as elsewhere:
            process = self.start("--demo", command=(sys.executable, str(ROOT / "watchlist")), cwd=elsewhere)
            self.send(process, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            self.assertGreater(len(self.receive(process)["result"]["tools"]), 5)
            process.communicate(timeout=20)
