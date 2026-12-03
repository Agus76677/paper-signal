"""One-run institutional browser fallback for a hosted private-library worker.

Credentials are sent only to explicitly allowlisted institutional SSO hosts. The
browser profile is temporary and is discarded after the workflow run. CAPTCHA,
MFA and unrecognized login hosts stop the attempt for a later human review.
"""
from __future__ import annotations

import base64
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


CHALLENGE_RE = re.compile(
    r"captcha|verify you are human|are you a robot|access denied|security check|"
    r"人机验证|安全验证|验证码",
    re.I,
)
MFA_RE = re.compile(r"one.time code|verification code|authenticator|two.factor|动态口令|二次验证", re.I)
INSTITUTION_LINK_RE = re.compile(
    r"institution|organization|access through|sign in through|shibboleth|openathens|"
    r"学校|机构|机构登录|通过机构",
    re.I,
)
LOGIN_BUTTON_RE = re.compile(r"log in|login|sign in|continue|submit|登录|统一认证|确认", re.I)

PDF_FETCH_JS = r"""async () => {
  const findUrl = () => {
    const meta = document.querySelector('meta[name="citation_pdf_url"]');
    if (meta?.content) return meta.content;
    return [...document.querySelectorAll('a[href]')].map(a => a.href)
      .find(h => /pdf|stamp\.jsp/i.test(h) && !/suppl|_si_|supporting|epdf|citation|ris$/i.test(h)) || '';
  };
  let url = findUrl();
  if (!url) return {status: 0, contentType: '', b64: ''};
  let response = await fetch(url, {credentials: 'include'});
  let bytes = new Uint8Array(await response.arrayBuffer());
  if (!(bytes[0] === 0x25 && bytes[1] === 0x50 && bytes[2] === 0x44 && bytes[3] === 0x46)) {
    const html = new DOMParser().parseFromString(new TextDecoder().decode(bytes), 'text/html');
    const embedded = [...html.querySelectorAll('iframe[src],embed[src],object[data]')]
      .map(e => e.getAttribute('src') || e.getAttribute('data'))
      .map(s => new URL(s, url).href).find(s => /pdf/i.test(s));
    if (embedded) {
      response = await fetch(embedded, {credentials: 'include'});
      bytes = new Uint8Array(await response.arrayBuffer());
    }
  }
  let binary = '';
  for (let i = 0; i < bytes.length; i += 32768) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 32768));
  }
  return {status: response.status, contentType: response.headers.get('content-type') || '',
          b64: btoa(binary)};
}"""


@dataclass
class CloudBrowserResult:
    doi: str
    status: str
    saved_path: Path | None = None
    reason: str = ""
    http: int | None = None


def allowed_auth_host(host: str, configured: str) -> bool:
    """Require an exact host or an explicit parent-domain suffix allowlist."""
    host = host.rstrip(".").casefold()
    for entry in configured.split(","):
        domain = entry.strip().lstrip(".").rstrip(".").casefold()
        if domain and (host == domain or host.endswith("." + domain)):
            return True
    return False


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").casefold()


def _visible(locator) -> bool:
    try:
        return locator.count() > 0 and locator.first.is_visible()
    except Exception:
        return False


def _text(page) -> str:
    try:
        return page.locator("body").inner_text(timeout=2000)[:12000]
    except Exception:
        return ""


def _challenge_or_mfa(page) -> str:
    text = _text(page)
    if CHALLENGE_RE.search(text) or _visible(page.locator('iframe[src*="captcha" i], [class*="captcha" i], [id*="captcha" i]')):
        return "publisher_challenge"
    if MFA_RE.search(text) or _visible(page.locator('input[autocomplete="one-time-code"], input[name*="otp" i], input[id*="otp" i]')):
        return "mfa_required"
    return ""


def _first_visible(page, selectors: list[str]):
    for selector in selectors:
        locator = page.locator(selector)
        if _visible(locator):
            return locator.first
    return None


def _login_form(page, username: str, password: str, allowed_hosts: str) -> str:
    host = _host(page.url)
    password_input = _first_visible(page, ['input[type="password"]'])
    if password_input is None:
        return ""
    if not allowed_auth_host(host, allowed_hosts):
        return "institution_host_not_allowed:" + (host or "unknown")
    challenge = _challenge_or_mfa(page)
    if challenge:
        return challenge

    user_input = _first_visible(page, [
        'input[autocomplete="username"]',
        'input[type="email"]',
        'input[name*="user" i]',
        'input[id*="user" i]',
        'input[name*="account" i]',
        'input[id*="account" i]',
        'input[placeholder*="账号"], input[placeholder*="用户名"]',
        'input[type="text"]',
    ])
    if user_input is None:
        return "institution_login_form_unrecognized"
    user_input.fill(username)
    password_input.fill(password)

    submit = _first_visible(page, [
        'button[type="submit"]',
        'input[type="submit"]',
        'button:has-text("登录")',
        'button:has-text("Sign in")',
        'button:has-text("Log in")',
    ])
    if submit is not None:
        submit.click(timeout=5000)
    else:
        password_input.press("Enter")
    try:
        page.wait_for_load_state("domcontentloaded", timeout=15000)
    except Exception:
        pass
    page.wait_for_timeout(3000)
    challenge = _challenge_or_mfa(page)
    if challenge:
        return challenge
    if _visible(page.locator('input[type="password"]')):
        text = _text(page)
        if re.search(r"incorrect|invalid|wrong password|用户名或密码|密码错误", text, re.I):
            return "institution_login_failed"
        return "institution_login_pending"
    return ""


def _begin_institution_login(page, institution_name: str) -> str:
    links = [
        page.get_by_role("link", name=INSTITUTION_LINK_RE),
        page.get_by_role("button", name=INSTITUTION_LINK_RE),
        page.get_by_text(INSTITUTION_LINK_RE),
    ]
    clicked = False
    for locator in links:
        if _visible(locator):
            try:
                locator.first.click(timeout=4000)
                clicked = True
                break
            except Exception:
                continue
    if not clicked:
        return "institution_login_link_missing"
    page.wait_for_timeout(1200)
    search = _first_visible(page, [
        'input[placeholder*="institution" i]',
        'input[placeholder*="organization" i]',
        'input[placeholder*="学校"], input[placeholder*="机构"]',
        'input[aria-label*="institution" i]',
    ])
    if search is not None and institution_name:
        search.fill(institution_name)
        page.wait_for_timeout(1200)
        result = page.get_by_text(re.compile(re.escape(institution_name), re.I))
        if _visible(result):
            try:
                result.last.click(timeout=5000)
                page.wait_for_timeout(1500)
            except Exception:
                return "institution_choice_failed"
    return ""


class CloudLibraryBrowser:
    """Headless Playwright access for a hosted runner, with explicit SSO host checks."""

    def __init__(self, ledger=None):
        self.ledger = ledger

    def download(self, doi: str, output_dir: Path, *, publisher_landing: str = "") -> CloudBrowserResult:
        username = os.getenv("INSTITUTION_USERNAME", "")
        password = os.getenv("INSTITUTION_PASSWORD", "")
        allowed_hosts = os.getenv("INSTITUTION_AUTH_HOSTS", "nudt.edu.cn")
        institution_name = os.getenv("INSTITUTION_NAME", "National University of Defense Technology")
        if not username or not password:
            return CloudBrowserResult(doi, "institution_credentials_missing")
        try:
            from playwright.sync_api import sync_playwright
            from auto_paper_download.ratelimit import COOLDOWN_S, LimitReached, block_signal
        except ImportError:
            return CloudBrowserResult(doi, "cloud_browser_unavailable")

        host_key = "browser:" + doi.split("/", 1)[0]
        reservation = None
        if self.ledger:
            try:
                reservation = self.ledger.acquire("browser", host_key)
            except LimitReached:
                return CloudBrowserResult(doi, "cooldown_or_limit")

        output_dir = Path(output_dir)
        target = output_dir / (re.sub(r"[^A-Za-z0-9._-]+", "_", doi.casefold()) + ".pdf")
        status = "browser_unavailable"
        reason = ""
        http_status = None
        byte_count = 0
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="paper-signal-browser-") as profile:
                with sync_playwright() as playwright:
                    context = playwright.chromium.launch_persistent_context(
                        profile, headless=True, accept_downloads=True
                    )
                    try:
                        page = context.new_page()
                        page.set_default_timeout(10000)
                        page.goto(publisher_landing or "https://doi.org/" + doi,
                                  wait_until="domcontentloaded", timeout=45000)
                        try:
                            page.wait_for_load_state("networkidle", timeout=8000)
                        except Exception:
                            pass
                        challenge = _challenge_or_mfa(page)
                        if challenge:
                            status = challenge
                            reason = "Publisher displayed a human or multi-factor challenge."
                        else:
                            user_input = _first_visible(page, ['input[autocomplete="username"]', 'input[type="email"]', 'input[name*="user" i]'])
                            if user_input is None and not _visible(page.locator('input[type="password"]')):
                                reason = _begin_institution_login(page, institution_name)
                            else:
                                reason = ""

                            if not reason and not status in {"publisher_challenge", "mfa_required"}:
                                login_result = _login_form(page, username, password, allowed_hosts)
                                if login_result:
                                    reason = login_result
                                elif _host(page.url) and allowed_auth_host(_host(page.url), allowed_hosts):
                                    reason = "institution_sso_pending"

                            if not reason and not status in {"publisher_challenge", "mfa_required"}:
                                try:
                                    page.wait_for_load_state("networkidle", timeout=10000)
                                except Exception:
                                    pass
                                challenge = _challenge_or_mfa(page)
                                if challenge:
                                    status = challenge
                                    reason = "Publisher displayed a human or multi-factor challenge."
                                else:
                                    payload = page.evaluate(PDF_FETCH_JS)
                                    http_status = int(payload.get("status") or 0)
                                    raw = base64.b64decode(payload.get("b64") or "")
                                    byte_count = len(raw)
                                    if http_status == 200 and raw.startswith(b"%PDF-"):
                                        target.write_bytes(raw)
                                        status = "ok"
                                    else:
                                        status = "publisher_denied_access" if http_status in {401, 403} else "no_pdf_in_publisher_page"
                                        reason = "Publisher response was not a valid PDF."
                                        if self.ledger and raw and block_signal(http_status, raw):
                                            self.ledger.block(host_key, "publisher challenge", seconds=COOLDOWN_S)
                    finally:
                        context.close()
        except Exception as exc:
            status = "browser_unavailable"
            reason = type(exc).__name__

        if status == "browser_unavailable":
            reason_code = reason.split(":", 1)[0]
            mapped = {
                "mfa_required": "mfa_required",
                "publisher_challenge": "publisher_challenge",
                "institution_host_not_allowed": "institution_auth_host_unapproved",
                "institution_login_failed": "institution_login_failed",
                "institution_login_pending": "institution_login_required",
                "institution_sso_pending": "institution_login_required",
                "institution_login_link_missing": "institution_login_required",
                "institution_login_form_unrecognized": "institution_login_required",
                "institution_choice_failed": "institution_login_required",
            }
            if reason_code in mapped:
                status = mapped[reason_code]
            elif not reason:
                status = "no_pdf_in_publisher_page"

        if self.ledger:
            channel_status = "ok" if status == "ok" else "fail"
            self.ledger.record("browser", host_key, doi, channel_status, http_status, byte_count,
                               status, reservation=reservation)
        return CloudBrowserResult(doi, status, target if status == "ok" else None, reason, http_status)
