from examples.groupmem_contextual_retrieval import ContextualSearch, contexts
from examples.groupmem_updates import TranscriptIndex


def message(node, minute, text, parent=None):
    return {
        "msg_node": node,
        "timestamp": f"2025-01-10T09:{minute:02d}:00",
        "author": "Editor",
        "role": "Coordinator",
        "reply_to": parent,
        "content": text,
    }


def test_reply_context_finds_the_original_through_its_parent():
    index = TranscriptIndex({"Safety": [
        message("parent", 0, "Guidestar training is the current rollout."),
        message("other", 1, "Budget forecast needs review."),
        message("child", 2, "I can finish the orientation tomorrow.", "parent"),
    ]})
    search = ContextualSearch(index)
    results = search.run({"one": ("Guidestar", {"parent"})}, limit=1)

    assert results["one"] == {"original": [], "metadata": [], "previous": [], "reply": ["child"]}
    assert search.replies["child"].node == "parent"
    assert search.previous["child"].node == "other"
    assert index.by_node["child"].text == "I can finish the orientation tomorrow."


def test_context_ignores_later_and_cross_channel_parents():
    index = TranscriptIndex({
        "Safety": [
            message("early", 1, "First post.", "late"),
            message("late", 2, "Second post.", "other-room"),
            message("same-time", 2, "Concurrent post.", "late"),
        ],
        "Other project": [message("other-room", 0, "Unrelated text.")],
    })

    assert contexts(index) == ({}, {})
