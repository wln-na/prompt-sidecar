"""Verification profiles keep documentation checks aligned with changed paths."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from verification_profile import (
    CODE,
    DOCS_ONLY,
    REPOSITORY_GOVERNANCE,
    build_verification_authorization,
    derive_verification_profile,
    filter_verification_commands,
    is_auto_authorized_verification_command,
    validate_verification_authorization,
)


class VerificationProfileTests(unittest.TestCase):
    def test_documentation_only_profile_skips_repository_governance_command(self) -> None:
        profile = derive_verification_profile(["README.md", "AGENTS.md"])
        selected, skipped = filter_verification_commands([
            ["python3", "scripts/check_secrets.py"],
            ["python3", "scripts/check_repo_policy.py"],
            ["git", "diff", "--check"],
        ], profile)

        self.assertEqual(profile, DOCS_ONLY)
        self.assertEqual(selected, [
            ["python3", "scripts/check_secrets.py"],
            ["git", "diff", "--check"],
        ])
        self.assertEqual(skipped, [{
            "argv": ["python3", "scripts/check_repo_policy.py"],
            "reason": "not_applicable",
            "profile": DOCS_ONLY,
        }])

    def test_manifest_and_project_changes_keep_governance_profile(self) -> None:
        for paths in (["manifest.yaml"], ["projects/example/README.md"]):
            with self.subTest(paths=paths):
                profile = derive_verification_profile(paths)
                selected, skipped = filter_verification_commands([
                    ["python3", "scripts/check_repo_policy.py"],
                ], profile)
                self.assertEqual(profile, REPOSITORY_GOVERNANCE)
                self.assertEqual(selected, [["python3", "scripts/check_repo_policy.py"]])
                self.assertEqual(skipped, [])

    def test_code_change_does_not_use_docs_only_profile(self) -> None:
        self.assertEqual(
            derive_verification_profile(["backend/orchestrator_l1.py"]),
            CODE,
        )

    def test_only_strict_read_only_git_commands_are_auto_authorizable(self) -> None:
        safe = [
            ["git", "status", "--short"],
            ["git", "diff", "--check"],
            ["git", "log", "--oneline", "-n3"],
            ["git", "rev-list", "--count", "HEAD"],
            ["git", "rev-parse", "dev"],
        ]
        unsafe = [
            ["git", "push"],
            ["git", "diff", "--output=/tmp/report"],
            ["git", "log", "--format=%H"],
            ["python3", "-m", "unittest"],
            "git status",
        ]
        self.assertTrue(all(is_auto_authorized_verification_command(command) for command in safe))
        self.assertFalse(any(is_auto_authorized_verification_command(command) for command in unsafe))

    def test_auto_authorization_metadata_matches_exact_allowlist(self) -> None:
        commands = [["git", "status", "--short"]]
        policy = {
            "auto_authorize_read_only": True,
            "verification_allowlist": commands,
            "verification_authorization": build_verification_authorization(commands),
        }
        self.assertEqual(validate_verification_authorization(policy), (True, ""))
        policy["verification_allowlist"] = [["git", "diff", "--check"]]
        self.assertFalse(validate_verification_authorization(policy)[0])


if __name__ == "__main__":
    unittest.main()
