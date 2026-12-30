"""Exercise native subprocess transport with an offline Python stub on all OSes."""
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

import cli_review as cli


def gray_pixel(value=0, width=1):
    def chunk(kind, pixels):
        return (struct.pack(">I", len(pixels)) + kind + pixels +
                struct.pack(">I", zlib.crc32(kind + pixels)))
    return (b"\x89PNG\r\n\x1a\n" +
            chunk(b"IHDR", struct.pack(">II5B", width, 1, 8, 0, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(bytes([0, value]))) + chunk(b"IEND", b""))


class VisualTransport(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.object(cli, "_find", return_value=sys.executable))
        self.enterContext(patch.dict(os.environ, OPENAI_API_KEY="test", CODEX_HOME=""))
        self.stub = self.home / "審圖 stub.py"
        invoke = cli._invoke

        def offline(args, env, **options):
            return invoke([args[0], "-I", str(self.stub), *args[1:]], env, **options)

        self.run = self.enterContext(patch.object(cli, "_invoke", side_effect=offline))
        self.images = (gray_pixel(), gray_pixel(255))

    def test_only_final_message_reaches_caller_and_inputs_are_removed(self):
        self.stub.write_text("""
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
assert 'OPENAI_API_KEY' not in os.environ
assert args[0] == 'exec' and '--ephemeral' in args and '--strict-config' in args
assert 'permissions.stepdraft.filesystem={":root"="deny"}' in args
assert 'permissions.stepdraft.network.enabled=false' in args
assert 'features.view_image=false' in args and 'features.shell_tool=false' in args
assert args[-3] == '--output-last-message' and args[-1] == '-'
schema = Path(args[args.index('--output-schema')+1])
root = json.loads(schema.read_text(encoding='utf-8'))
issue = root["properties"]["findings"]["items"]
assert root["properties"]["decision"]["enum"] == ["PASS", "STOP", "REDRAW"]
assert issue["properties"]["kind"]["enum"] == ["DIM", "HOLE", "GRIND", "NOTE"]
for obj in (root, issue):
    assert set(obj["required"]) == set(obj["properties"]) and obj["additionalProperties"] is False
paths = [Path(args[i+1]) for i, flag in enumerate(args) if flag == '--image']
assert len(paths) == 2 and all(p.parent == Path('.') for p in paths)
assert set(Path.cwd().glob('*')) == {p.absolute() for p in [*paths, schema]}
assert os.name == 'nt' or not Path.cwd().stat().st_mode & 0o077
print('PASS')
message = [str(Path.cwd()), sys.stdin.buffer.read().decode(), [p.read_bytes().hex() for p in paths]]
Path(args[-2]).write_text(json.dumps(message), encoding='utf-8')
""", encoding="utf-8")
        prompt = "檢查槽深及加工面"
        reply = cli.ask("codex", prompt, images=self.images)
        cwd, text, data = json.loads(reply)
        self.assertEqual(text, prompt)
        self.assertEqual(data, [p.hex() for p in self.images])
        self.assertFalse(Path(cwd).exists())
        self.run.assert_called_once()

    def test_no_fallback_and_cleanup_on_failure(self):
        marker = self.home / "invoked"
        for behavior in ("", "sys.exit(1)", "Path(sys.argv[-2]).write_bytes(b'x'*65537)"):
            with self.subTest(behavior=behavior):
                self.stub.write_text(f"""
from pathlib import Path
import sys
Path({str(marker)!r}).write_text(str(Path.cwd()), encoding='utf-8')
print('PASS')
{behavior}
""", encoding="utf-8")
                self.run.reset_mock()
                with self.assertRaises(cli.CLIError) as ctx:
                    cli.ask("codex", "private", images=self.images)
                self.assertNotIn("private", str(ctx.exception))
                self.assertFalse(Path(marker.read_text(encoding="utf-8")).exists())
                self.run.assert_called_once()

    def test_bad_inputs_never_launch(self):
        png = self.images[0]
        corrupt = png[:40] + b"X" + png[41:]
        for images in ((png[:-1],), (png+b"private",), (corrupt,), ("test.png",), png,
                       (gray_pixel(width=4097),), (b"x" * 8388609,), (png,) * 9):
            with self.assertRaises(cli.CLIError):
                cli.ask("codex", "private", images=images)
        with self.assertRaises(cli.CLIError):
            cli.ask("grok", "private", images=self.images)
        self.run.assert_not_called()
