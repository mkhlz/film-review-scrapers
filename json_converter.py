#!/usr/bin/env python3
import os
import json
import pandas as pd

def convert_csv_to_json(csv_path):
    """Convert a single CSV file to a .json file with a list of objects."""
    json_path = os.path.splitext(csv_path)[0] + ".json"

    try:
        df = pd.read_csv(csv_path, encoding="utf-8-sig").fillna("")
    except Exception as e:
        print(f"[!] Failed to read {csv_path}: {e}")
        return

    # convert dataframe rows → list of dicts
    records = df.to_dict(orient="records")

    try:
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(records, f, ensure_ascii=False, indent=2)
        print(f"[✔] Converted: {csv_path} → {json_path}")
    except Exception as e:
        print(f"[!] Failed to write {json_path}: {e}")


def batch_convert(folder="."):
    """Convert all CSVs in the given folder into JSON."""
    files = os.listdir(folder)

    # filter CSVs only
    csv_files = [f for f in files if f.lower().endswith(".csv")]

    if not csv_files:
        print("No CSV files found in folder.")
        return

    print(f"Found {len(csv_files)} CSV files.\n")

    for csv_file in csv_files:
        convert_csv_to_json(os.path.join(folder, csv_file))

    print("\nAll conversions completed.")


if __name__ == "__main__":
    batch_convert(".")
