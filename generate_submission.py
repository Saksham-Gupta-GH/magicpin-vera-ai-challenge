import json
import sys
from pathlib import Path

# Add current directory to path so we can import bot
sys.path.append(str(Path(__file__).parent))
from bot import compose

def main():
    base_dir = Path("./dataset/expanded")
    with open(base_dir / "test_pairs.json", "r") as f:
        test_pairs = json.load(f)["pairs"]

    # Load all needed data
    categories = {}
    for f in (base_dir / "categories").glob("*.json"):
        with open(f) as fp:
            data = json.load(fp)
            categories[data["slug"]] = data

    merchants = {}
    for f in (base_dir / "merchants").glob("*.json"):
        with open(f) as fp:
            data = json.load(fp)
            merchants[data["merchant_id"]] = data

    customers = {}
    for f in (base_dir / "customers").glob("*.json"):
        with open(f) as fp:
            data = json.load(fp)
            customers[data["customer_id"]] = data

    triggers = {}
    for f in (base_dir / "triggers").glob("*.json"):
        with open(f) as fp:
            data = json.load(fp)
            triggers[data["id"]] = data

    out_lines = []
    for pair in test_pairs:
        test_id = pair["test_id"]
        merchant_id = pair["merchant_id"]
        trigger_id = pair["trigger_id"]
        customer_id = pair["customer_id"]

        merchant = merchants[merchant_id]
        trigger = triggers[trigger_id]
        category = categories[merchant["category_slug"]]
        customer = customers[customer_id] if customer_id else None

        result = compose(category, merchant, trigger, customer)
        
        out_record = {
            "test_id": test_id,
            "body": result["body"],
            "cta": result["cta"],
            "send_as": result["send_as"],
            "suppression_key": result["suppression_key"],
            "rationale": result["rationale"]
        }
        out_lines.append(json.dumps(out_record))

    with open("submission.jsonl", "w") as f:
        f.write("\n".join(out_lines) + "\n")
        
    print("Successfully generated submission.jsonl with 30 lines.")

if __name__ == "__main__":
    main()
