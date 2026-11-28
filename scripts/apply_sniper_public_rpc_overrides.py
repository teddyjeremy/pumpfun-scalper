from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pumpbot.sniper_event_overrides import apply_public_rpc_override


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Apply a verified confirmed-block public-RPC event override to a temporary tape."
    )
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--audit-json", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    result = apply_public_rpc_override(args.data_dir, args.audit_json)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2)


if __name__ == "__main__":
    main()
