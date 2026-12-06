"""Provider-level tests that need no network and no API key."""

from types import SimpleNamespace

from app.llm import GroqAnswerModel, SourceChunk, default_answer_model, parse_marked_answer

SOURCES = [
    SourceChunk(10, 1, "Leave policy", "Members of the Platform team receive 18 days of paid annual leave."),
    SourceChunk(11, 1, "Carry-over", "Up to 5 unused days may be carried over."),
]


def test_valid_markers_become_citations():
    text, cites = parse_marked_answer("Platform gets 18 days [S1]. Five days carry over [S2].", 2)
    assert [c.source_index for c in cites] == [0, 1]
    assert cites[0].cited_text == "Platform gets 18 days."
    assert "[S1]" in text and "[S2]" in text


def test_invented_markers_are_removed_and_never_cited():
    text, cites = parse_marked_answer("Sales gets 30 days [S9]. Platform gets 18 [S1].", 2)
    assert "[S9]" not in text
    assert [c.source_index for c in cites] == [0]


def test_marker_zero_and_garbage_are_ignored():
    text, cites = parse_marked_answer("A [S0]. B [S-1]. C [Sx].", 2)
    assert cites == []
    assert "[S0]" not in text


def test_not_found_answer_has_no_citations():
    text, cites = parse_marked_answer("I couldn't find that in the documents you have access to.", 2)
    assert cites == [] and text.startswith("I couldn't find")


class FakeGroqClient:
    """Mimics groq.Groq().chat.completions.create and records the request."""

    def __init__(self, reply):
        self.reply, self.sent = reply, None
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.sent = kwargs
        msg = SimpleNamespace(content=self.reply)
        return SimpleNamespace(model=kwargs["model"], choices=[SimpleNamespace(message=msg, finish_reason="stop")])


def make_model(reply):
    m = GroqAnswerModel.__new__(GroqAnswerModel)  # skip __init__: no key, no network
    m._client, m.model, m.max_tokens = FakeGroqClient(reply), "llama-3.3-70b-versatile", 600
    return m


def test_groq_model_sends_only_given_sources_and_validates_reply():
    m = make_model("Platform staff get 18 days [S1]. Sales get 40 days [S7].")
    ans = m.answer("How much leave?", SOURCES)
    user_msg = m._client.sent["messages"][1]["content"]
    assert user_msg.count("<source id=") == 2 and "How much leave?" in user_msg
    assert m._client.sent["temperature"] == 0
    assert [c.source_index for c in ans.citations] == [0]
    assert "[S7]" not in ans.text


def test_provider_selection(monkeypatch):
    for var in ("LLM_PROVIDER", "GROQ_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    assert type(default_answer_model()).__name__ == "ExtractiveAnswerModel"
    monkeypatch.setenv("GROQ_API_KEY", "test-key-not-real")
    assert type(default_answer_model()).__name__ == "GroqAnswerModel"
    monkeypatch.setenv("LLM_PROVIDER", "extractive")
    assert type(default_answer_model()).__name__ == "ExtractiveAnswerModel"
