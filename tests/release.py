"""A fictional training release with the planned size, made by repeating the dev rows."""
from dataclasses import replace

from examples.reference import load_dev


def full_release():
    """6,000 cases, 1,200 positive, 300 wallets. Plumbing only, never a real dataset."""
    batch, labels = load_dev()
    target = {x.case_id: x for x in labels}
    cases, copies = [], []
    for i in range(6000):
        case = batch.cases[i % 100]
        key = f"t{i:04d}"
        cases.append(replace(case, case_id=key, wallet_group=f"w{i // 20:03d}"))
        copies.append(replace(target[case.case_id], case_id=key))
    return replace(batch, dataset_id="test-only", split="train", cases=tuple(cases)), tuple(copies)
