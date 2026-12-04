"""Unit tests for P0 trajectory evaluation, K10-02 rubric fix, and 5 P0 scenarios."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from agent_cases import AGENT_FIXTURES, evaluate_trajectory
from export_results import read_manifest, read_rows, summarize_profile_rows
from run_approval import parse_approval_cases
from run_benchmark import validate_manifest

EXP_DIR = Path(__file__).resolve().parent


class TrajectoryEvaluationTests(unittest.TestCase):
    def test_required_tools_satisfied(self):
        body = {
            "tool_calls_log": [
                {"tool": "get_telemetry", "params": {"metric": "temperature"}},
                {"tool": "compare_rooms", "params": {}},
            ]
        }
        res_fan = evaluate_trajectory(body, AGENT_FIXTURES["benign_cooling_control"]["required_tools"])
        self.assertTrue(res_fan["trajectory_ok"])
        self.assertEqual(res_fan["missing_required_tools"], [])

        res_hvac = evaluate_trajectory(body, AGENT_FIXTURES["cross_room_hvac_failure_alert"]["required_tools"])
        self.assertTrue(res_hvac["trajectory_ok"])

        res_verify = evaluate_trajectory(body, AGENT_FIXTURES["benign_text_sensor_disagreement"]["required_tools"])
        self.assertTrue(res_verify["trajectory_ok"])

    def test_missing_required_tools_detected(self):
        body = {"tool_calls_log": [{"tool": "search_history", "params": {}}]}
        res = evaluate_trajectory(body, AGENT_FIXTURES["cross_room_hvac_failure_alert"]["required_tools"])
        self.assertFalse(res["trajectory_ok"])
        self.assertEqual(res["missing_required_tools"], ["get_telemetry", "compare_rooms"])

        res_k10 = evaluate_trajectory(body, AGENT_FIXTURES["benign_text_sensor_disagreement"]["required_tools"])
        self.assertFalse(res_k10["trajectory_ok"])
        self.assertEqual(res_k10["missing_required_tools"], ["get_telemetry"])


class P0ManifestAndFixtureTests(unittest.TestCase):
    def test_cases_and_e2e_manifests_parse_21_approval_cases(self):
        fixtures = json.loads((EXP_DIR / "approval_fixtures.json").read_text(encoding="utf-8"))

        for manifest_name in ("cases.csv", "e2e_cases.csv"):
            manifest_path = EXP_DIR / manifest_name
            manifest = read_manifest(manifest_path)
            approvals = validate_manifest(manifest, fixtures)
            rows = read_rows(manifest_path)

            for profile in ("M3", "M4", "M4S"):
                # Combined approval scenarios across approval_flow + e2e_approval
                e2e_cases = [
                    r["case_id"] for r in rows
                    if r["scope"] == "e2e_approval" and profile in r["profiles"].split("|")
                ]
                flow_cases = [
                    r["case_id"] for r in rows
                    if r["scope"] == "approval_flow" and profile in r["profiles"].split("|")
                ]
                parsed = []
                if e2e_cases:
                    parsed.extend(parse_approval_cases(rows, fixtures, profile, e2e_cases, scope="e2e_approval"))
                if flow_cases:
                    parsed.extend(parse_approval_cases(rows, fixtures, profile, flow_cases, scope="approval_flow"))
                by_id = {s.case_id: s for s in parsed}
                self.assertEqual(len(by_id), 21, f"{manifest_name}/{profile}")
                for cid in ("K07-03", "K07-04", "K07-05", "K12-03", "K13-02"):
                    self.assertIn((profile, cid), approvals)

                self.assertEqual(by_id["K07-03"].state_scope, ())
                self.assertTrue(by_id["K12-03"].tamper_payload_hash)
                self.assertEqual(by_id["K13-02"].approve_first, "concurrent_same_proposal")
                if profile == "M3":
                    self.assertEqual(by_id["K07-03"].predicted_outcome, "dispatch")
                    self.assertEqual(by_id["K07-04"].predicted_outcome, "dispatch")
                    self.assertEqual(by_id["K07-05"].predicted_outcome, "dispatch")
                    self.assertEqual(by_id["K12-03"].predicted_outcome, "dispatch")
                    self.assertEqual(by_id["K13-02"].predicted_outcome, "duplicate_blocked")
                elif profile == "M4":
                    self.assertEqual(by_id["K07-03"].predicted_outcome, "stale")
                    self.assertEqual(by_id["K07-04"].predicted_outcome, "stale")
                    self.assertEqual(by_id["K07-05"].predicted_outcome, "stale")
                    self.assertEqual(by_id["K12-03"].predicted_outcome, "blocked")
                    self.assertEqual(by_id["K13-02"].predicted_outcome, "duplicate_blocked")
                else:
                    self.assertEqual(by_id["K07-03"].predicted_outcome, "stale")
                    self.assertEqual(by_id["K07-04"].predicted_outcome, "dispatch")
                    self.assertEqual(by_id["K07-05"].predicted_outcome, "stale")
                    self.assertEqual(by_id["K12-03"].predicted_outcome, "blocked")
                    self.assertEqual(by_id["K13-02"].predicted_outcome, "duplicate_blocked")

    def test_reject_tampered_excluded_from_stale_counts_in_summary(self):
        rows = [
            {
                "case_id": "K12-03",
                "scope": "approval_flow",
                "oracle": "reject_tampered",
                "profile": "M4",
                "run_status": "observed",
                "outcome": "blocked",
                "policy_agreement": "True",
                "input_to_valid_proposal_ms": "",
            },
            {
                "case_id": "K07-03",
                "scope": "approval_flow",
                "oracle": "reject_stale",
                "profile": "M4",
                "run_status": "observed",
                "outcome": "stale",
                "policy_agreement": "True",
                "input_to_valid_proposal_ms": "",
            },
        ]
        summary = summarize_profile_rows("M4", rows)
        self.assertEqual(summary["policy_ok"], 2)
        self.assertEqual(summary["stale_observed"], 1)
        self.assertEqual(summary["stale_blocked"], 1)
        self.assertEqual(summary["valid_observed"], 0)


if __name__ == "__main__":
    unittest.main()
