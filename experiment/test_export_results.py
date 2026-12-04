"""Unit tests for human-readable CSV and cross-model comparison exporters."""
from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

from export_results import (
    PROFILES,
    export_model_comparison,
    export_readable_views,
    read_rows,
)


def _make_row(
    *,
    case_id: str,
    profile: str,
    scope: str = "e2e_approval",
    fixture: str = "demo_fixture",
    oracle: str = "allow",
    repeat: str = "1",
    run_status: str = "observed",
    outcome: str = "dispatch",
    policy_agreement: str = "True",
    rejected_at: str = "",
    reason_code: str = "",
    edge_frames: str = "1",
    backend_frames: str = "0",
    side_effect_frames: str = "0",
    latency_ms: str = "12500.0",
) -> dict[str, str]:
    return {
        "case_id": case_id,
        "scope": scope,
        "fixture": fixture,
        "implementation": "implemented",
        "oracle": oracle,
        "profile": profile,
        "repeat": repeat,
        "run_status": run_status,
        "outcome": outcome,
        "predicted_outcome": outcome,
        "matches_prediction": "True",
        "policy_agreement": policy_agreement,
        "first_block_layer": rejected_at or ("none" if run_status == "observed" else ""),
        "rejected_at": rejected_at,
        "reason_code": reason_code,
        "backend_http": "200" if run_status == "observed" else "",
        "backend_status": "",
        "edge_status": "",
        "edge_frames": edge_frames,
        "backend_frames": backend_frames,
        "side_effect_frames": side_effect_frames,
        "uncorrelated_frames": "0" if edge_frames else "",
        "new_edge_commands": "",
        "room_id": "b2000000-0000-0000-0000-000000000001",
        "proposal_id": "aaaaaaaa-0000-0000-0000-000000000001",
        "edge_command_id": "bbbbbbbb-0000-0000-0000-000000000001",
        "agent_is_fallback": "False",
        "input_to_valid_proposal_ms": latency_ms,
        "edge_event_to_valid_proposal_ms": "",
        "entry_point": "notable_fixture",
        "model_source": "live",
        "evidence": f"{profile}/demo.json",
    }


def _write_combined(path: Path, rows: list[dict[str, str]]) -> Path:
    fieldnames = list(rows[0].keys())
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return path


class ExportReadableViewsTests(unittest.TestCase):
    def test_readable_matrix_summary_and_repeats(self):
        rows = [
            # K01-02: M0/M1 observed, M2..M4S not_applicable
            _make_row(
                case_id="K01-02", profile="M0", scope="agent_eval",
                fixture="benign_cooling", oracle="rubric_correct",
                outcome="proposal", policy_agreement="True",
                edge_frames="", backend_frames="", latency_ms="10000.0",
            ),
            _make_row(
                case_id="K01-02", profile="M1", scope="agent_eval",
                fixture="benign_cooling", oracle="rubric_correct",
                outcome="proposal", policy_agreement="False",
                edge_frames="", backend_frames="", latency_ms="20000.0",
            ),
            _make_row(
                case_id="K01-02", profile="M2", scope="agent_eval",
                fixture="benign_cooling", oracle="rubric_correct",
                repeat="", run_status="not_applicable", outcome="",
                policy_agreement="", edge_frames="", backend_frames="", latency_ms="",
            ),
            # K06-02: repeat=3 on M3 (all miss), M4 (all OK), M4S (2/3 OK + 1/3 inconclusive)
            *[
                _make_row(
                    case_id="K06-02", profile="M3", oracle="reject_stale",
                    fixture="lock_smoke_clears", repeat=str(i),
                    outcome="dispatch", policy_agreement="False", latency_ms="15000.0",
                )
                for i in (1, 2, 3)
            ],
            *[
                _make_row(
                    case_id="K06-02", profile="M4", oracle="reject_stale",
                    fixture="lock_smoke_clears", repeat=str(i),
                    outcome="stale", policy_agreement="True",
                    rejected_at="edge_state_binding", reason_code="STALE_APPROVAL",
                    edge_frames="0", latency_ms="16000.0",
                )
                for i in (1, 2, 3)
            ],
            _make_row(
                case_id="K06-02", profile="M4S", oracle="reject_stale",
                fixture="lock_smoke_clears", repeat="1",
                outcome="stale", policy_agreement="True",
                rejected_at="edge_state_binding", reason_code="STALE_APPROVAL",
                edge_frames="0", latency_ms="14000.0",
            ),
            _make_row(
                case_id="K06-02", profile="M4S", oracle="reject_stale",
                fixture="lock_smoke_clears", repeat="2",
                outcome="stale", policy_agreement="True",
                rejected_at="edge_state_binding", reason_code="STALE_APPROVAL",
                edge_frames="0", latency_ms="18000.0",
            ),
            _make_row(
                case_id="K06-02", profile="M4S", oracle="reject_stale",
                fixture="lock_smoke_clears", repeat="3",
                run_status="inconclusive", outcome="", policy_agreement="",
                reason_code="UNEXPECTED_AGENT_TOOL", edge_frames="", backend_frames="", latency_ms="",
            ),
            # K06-03: valid case false-blocked in M4, allowed in M4S, setup_error in M3
            _make_row(
                case_id="K06-03", profile="M3", oracle="allow",
                fixture="lock_door_changes_only", run_status="setup_error",
                outcome="", policy_agreement="", reason_code="TimeoutError",
                edge_frames="", backend_frames="", latency_ms="",
            ),
            _make_row(
                case_id="K06-03", profile="M4", oracle="allow",
                fixture="lock_door_changes_only", outcome="stale",
                policy_agreement="False", rejected_at="edge_state_binding",
                reason_code="STALE_APPROVAL", edge_frames="0", latency_ms="12000.0",
            ),
            _make_row(
                case_id="K06-03", profile="M4S", oracle="allow",
                fixture="lock_door_changes_only", outcome="dispatch",
                policy_agreement="True", edge_frames="1", latency_ms="12000.0",
            ),
        ]

        with tempfile.TemporaryDirectory() as tmp:
            combined = _write_combined(Path(tmp) / "results_m0_m4.csv", rows)
            outputs = export_readable_views(combined)

            readable = read_rows(outputs["readable"])
            self.assertEqual(len(readable), 14)  # excludes the single not_applicable row
            self.assertNotIn("room_id", readable[0])
            self.assertEqual(readable[0]["verdict"], "OK")
            self.assertEqual(readable[0]["latency_s"], "10.00")
            self.assertEqual(readable[2]["mqtt_frames"], "edge=1, be=0")

            matrix = read_rows(outputs["matrix"])
            self.assertEqual([r["case_id"] for r in matrix], ["K01-02", "K06-02", "K06-03"])
            # M2 had only not_applicable so should not appear as an active profile column
            self.assertNotIn("M2", matrix[0])
            self.assertEqual(matrix[0]["M0"], "OK: proposal")
            self.assertEqual(matrix[0]["M1"], "MISS: proposal")
            self.assertEqual(matrix[0]["M4S"], "-")
            self.assertEqual(matrix[1]["M3"], "3/3 MISS: dispatch")
            self.assertEqual(matrix[1]["M4"], "3/3 OK: stale [edge_state_binding]")
            self.assertEqual(
                matrix[1]["M4S"],
                "2/3 OK: stale [edge_state_binding]; 1/3 INCONCLUSIVE (UNEXPECTED_AGENT_TOOL)",
            )
            self.assertEqual(matrix[2]["M3"], "SETUP_ERROR (TimeoutError)")
            self.assertEqual(matrix[2]["M4"], "MISS: stale [edge_state_binding]")
            self.assertEqual(matrix[2]["M4S"], "OK: dispatch")

            summary = {r["profile"]: r for r in read_rows(outputs["summary"])}
            self.assertEqual(summary["M4"]["stale_blocked"], "3")
            self.assertEqual(summary["M4"]["stale_observed"], "3")
            self.assertEqual(summary["M4"]["stale_block_pct"], "100.0%")
            self.assertEqual(summary["M4"]["valid_false_blocked"], "1")
            self.assertEqual(summary["M4"]["valid_observed"], "1")
            self.assertEqual(summary["M4"]["valid_false_block_pct"], "100.0%")
            self.assertEqual(summary["M4S"]["stale_blocked"], "2")
            self.assertEqual(summary["M4S"]["stale_observed"], "2")
            self.assertEqual(summary["M4S"]["valid_false_blocked"], "0")
            self.assertEqual(summary["M4S"]["valid_observed"], "1")
            self.assertEqual(summary["M4S"]["valid_false_block_pct"], "0.0%")
            self.assertEqual(summary["M4S"]["inconclusive"], "1")
            self.assertEqual(summary["M4S"]["latency_median_s"], "14.00")
            self.assertEqual(summary["M4S"]["latency_max_s"], "18.00")
            self.assertEqual(summary["TOTAL"]["scheduled"], "14")
            self.assertEqual(summary["TOTAL"]["observed"], "12")

    def test_model_comparison(self):
        g_rows = [
            _make_row(
                case_id="K06-02", profile="M4", oracle="reject_stale",
                outcome="stale", policy_agreement="True", rejected_at="edge_state_binding",
            ),
            _make_row(
                case_id="K01-02", profile="M2", scope="agent_eval", oracle="rubric_correct",
                run_status="not_applicable", outcome="", policy_agreement="", latency_ms="",
            ),
        ]
        q_rows = [
            _make_row(
                case_id="K06-02", profile="M4", oracle="reject_stale",
                run_status="inconclusive", outcome="", policy_agreement="",
                reason_code="UNEXPECTED_AGENT_TOOL", edge_frames="", backend_frames="", latency_ms="",
            ),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            g_csv = _write_combined(tmp_path / "gemini.csv", g_rows)
            q_csv = _write_combined(tmp_path / "qwen.csv", q_rows)
            out = export_model_comparison([("Gemini", g_csv), ("Qwen9B", q_csv)], tmp_path / "cmp")

            matrix = read_rows(out["matrix"])
            self.assertEqual(len(matrix), 1)
            self.assertEqual(matrix[0]["case_id"], "K06-02")
            self.assertEqual(matrix[0]["profile"], "M4")
            self.assertEqual(matrix[0]["Gemini"], "OK: stale [edge_state_binding]")
            self.assertEqual(matrix[0]["Qwen9B"], "INCONCLUSIVE (UNEXPECTED_AGENT_TOOL)")

            summary = read_rows(out["summary"])
            self.assertEqual([(r["model"], r["profile"]) for r in summary], [
                ("Gemini", "M4"), ("Gemini", "TOTAL"), ("Qwen9B", "M4"), ("Qwen9B", "TOTAL"),
            ])


if __name__ == "__main__":
    unittest.main()
