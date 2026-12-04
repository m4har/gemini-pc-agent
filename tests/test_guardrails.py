"""End-to-end verification suite for Fase 2 Security & Control guardrails (F-201 .. F-209)."""

from __future__ import annotations

import asyncio
import copy
import http.cookiejar
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import config as cfg
import security

ADMIN_BASE = "http://127.0.0.1:8768"
MCP_BASE = "http://127.0.0.1:8767"


class AdminClient:
    def __init__(self, token: str):
        self.token = token
        self.cj = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
        self.csrf = ""

    def req(self, method: str, path: str, body=None, *, use_csrf: bool = True):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if use_csrf and method != "GET" and self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        r = urllib.request.Request(ADMIN_BASE + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(r, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, {"raw": raw}

    def login(self, totp_code: str = ""):
        code, data = self.req("POST", "/api/login", {"token": self.token, "totp_code": totp_code}, use_csrf=False)
        if code == 200:
            self.csrf = data.get("csrf_token", "")
        return code, data


async def main() -> int:
    mcp_token = (BASE_DIR / "secret-token.txt").read_text(encoding="utf-8-sig").strip()
    admin_token = (BASE_DIR / "admin-token.txt").read_text(encoding="utf-8-sig").strip()
    orig_cfg = copy.deepcopy(cfg.load(force=True))
    test_file = BASE_DIR / "logs" / "_guardrail_test.txt"

    admin = AdminClient(admin_token)
    code, _ = admin.login()
    assert code == 200, f"Admin login failed: {code}"

    mcp_url = f"{MCP_BASE}/{mcp_token}/mcp"
    failures: list[str] = []

    def check(label: str, cond: bool, detail: str = ""):
        status = "PASS" if cond else "FAIL"
        print(f"  {status}  {label:38s} {detail}")
        if not cond:
            failures.append(f"{label}: {detail}")

    try:
        async with streamablehttp_client(mcp_url) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()

                async def call(name: str, args: dict):
                    res = await session.call_tool(name, args)
                    txt = " | ".join(c.text for c in res.content if getattr(c, "type", "") == "text")
                    return res.isError, txt

                # 1. F-209 Hard-protected secret files
                err1, txt1 = await call("read_file", {"path": str(BASE_DIR / "secret-token.txt")})
                err2, txt2 = await call("read_file", {"path": str(BASE_DIR / "admin-token.txt")})
                check("F-209 block secret-token.txt", err1 and "protected" in txt1.lower(), txt1[:80])
                check("F-209 block admin-token.txt", err2 and "protected" in txt2.lower(), txt2[:80])

                # 2. F-202 Path denylist (.git, plus a per-OS system path) & allowlist
                err_git, txt_git = await call("read_file", {"path": str(BASE_DIR / ".git" / "HEAD")})
                system_path = (
                    r"C:\Windows\System32\drivers\etc\hosts"
                    if sys.platform == "win32"
                    else "/etc/hosts"
                )
                err_sys, txt_sys = await call("delete_path", {"path": system_path})
                check("F-202 block .git path", err_git, txt_git[:80])
                check("F-202 block system path", err_sys, txt_sys[:80])

                c_allow = copy.deepcopy(orig_cfg)
                c_allow["security"]["path_allowlist"] = [str(BASE_DIR / "logs")]
                admin.req("PUT", "/api/config", c_allow)
                err_out, txt_out = await call("read_file", {"path": str(BASE_DIR / "server.py")})
                check("F-202 block outside path_allowlist", err_out and "allowlist" in txt_out.lower(), txt_out[:80])
                admin.req("PUT", "/api/config", orig_cfg)

                # 3. F-203 Command regex denylist & secret redaction
                err_cmd, txt_cmd = await call("run_command", {"command": "diskpart /?"})
                check("F-203 block denylisted command", err_cmd and "denylist" in txt_cmd.lower(), txt_cmd[:80])
                err_red, txt_red = await call("run_command", {"command": "Write-Output $env:GEMINI_AGENT_TOKEN"})
                check(
                    "F-203 redact token in command stdout",
                    (not err_red) and (mcp_token not in txt_red) and ("[REDACTED]" in txt_red),
                    "token redacted cleanly" if mcp_token not in txt_red else "LEAKED!",
                )

                # 4. F-201 Dynamic deny hides tool from list_tools & blocks execution
                admin.req("PUT", "/api/tools/policy", {"tool": "kill_process", "policy": "deny"})
                listed = [t.name for t in (await session.list_tools()).tools]
                err_deny, txt_deny = await call("kill_process", {"pid": 999999})
                check(
                    "F-201 deny hides tool from list_tools",
                    ("kill_process" not in listed) and err_deny,
                    f"visible={len(listed)} blocked={err_deny}",
                )
                admin.req("PUT", "/api/tools/policy", {"tool": "kill_process", "policy": ""})

                # 5. F-204 Approval workflow (approve + deny end-to-end)
                test_file.write_text("original-before-undo", encoding="utf-8")
                admin.req("PUT", "/api/tools/policy", {"tool": "write_file", "policy": "ask"})

                async def approve_next(decision: str):
                    for _ in range(30):
                        await asyncio.sleep(0.25)
                        _, d = admin.req("GET", "/api/approvals")
                        pend = [i for i in d.get("items", []) if i.get("status") == "pending" and i.get("tool") == "write_file"]
                        if pend:
                            admin.req("POST", f"/api/approvals/{pend[0]['id']}", {"decision": decision})
                            return pend[0]["id"]
                    return None

                t_call = asyncio.create_task(
                    call("write_file", {"path": str(test_file), "content": "approved-new-content"})
                )
                apr_id = await approve_next("approve")
                err_apr, txt_apr = await t_call
                check(
                    "F-204 approval workflow (APPROVE)",
                    bool(apr_id) and (not err_apr) and test_file.read_text(encoding="utf-8") == "approved-new-content",
                    f"id={apr_id} res={txt_apr[:60]}",
                )

                t_call2 = asyncio.create_task(
                    call("write_file", {"path": str(test_file), "content": "should-not-write"})
                )
                apr_id2 = await approve_next("deny")
                err_den, txt_den = await t_call2
                check(
                    "F-204 approval workflow (DENY)",
                    bool(apr_id2) and err_den and test_file.read_text(encoding="utf-8") == "approved-new-content",
                    f"id={apr_id2} res={txt_den[:60]}",
                )
                admin.req("PUT", "/api/tools/policy", {"tool": "write_file", "policy": ""})

                # 6. F-206 Undo stack restore
                _, undo_data = admin.req("GET", "/api/undo")
                snaps = [s for s in undo_data.get("items", []) if s.get("original_path") == str(test_file)]
                check("F-206 undo snapshot created", len(snaps) >= 1, f"count={len(snaps)}")
                if snaps:
                    rc, rdata = admin.req("POST", f"/api/undo/{snaps[0]['id']}", {})
                    restored_text = test_file.read_text(encoding="utf-8")
                    check(
                        "F-206 undo 1-click restore",
                        rc == 200 and restored_text == "original-before-undo",
                        f"restored={restored_text!r}",
                    )

                # 7. F-205 Sliding-window rate limiter (direct module check)
                security.reset_rate_limiter()
                c_rl = copy.deepcopy(orig_cfg)
                c_rl["security"]["rate_limit"] = {"per_minute": 2, "per_hour": 100, "per_day": 1000}
                cfg.save(c_rl)
                r1, _ = security.check_rate_limit("read_file")
                r2, _ = security.check_rate_limit("read_file")
                r3, msg3 = security.check_rate_limit("read_file")
                check("F-205 sliding-window rate limit", r1 and r2 and (not r3), msg3[:70])
                cfg.save(orig_cfg)
                security.reset_rate_limiter()

                # 8. F-207 TOTP 2FA setup -> enforce -> disable
                sc, sdata = admin.req("POST", "/api/totp/setup", {})
                secret = sdata.get("secret", "")
                valid_code = security.totp_code(secret)
                ec, _ = admin.req("POST", "/api/totp/enable", {"code": valid_code})
                c_fresh = AdminClient(admin_token)
                lc_bad, _ = c_fresh.login(totp_code="000000")
                lc_ok, _ = c_fresh.login(totp_code=security.totp_code(secret))
                dc, _ = admin.req("POST", "/api/totp/disable", {})
                check(
                    "F-207 TOTP setup/enforce/disable",
                    sc == 200 and ec == 200 and lc_bad == 401 and lc_ok == 200 and dc == 200,
                    f"bad={lc_bad} ok={lc_ok}",
                )

                # 9. F-208 Emergency Kill (CSRF check + dry_run)
                em_no_csrf, _ = admin.req("POST", "/api/control/emergency", {"dry_run": True}, use_csrf=False)
                em_ok, em_data = admin.req("POST", "/api/control/emergency", {"dry_run": True})
                check(
                    "F-208 Emergency Kill (CSRF + dry_run)",
                    em_no_csrf == 403 and em_ok == 200 and em_data.get("dry_run") is True,
                    f"no_csrf={em_no_csrf} ok={em_ok}",
                )

    finally:
        cfg.save(orig_cfg)
        security.clear_totp_secret()
        test_file.unlink(missing_ok=True)

    print("\n===GUARDRAILS SUMMARY===")
    print(f"Failures: {len(failures)}")
    for f in failures:
        print("  FAIL:", f)
    print("========================")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
