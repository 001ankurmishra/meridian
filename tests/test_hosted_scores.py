"""Ensure the precommitted comparison cannot pass on latency or coverage ties."""

from scripts.evaluate_hosted import fixtures, summarize


def test_protocol() -> None:
    cases = fixtures()
    assert len(cases) == 10
    for package, required in cases:
        assert len(required) == 2
        assert required <= {p.passage_id for p in package.passages}
    rows = [
        dict(status="DRAFT", facts=2, unsupported=0, seconds=9.99) for _ in cases
    ]
    rows[0].update(status="UNAVAILABLE", facts=0)
    assert summarize(rows, 10)["passed"]
    assert not summarize(rows, 18)["passed"]
    assert not summarize(rows[:-1], 10)["passed"]
    assert not summarize([dict(r, seconds=10) for r in rows], 10)["passed"]
    rows[2]["unsupported"] = 1
    assert not summarize(rows, 10)["passed"]
    rows[2].update(unsupported=0, status="ABSTAIN", facts=0)
    assert not summarize(rows, 10)["passed"]
