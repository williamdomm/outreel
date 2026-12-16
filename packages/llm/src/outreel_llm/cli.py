"""`outreel-llm check` shows which models can run; `outreel-llm usage` sums the cost ledger."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict

from .router import LLM


def check(llm: LLM) -> None:
    print("Providers:")
    for name, p in llm.providers.items():
        state = "ready" if p.available else f"no key (set {p.cfg.api_key_env})"
        print(f"  {name:12} {p.cfg.kind:9} {state}")
    print("\nRoutes (first model with a key is used, the rest are fallbacks):")
    for task, names in llm.routes.items():
        marks = [f"{n}{'' if llm.providers[llm.models[n].provider].available else ' (no key)'}" for n in names]
        print(f"  {task:18} " + " -> ".join(marks))


def usage(llm: LLM, by: str) -> None:
    if not llm.ledger or not llm.ledger.exists():
        print("No usage recorded yet.")
        return
    totals: dict[str, list[float]] = defaultdict(lambda: [0, 0, 0, 0.0])
    for line in llm.ledger.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        t = totals[row[by]]
        t[0] += 1
        t[1] += row["input_tokens"]
        t[2] += row["output_tokens"]
        t[3] += row["cost_usd"]
    print(f"{by:20} {'calls':>6} {'in tok':>10} {'out tok':>10} {'USD':>10}")
    for key, (n, i, o, c) in sorted(totals.items(), key=lambda kv: -kv[1][3]):
        print(f"{key:20} {n:>6.0f} {i:>10.0f} {o:>10.0f} {c:>10.4f}")
    print(f"{'total':20} {sum(t[0] for t in totals.values()):>6.0f} {'':>10} {'':>10} "
          f"{sum(t[3] for t in totals.values()):>10.4f}")


def main() -> None:
    p = argparse.ArgumentParser(prog="outreel-llm")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="show providers, keys and routes")
    u = sub.add_parser("usage", help="sum token use and cost from the ledger")
    u.add_argument("--by", choices=["task", "model", "provider"], default="task")
    a = p.parse_args()

    llm = LLM.load(verbose=False)
    if a.cmd == "check":
        check(llm)
    else:
        usage(llm, a.by)


if __name__ == "__main__":
    main()
