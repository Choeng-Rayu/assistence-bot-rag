"""Refusal policy for ungrounded answers.

Owner: Reach.
"""

from __future__ import annotations

from collections.abc import Sequence

from ..contracts import RetrievalResult

__all__ = ["ANSWERABLE_KEY", "calibrate_threshold", "should_refuse"]

#: Key in ``RetrievalResult.diagnostics`` holding the dev-split label: ``True``
#: when the query is answerable from the docs, ``False`` when it is not.
ANSWERABLE_KEY = "answerable"


def should_refuse(result: RetrievalResult, threshold: float | None) -> bool:
    """Return whether the assistant must refuse to answer.

    Refuse when the result has no hits, or when *threshold* is set and the top
    score is below it. ``threshold=None`` disables the score check.
    """

    if not result.hits:
        return True
    if threshold is None:
        return False
    return max(hit.score for hit in result.hits) < threshold


def calibrate_threshold(dev_results: Sequence[RetrievalResult]) -> float:
    """Choose a refusal threshold from dev-split retrieval results.

    Pick the score cut-off that maximises answerable-vs-unanswerable separation
    on the dev split only; the hold-out split is never consulted.

    Each result must carry ``diagnostics["answerable"]`` (bool). A query is
    classified correctly when it is answerable and kept (top score >=
    threshold), or unanswerable and refused (no hits or top score <
    threshold). Candidates are 0.0 and the midpoints between consecutive
    distinct top scores, plus one just above the highest. The candidate with
    the most correct classifications wins; ties go to the lowest threshold, so
    the bot refuses as rarely as the dev data allows.
    """

    labelled: list[tuple[float | None, bool]] = []
    for result in dev_results:
        label = result.diagnostics.get(ANSWERABLE_KEY)
        if not isinstance(label, bool):
            raise ValueError(
                f"dev result for {result.query!r} lacks a bool "
                f"diagnostics[{ANSWERABLE_KEY!r}] label"
            )
        top = max((h.score for h in result.hits), default=None)
        labelled.append((top, label))
    if not labelled:
        raise ValueError("calibrate_threshold needs at least one dev result")

    scores = sorted({top for top, _ in labelled if top is not None})
    candidates = [0.0]
    candidates += [(a + b) / 2 for a, b in zip(scores, scores[1:])]
    if scores:
        candidates.append(scores[-1] + 1.0)

    def correct(threshold: float) -> int:
        total = 0
        for top, answerable in labelled:
            kept = top is not None and top >= threshold
            total += kept == answerable
        return total

    best = candidates[0]
    best_correct = correct(best)
    for threshold in sorted(set(candidates))[1:]:
        count = correct(threshold)
        if count > best_correct:
            best, best_correct = threshold, count
    return best
