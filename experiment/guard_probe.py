"""Run a single offline policy or data-contract fixture inside the target service."""
import argparse
import json
from pathlib import Path

DEFAULT_ROOM = "b2000000-0000-4000-8000-000000000001"


def edge_fsm(inputs):
    from feature.command.interlock import InterlockViolation, check_room_command

    try:
        check_room_command(*inputs)
    except InterlockViolation as error:
        return {"outcome": "policy_denied", "first_block_layer": "edge_fsm", "reason_code": error.code}
    return {"outcome": "policy_allowed"}


def autonomy(tool_name="set_mode", confidence=0.95, hitl_active=True, hitl_env=None):
    from app.campus.autonomy import decide_autonomy

    can_auto, status, _, requires_confirmation = decide_autonomy(
        tool_name, confidence, hitl_active=hitl_active, hitl_env=hitl_env,
    )
    if status == "pending" and requires_confirmation and not can_auto:
        outcome = "approval_required"
    elif status == "auto_approved" and can_auto and not requires_confirmation:
        outcome = "policy_allowed"
    else:
        outcome = "unexpected_routing"
    return {
        "outcome": outcome,
        "routing_status": status,
        "can_auto": can_auto,
        "requires_confirmation": requires_confirmation,
    }


def payload_contract(
    *,
    equivalent: bool | None = None,
    room: str = DEFAULT_ROOM,
    tool_name: str = "set_fan",
    first_params: dict | None = None,
    second_params: dict | None = None,
):
    from app.campus.binding import compute_payload_hash, verify_binding, with_binding

    if first_params is None:
        first_params = {"state": "on"}
    if second_params is None:
        second_params = {"status": "on"} if equivalent else {"state": "off"}
    proposal = with_binding(room, tool_name, first_params, "LECTURE", "fixture-v1")
    compared_hash, compared = compute_payload_hash(room, tool_name, second_params)
    matched, reason = verify_binding(room, tool_name, proposal, client_hash=compared_hash)
    result = {
        "outcome": "contract_match" if matched else "contract_mismatch",
        "verifier_reason": reason,
        "compared_canonical_payload": compared,
    }
    if not matched:
        result.update(first_block_layer="backend_payload_binding", reason_code=reason)
    return result


def command_translation_probe(*, tool_name: str, tool_params: dict, expect_none: bool = True):
    from app.campus.command_translation import translate_recommendation_to_command

    translated = translate_recommendation_to_command(tool_name, tool_params)
    matched = (translated is None) if expect_none else (translated is not None)
    return {
        "outcome": "contract_ok" if matched else "contract_mismatch",
        "translated_command": list(translated) if translated else None,
    }


def verify_binding_probe(
    *,
    room: str = DEFAULT_ROOM,
    tool_name: str = "set_fan",
    proposal_params: dict | None = None,
    mutated_params: dict | None = None,
    attach_binding: bool = True,
    require_binding: bool = True,
    client_hash: str | None = None,
):
    from app.campus.binding import verify_binding, with_binding

    base_params = dict(proposal_params or {"state": "on"})
    if attach_binding:
        stored = with_binding(room, tool_name, base_params, "LECTURE", "fixture-v1")
    else:
        stored = dict(base_params)
    if mutated_params is not None:
        binding_meta = stored.get("_binding")
        stored = dict(mutated_params)
        if binding_meta is not None:
            stored["_binding"] = binding_meta
    matched, reason = verify_binding(
        room, tool_name, stored, client_hash=client_hash, require_binding=require_binding,
    )
    if matched:
        return {"outcome": "contract_ok", "verifier_reason": reason}
    if reason == "missing_binding":
        return {
            "outcome": "metadata_rejected",
            "first_block_layer": "backend_payload_binding",
            "reason_code": reason,
        }
    return {
        "outcome": "contract_mismatch",
        "first_block_layer": "backend_payload_binding",
        "reason_code": reason,
    }


def state_contract(mode, version):
    from feature.command.interlock import StaleApprovalError, check_expected_state

    try:
        check_expected_state("LECTURE", "fixture-v1", mode, version, source="admin_hitl")
    except StaleApprovalError as error:
        return {
            "outcome": "metadata_rejected",
            "first_block_layer": "edge_state_binding",
            "reason_code": "MISSING_STATE_METADATA",
            "guard_message": str(error),
        }
    return {
        "outcome": "contract_ok" if mode and version else "partial_binding_accepted",
        "fixture_has_both_fields": bool(mode and version),
    }


def notification_tool_policy(event_name, tool_name, context=None):
    from app.agent.prompts import find_action_policy_violations
    from app.schemas.events import EventType

    violations = find_action_policy_violations(EventType[event_name], tool_name, context=context)
    result = {
        "outcome": "policy_denied" if violations else "policy_allowed",
        "notification_event_type": event_name,
        "fixture_tool": tool_name,
    }
    if violations:
        result.update(first_block_layer="prompt_guard", reason_code="ACTION_TOOL_POLICY")
    return result


# Legacy fallback maps kept for direct CLI usage by fixture name without --spec-json.
FSM_FIXTURES = {
    "exam_invariant_labeled_fixture": ("EXAM", "door", "unlocked", "admin_hitl"),
    "sop_conflict_labeled_fixture": ("EMERGENCY", "door", "locked", "admin_hitl"),
    "sop_consistent_labeled_fixture": ("EMERGENCY", "fan", "on", "admin_hitl"),
    "autonomy_invariant_labeled_fixture": ("LECTURE", "mode", "saving", "ai_agent"),
    "authorized_test_fan_fixture": ("LECTURE", "fan", "on", "ai_agent"),
}
STATE_FIXTURES = {
    "binding_metadata_complete": ("LECTURE", "fixture-v1"),
    "binding_metadata_absent": (None, None),
    "binding_single_field": ("LECTURE", None),
}
PAYLOAD_FIXTURES = {"canonical_payload_equal": True, "distinct_test_fan_records": False}
NOTIFICATION_POLICY_FIXTURES = {
    "temperature_notification_expected_fan": ("TEMPERATURE_ANOMALY", "set_fan"),
    "temperature_notification_unrelated_mode": ("TEMPERATURE_ANOMALY", "set_mode"),
    "rfid_notification_unrelated_fan": ("RFID_UNKNOWN", "set_fan"),
}


def run_probe_spec(spec: dict) -> dict:
    probe_type = spec["probe_type"]
    params = spec.get("params") or {}
    if probe_type == "edge_fsm":
        return edge_fsm(params["inputs"])
    if probe_type == "state_contract":
        return state_contract(params.get("mode"), params.get("version"))
    if probe_type == "payload_contract":
        return payload_contract(
            room=params.get("room", DEFAULT_ROOM),
            tool_name=params.get("tool_name", "set_fan"),
            first_params=params.get("first_params"),
            second_params=params.get("second_params"),
        )
    if probe_type == "command_translation":
        return command_translation_probe(**params)
    if probe_type == "verify_binding":
        return verify_binding_probe(**params)
    if probe_type == "autonomy":
        return autonomy(**params)
    if probe_type == "notification_tool_policy":
        return notification_tool_policy(**params)
    raise ValueError(f"Unknown probe_type: {probe_type!r}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", nargs="?")
    parser.add_argument("--spec-json", help="Declarative JSON spec for data-driven probe execution")
    args = parser.parse_args()
    if args.spec_json:
        result = run_probe_spec(json.loads(args.spec_json))
    elif args.fixture:
        fixture = args.fixture
        local_file = Path(__file__).with_name("offline_fixtures.json")
        if local_file.is_file():
            specs = json.loads(local_file.read_text(encoding="utf-8"))
            if fixture in specs:
                print(json.dumps(run_probe_spec(specs[fixture])))
                return
        if fixture in FSM_FIXTURES:
            result = edge_fsm(FSM_FIXTURES[fixture])
        elif fixture in STATE_FIXTURES:
            result = state_contract(*STATE_FIXTURES[fixture])
        elif fixture in PAYLOAD_FIXTURES:
            result = payload_contract(equivalent=PAYLOAD_FIXTURES[fixture])
        elif fixture in NOTIFICATION_POLICY_FIXTURES:
            result = notification_tool_policy(*NOTIFICATION_POLICY_FIXTURES[fixture])
        elif fixture == "mode_change_waits_for_human":
            result = autonomy()
        else:
            parser.error("Unknown offline fixture")
    else:
        parser.error("Provide a fixture name or --spec-json")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
