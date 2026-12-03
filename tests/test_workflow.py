"""Static deployment safety checks for the public Actions template."""
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

class WorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workflow=(ROOT/'.github/workflows/codeql-config-sync.yml').read_text()

    def test_upstream_requires_explicit_enable_and_schedule_apply(self):
        w=self.workflow
        self.assertIn("if: vars.SCALER_ENABLED == 'true'",w)
        self.assertIn("cron: '7,37 * * * *'",w)
        self.assertIn('SCHEDULE_APPLY: ${{ vars.SCALER_SCHEDULE_APPLY }}',w)
        self.assertIn('cancel-in-progress: false',w)

    def test_node24_checkout_and_no_lab_secrets(self):
        w=self.workflow
        self.assertIn('actions/checkout@08c6903cd8c0fde910a37f88322edcfb5dd907a8',w)
        self.assertIn('secrets.SCALER_APP_PRIVATE_KEY',w)
        self.assertIn('permissions:\n  contents: read',w)
        for forbidden in ('LEGACY_MANAGED_PREFIX','vault-tec','redcloud.land','ghp_'):
            self.assertNotIn(forbidden,w)

    def test_adoption_is_manual_only(self):
        w=self.workflow
        self.assertIn('GITHUB_EVENT_NAME}" == "workflow_dispatch" && -n "${DISPATCH_ADOPT}',w)
        self.assertIn("export ADOPT_REPOSITORIES=''",w)
        self.assertIn('-e ADOPT_REPOSITORIES',w)

if __name__=='__main__':unittest.main()
