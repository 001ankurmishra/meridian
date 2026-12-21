import json
from copy import deepcopy

from meridian.evaluation.external.check_ext2 import ROOT, check


def test_aggregate_consistency() -> None:
    ibm = json.loads((ROOT / "transaction-signals-ibm-v1.json").read_text())
    synth = json.loads((ROOT / "transaction-signals-v1.json").read_text())
    assert check(ibm, synth)
    altered = deepcopy(ibm)
    altered["worlds"]["HI"]["amount_deviation"]["verdict"] = "no demonstrated value"
    assert not check(altered, synth)
