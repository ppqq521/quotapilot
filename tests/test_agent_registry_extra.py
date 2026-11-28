"""Additional agent_registry coverage: runner and profile document loading."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fleet_hub import agent_registry as ar


class TestAgentRegistryHelpers(unittest.TestCase):
    def test_default_runner_parses_json_and_fails_closed(self) -> None:
        runner = ar._default_runner(Path("/bin/paseo"), 5, "http://proxy")
        with patch("fleet_hub.agent_registry.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = 'noise\n{"providers": []}'
            self.assertEqual(runner(["provider", "ls"]), {"providers": []})
            run.return_value.stdout = "[{\"id\": 1}]"
            self.assertEqual(runner(["x"]), [{"id": 1}])
            run.return_value.stdout = "not json"
            self.assertIsNone(runner(["x"]))
            run.return_value.stdout = ""
            self.assertIsNone(runner(["x"]))
            run.return_value.returncode = 1
            self.assertIsNone(runner(["x"]))
            run.side_effect = OSError("missing")
            self.assertIsNone(runner(["x"]))

    def test_load_profile_documents_inline_and_file(self) -> None:
        inline = [{"name": "p1", "provider": "codex"}]
        with patch.dict("os.environ", {"FLEET_PASEO_PROFILES_JSON": json.dumps(inline)}, clear=False):
            docs = ar._load_profile_documents()
            self.assertEqual(docs[0]["name"], "p1")

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "profiles.json"
            path.write_text(json.dumps({"profiles": [{"name": "p2"}]}), encoding="utf-8")
            with patch.dict("os.environ", {"FLEET_PASEO_PROFILES_JSON": str(path)}, clear=False):
                docs = ar._load_profile_documents()
                self.assertEqual(docs[0]["name"], "p2")

            bad = Path(td) / "bad.json"
            bad.write_text("{bad", encoding="utf-8")
            with patch.dict("os.environ", {"FLEET_PASEO_PROFILES_JSON": str(bad)}, clear=False):
                self.assertEqual(ar._load_profile_documents(), [])


if __name__ == "__main__":
    unittest.main()
