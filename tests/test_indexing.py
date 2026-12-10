"""Golden tokenizer + index tests (Somnang).

Locks the tokenizer's observable contract so a later refactor (stemmer tweaks,
stopword list edits, identifier handling) cannot silently change what the
inverted index stores — and therefore what ranking retrieves.
"""

from __future__ import annotations

from rayu_rag.contracts import Chunk, LoadedIndex
from rayu_rag.indexing import (
    boolean_query,
    build_index,
    build_postings,
    complement,
    intersect,
    normalize,
    parse_boolean,
    stem,
    tokenize,
    union,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _chunk(chunk_id: str, text: str) -> Chunk:
    """Minimal Chunk carrier — the indexer only reads ``chunk_id`` + ``text``."""
    return Chunk(
        chunk_id=chunk_id,
        slug=chunk_id.split("#")[0],
        title="T",
        heading="",
        heading_path=(),
        url=f"https://example.test/{chunk_id}",
        text=text,
        char_len=len(text),
        token_count=0,
        part_index=0,
        order=0,
    )


# ---------------------------------------------------------------------------
# Golden cases (the README deliverable)
# ---------------------------------------------------------------------------


def test_identifier_is_indexed_whole_and_split() -> None:
    # API-key style underscore name: keep the whole token AND its parts.
    assert tokenize("rayu_sk_live_xxx") == [
        "rayu_sk_live_xxx",
        "rayu",
        "sk",
        "live",
        "xxx",
    ]


def test_model_id_is_indexed_whole_and_split() -> None:
    # Versioned, hyphen/dot model id: whole + alphanumeric segments.
    assert tokenize("deepseek-v4.1-flash-cloud") == [
        "deepseek-v4.1-flash-cloud",
        "deepseek",
        "v4",
        "1",
        "flash",
        "cloud",
    ]


def test_pure_number_is_kept_intact() -> None:
    # HTTP status codes must survive unstemmed: "404" must not become "40".
    assert tokenize("429") == ["429"]
    assert stem("429") == "429"


# ---------------------------------------------------------------------------
# Normalization + stemming
# ---------------------------------------------------------------------------


def test_normalize_nfkc_lowercase_and_whitespace() -> None:
    assert normalize("  Rayu   CODE\tCloud \n") == "rayu code cloud"
    # NFKC: ligature ﬁ -> fi
    assert normalize("ﬁle") == "file"


def test_light_stemming() -> None:
    assert stem("installing") == "install"
    assert stem("tokens") == "token"
    assert stem("rayu_sk_live_xxx") == "rayu_sk_live_xxx"  # identifier untouched


# ---------------------------------------------------------------------------
# Stopwords — negations must be preserved
# ---------------------------------------------------------------------------


def test_negation_stopwords_are_kept() -> None:
    assert "not" in tokenize("install NOT working")
    assert "no" in tokenize("no api key")
    assert "without" in tokenize("install without sudo")


def test_filler_stopwords_are_dropped() -> None:
    assert tokenize("the cost of the api key") == ["cost", "api", "key"]


# ---------------------------------------------------------------------------
# Postings + Boolean set operations
# ---------------------------------------------------------------------------


def test_build_postings_tf_and_sorted_lists() -> None:
    chunks = (
        _chunk("b#2", "rate limit rate"),
        _chunk("a#1", "rate limit"),
    )
    postings, doc_lengths = build_postings(chunks)

    assert [p.chunk_id for p in postings["rate"]] == ["a#1", "b#2"]  # sorted
    assert postings["rate"][1].tf == 2  # term frequency counted
    assert doc_lengths == {"a#1": 2, "b#2": 3}


def test_set_operations_are_linear_merges() -> None:
    assert intersect(["a", "b", "c"], ["b", "c", "d"]) == ["b", "c"]
    assert union(["a", "b"], ["b", "c"]) == ["a", "b", "c"]
    assert complement(["b"], ["a", "b", "c"]) == ["a", "c"]


def test_boolean_precedence_and_binds_tighter_than_or() -> None:
    assert parse_boolean("429 OR rate AND limit") == (
        "OR",
        "429",
        ("AND", "rate", "limit"),
    )


def test_boolean_query_filters_chunks() -> None:
    chunks = (
        _chunk("a#rates", "rate limit 429"),
        _chunk("b#install", "install without sudo"),
    )
    artifact = build_index(chunks, {})
    loaded = LoadedIndex(
        artifact=artifact,
        chunks=chunks,
        by_id={c.chunk_id: c for c in chunks},
    )

    assert boolean_query("429 AND rate", loaded) == ["a#rates"]
    assert boolean_query("429 AND NOT rate", loaded) == []
    assert boolean_query("install OR 429", loaded) == ["a#rates", "b#install"]


# ---------------------------------------------------------------------------
# Index build determinism
# ---------------------------------------------------------------------------


def test_build_index_is_deterministic_and_bounded() -> None:
    chunks = (_chunk("b", "beta beta"), _chunk("a", "alpha"))
    first = build_index(chunks, {})
    second = build_index(chunks, {})
    assert first == second
    assert first.chunk_ids == ("a", "b")
    assert first.chunk_count == 2
    assert first.avgdl == 1.5  # (2 + 1) / 2


def test_empty_corpus_has_zero_avgdl() -> None:
    artifact = build_index((), {})
    assert artifact.chunk_count == 0
    assert artifact.avgdl == 0.0
