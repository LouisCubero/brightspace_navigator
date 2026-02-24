"""
Custom nanobot entry point with Brightspace tools registered.

Usage:
    python run_brightspace_agent.py                          # interactive
    python run_brightspace_agent.py "what are my grades?"   # single message
"""

import asyncio
import sys
from loguru import logger
from nanobot.config.loader import load_config, get_data_dir
from nanobot.bus.queue import MessageBus
from nanobot.agent.loop import AgentLoop
from nanobot.cron.service import CronService
from nanobot.cli.commands import _make_provider
from brightspace_nanobot_tools import register_all

logger.disable("nanobot")


def _make_agent() -> AgentLoop:
    config = load_config()
    bus = MessageBus()
    provider = _make_provider(config)
    cron_store_path = get_data_dir() / "cron" / "jobs.json"
    cron = CronService(cron_store_path)
    agent_loop = AgentLoop(
        bus=bus,
        provider=provider,
        workspace=config.workspace_path,
        model=config.agents.defaults.model,
        temperature=config.agents.defaults.temperature,
        max_tokens=config.agents.defaults.max_tokens,
        max_iterations=config.agents.defaults.max_tool_iterations,
        memory_window=config.agents.defaults.memory_window,
        brave_api_key=config.tools.web.search.api_key or None,
        exec_config=config.tools.exec,
        cron_service=cron,
        restrict_to_workspace=config.tools.restrict_to_workspace,
        mcp_servers=config.tools.mcp_servers,
    )
    register_all(agent_loop)
    return agent_loop


async def run_once(message: str) -> None:
    agent_loop = _make_agent()
    try:
        response = await agent_loop.process_direct(message, session_key="cli:direct")
        print(f"\nnanobot: {response}\n")
    finally:
        await agent_loop.close_mcp()


async def run_interactive() -> None:
    agent_loop = _make_agent()
    print("Brightspace Agent — type 'exit' to quit\n")
    try:
        while True:
            try:
                user_input = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nGoodbye!")
                break
            if not user_input:
                continue
            if user_input.lower() in ("exit", "quit", "/exit", "/quit"):
                print("Goodbye!")
                break
            response = await agent_loop.process_direct(user_input, session_key="cli:direct")
            print(f"\nnanobot: {response}\n")
    finally:
        await agent_loop.close_mcp()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        asyncio.run(run_once(" ".join(sys.argv[1:])))
    else:
        asyncio.run(run_interactive())
