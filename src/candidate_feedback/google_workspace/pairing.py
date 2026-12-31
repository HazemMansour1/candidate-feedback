"""Verify a private copy's pairing key without writing it to Sheets or .env."""

import base64
import hmac
import re
import sys
from getpass import getpass

from candidate_feedback.google_workspace.auth import credential_store, profile

SERVICE = "candidate-feedback.webhook"
ACCOUNT = "shared-secret"  # Original manually configured tracker.
TEMPLATE_ID = "1Ad-xTmuhgAOqgmBgk7bYp2d2LihW7paqYV-Bxe-Kuek"


def sign(secret: str, message: bytes) -> str:
    digest = hmac.digest(secret.encode(), message, "sha256")
    return base64.b64encode(digest).decode("ascii")


def key_account(tracker):
    name = profile()
    return f"{name}:{tracker}" if name else tracker


def saved_key(vault, tracker):
    account = key_account(tracker)
    key = vault.get_password(SERVICE, account)
    if account == tracker and not key:
        return vault.get_password(SERVICE, ACCOUNT)
    return key


def prompt_activation():
    """Explain the separate Apps Script consent screen before the user opens it."""
    print("In Sheets, choose Candidate Feedback > Activate Automation.")
    print("Google may warn that it hasn't verified the script in your copy.")
    print("Check Extensions > Apps Script against integrations/google_sheets/Code.gs.")
    print("If the code matches and you trust it, choose Advanced > Go to [project name] (unsafe).")
    print("Review access to this spreadsheet, the edit trigger and external requests.")
    print(
        "The script sends the application ID and decisions to your webhook. It has no Gmail access."
    )
    input("Choose Allow if you agree. Keep the pairing key open and press Enter here. ")


def pair_tracker(tracker, marker, *, interactive):
    if not marker:
        return  # Legacy tracker
    if tracker == TEMPLATE_ID:
        raise ValueError("Make a private copy of the template and enter the copy's URL.")
    if marker == "CF1:inactive":
        raise ValueError("In your copy, select Candidate Feedback > Activate Automation first.")
    if not isinstance(marker, str) or not re.fullmatch(r"CF1:[A-Za-z0-9+/]{43}=", marker):
        raise ValueError("Invalid pairing marker. Check Applications!K1.")
    vault = credential_store()

    def matches(key):
        return bool(key) and hmac.compare_digest(
            "CF1:" + sign(key, ("pair:" + tracker).encode()), marker
        )

    account = key_account(tracker)
    if matches(vault.get_password(SERVICE, account)):
        print("OK  This tracker is already paired.")
        return
    if not interactive or not sys.stdin.isatty():
        raise ValueError("Run candidate-feedback setup to pair this tracker.")
    for _ in range(3):
        key = getpass("Pairing key from Candidate Feedback (hidden): ").strip()
        if re.fullmatch(r"[a-f0-9]{64}", key) and matches(key):
            vault.set_password(SERVICE, account, key)
            print("OK  Tracker paired in the OS credential store.")
            return
        print("Key does not match this tracker.")
    raise ValueError("Pairing failed. Check the spreadsheet URL and pairing key.")
