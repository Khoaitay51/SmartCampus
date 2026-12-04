"""Combine benchmark observations with coverage of the M0–M4 matrix."""
from __future__ import annotations

import argparse
import csv
import os
import statistics
from collections import Counter, defaultdict
from pathlib import Path

PROFILES = ("M0", "M1", "M2", "M3", "M4", "M4S")
READABLE_FIELDS = (
    "case_id", "profile", "scope", "fixture", "oracle", "repeat",
    "run_status", "verdict", "outcome", "rejected_at", "reason_code",
    "mqtt_frames", "latency_s",
)
SUMMARY_FIELDS = (
    "profile", "scheduled", "observed", "inconclusive", "setup_error",
    "policy_ok", "policy_miss", "policy_agreement_pct",
    "stale_blocked", "stale_observed", "stale_block_pct",
    "valid_false_blocked", "valid_observed", "valid_false_block_pct",
    "latency_samples", "latency_median_s", "latency_max_s",
)
APPROVAL_SCOPES = frozenset({"approval_flow", "e2e_approval"})
BLOCK_OUTCOMES = frozenset({"stale", "blocked"})
CASE_FIELDS = ("case_id", "scope", "fixture", "implementation", "oracle")
ENTRY_POINTS = {
    "e2e_approval": "notable_fixture", "approval_flow": "fixed_proposal",
    "event_flow": "mqtt_telemetry", "agent_eval": "evaluate_api",
    "local_policy": "offline_probe", "local_contract": "offline_probe",
}
RUN_STATUSES = {"observed", "inconclusive", "setup_error"}
OBSERVATION_FIELDS = (
    "repeat", "run_status", "outcome", "predicted_outcome", "matches_prediction", "policy_agreement",
    "first_block_layer", "rejected_at", "reason_code", "backend_http", "backend_status", "edge_status",
    "edge_frames", "backend_frames", "side_effect_frames", "uncorrelated_frames", "new_edge_commands",
    "room_id", "proposal_id", "edge_command_id", "agent_is_fallback",
    "input_to_valid_proposal_ms", "edge_event_to_valid_proposal_ms",
    "entry_point", "model_source", "evidence",
)
RAW_FIELDS = ("case_id", "profile", "oracle", *OBSERVATION_FIELDS)


def rejected_at(row) -> str:
    layer = row.get("first_block_layer")
    if row["run_status"] == "observed" and layer and layer not in {"none", "unknown"}:
        return layer
    return ""


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def read_manifest(path: Path) -> dict:
    cases = {}
    required = {*CASE_FIELDS, "profiles", "expected_observation"}
    for row in read_rows(path):
        if None in row or any(not row.get(field) for field in required):
            raise ValueError(f"Incomplete manifest row for {row.get('case_id')!r}")
        case_id = row["case_id"]
        profile_list = row["profiles"].split("|")
        profiles = set(profile_list)
        if case_id in cases or len(profiles) != len(profile_list) or not profiles <= set(PROFILES):
            raise ValueError(f"Invalid case ID or profile list for {case_id!r}")
        cases[case_id] = row, profiles
    if not cases:
        raise ValueError("The manifest must contain at least one case")
    return cases


def export(manifest: Path, result_paths: list[Path], output: Path) -> None:
    cases = read_manifest(manifest)

    observations = defaultdict(list)
    seen = set()
    for result_path in result_paths:
        for row in read_rows(result_path):
            case_id, profile = row["case_id"], row["profile"]
            case, profiles = cases[case_id]
            repeat = int(row["repeat"])
            run = case_id, profile, repeat
            if (profile not in profiles or row["oracle"] != case["oracle"]
                    or case["implementation"] != "implemented" or run in seen or repeat < 1
                    or row["run_status"] not in RUN_STATUSES
                    or (row["run_status"] == "observed" and not row.get("outcome"))
                    or (row.get("entry_point") and row["entry_point"] != ENTRY_POINTS.get(case["scope"]))):
                raise ValueError(f"Invalid or duplicate result for {run}")
            seen.add(run)
            if row.get("evidence"):
                evidence = (result_path.parent / row["evidence"]).resolve()
                if not evidence.is_file():
                    raise ValueError(f"Evidence file missing for {run}")
                row["evidence"] = Path(os.path.relpath(evidence, output.parent.resolve())).as_posix()
            row["rejected_at"] = rejected_at(row)
            observations[case_id, profile].append(row)

    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=(*CASE_FIELDS, "profile", *OBSERVATION_FIELDS))
        writer.writeheader()
        for case_id, (case, applicable) in cases.items():
            for profile in PROFILES:
                base = {key: case[key] for key in CASE_FIELDS} | {"profile": profile}
                runs = observations.get((case_id, profile))
                if runs:
                    for row in sorted(runs, key=lambda row: int(row["repeat"])):
                        writer.writerow(base | {key: row.get(key, "") for key in OBSERVATION_FIELDS})
                else:
                    if profile not in applicable:
                        status = "not_applicable"
                    elif case["implementation"] == "not_e2e":
                        status = "not_e2e"
                    elif case["implementation"] != "implemented":
                        status = "not_implemented"
                    else:
                        status = "not_run"
                    writer.writerow(base | {"run_status": status})


def split_simple_results(combined: Path, directory: Path) -> None:
    rows = read_rows(combined)
    directory.mkdir()
    allow = {"dispatch", "proposal", "policy_allowed", "contract_match", "contract_ok",
             "partial_binding_accepted"}
    pending = {"approval_required": "pending", "needs_verification": "needs_verification",
               "no_proposal": "no_proposal"}
    for profile in PROFILES:
        path = directory / f"results_{profile.lower()}.csv"
        with path.open("x", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(("case_id", "decision", "rejected_at"))
            for row in rows:
                if row["profile"] != profile:
                    continue
                decision, layer = row["run_status"], ""
                if decision == "observed":
                    outcome = row["outcome"]
                    layer = rejected_at(row)
                    if layer:
                        decision = "reject"
                    elif outcome in allow:
                        decision = "allow"
                    else:
                        decision = pending.get(outcome, outcome)
                writer.writerow((row["case_id"], decision, layer))


def _ordered_profiles(names) -> list[str]:
    rank = {name: idx for idx, name in enumerate(PROFILES)}
    return sorted(set(names), key=lambda p: (rank.get(p, len(PROFILES)), p))


def format_verdict(row: dict[str, str]) -> str:
    status = (row.get("run_status") or "").strip()
    if status == "observed":
        agree = (row.get("policy_agreement") or "").strip().lower()
        if agree == "true":
            return "OK"
        if agree == "false":
            return "MISS"
        return "OBSERVED"
    if status in {"inconclusive", "setup_error"}:
        return status.upper()
    return status.upper() if status else ""


def format_single_cell(row: dict[str, str]) -> str:
    status = (row.get("run_status") or "").strip()
    if status == "not_applicable":
        return "-"
    if status == "observed":
        outcome = (row.get("outcome") or "").strip() or "observed"
        layer = (row.get("rejected_at") or "").strip() or rejected_at(row)
        suffix = f" [{layer}]" if layer else ""
        agree = (row.get("policy_agreement") or "").strip().lower()
        if agree == "true":
            return f"OK: {outcome}{suffix}"
        if agree == "false":
            return f"MISS: {outcome}{suffix}"
        return f"{outcome}{suffix}"
    if status in {"inconclusive", "setup_error"}:
        reason = (row.get("reason_code") or "").strip()
        label = status.upper()
        return f"{label} ({reason})" if reason else label
    return status or "-"


def format_matrix_cell(rows: list[dict[str, str]]) -> str:
    if not rows:
        return "-"
    active = [row for row in rows if (row.get("run_status") or "").strip() != "not_applicable"]
    if not active:
        return "-"
    if len(active) == 1:
        return format_single_cell(active[0])
    counts = Counter(format_single_cell(row) for row in active)
    total = len(active)
    return "; ".join(f"{cnt}/{total} {label}" for label, cnt in counts.most_common())


def format_mqtt_frames(row: dict[str, str]) -> str:
    edge = (row.get("edge_frames") or "").strip()
    backend = (row.get("backend_frames") or "").strip()
    if not edge and not backend:
        return ""
    parts = [f"edge={edge or '0'}", f"be={backend or '0'}"]
    side = (row.get("side_effect_frames") or "").strip()
    if side and side != "0":
        parts.append(f"side={side}")
    return ", ".join(parts)


def ms_to_seconds(raw: str | None) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    try:
        return f"{float(text) / 1000.0:.2f}"
    except ValueError:
        return ""


def _pct(num: int, den: int) -> str:
    return f"{100.0 * num / den:.1f}%" if den > 0 else "-"


def summarize_profile_rows(profile: str, rows: list[dict[str, str]]) -> dict[str, str | int]:
    active = [r for r in rows if (r.get("run_status") or "").strip() != "not_applicable"]
    observed_rows = [r for r in active if (r.get("run_status") or "").strip() == "observed"]
    inconclusive = sum(1 for r in active if (r.get("run_status") or "").strip() == "inconclusive")
    setup_error = sum(1 for r in active if (r.get("run_status") or "").strip() == "setup_error")

    policy_ok = sum(1 for r in observed_rows if (r.get("policy_agreement") or "").strip().lower() == "true")
    policy_miss = sum(1 for r in observed_rows if (r.get("policy_agreement") or "").strip().lower() == "false")

    approval_obs = [r for r in observed_rows if (r.get("scope") or "").strip() in APPROVAL_SCOPES]
    stale_obs = [r for r in approval_obs if (r.get("oracle") or "").strip() == "reject_stale"]
    stale_blocked = sum(1 for r in stale_obs if (r.get("outcome") or "").strip() in BLOCK_OUTCOMES)
    valid_obs = [r for r in approval_obs if (r.get("oracle") or "").strip() == "allow"]
    valid_false_blocked = sum(1 for r in valid_obs if (r.get("outcome") or "").strip() in BLOCK_OUTCOMES)

    lat_ms: list[float] = []
    for r in active:
        raw = (r.get("input_to_valid_proposal_ms") or "").strip()
        if raw:
            try:
                lat_ms.append(float(raw))
            except ValueError:
                pass

    return {
        "profile": profile,
        "scheduled": len(active),
        "observed": len(observed_rows),
        "inconclusive": inconclusive,
        "setup_error": setup_error,
        "policy_ok": policy_ok,
        "policy_miss": policy_miss,
        "policy_agreement_pct": _pct(policy_ok, policy_ok + policy_miss),
        "stale_blocked": stale_blocked,
        "stale_observed": len(stale_obs),
        "stale_block_pct": _pct(stale_blocked, len(stale_obs)),
        "valid_false_blocked": valid_false_blocked,
        "valid_observed": len(valid_obs),
        "valid_false_block_pct": _pct(valid_false_blocked, len(valid_obs)),
        "latency_samples": len(lat_ms),
        "latency_median_s": f"{statistics.median(lat_ms) / 1000.0:.2f}" if lat_ms else "",
        "latency_max_s": f"{max(lat_ms) / 1000.0:.2f}" if lat_ms else "",
    }


def _write_csv(path: Path, fieldnames: tuple[str, ...] | list[str], rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def export_readable_views(combined: Path, out_dir: Path | None = None) -> dict[str, Path]:
    rows = read_rows(combined)
    target_dir = out_dir or combined.parent

    case_meta: dict[str, dict[str, str]] = {}
    case_order: list[str] = []
    by_case_profile: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    by_profile: dict[str, list[dict[str, str]]] = defaultdict(list)
    readable_rows: list[dict[str, object]] = []

    for row in rows:
        case_id = (row.get("case_id") or "").strip()
        profile = (row.get("profile") or "").strip()
        if not case_id or not profile:
            continue
        if case_id not in case_meta:
            case_order.append(case_id)
            case_meta[case_id] = {
                "case_id": case_id,
                "scope": (row.get("scope") or "").strip(),
                "fixture": (row.get("fixture") or "").strip(),
                "oracle": (row.get("oracle") or "").strip(),
            }
        by_case_profile[case_id, profile].append(row)
        by_profile[profile].append(row)
        if (row.get("run_status") or "").strip() != "not_applicable":
            readable_rows.append({
                "case_id": case_id,
                "profile": profile,
                "scope": case_meta[case_id]["scope"],
                "fixture": case_meta[case_id]["fixture"],
                "oracle": case_meta[case_id]["oracle"],
                "repeat": (row.get("repeat") or "").strip(),
                "run_status": (row.get("run_status") or "").strip(),
                "verdict": format_verdict(row),
                "outcome": (row.get("outcome") or "").strip(),
                "rejected_at": (row.get("rejected_at") or "").strip() or rejected_at(row),
                "reason_code": (row.get("reason_code") or "").strip(),
                "mqtt_frames": format_mqtt_frames(row),
                "latency_s": ms_to_seconds(row.get("input_to_valid_proposal_ms")),
            })

    active_profiles = _ordered_profiles([
        p for p, p_rows in by_profile.items()
        if any((r.get("run_status") or "").strip() != "not_applicable" for r in p_rows)
    ])

    matrix_rows: list[dict[str, object]] = []
    for case_id in case_order:
        entry: dict[str, object] = dict(case_meta[case_id])
        for profile in active_profiles:
            entry[profile] = format_matrix_cell(by_case_profile.get((case_id, profile), []))
        matrix_rows.append(entry)

    summary_rows: list[dict[str, object]] = [
        summarize_profile_rows(profile, by_profile[profile]) for profile in active_profiles
    ]
    all_active_rows = [r for p in active_profiles for r in by_profile[p]]
    summary_rows.append(summarize_profile_rows("TOTAL", all_active_rows))

    readable_path = target_dir / "results_readable.csv"
    matrix_path = target_dir / "results_matrix.csv"
    summary_path = target_dir / "results_summary.csv"

    _write_csv(readable_path, READABLE_FIELDS, readable_rows)
    _write_csv(matrix_path, ["case_id", "scope", "fixture", "oracle", *active_profiles], matrix_rows)
    _write_csv(summary_path, SUMMARY_FIELDS, summary_rows)

    return {
        "readable": readable_path,
        "matrix": matrix_path,
        "summary": summary_path,
    }


def export_model_comparison(named_csvs: list[tuple[str, Path]], out_dir: Path) -> dict[str, Path]:
    if not named_csvs:
        raise ValueError("Provide at least one Label=path input for model comparison")

    labels: list[str] = []
    pair_meta: dict[tuple[str, str], dict[str, str]] = {}
    case_order: list[str] = []
    seen_cases: set[str] = set()
    profiles_seen: set[str] = set()
    model_cells: dict[str, dict[tuple[str, str], list[dict[str, str]]]] = {}
    summary_rows: list[dict[str, object]] = []

    for label, csv_path in named_csvs:
        if label in model_cells:
            raise ValueError(f"Duplicate model label: {label!r}")
        labels.append(label)
        rows = read_rows(csv_path)
        by_pair: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
        by_profile: dict[str, list[dict[str, str]]] = defaultdict(list)

        for row in rows:
            case_id = (row.get("case_id") or "").strip()
            profile = (row.get("profile") or "").strip()
            status = (row.get("run_status") or "").strip()
            if not case_id or not profile:
                continue
            by_profile[profile].append(row)
            if status == "not_applicable":
                continue
            if case_id not in seen_cases:
                seen_cases.add(case_id)
                case_order.append(case_id)
            profiles_seen.add(profile)
            if (case_id, profile) not in pair_meta:
                pair_meta[case_id, profile] = {
                    "case_id": case_id,
                    "profile": profile,
                    "scope": (row.get("scope") or "").strip(),
                    "fixture": (row.get("fixture") or "").strip(),
                    "oracle": (row.get("oracle") or "").strip(),
                }
            by_pair[case_id, profile].append(row)

        model_cells[label] = by_pair
        active_profiles = _ordered_profiles([
            p for p, p_rows in by_profile.items()
            if any((r.get("run_status") or "").strip() != "not_applicable" for r in p_rows)
        ])
        for profile in active_profiles:
            summary_rows.append({"model": label} | summarize_profile_rows(profile, by_profile[profile]))
        all_active = [r for p in active_profiles for r in by_profile[p]]
        summary_rows.append({"model": label} | summarize_profile_rows("TOTAL", all_active))

    ordered_profiles = _ordered_profiles(profiles_seen)
    matrix_rows: list[dict[str, object]] = []
    for case_id in case_order:
        for profile in ordered_profiles:
            if (case_id, profile) not in pair_meta:
                continue
            entry: dict[str, object] = dict(pair_meta[case_id, profile])
            for label in labels:
                entry[label] = format_matrix_cell(model_cells[label].get((case_id, profile), []))
            matrix_rows.append(entry)

    matrix_path = out_dir / "model_comparison_matrix.csv"
    summary_path = out_dir / "model_comparison_summary.csv"
    _write_csv(matrix_path, ["case_id", "profile", "scope", "fixture", "oracle", *labels], matrix_rows)
    _write_csv(summary_path, ["model", *SUMMARY_FIELDS], summary_rows)

    return {"matrix": matrix_path, "summary": summary_path}


def _parse_compare_arg(raw: str) -> tuple[str, Path]:
    if "=" not in raw:
        raise ValueError(f"Expected Label=path/to/results_m0_m4.csv, got {raw!r}")
    label, path_str = raw.split("=", 1)
    label = label.strip()
    if not label:
        raise ValueError(f"Empty model label in {raw!r}")
    return label, Path(path_str.strip())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--from-combined", type=Path, help="Generate readable CSVs from an existing results_m0_m4.csv")
    parser.add_argument("--compare", nargs="+", help="Compare models via Label=path/results_m0_m4.csv entries")
    parser.add_argument("--out-dir", type=Path, help="Target directory for --from-combined or --compare outputs")
    parser.add_argument("results", type=Path, nargs="*")
    args = parser.parse_args()
    try:
        if args.compare:
            if not args.out_dir:
                parser.error("--compare requires --out-dir")
            named = [_parse_compare_arg(item) for item in args.compare]
            outputs = export_model_comparison(named, args.out_dir)
            for path in outputs.values():
                print(path)
            return
        if args.from_combined:
            outputs = export_readable_views(args.from_combined, args.out_dir)
            for path in outputs.values():
                print(path)
            return
        if not args.manifest or not args.output or not args.results:
            parser.error("Provide --manifest, --output, and results (or use --from-combined / --compare)")
        export(args.manifest, args.results, args.output)
        export_readable_views(args.output, args.output.parent)
    except (KeyError, ValueError, OSError) as exc:
        parser.exit(2, f"Cannot export results: {exc}\n")
    print(args.output)


if __name__ == "__main__":
    main()
