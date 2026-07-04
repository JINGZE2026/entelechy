"""Basic CLI entry point for EvoAgent."""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from evo_agent.config import AgentConfig
from evo_agent.core.agent import ReActAgent


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


async def chat_session(config: AgentConfig) -> None:
    """Interactive read-eval-print loop."""
    agent = ReActAgent(config)
    print("EvoAgent interactive session. Type 'exit' or 'quit' to leave.\n")
    try:
        while True:
            try:
                user_input = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nGoodbye!")
                break
            if user_input.lower() in {"exit", "quit"}:
                print("Goodbye!")
                break
            if not user_input:
                continue
            result = await agent.run(user_input)
            print(f"Agent: {result.answer}")
            print(
                f"(completed in {result.iterations} iterations, "
                f"{len(result.tool_calls)} tool calls)\n"
            )
    finally:
        await agent.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="EvoAgent CLI")
    parser.add_argument("command", choices=["chat"], help="Command to run")
    parser.add_argument("--config", type=str, default=None, help="Path to config file")
    args = parser.parse_args()

    config = AgentConfig.from_file(args.config) if args.config else AgentConfig.from_env()
    setup_logging(config.log_level)

    if args.command == "chat":
        asyncio.run(chat_session(config))
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
