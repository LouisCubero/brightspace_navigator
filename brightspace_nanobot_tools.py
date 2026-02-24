"""
Nanobot tool wrappers for BrightspaceSession.

Each tool opens a fresh BrightspaceSession, runs the scrape in a thread
(so sync Playwright doesn't block the async event loop), then closes.
"""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from nanobot.agent.tools.base import Tool
from brightspace_tools import BrightspaceSession

# Single-worker pool keeps Playwright calls sequential (one browser at a time)
_executor = ThreadPoolExecutor(max_workers=1)


def _to_json(result: dict) -> str:
    return json.dumps(result, ensure_ascii=False)


async def _in_thread(fn):
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(_executor, fn)


class BrightspaceGetCoursesTool(Tool):

    @property
    def name(self) -> str:
        return "brightspace_get_courses"

    @property
    def description(self) -> str:
        return (
            "List all courses the user is currently enrolled in on Brightspace (CUNY). "
            "Returns course IDs and full names for the latest semester. "
            "Call this first if you are unsure what courses the user is taking."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {"type": "object", "properties": {}, "required": []}

    async def execute(self, **kwargs) -> str:
        def _run():
            with BrightspaceSession(headless=True) as s:
                return s.get_courses()
        return _to_json(await _in_thread(_run))


class BrightspaceGetContentTool(Tool):

    @property
    def name(self) -> str:
        return "brightspace_get_content"

    @property
    def description(self) -> str:
        return (
            "Fetch all content items posted for a Brightspace course — PDFs, lecture slides, "
            "external links (e.g. Figma boards), videos, and HTML pages. "
            "Items are grouped by module (e.g. 'Notes', 'PowerPoints', 'Information'). "
            "Use this to find the syllabus, lecture notes, exam info, or any course materials. "
            "Each item has: title, url, type, module, and one of embed_url / final_url / body."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "course_query": {
                    "type": "string",
                    "description": (
                        "Case-insensitive substring matched against enrolled course names. "
                        "Examples: 'math 131', 'dance', 'calculus'."
                    ),
                }
            },
            "required": ["course_query"],
        }

    async def execute(self, course_query: str, **kwargs) -> str:
        def _run():
            with BrightspaceSession(headless=True) as s:
                return s.get_content(course_query)
        return _to_json(await _in_thread(_run))


class BrightspaceGetGradesTool(Tool):

    @property
    def name(self) -> str:
        return "brightspace_get_grades"

    @property
    def description(self) -> str:
        return (
            "Fetch the grade table for a Brightspace course. "
            "Returns each grade item with its name, score, and weight."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "course_query": {
                    "type": "string",
                    "description": "Case-insensitive substring matched against enrolled course names.",
                }
            },
            "required": ["course_query"],
        }

    async def execute(self, course_query: str, **kwargs) -> str:
        def _run():
            with BrightspaceSession(headless=True) as s:
                return s.get_grades(course_query)
        return _to_json(await _in_thread(_run))


class BrightspaceGetAssignmentsTool(Tool):

    @property
    def name(self) -> str:
        return "brightspace_get_assignments"

    @property
    def description(self) -> str:
        return (
            "Fetch assignment rows for a Brightspace course. "
            "Returns assignment names, due dates, and submission status."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "course_query": {
                    "type": "string",
                    "description": "Case-insensitive substring matched against enrolled course names.",
                }
            },
            "required": ["course_query"],
        }

    async def execute(self, course_query: str, **kwargs) -> str:
        def _run():
            with BrightspaceSession(headless=True) as s:
                return s.get_assignments(course_query)
        return _to_json(await _in_thread(_run))


class BrightspaceGetAnnouncementsTool(Tool):

    @property
    def name(self) -> str:
        return "brightspace_get_announcements"

    @property
    def description(self) -> str:
        return (
            "Fetch instructor announcements for a Brightspace course. "
            "Returns title, date posted, and full announcement body text."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "course_query": {
                    "type": "string",
                    "description": "Case-insensitive substring matched against enrolled course names.",
                }
            },
            "required": ["course_query"],
        }

    async def execute(self, course_query: str, **kwargs) -> str:
        def _run():
            with BrightspaceSession(headless=True) as s:
                return s.get_announcements(course_query)
        return _to_json(await _in_thread(_run))


def register_all(agent_loop) -> None:
    """Register every Brightspace tool onto an existing AgentLoop instance."""
    for cls in (
        BrightspaceGetCoursesTool,
        BrightspaceGetContentTool,
        BrightspaceGetGradesTool,
        BrightspaceGetAssignmentsTool,
        BrightspaceGetAnnouncementsTool,
    ):
        agent_loop.tools.register(cls())
