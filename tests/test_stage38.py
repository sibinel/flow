"""Etapa 38: a ponte usa a revisão atual do WhatsApp Web e mostra o código do fechamento."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest

from flow.paths import package_dir


def _functions(*names: str) -> str:
    source = (package_dir() / "baileys" / "bridge.mjs").read_text(encoding="utf-8")
    parts = [
        "const DisconnectReason = { restartRequired: 515, loggedOut: 401 }",
    ]
    for name in names:
        found = re.search(rf"function {name}\(.*?\n\}}\n", source, re.S)
        if found is None:
            raise AssertionError(f"função {name} ausente")
        parts.append(found.group(0))
    return "\n".join(parts)


class WebRevisionTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node ausente")
    def test_reads_the_revision_safari_uses(self) -> None:
        samples = {
            r'client_revision\":1057208559': [2, 3000, 1057208559],
            '"client_revision": 1057208559': [2, 3000, 1057208559],
            "sem revisão": None,
            "client_revision\":0": None,
        }
        script = _functions("revisionFromServiceWorker")
        script += f"\nconsole.log(JSON.stringify({json.dumps(list(samples))}.map(revisionFromServiceWorker)))"
        output = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        self.assertEqual(json.loads(output), list(samples.values()))

    @unittest.skipUnless(shutil.which("node"), "Node ausente")
    def test_unknown_close_includes_the_code(self) -> None:
        script = _functions("closeOutcome", "closeMessage")
        script += """
const cases = [515, 401, 405, undefined, 0]
console.log(JSON.stringify(cases.map((code) => closeMessage(closeOutcome(code)))))
"""
        output = subprocess.run(
            ["node", "--input-type=module", "-e", script],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        self.assertEqual(
            json.loads(output),
            [
                "conexão fechada",
                "conexão fechada",
                "conexão fechada (405)",
                "conexão fechada",
                "conexão fechada",
            ],
        )

    def test_socket_receives_the_fetched_version(self) -> None:
        source = (package_dir() / "baileys" / "bridge.mjs").read_text(encoding="utf-8")
        self.assertIn("const version = await webVersion()", source)
        self.assertIn("...(version ? { version } : {})", source)
        self.assertIn("throw new Error(closeMessage(outcome))", source)
