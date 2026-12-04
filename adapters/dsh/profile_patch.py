"""Print the local DSH desktop profile overlay for this installed copy."""
import json
from pathlib import Path

if __name__ == "__main__":
    module = Path(__file__).resolve().with_name("index.mjs")
    print("- insert:\n    - id: student-handoff\n      name: " + json.dumps(module.as_uri()))
