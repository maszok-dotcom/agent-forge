"""Wiersz poleceń: forge run | status | log | answer | kill | unkill."""
from __future__ import annotations

import argparse
import sys
from datetime import datetime

from .config import load_config
from .registry import Registry


def _print_event(agent_id: str, text: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {agent_id}: {text}", flush=True)


def _ask_tty(agent_id: str, question: str) -> str:
    print(f"\n>>> {agent_id} pyta: {question}")
    return input(">>> Twoja odpowiedź: ")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="forge")
    p.add_argument("--config", default="config.yaml")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="zleć zadanie agentowi-matce")
    r.add_argument("task")
    r.add_argument("--budget", type=float, default=None, help="budżet zadania w USD")
    sub.add_parser("status", help="drzewo agentów i koszty")
    lg = sub.add_parser("log", help="ostatnie zdarzenia")
    lg.add_argument("agent_id", nargs="?")
    a = sub.add_parser("answer", help="odpowiedz na pytanie agenta")
    a.add_argument("question_id", type=int)
    a.add_argument("text")
    pn = sub.add_parser("panel", help="uruchom panel web")
    pn.add_argument("--host", default="127.0.0.1")
    pn.add_argument("--port", type=int, default=8800)
    sub.add_parser("kill", help="zatrzymaj wszystkie agenty")
    sub.add_parser("unkill", help="wyłącz kill switch")
    args = p.parse_args(argv)

    cfg = load_config(args.config)
    reg = Registry(cfg.db_path)

    if args.cmd == "run":
        from .agent import Forge
        from .llm import AnthropicLLM

        forge = Forge(cfg, AnthropicLLM(), reg,
                      ask_callback=_ask_tty if sys.stdin.isatty() else None,
                      on_event=_print_event)
        report = forge.submit(args.task, args.budget)
        print("\n=== RAPORT ===\n" + report)
        print(f"\nKoszt dziś: {reg.spent_today():.4f} USD")
    elif args.cmd == "panel":
        import uvicorn

        from .agent import Forge
        from .llm import AnthropicLLM
        from .web import create_app

        llm = AnthropicLLM()
        app = create_app(cfg, lambda: Forge(cfg, llm, reg), reg)
        uvicorn.run(app, host=args.host, port=args.port)
    elif args.cmd == "status":
        rows = reg.tree()
        by_parent: dict = {}
        for row in rows:
            by_parent.setdefault(row["parent_id"], []).append(row)

        def show(parent, indent=0):
            for row in by_parent.get(parent, []):
                print(f"{'  ' * indent}- {row['id']} [{row['status']}] "
                      f"{row['spent_usd']:.4f}/{row['budget_usd']:.2f} USD  {row['task'][:60]}")
                show(row["id"], indent + 1)
        show(None)
        print(f"\nWydane dziś: {reg.spent_today():.4f} / {cfg.limits.daily_budget_usd} USD")
        for q in reg.open_questions():
            print(f"Otwarte pytanie #{q['id']} od {q['agent_id']}: {q['question']}")
        if cfg.kill_file.exists():
            print("KILL SWITCH AKTYWNY")
    elif args.cmd == "log":
        for e in reversed(reg.events(args.agent_id, 50)):
            print(f"{datetime.fromtimestamp(e['ts']):%H:%M:%S} {e['agent_id']} {e['kind']}: {e['data'][:200]}")
    elif args.cmd == "answer":
        reg.answer(args.question_id, args.text)
        print("Odpowiedź zapisana.")
    elif args.cmd in ("kill", "unkill"):
        from .guard import Guard
        g = Guard(cfg, reg)
        g.kill("cli") if args.cmd == "kill" else g.unkill()
        print("Kill switch " + ("WŁĄCZONY" if args.cmd == "kill" else "wyłączony"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
