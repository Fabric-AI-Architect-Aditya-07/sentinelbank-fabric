"""
Unit tests for the deployment helpers (ADR-008). No Fabric needed.

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import deploy_fabric  # noqa: E402

from sentinelbank.deploy import DeployError, read_settings, render_items, sql_batches  # noqa: E402
from sentinelbank.semantic_model import check_model  # noqa: E402

ITEMS = ROOT / "powerbi"
DDL = sorted((ROOT / "sql" / "fabric-warehouse").glob("*.sql"))


def fake_environ(env: str = "DEV") -> dict[str, str]:
    """Made-up values in the right shape, for tests and the CI dry run."""
    return {
        f"SENTINELBANK_{env}_WORKSPACE_ID": "00000000-0000-0000-0000-000000000001",
        f"SENTINELBANK_{env}_SQL_ENDPOINT": f"example-{env.lower()}.datawarehouse.fabric.microsoft.com",
        f"SENTINELBANK_{env}_WAREHOUSE": f"SentinelBank_{env}",
    }


class SettingsTest(unittest.TestCase):
    def test_reads_and_checks_values(self):
        s = read_settings("prod", fake_environ("PROD"))
        self.assertEqual((s.environment, s.warehouse), ("PROD", "SentinelBank_PROD"))

    def test_missing_variables_are_named_without_values(self):
        with self.assertRaisesRegex(DeployError, "SENTINELBANK_PROD_WORKSPACE_ID, SENTINELBANK_PROD_SQL_ENDPOINT"):
            read_settings("PROD", fake_environ("DEV"))

    def test_bad_shapes(self):
        for name, value, message in (
            ("WORKSPACE_ID", "my-workspace", "GUID"),
            ("SQL_ENDPOINT", "evil.example.com", "Fabric SQL endpoint"),
            ("WAREHOUSE", "x; DROP TABLE y", "Warehouse name"),
        ):
            env = {**fake_environ(), f"SENTINELBANK_DEV_{name}": value}
            with self.assertRaisesRegex(DeployError, message) as caught:
                read_settings("DEV", env)
            self.assertNotIn(value, str(caught.exception))

    def test_unknown_environment(self):
        with self.assertRaisesRegex(DeployError, "Unknown environment"):
            read_settings("TEST", fake_environ())


class RenderTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_each_environment_renders_and_the_model_still_checks(self):
        for env in ("DEV", "PROD"):
            out = self.tmp / env
            changed = render_items(ITEMS, out, env, fake_environ(env))
            self.assertEqual([p.name for p in changed], ["expressions.tmdl"])
            text = (out / "SentinelBank.SemanticModel/definition/expressions.tmdl").read_text(encoding="utf-8")
            self.assertIn(f'Sql.Database("example-{env.lower()}.datawarehouse.fabric.microsoft.com", "SentinelBank_{env}")', text)
            self.assertEqual(check_model(out / "SentinelBank.SemanticModel", DDL), [])

    def test_repository_copy_is_untouched(self):
        render_items(ITEMS, self.tmp / "out", "DEV", fake_environ())
        self.assertIn("<warehouse-sql-endpoint>", (ITEMS / "SentinelBank.SemanticModel/definition/expressions.tmdl").read_text(encoding="utf-8"))

    def test_missing_environment_variable(self):
        env = fake_environ()
        del env["SENTINELBANK_DEV_WAREHOUSE"]
        with self.assertRaisesRegex(DeployError, "SENTINELBANK_DEV_WAREHOUSE is not set"):
            render_items(ITEMS, self.tmp / "out", "DEV", env)

    def copy(self) -> Path:
        items = self.tmp / "items"
        shutil.copytree(ITEMS, items)
        return items

    def test_new_placeholder_without_a_parameter_fails(self):
        items = self.copy()
        model = items / "SentinelBank.SemanticModel/definition/model.tmdl"
        model.write_text(model.read_text(encoding="utf-8") + "\n\tannotation Owner = <owner-email>\n", encoding="utf-8")
        with self.assertRaisesRegex(DeployError, "model.tmdl: <owner-email>"):
            render_items(items, self.tmp / "out", "DEV", fake_environ())

    def test_environment_without_a_value_fails(self):
        items = self.copy()
        params = items / "parameter.yml"
        params.write_text(params.read_text(encoding="utf-8").replace('      PROD: "$ENV:SENTINELBANK_PROD_WAREHOUSE"\n', ""), encoding="utf-8")
        with self.assertRaisesRegex(DeployError, "no value for PROD"):
            render_items(items, self.tmp / "out", "DEV", fake_environ())

    def test_stale_find_value_fails(self):
        items = self.copy()
        params = items / "parameter.yml"
        params.write_text(params.read_text(encoding="utf-8").replace('"<warehouse-name>"', '"<old-name>"'), encoding="utf-8")
        with self.assertRaisesRegex(DeployError, "matches no file"):
            render_items(items, self.tmp / "out", "DEV", fake_environ())

    def test_parameter_file_holds_no_real_values(self):
        text = (ITEMS / "parameter.yml").read_text(encoding="utf-8")
        self.assertNotIn("fabric.microsoft.com", text)
        self.assertNotRegex(text, r"[0-9a-f]{8}-[0-9a-f]{4}-")


class SqlBatchTest(unittest.TestCase):
    def test_split_on_go(self):
        sql = "SELECT 1;\nGO\n  go  \n/* only a comment */\nGO\nSELECT 2; -- GO inside a line stays\nGO -- trailing\n"
        self.assertEqual(sql_batches(sql), ["SELECT 1;", "SELECT 2; -- GO inside a line stays"])

    def test_warehouse_scripts(self):
        batches = [b for path in DDL for b in sql_batches(path.read_text(encoding="utf-8"))]
        self.assertEqual(len(batches), 9)   # schema + 4 Gold tables, then 3 alert tables + security
        self.assertTrue(all("GO" not in b.splitlines() for b in batches))
        self.assertTrue(all(b.startswith(("IF ", "/*")) for b in batches))


class FakeCursor:
    def __init__(self, log):
        self.log = log

    def execute(self, sql):
        self.log.append(sql)


class FakeConnection:
    def __init__(self):
        self.log, self.closed = [], False

    def cursor(self):
        return FakeCursor(self.log)

    def close(self):
        self.closed = True


class FakeFabricCicd:
    def __init__(self):
        self.flags, self.calls = [], []

    def append_feature_flag(self, flag):
        self.flags.append(flag)

    def FabricWorkspace(self, **kwargs):  # noqa: N802 - mirrors the library
        self.calls.append(("workspace", kwargs))
        return kwargs

    def publish_all_items(self, workspace):
        self.calls.append(("publish", workspace))


class DeployScriptTest(unittest.TestCase):
    def run_main(self, argv, environ):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = deploy_fabric.main(argv, environ)
        return code, out.getvalue(), err.getvalue()

    def test_dry_run_for_both_environments(self):
        for env in ("DEV", "PROD"):
            code, out, _ = self.run_main(["--environment", env.lower(), "--dry-run"], fake_environ(env))
            self.assertEqual(code, 0)
            self.assertIn(f"Dry run {env}: 1 file(s) parameterised", out)
            self.assertIn("9 DDL batches in 2 scripts", out)

    def test_dry_run_fails_without_settings(self):
        code, _, err = self.run_main(["--environment", "PROD", "--dry-run"], fake_environ("DEV"))
        self.assertEqual(code, 1)
        self.assertIn("SENTINELBANK_PROD_WORKSPACE_ID", err)

    def test_prod_needs_confirmation(self):
        code, _, err = self.run_main(["--environment", "PROD"], fake_environ("PROD"))
        self.assertEqual(code, 2)
        self.assertIn("--confirm-prod", err)

    def test_ddl_runs_every_batch_in_order_and_closes(self):
        conn = FakeConnection()
        with redirect_stdout(StringIO()):
            count = deploy_fabric.apply_ddl(read_settings("DEV", fake_environ()), lambda: conn)
        self.assertEqual(count, 9)
        self.assertTrue(conn.closed)
        self.assertIn("CREATE SCHEMA gold", conn.log[0])
        self.assertIn("gold.security_user_bank", conn.log[-1])

    def test_publish_uses_parameters_and_scope(self):
        fake = FakeFabricCicd()
        with redirect_stdout(StringIO()):
            deploy_fabric.publish_items(read_settings("DEV", fake_environ()), credential="cred", fabric_cicd=fake)
        self.assertEqual(fake.flags, ["enable_environment_variable_replacement"])
        kwargs = fake.calls[0][1]
        self.assertEqual(kwargs["environment"], "DEV")
        self.assertEqual(kwargs["item_type_in_scope"], ["SemanticModel"])
        self.assertEqual(Path(kwargs["repository_directory"]), ITEMS)
        self.assertEqual(fake.calls[1][0], "publish")


class DeployWorkflowTest(unittest.TestCase):
    """The deploy workflow's safety properties (ADR-008)."""

    @classmethod
    def setUpClass(cls):
        import yaml

        cls.text = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
        cls.flow = yaml.safe_load(cls.text)

    def test_started_by_hand_only(self):
        triggers = self.flow[True]   # YAML reads the key `on` as True
        self.assertEqual(list(triggers), ["workflow_dispatch"])
        self.assertEqual(triggers["workflow_dispatch"]["inputs"]["environment"]["options"], ["DEV", "PROD"])

    def test_runs_in_the_chosen_github_environment(self):
        job = self.flow["jobs"]["deploy"]
        self.assertEqual(job["environment"], "${{ inputs.environment }}")
        self.assertEqual(self.flow["permissions"], {"contents": "read", "id-token": "write"})

    def test_no_stored_secrets_and_dry_run_first(self):
        self.assertNotIn("secrets.", self.text)
        names = [step.get("name", "") for step in self.flow["jobs"]["deploy"]["steps"]]
        self.assertLess(names.index("Dry run"), names.index("Sign in to Azure"))
        self.assertLess(names.index("Sign in to Azure"), names.index("Deploy"))

    def test_every_setting_is_passed(self):
        env = self.flow["jobs"]["deploy"]["env"]
        for e in ("DEV", "PROD"):
            for key in fake_environ(e):
                self.assertEqual(env[key], f"${{{{ vars.{key} }}}}")


if __name__ == "__main__":
    unittest.main()
