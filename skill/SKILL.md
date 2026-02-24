---
name: brightspace
description: >
  Access the user's CUNY Brightspace LMS via headless browser scraping. Use
  this skill whenever the user asks about their courses, grades, assignments,
  due dates, professor announcements, or course materials (PDFs, slides, links).
  Trigger on phrases like "what's due", "check my grades", "any announcements",
  "find the syllabus", "what courses am I taking", or anything involving
  Brightspace, D2L, or CUNY coursework.
---

# Brightspace Skill

Authenticates into CUNY Brightspace (including TOTP 2FA) and exposes five
tools via a headless Playwright session.

## Required Environment Variables

```
BRIGHTSPACE_USERNAME=your_cuny_login
BRIGHTSPACE_PASSWORD=your_password
BRIGHTSPACE_TOTP_SECRET=BASE32_SECRET
```

Set in `~/.nanobot/.env`. The TOTP secret is the `secret=` parameter from the
otpauth URI behind your authenticator app's QR code.

## Tools

| Tool | What it returns |
|------|----------------|
| `brightspace_get_courses` | All enrolled courses for the current semester |
| `brightspace_get_grades` | Grade table (name, score, weight) |
| `brightspace_get_assignments` | Assignments with due dates and submission status |
| `brightspace_get_announcements` | Instructor announcements with full body text |
| `brightspace_get_content` | All course materials grouped by module (PDFs, slides, links, videos) |

All per-course tools take a `course_query` string — a case-insensitive
substring of the course name (e.g. `"math"`, `"dance"`).

## Usage Pattern

Always call `brightspace_get_courses` first if the exact course name is unknown.
Each tool call opens and closes a fresh browser session (10–30s). Let the user
know you're fetching live data.

## Response Shape

```json
{
  "course":     { "id": "1152675", "name": "2026 SP [1] MATH 131 ..." },
  "section":    "grades",
  "data":       [...],
  "scraped_at": "2026-02-23T12:34:56Z"
}
```

On error: `{ "error": "Course not found: 'physics'", "available": [...] }`

Content item types: `pdf` → `embed_url`, `external` → `final_url`,
`video` → `embed_url`, `html` → `body` (capped at 5000 chars). Capped at 50
items per course.

## Scripts

All scripts live in `scripts/`. Copy them to your working directory before use:

- `brightspace_tools.py` — Core Playwright scraper (`BrightspaceSession`)
- `brightspace_nanobot_tools.py` — Nanobot `Tool` wrappers + `register_all()`
- `run_brightspace_agent.py` — Standalone entry point (interactive or single-shot)

### Running standalone

```bash
cd ~/.nanobot/workspace
cp <skill-path>/scripts/*.py .
python run_brightspace_agent.py "what are my assignments this week?"
python run_brightspace_agent.py   # interactive mode
```

### Registering with nanobot gateway

In any custom entry point, call `register_all(agent_loop)` after constructing
the `AgentLoop` to make all five tools available to the agent.

### Dependencies

```bash
pip install playwright beautifulsoup4 python-dotenv pyotp
playwright install chromium
```
