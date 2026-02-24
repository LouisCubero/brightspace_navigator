"""
brightspace_tools — SLM Tool Interface for Brightspace (CUNY)
=============================================================

This module owns a persistent browser session (via Playwright) and exposes
clean, typed tool functions an SLM can call without re-authenticating on every
request.

Usage
-----
    from brightspace_tools import BrightspaceSession

    with BrightspaceSession(headless=False) as s:
        print(s.get_courses())
        print(s.get_grades("math"))
        print(s.get_assignments("math"))
        print(s.get_announcements("dance"))
        print(s.get_content("math"))
        print(s.get_grades("physics"))   # returns error dict if not found

Available Tools (public methods on BrightspaceSession)
------------------------------------------------------
    get_courses()                → list all enrolled courses for latest semester
    get_grades(course_query)     → grade rows for a matched course
    get_assignments(course_query)→ assignment rows for a matched course
    get_announcements(course_query) → announcements for a matched course
    get_content(course_query)    → content items for a matched course

All tools return dicts — they never raise to the caller.

Error shape
-----------
    {"error": "Course not found: 'physics'", "available": ["math 131", ...]}

Success shape (per-course tools)
---------------------------------
    {
        "course":     {"id": "1152675", "name": "2026 SP [1] MATH 131 ..."},
        "section":    "grades",
        "data":       [...],
        "scraped_at": "2026-02-23T12:34:56.789012"
    }

get_courses shape
-----------------
    {"section": "courses", "data": [{"id": ..., "name": ...}, ...], "scraped_at": ...}
"""

import os
import re
import time
from datetime import datetime, timezone

from bs4 import BeautifulSoup
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout
import pyotp

load_dotenv()

# ─────────────────────────────────────────────────────────────────────────────
# Constants
# ─────────────────────────────────────────────────────────────────────────────

BASE_URL    = "https://brightspace.cuny.edu"
ROOT_ORG_ID = "6606"
USER_ID     = "131271"

PROGRESS_SECTIONS = ["Grades", "Discussions", "Assignments", "Quizzes"]

# ─────────────────────────────────────────────────────────────────────────────
# Envelope helper
# ─────────────────────────────────────────────────────────────────────────────

def _wrap(section: str, data, course: dict | None = None) -> dict:
    """Return a consistent envelope dict for all tool responses."""
    result = {
        "section":    section,
        "data":       data,
        "scraped_at": datetime.now(timezone.utc).isoformat(),
    }
    if course is not None:
        result["course"] = course
    return result


# ─────────────────────────────────────────────────────────────────────────────
# Exceptions
# ─────────────────────────────────────────────────────────────────────────────

class BrightspaceError(Exception):
    """Base error for all Brightspace tool failures."""

class CourseNotFoundError(BrightspaceError):
    """Raised when a course query matches no enrolled courses."""

class NotLoggedInError(BrightspaceError):
    """Raised when a tool is called before start() completes successfully."""


# ─────────────────────────────────────────────────────────────────────────────
# BrightspaceSession
# ─────────────────────────────────────────────────────────────────────────────

class BrightspaceSession:
    """
    Owns a single Playwright browser session for the lifetime of the object.

    Lifecycle
    ---------
        s = BrightspaceSession(headless=True)
        s.start()        # launches browser, logs in, pre-warms course list
        ...
        s.close()        # tears down browser

    Or use as a context manager (preferred):
        with BrightspaceSession() as s:
            s.get_grades("math")
    """

    def __init__(self, headless: bool = True, debug: bool = False):
        self._headless = headless
        self._debug    = debug
        self._pw       = None   # sync_playwright instance
        self._browser  = None
        self._page     = None
        self._courses: list[dict] = []   # [{id, name}, ...]
        self._ready    = False

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def start(self) -> None:
        """Launch Playwright, open browser, log in, pre-warm course list."""
        self._pw      = sync_playwright().start()
        self._browser = self._pw.chromium.launch(
            headless=self._headless, slow_mo=20
        )
        ctx = self._browser.new_context(
            locale="en-US",
            viewport={"width": 1440, "height": 900},
            permissions=[],
        )
        self._page = ctx.new_page()
        self._page.on("dialog", lambda d: d.dismiss())

        if not self._login():
            self.close()
            raise NotLoggedInError("Login failed — check credentials and TOTP secret.")

        self._courses = self._discover_courses()
        self._ready   = True

    def close(self) -> None:
        """Tear down the browser and Playwright runtime."""
        try:
            if self._browser:
                self._browser.close()
        finally:
            if self._pw:
                self._pw.stop()
        self._ready = False

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *_):
        self.close()

    def _assert_ready(self) -> None:
        if not self._ready:
            raise NotLoggedInError("Session not started — call start() first.")

    # ── Private helpers ───────────────────────────────────────────────────────

    def _wait_idle(self, t: int = 5_000) -> None:
        """Wait for networkidle, falling through gracefully on timeout."""
        try:
            self._page.wait_for_load_state("networkidle", timeout=t)
        except PlaywrightTimeout:
            pass

    def _safe_goto(self, url: str) -> None:
        self._page.goto(url, wait_until="domcontentloaded", timeout=40_000)
        self._wait_idle()

    def _fetch_html(self, path: str) -> str:
        return self._page.evaluate(
            """(url) =>
                fetch(url, { credentials: 'include' })
                .then(r => r.text())
                .catch(e => '')
            """,
            f"{BASE_URL}{path}",
        )

    def _fetch_json(self, path: str) -> dict | list | None:
        return self._page.evaluate(
            """(url) =>
                fetch(url, { credentials: 'include' })
                .then(r => r.json())
                .catch(e => null)
            """,
            f"{BASE_URL}{path}",
        )

    # ── Login ─────────────────────────────────────────────────────────────────

    def _login(self) -> bool:
        username    = os.getenv("BRIGHTSPACE_USERNAME")
        password    = os.getenv("BRIGHTSPACE_PASSWORD")
        totp_secret = os.getenv("BRIGHTSPACE_TOTP_SECRET")

        self._page.goto(BASE_URL, wait_until="domcontentloaded", timeout=30_000)

        if "brightspace.cuny.edu" in self._page.url and "home" in self._page.url:
            print("  Already authenticated.")
            return True

        try:
            self._page.wait_for_url("**ssologin.cuny.edu**", timeout=12_000)
        except PlaywrightTimeout:
            pass

        for sel in ['input#CUNYLoginUsernameDisplay', 'input[name="usernameDisplay"]']:
            try:
                self._page.wait_for_selector(sel, timeout=4_000)
                self._page.fill(sel, username)
                break
            except PlaywrightTimeout:
                pass

        for sel in ['input#CUNYLoginPassword', 'input[type="password"]']:
            el = self._page.query_selector(sel)
            if el:
                self._page.fill(sel, password)
                break

        for sel in ['button#submit', 'button[type="submit"]']:
            el = self._page.query_selector(sel)
            if el:
                el.click()
                break

        for sel in [
            'input[placeholder*="OTP"]',
            'input[placeholder*="code"]',
            'input[autocomplete="one-time-code"]',
        ]:
            try:
                self._page.wait_for_selector(sel, timeout=6_000)
                code = pyotp.TOTP(totp_secret).now()
                time.sleep(1.2)
                self._page.click(sel)
                self._page.type(sel, code, delay=80)
                time.sleep(0.5)
                for bsel in ['button.oj-button-button', 'button[type="submit"]']:
                    el = self._page.query_selector(bsel)
                    if el:
                        el.click()
                        break
                break
            except PlaywrightTimeout:
                pass

        try:
            self._page.wait_for_url("**brightspace.cuny.edu**", timeout=20_000)
            print(f"  Authenticated  {self._page.url}")
            return True
        except PlaywrightTimeout:
            if self._debug:
                self._page.screenshot(path="debug_login_fail.png")
            print(f"  Login failed - {self._page.url}")
            return False

    # ── Course discovery ──────────────────────────────────────────────────────

    def _discover_courses(self) -> list[dict]:
        url = (
            f"{BASE_URL}/d2l/le/userprogress/{USER_ID}/{ROOT_ORG_ID}/Summary"
            f"?searchString=&sortField=SortLastName&sortDirection=0"
        )
        print(f"  Navigating to: {url}")
        self._safe_goto(url)

        try:
            self._page.wait_for_selector("a[href*='courseId=']", timeout=8_000)
        except PlaywrightTimeout:
            pass

        for _ in range(30):
            btn = self._page.query_selector(
                "a.d2l-datalist-pager-load-more-link, "
                "a:text('Load More Courses'), "
                "button:text('Load More Courses')"
            )
            if not btn or not btn.is_visible():
                break
            btn.click()
            time.sleep(1.5)
            self._wait_idle()

        html = self._page.content()
        soup = BeautifulSoup(html, "html.parser")
        seen: set[str] = set()
        all_courses: list[dict] = []
        for a in soup.find_all("a", href=True, title=True):
            href  = a["href"]
            title = a.get("title", "")
            m = re.search(r"[?&]courseId=(\d+)", href)
            if not m:
                continue
            course_id = m.group(1)
            if course_id in seen:
                continue
            seen.add(course_id)
            name = re.sub(
                r"^(Currently Selected\s*-\s*)?(View \w+ report for\s*)",
                "", title, flags=re.IGNORECASE,
            ).strip()
            if not name:
                name = title or href
            all_courses.append({"id": course_id, "name": name})

        if not all_courses:
            return []

        semester_pattern = re.compile(r"(20\d\d)\s*(SP|FA|SU|WI)", re.IGNORECASE)

        def semester_sort_key(sem: str) -> tuple:
            m = semester_pattern.search(sem)
            if not m:
                return (0, 0)
            year = int(m.group(1))
            term_order = {"SP": 1, "SU": 2, "FA": 3, "WI": 4}
            return (year, term_order.get(m.group(2).upper(), 0))

        all_semesters: set[str] = set()
        for c in all_courses:
            for match in semester_pattern.finditer(c["name"]):
                all_semesters.add(f"{match.group(1)} {match.group(2).upper()}")

        if not all_semesters:
            return all_courses

        latest_semester = max(all_semesters, key=semester_sort_key)
        filtered = [
            c for c in all_courses
            if latest_semester in c["name"].upper()
            or latest_semester.replace(" ", "") in c["name"].replace(" ", "").upper()
        ]
        return filtered

    def _scrape_table(self) -> list[list[str]]:
        rows = []
        for row in self._page.query_selector_all("table tbody tr"):
            cells = [
                c.inner_text().strip()
                for c in row.query_selector_all("td, th")
            ]
            if any(cells):
                rows.append(cells)

        if rows:
            return rows

        rows = self._page.evaluate("""() => {
            const out = [];
            function walk(root) {
                for (const tr of root.querySelectorAll('tr')) {
                    const cells = [...tr.querySelectorAll('td, th')]
                        .map(c => (c.innerText || c.textContent || '').trim());
                    if (cells.some(c => c)) out.push(cells);
                }
                for (const el of root.querySelectorAll('*'))
                    if (el.shadowRoot) walk(el.shadowRoot);
            }
            walk(document);
            return out;
        }""")
        return rows

    def _detect_content_type(self) -> tuple[str, str]:
        result = self._page.evaluate("""() => {
            const pdfEl = document.querySelector(
                'embed[src*=".pdf"], iframe[src*=".pdf"], object[data*=".pdf"]'
            );
            if (pdfEl) return { type: 'pdf', url: pdfEl.src || pdfEl.data || '' };

            const vid = document.querySelector(
                'iframe[src*="youtube"], iframe[src*="kaltura"], iframe[src*="vimeo"], video'
            );
            if (vid) return { type: 'video', url: vid.src || '' };

            if (!window.location.hostname.includes('brightspace.cuny.edu'))
                return { type: 'external', url: window.location.href };

            return { type: 'html', url: '' };
        }""")
        return result["type"], result.get("url", "")

    def _scrape_progress_section(self, course_id: str, section: str) -> list[list[str]]:
        url = (
            f"{BASE_URL}/d2l/le/userprogress/{USER_ID}/{ROOT_ORG_ID}"
            f"/{section}/Details"
            f"?searchString=&sortField=SortLastName&sortDirection=0"
            f"&courseId={course_id}"
        )
        self._safe_goto(url)
        return self._scrape_table()

    def _scrape_announcements(self, course_id: str) -> list[dict]:
        path = f"/d2l/lms/news/main.d2l?ou={course_id}"
        raw_html = self._fetch_html(path)
        soup = BeautifulSoup(raw_html, "html.parser")

        titles_in_order: list[str] = []
        dates_in_order:  list[str] = []
        seen_ids: set[str] = set()
        for a in soup.find_all("a", href=True):
            href = a["href"]
            m = re.search(r"[?&]newsId=(\d+)", href, re.IGNORECASE)
            if not m:
                continue
            nid = m.group(1)
            if nid in seen_ids:
                continue
            seen_ids.add(nid)
            title = a.get_text(strip=True)
            date  = ""
            container = a.find_parent(["td", "tr", "div", "li"])
            if container:
                date_el = container.find(class_=re.compile(r"date", re.IGNORECASE))
                if not date_el and container.parent:
                    date_el = container.parent.find(
                        class_=re.compile(r"date", re.IGNORECASE)
                    )
                if date_el:
                    date = date_el.get_text(strip=True)
            titles_in_order.append(title)
            dates_in_order.append(date)

        self._safe_goto(f"{BASE_URL}{path}")

        try:
            self._page.wait_for_function(
                "() => { const b=document.querySelector('d2l-html-block'); "
                "return !b || b.html!=null; }",
                timeout=6_000,
            )
        except PlaywrightTimeout:
            pass

        bodies: list[str] = self._page.evaluate("""() => {
            const out = [];
            for (const block of document.querySelectorAll('d2l-html-block')) {
                if (typeof block.html !== 'string' || !block.html.trim()) continue;
                const tmp = document.createElement('div');
                tmp.innerHTML = block.html;
                out.push((tmp.innerText || tmp.textContent || '').trim());
            }
            return out;
        }""")

        items = []
        for i, body in enumerate(bodies):
            items.append({
                "title": titles_in_order[i] if i < len(titles_in_order) else "",
                "date":  dates_in_order[i]  if i < len(dates_in_order)  else "",
                "body":  body,
            })
        return items

    def _discover_content_modules(self, course_id: str) -> list[dict]:
        home_url = f"{BASE_URL}/d2l/le/content/{course_id}/Home"
        self._safe_goto(home_url)
        try:
            self._page.wait_for_selector("li[data-key*='ModuleCO-']", timeout=8_000)
        except PlaywrightTimeout:
            pass

        mods = self._page.evaluate(r"""() => {
            const seen = new Set(), mods = [];
            for (const li of document.querySelectorAll('li[data-key*="ModuleCO-"]')) {
                const key = li.getAttribute('data-key') || '';
                const m = key.match(/ModuleCO-(\d+)/);
                if (m && !seen.has(m[1])) {
                    seen.add(m[1]);
                    mods.push({ id: m[1], name: (li.innerText||li.textContent||'').trim().split('\n')[0].trim() });
                }
            }
            return mods;
        }""")
        return mods or []

    def _scrape_content(self, course_id: str) -> list[dict]:
        home_url = f"{BASE_URL}/d2l/le/content/{course_id}/Home"
        modules = self._discover_content_modules(course_id)

        seen_hrefs: set[str] = set()
        links: list[dict] = []

        def collect(frame, module_name: str) -> None:
            try:
                found = frame.evaluate("""() =>
                    [...document.querySelectorAll('a[href*="viewContent"]')]
                    .map(a => ({ href: a.href, text: (a.innerText||a.textContent||'').trim() }))
                    .filter(x => x.href.includes('/View'))
                """)
                for lk in found:
                    if lk["href"] not in seen_hrefs:
                        seen_hrefs.add(lk["href"])
                        links.append({**lk, "module": module_name})
            except Exception:
                pass
            for child in frame.child_frames:
                collect(child, module_name)

        if modules:
            for mod in modules:
                mod_url = (
                    f"{BASE_URL}/d2l/le/content/{course_id}/Home"
                    f"?itemIdentifier=D2L.LE.Content.ContentObject.ModuleCO-{mod['id']}"
                )
                self._safe_goto(mod_url)
                try:
                    self._page.wait_for_selector("a[href*='viewContent']", timeout=8_000)
                except PlaywrightTimeout:
                    pass
                collect(self._page.main_frame, mod["name"])
        else:
            self._safe_goto(home_url)
            collect(self._page.main_frame, "")

        items = []
        for lk in links[:50]:
            self._safe_goto(lk["href"])

            popup_url = None
            try:
                for frame in self._page.frames:
                    try:
                        result = frame.evaluate("""() => {
                            const isExt = u =>
                                u && typeof u === 'string' &&
                                u.startsWith('http') &&
                                !u.includes('brightspace.cuny.edu') &&
                                !u.includes('javascript:');
                            function scan(el) {
                                if (el.getAttribute) {
                                    const txt = (el.textContent || el.innerText || '');
                                    if (txt.includes('Open in New Window')) {
                                        let p = el;
                                        while (p) {
                                            if (isExt(p.href)) return p.href;
                                            if (p.getAttribute && isExt(p.getAttribute('href')))
                                                return p.getAttribute('href');
                                            p = p.parentElement;
                                        }
                                    }
                                    if (el.tagName === 'A' && el.target === '_blank' && isExt(el.href))
                                        return el.href;
                                    for (const attr of ['data-url','data-href','data-location','data-src']) {
                                        const v = el.getAttribute(attr);
                                        if (isExt(v)) return v;
                                    }
                                }
                                if (el.shadowRoot) {
                                    for (const child of el.shadowRoot.querySelectorAll('*')) {
                                        const r = scan(child);
                                        if (r) return r;
                                    }
                                }
                                return null;
                            }
                            for (const el of document.querySelectorAll('*')) {
                                const r = scan(el);
                                if (r) return r;
                            }
                            return null;
                        }""")
                        if result:
                            popup_url = result
                            break
                    except Exception:
                        pass
            except Exception:
                pass

            if not popup_url:
                try:
                    for frame in self._page.frames:
                        for sel in [
                            'a:has-text("Open in New Window")',
                            'button:has-text("Open in New Window")',
                            'a[target="_blank"]',
                        ]:
                            try:
                                el = frame.query_selector(sel)
                                if el and el.is_visible():
                                    with self._page.expect_popup(timeout=8_000) as popup_info:
                                        el.click()
                                    popup = popup_info.value
                                    try:
                                        popup.wait_for_load_state("domcontentloaded", timeout=15_000)
                                    except PlaywrightTimeout:
                                        pass
                                    popup_url = popup.url
                                    popup.close()
                                    break
                            except Exception:
                                pass
                        if popup_url:
                            break
                except Exception:
                    pass

            if popup_url:
                url_lower = popup_url.lower()
                if ".pdf" in url_lower:
                    content_type, extra_url = "pdf", popup_url
                elif any(x in url_lower for x in ["youtube", "kaltura", "vimeo"]):
                    content_type, extra_url = "video", popup_url
                else:
                    content_type, extra_url = "external", popup_url
            else:
                try:
                    content_type, extra_url = self._detect_content_type()
                except Exception:
                    content_type, extra_url = "html", ""

            item: dict = {
                "title":  lk["text"],
                "url":    lk["href"],
                "type":   content_type,
                "module": lk["module"],
            }

            if content_type == "html":
                best_text = ""
                for frame in self._page.frames:
                    try:
                        t = frame.evaluate(
                            "() => document.body ? document.body.innerText.trim() : ''"
                        )
                        if len(t) > len(best_text):
                            best_text = t
                    except Exception:
                        pass
                item["body"] = best_text[:5000]
            elif content_type in ("pdf", "video"):
                item["embed_url"] = extra_url
            elif content_type == "external":
                item["final_url"] = extra_url

            items.append(item)

        return items

    def _resolve_course(self, query: str) -> dict:
        q = query.lower().strip()
        matches = [c for c in self._courses if q in c["name"].lower()]
        if not matches:
            raise CourseNotFoundError(query)
        return min(matches, key=lambda c: len(c["name"]))

    # ─────────────────────────────────────────────────────────────────────────
    # Public Tool API
    # ─────────────────────────────────────────────────────────────────────────

    def get_courses(self) -> dict:
        try:
            self._assert_ready()
            return _wrap("courses", self._courses)
        except Exception as exc:
            return {"error": str(exc), "available": []}

    def get_grades(self, course_query: str) -> dict:
        try:
            self._assert_ready()
            course = self._resolve_course(course_query)
            data   = self._scrape_progress_section(course["id"], "Grades")
            return _wrap("grades", data, course)
        except CourseNotFoundError as exc:
            return {"error": f"Course not found: {str(exc)!r}", "available": [c["name"] for c in self._courses]}
        except Exception as exc:
            return {"error": str(exc)}

    def get_assignments(self, course_query: str) -> dict:
        try:
            self._assert_ready()
            course = self._resolve_course(course_query)
            data   = self._scrape_progress_section(course["id"], "Assignments")
            return _wrap("assignments", data, course)
        except CourseNotFoundError as exc:
            return {"error": f"Course not found: {str(exc)!r}", "available": [c["name"] for c in self._courses]}
        except Exception as exc:
            return {"error": str(exc)}

    def get_announcements(self, course_query: str) -> dict:
        try:
            self._assert_ready()
            course = self._resolve_course(course_query)
            data   = self._scrape_announcements(course["id"])
            return _wrap("announcements", data, course)
        except CourseNotFoundError as exc:
            return {"error": f"Course not found: {str(exc)!r}", "available": [c["name"] for c in self._courses]}
        except Exception as exc:
            return {"error": str(exc)}

    def get_content(self, course_query: str) -> dict:
        try:
            self._assert_ready()
            course = self._resolve_course(course_query)
            data   = self._scrape_content(course["id"])
            return _wrap("content", data, course)
        except CourseNotFoundError as exc:
            return {"error": f"Course not found: {str(exc)!r}", "available": [c["name"] for c in self._courses]}
        except Exception as exc:
            return {"error": str(exc)}
