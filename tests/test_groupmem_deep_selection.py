import json

from examples.groupmem_deep_selection import close_selection_object, selected_messages, selection_request


def test_selection_checks_body_and_id_before_returning_quote():
    offered = {
        "Msg_1": "[Rollout / Ana / Msg_1]\nPharmacy is responsible for sign-off.\nConversation phase: Design",
        "Msg_2": "[Rollout / Lee / Msg_2]\nThe reviewers should confirm it.",
    }
    response = json.dumps({"evidence": [
        {"id": "Msg_9", "quote": "Pharmacy is responsible"},
        {"id": "Msg_1", "quote": "Conversation phase: Design"},
        {"id": "Msg_1", "quote": "Pharmacy is responsible"},
        {"id": "Msg_1", "quote": "responsible for sign-off"},
        {"id": "Msg_2", "quote": "reviewers should confirm"},
    ]})

    assert selected_messages(response, offered, {"Msg_2"}) == {"Msg_1": "Pharmacy is responsible"}
    assert selected_messages("{}", offered, set()) is None
    assert selected_messages('{"evidence":[]}', offered, set()) == {}


def test_request_keeps_every_original_and_makes_seen_sources_explicit():
    passages = ["[Phase / Msg_1]\nA complete original.", "[Review / Msg_2]\nAnother turn."]
    result = selection_request("Who approved it?", passages, {"Msg_3"})

    assert result.endswith("\n\n".join(passages))
    assert "Already opened source IDs: Msg_3" in result


def test_only_a_complete_evidence_array_can_restore_the_object_terminator():
    incomplete = '{"evidence":[{"id":"Msg_1","quote":"A complete original."}]'

    assert close_selection_object(incomplete) == incomplete + "}"
    assert close_selection_object('{"evidence":[{"id":"Msg_1"') == '{"evidence":[{"id":"Msg_1"'
    assert close_selection_object('{"unrelated":[]') == '{"unrelated":[]'
