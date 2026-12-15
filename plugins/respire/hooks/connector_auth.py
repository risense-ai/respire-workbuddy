#!/usr/bin/env python3
"""CLI-free WorkBuddy pre-auth adapter for Runtime's public host transactions.

Current Runtime only admits a pending local confirmation for browser_oauth;
it does not expose device-code token exchange/completion through /v1 yet.
"""
import argparse
import sys
from urllib.parse import urlsplit

from respire_runtime import RuntimeClient, RuntimeError

VERSION = "1.0.0"


def connected(runtime):
    account = runtime.request("GET", "/v1/host/account")
    if (not isinstance(account, dict) or type(account.get("signed_in")) is not bool
            or account.get("transaction_state") not in {"none", "login_pending", "recovery_pending"}):
        raise ValueError("Invalid Runtime account response")
    if not account["signed_in"] or account["transaction_state"] != "none":
        return False
    if not isinstance(account.get("account_id"), str) or not account["account_id"]:
        raise ValueError("Runtime did not identify the signed-in account")
    status = runtime.request("GET", "/v1/status/light")
    if not isinstance(status, dict) or type(status.get("memory_count")) is not int:
        raise ValueError("Invalid Runtime status response")
    return True

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "auth", "logout", "status", "version"), nargs="?")
    parser.add_argument("--version", action="store_true")
    args = parser.parse_args(argv)
    if args.version or args.action == "version":
        print("respire-runtime-auth " + VERSION)
        return 0
    if not args.action:
        parser.error("an action is required")
    runtime = RuntimeClient(timeouts={"health": 2000, "recall": 5000, "write": 5000})
    try:
        if args.action == "status":
            ready = connected(runtime)
            print("User PASS" if ready else "User FAIL")
            return 0 if ready else 1
        runtime.connect()
        if args.action == "check":
            print("Runtime available")
            return 0
        # Host transactions have strict schemas, not memory expected_scope payloads.
        if args.action == "logout":
            result = runtime._send(runtime.url, "/v1/host/transactions/logout", "POST", timeout=5000)
            if not isinstance(result, dict) or result.get("status") != "completed":
                raise ValueError("Runtime did not confirm logout")
            account = runtime.request("GET", "/v1/host/account")
            if not isinstance(account, dict) or account.get("signed_in") is not False:
                raise ValueError("Runtime did not confirm a signed-out account")
            print("User FAIL (signed out)")
            return 0
        result = runtime._send(runtime.url, "/v1/host/transactions/login", "POST",
                               {"mode": "browser_oauth"}, 5000)
        if not isinstance(result, dict) or result.get("status") != "pending_browser":
            raise ValueError("Runtime cannot provide device authorization through /v1; "
                             "complete login in the Runtime host (pending confirmation is not authorization)")
        url = result.get("authorize_url")
        parsed = urlsplit(url) if isinstance(url, str) else None
        if (not parsed or parsed.scheme != "https" or parsed.hostname != "dash.rsrs.rs"
                or parsed.username or parsed.password or parsed.port not in (None, 443)):
            raise ValueError("Runtime returned an untrusted authorization URL")
        print(url, flush=True)
        print("Authorization pending; connection is determined by status", flush=True)
        return 0
    except (RuntimeError, ValueError, OSError) as error:
        print("Respire authorization failed: " + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
