"""Split document text into overlapping chunks.

Why chunk? An embedding is one point summarizing a whole text. For a long
document that point is a blur of every topic in it, so a specific question
matches it poorly. Small chunks each cover one idea, so the right passage can
be found and only that passage is sent to the LLM.

Why overlap? If a key fact sits on a chunk boundary, repeating the last
sentence of one chunk at the start of the next keeps it whole somewhere.

MiniLM reads at most 256 tokens (roughly 180 words) and silently ignores the
rest, so chunks are kept well under that. 80 words is a common starting point;
the retrieval eval later is how we would tune it.
"""

import re

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def split_sentences(text: str) -> list[str]:
    sentences = []
    for paragraph in text.split("\n"):
        paragraph = paragraph.strip()
        if paragraph:
            sentences.extend(s.strip() for s in _SENTENCE_END.split(paragraph) if s.strip())
    return sentences


def chunk_text(text: str, max_words: int = 80, overlap_sentences: int = 1) -> list[str]:
    """Group whole sentences into chunks of at most ~max_words words.

    Sentences are never cut in half. A single sentence longer than max_words
    becomes its own chunk.
    """
    sentences = split_sentences(text)
    chunks: list[str] = []
    current: list[str] = []
    current_words = 0

    for sentence in sentences:
        words = len(sentence.split())
        if current and current_words + words > max_words:
            chunks.append(" ".join(current))
            # Start the next chunk with the last sentence(s) of this one.
            current = current[-overlap_sentences:] if overlap_sentences else []
            current_words = sum(len(s.split()) for s in current)
        current.append(sentence)
        current_words += words

    if current:
        tail = " ".join(current)
        # Don't emit a final chunk that is only the overlap we already stored.
        if not chunks or not chunks[-1].endswith(tail):
            chunks.append(tail)
    return chunks
