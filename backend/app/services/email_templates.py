"""Transactional email content, kept apart from sending logic and endpoints.

Every value that comes from a user (the name) is HTML-escaped, so a name like
"<script>" cannot inject markup into the email.
"""

from dataclasses import dataclass
from html import escape


@dataclass(frozen=True)
class EmailContent:
    subject: str
    html: str
    text: str


def verification_email(name: str, link: str, expires_hours: int) -> EmailContent:
    safe_name, safe_link = escape(name), escape(link, quote=True)
    html = f"""\
<div style="font-family:Arial,Helvetica,sans-serif;max-width:520px;margin:auto;color:#1e1c17">
  <h2 style="color:#0e6b62">Welcome to the marketplace, {safe_name}!</h2>
  <p>Please confirm your email address to finish setting up your account.</p>
  <p style="margin:28px 0">
    <a href="{safe_link}" style="background:#0e6b62;color:#fff;padding:12px 22px;
       border-radius:8px;text-decoration:none;font-weight:bold">Verify my email</a>
  </p>
  <p style="font-size:13px;color:#6b6457">Or paste this link into your browser:<br>{safe_link}</p>
  <p style="font-size:13px;color:#6b6457">This link expires in {expires_hours} hours and can be
     used once.</p>
  <p style="font-size:13px;color:#6b6457">If you did not create an account, you can ignore this
     email. No account will be activated without this confirmation.</p>
</div>"""
    text = (
        f"Welcome to the marketplace, {name}!\n\n"
        f"Confirm your email address by opening this link:\n{link}\n\n"
        f"The link expires in {expires_hours} hours and can be used once.\n"
        "If you did not create an account, you can ignore this email.\n"
    )
    return EmailContent("Verify your marketplace account", html, text)


def password_reset_email(name: str, link: str, expires_minutes: int) -> EmailContent:
    safe_name, safe_link = escape(name), escape(link, quote=True)
    html = f"""\
<div style="font-family:Arial,Helvetica,sans-serif;max-width:520px;margin:auto;color:#1e1c17">
  <h2 style="color:#0e6b62">Reset your password</h2>
  <p>Hi {safe_name}, we received a request to reset the password for your account.</p>
  <p style="margin:28px 0">
    <a href="{safe_link}" style="background:#0e6b62;color:#fff;padding:12px 22px;
       border-radius:8px;text-decoration:none;font-weight:bold">Choose a new password</a>
  </p>
  <p style="font-size:13px;color:#6b6457">Or paste this link into your browser:<br>{safe_link}</p>
  <p style="font-size:13px;color:#6b6457">This link expires in {expires_minutes} minutes and can be
     used once. Resetting your password signs you out on every device.</p>
  <p style="font-size:13px;color:#6b6457">If you did not ask for this, ignore this email: your
     password stays the same.</p>
</div>"""
    text = (
        f"Hi {name},\n\n"
        "We received a request to reset your password. Choose a new one here:\n"
        f"{link}\n\n"
        f"The link expires in {expires_minutes} minutes and can be used once.\n"
        "Resetting your password signs you out on every device.\n"
        "If you did not ask for this, ignore this email: your password stays the same.\n"
    )
    return EmailContent("Reset your marketplace password", html, text)
