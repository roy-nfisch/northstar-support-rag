"""Offline bootstrap contracts: no credentials, gateway or sandbox required."""

import importlib.util
import io
import json
import os
import tempfile
import sys
import unittest
import pytest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/bootstrap-openshell.py"
spec = importlib.util.spec_from_file_location("bootstrap", SCRIPT)
bootstrap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bootstrap)

@pytest.mark.unit
class BootstrapTests(unittest.TestCase):
    def test_gateway_overrides_stop_before_any_command(self):
        for variable, value in (
            ("OPENSHELL_GATEWAY_ENDPOINT", "https://unexpected.invalid"),
            ("OPENSHELL_GATEWAY_INSECURE", "true"),
            ("OPENSHELL_GATEWAY_INSECURE", "1"),
        ):
            for mode in ("plan", "create", "check"):
                with self.subTest(variable=variable, mode=mode), patch.dict(os.environ, {variable: value}), patch.object(bootstrap, "run") as cli, self.assertRaises(SystemExit):
                    bootstrap.main([mode, "--config", str(self.path)])
                cli.assert_not_called()

    def test_explicit_secure_tls_values_are_allowed(self):
        for value in ("", "0", "false"):
            with self.subTest(value=value), patch.dict(os.environ, {"OPENSHELL_GATEWAY_ENDPOINT": "", "OPENSHELL_GATEWAY_INSECURE": value}):
                self.assertEqual(self.invoke("plan"), 0)

    def test_version_probe_enforces_project_requirements(self):
        for python, uv, valid in (
            ((3, 13, 18), "uv 0.13.13", True),
            ((3, 13, 18), "uv 0.13.13 (build)", True),
            ((3, 13, 17), "uv 0.13.13", False),
            ((3, 14, 0), "uv 0.13.13", False),
            ((3, 13, 18), "uv 0.13.12", False),
            ((3, 13, 18), "unknown", False),
        ):
            with self.subTest(python=python, uv=uv), patch.object(sys, "version_info", python), patch("subprocess.check_output", return_value=uv):
                if valid:
                    exec(bootstrap.VERSION_CHECK, {})
                else:
                    with self.assertRaises(SystemExit):
                        exec(bootstrap.VERSION_CHECK, {})

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        (root / "policy.yaml").write_text("version: 1\n")
        self.path = root / "runtime.json"
        self.data = dict(gateway="openshell", workspace="default", sandbox="rag-workspace",
                         image="sha256:" + "a" * 64, policy="policy.yaml")
        self.path.write_text(json.dumps(self.data))
        self.calls = []

    def fake_run(self, args):
        self.calls.append(args)
        if args == ["openshell", "--version"]:
            return "openshell 0.1.10\n"
        if "list" in args:
            return '{"sandboxes": [], "next_page_token": ""}'
        if args[:3] == ["docker", "image", "inspect"]:
            return json.dumps({"Os": "linux", "Architecture": "arm64", "Id": "sha256:" + "a" * 64})
        return ""

    def invoke(self, mode, runner=None):
        with patch.object(bootstrap, "run", side_effect=runner or self.fake_run), redirect_stdout(io.StringIO()):
            return bootstrap.main([mode, "--config", str(self.path)])

    def test_plan_never_creates(self):
        self.assertEqual(self.invoke("plan"), 0)
        self.assertFalse(any("create" in c for c in self.calls))

    def test_built_tag_is_resolved_to_immutable_image_for_creation(self):
        self.path.write_text(json.dumps(self.data | {"image": "rag-tools:reviewed"}))
        with patch("builtins.input", return_value="rag-workspace"):
            self.assertEqual(self.invoke("create"), 0)
        command = next(c for c in self.calls if "create" in c)
        assert command[command.index("--from") + 1] == "sha256:" + "a" * 64

    def test_invalid_inspected_image_id_stops_creation(self):
        def runner(args):
            if args[:3] == ["docker", "image", "inspect"]:
                return '{"Os":"linux", "Architecture":"arm64", "Id":"mutable-tag"}'
            return self.fake_run(args)
        with patch("builtins.input") as prompt, self.assertRaises(SystemExit):
            self.invoke("create", runner)
        prompt.assert_not_called()

    def test_registry_digest_is_preserved_instead_of_local_config_id(self):
        reference = "registry.invalid/team/tools@sha256:" + "b" * 64
        self.path.write_text(json.dumps(self.data | {"image": reference}))
        with patch("builtins.input", return_value="rag-workspace"):
            self.assertEqual(self.invoke("create"), 0)
        command = next(c for c in self.calls if "create" in c)
        assert command[command.index("--from") + 1] == reference

    def test_missing_or_wrong_image_stops_before_confirmation(self):
        for value in (None, '{"Os":"windows", "Architecture":"amd64"}'):
            def runner(args):
                if args[:3] == ["docker", "image", "inspect"]:
                    if value is None:
                        raise OSError("missing image")
                    return value
                return self.fake_run(args)
            with self.subTest(value=value), patch("builtins.input") as prompt, self.assertRaises(SystemExit):
                self.invoke("create", runner)
            prompt.assert_not_called()
            self.assertFalse(any("create" in c for c in self.calls))

    def test_create_requires_exact_confirmation_and_has_no_providers(self):
        with patch("builtins.input", return_value="rag-workspace"):
            self.assertEqual(self.invoke("create"), 0)
        command = next(c for c in self.calls if "create" in c)
        self.assertIn("--no-auto-providers", command)
        self.assertEqual(command[command.index("--env") + 1],
                         "ENV=/etc/profile.d/openshell-warning.sh")
        self.assertIn("manual", command)
        self.assertNotIn("--provider", command)
        self.assertNotIn("--upload", command)

    def test_wrong_confirmation_stops(self):
        with patch("builtins.input", return_value="yes"), self.assertRaises(SystemExit):
            self.invoke("create")
        self.assertFalse(any("create" in c for c in self.calls))

    def test_create_applies_reviewed_snapshot_if_source_changes(self):
        def confirm(prompt):
            (self.path.parent / "policy.yaml").write_text("unreviewed policy")
            return "rag-workspace"

        def runner(args):
            if "create" in args:
                applied = Path(args[args.index("--policy") + 1])
                self.assertEqual(applied.read_text(), "version: 1\n")
                self.assertEqual(applied.stat().st_mode & 0o777, 0o600)
            return self.fake_run(args)

        with patch("builtins.input", side_effect=confirm):
            self.assertEqual(self.invoke("create", runner), 0)
        lint = next(c for c in self.calls if "lint" in c)
        command = next(c for c in self.calls if "create" in c)
        self.assertEqual(lint[-1], command[command.index("--policy") + 1])
        self.assertFalse(Path(lint[-1]).exists())

    def test_existing_name_stops_without_confirmation(self):
        def runner(args):
            if "list" in args:
                return '{"sandboxes": [{"name":"rag-workspace"}]}'
            return self.fake_run(args)
        with patch("builtins.input") as prompt, self.assertRaises(SystemExit):
            self.invoke("create", runner)
        prompt.assert_not_called()
        self.assertFalse(any("create" in c for c in self.calls))

    def test_inventory_failure_cannot_create(self):
        def runner(args):
            if "list" in args:
                raise OSError("private diagnostic")
            return self.fake_run(args)
        with self.assertRaises(SystemExit):
            self.invoke("create", runner)
        self.assertFalse(any("create" in c for c in self.calls))

    def test_invalid_configuration_stops_before_cli(self):
        for field, value in (("image", "floating:latest"), ("sandbox", "--unsafe"), ("token", "not-allowed")):
            with self.subTest(field=field):
                data = self.data | {field: value}
                self.path.write_text(json.dumps(data))
                with patch.object(bootstrap, "run") as cli, self.assertRaises(SystemExit):
                    bootstrap.main(["plan", "--config", str(self.path)])
                cli.assert_not_called()

    def test_non_object_configuration_stops_before_cli(self):
        for data in (None, [], "text", 3):
            with self.subTest(data=data):
                self.path.write_text(json.dumps(data))
                with patch.object(bootstrap, "run") as cli, self.assertRaises(SystemExit):
                    bootstrap.main(["plan", "--config", str(self.path)])
                cli.assert_not_called()

    def test_version_lint_and_timeout_failures_cannot_create(self):
        import subprocess

        for failure in ("version", "lint", "timeout"):
            def runner(args):
                if failure == "version" and "--version" in args:
                    return "openshell 0.1.11"
                if failure == "lint" and "lint" in args:
                    raise subprocess.CalledProcessError(1, args)
                if failure == "timeout" and "list" in args:
                    raise subprocess.TimeoutExpired(args, 600)
                return self.fake_run(args)
            with self.subTest(failure=failure), self.assertRaises(SystemExit):
                self.invoke("create", runner)
            self.assertFalse(any("create" in c for c in self.calls))

    def test_check_does_not_create_and_requires_ready(self):
        def runner(args):
            if "list" in args:
                return '{"sandboxes": [{"name":"rag-workspace"}]}'
            if "get" in args:
                return '{"phase":"Stopped"}'
            return self.fake_run(args)
        with self.assertRaises(SystemExit):
            self.invoke("check", runner)
        self.assertFalse(any("create" in c or "exec" in c for c in self.calls))

    def test_partial_inventory_stops(self):
        def runner(args):
            if "list" in args:
                return '{"sandboxes": [], "next_page_token":"more"}'
            return self.fake_run(args)
        with self.assertRaises(SystemExit):
            self.invoke("create", runner)
        self.assertFalse(any("create" in c for c in self.calls))

    def test_ready_check_only_checks_tools(self):
        def runner(args):
            if "list" in args:
                return '{"sandboxes": [{"name":"rag-workspace"}]}'
            if "get" in args:
                return '{"phase":"Ready"}'
            return self.fake_run(args)
        self.assertEqual(self.invoke("check", runner), 0)
        self.assertTrue(any("exec" in c for c in self.calls))
        command = next(c for c in self.calls if "exec" in c)
        self.assertIn("--no-login-shell", command)
        self.assertIn("--timeout", command)
        self.assertFalse(any("create" in c for c in self.calls))

    def test_create_failure_is_not_retried_or_cleaned_up(self):
        def runner(args):
            result = self.fake_run(args)
            if "create" in args:
                raise OSError("creation failed")
            return result
        with patch("builtins.input", return_value="rag-workspace"), self.assertRaises(SystemExit):
            self.invoke("create", runner)
        self.assertEqual(sum("create" in c for c in self.calls), 1)
        self.assertFalse(any("delete" in c for c in self.calls))


if __name__ == "__main__":
    unittest.main()
