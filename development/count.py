import json
from pathlib import Path

dataset_folder = Path(__file__).parent / "MedVidQA"

expected_counts = {
    "train": 2710,
    "val": 145,
    "test": 155,
}

total = 0

for split, expected in expected_counts.items():
    file_path = dataset_folder / f"{split}.json"

    with file_path.open(encoding="utf-8") as file:
        records = json.load(file)

    count = len(records)
    total += count

    print(f"{split}: {count} questions — expected {expected}")
    print("Record fields:", list(records[0].keys()))
    print()

    if count != expected:
        raise ValueError(f"Unexpected question count in {split}")

print(f"Total: {total} questions")
