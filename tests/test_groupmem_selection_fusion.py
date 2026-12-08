from examples.groupmem_selection_fusion import diverse_order, fused_context, reciprocal_ranks
from examples.groupmem_source_previews import PreviewIndex


def archive():
    texts = (
        "The registry mapping takes effect on Friday.",
        "The registry mapping takes effect on Friday.",
        "Compliance approves the registry for rollout.",
    )
    return PreviewIndex({"Project": [
        {"msg_node": f"Msg_{number}", "timestamp": f"2026-07-{number:02d}T12:00:00",
         "author": "Ana", "role": "Engineer", "phase_name": "Rollout", "content": text}
        for number, text in enumerate(texts, 1)
    ]})


def test_fusion_counts_an_original_once_per_selection():
    scores = reciprocal_ranks(
        [["Msg_1", "Msg_1", "fabricated"], ["Msg_2", "Msg_1"]],
        {"Msg_1", "Msg_2"},
    )
    assert scores == {"Msg_1": 1/61 + 1/62, "Msg_2": 1/61}


def test_diversity_prefers_novel_support_over_a_near_duplicate():
    index = archive()
    scores = {"Msg_1": 1.0, "Msg_2": 0.95, "Msg_3": 0.8}
    assert diverse_order(index.transcript, scores, "What happened with the registry?") == ["Msg_1", "Msg_3", "Msg_2"]


def test_fused_context_preserves_leading_passages_and_original_token_cap():
    def count(passages):
        return len("\n".join(passages))

    index = archive()
    initial = ["First anchor", "Second anchor", "Third anchor", "Unused starting material"]
    message = index.transcript.by_node["Msg_1"]
    cap = count([*initial[:3], f"{message.render()}\nConversation phase: Rollout"])

    passages, kept = fused_context(
        index, initial, [["Msg_1", "fabricated"], ["Msg_2", "Msg_1"]],
        "When does the registry rollout start?", count, cap,
    )

    assert passages[:3] == initial[:3]
    assert kept == ["Msg_1"]
    assert passages[-1].startswith(message.render())
    assert count(passages) <= cap
