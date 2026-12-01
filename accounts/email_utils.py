"""Shared helpers for sending password-reset email with real success/failure results."""
import json
import logging
import urllib.request
import urllib.error

from django.conf import settings
from django.core.mail import send_mail

logger = logging.getLogger(__name__)


def send_password_reset_email(subject: str, message: str, recipient: str) -> tuple[bool, str | None]:
    """Send one reset email. Returns (ok, error_message)."""
    if not recipient:
        return False, "No recipient email address."

    resend_key = getattr(settings, 'RESEND_API_KEY', '') or ''
    if resend_key:
        return _send_via_resend(subject, message, recipient, resend_key)

    try:
        send_mail(
            subject=subject,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL or None,
            recipient_list=[recipient],
            fail_silently=False,
        )
        return True, None
    except Exception as exc:
        logger.exception("Password reset email failed for %s", recipient)
        return False, _friendly_mail_error(exc)


def _send_via_resend(subject: str, message: str, recipient: str, api_key: str) -> tuple[bool, str | None]:
    from_email = getattr(settings, 'RESEND_FROM_EMAIL', None) or 'onboarding@resend.dev'
    # Resend requires "Name <email>" form for from when using custom domains;
    # plain address works for resend.dev test domain.
    payload = {
        "from": from_email,
        "to": [recipient],
        "subject": subject,
        "text": message,
    }
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=getattr(settings, 'EMAIL_TIMEOUT', 20)) as resp:
            if 200 <= resp.status < 300:
                return True, None
            body = resp.read().decode("utf-8", errors="replace")
            logger.error("Resend API error %s: %s", resp.status, body)
            return False, f"Email API error ({resp.status}). Check RESEND_API_KEY and from address."
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        logger.error("Resend HTTP %s: %s", exc.code, body)
        detail = _resend_error_message(body)
        if exc.code in (401, 403):
            msg = "Email API rejected the credentials. Check RESEND_API_KEY."
            if detail:
                msg = f"{msg} ({detail})"
            return False, msg
        if detail:
            return False, f"Email API error ({exc.code}): {detail}"
        return False, f"Email API error ({exc.code}). Try again later."
    except Exception as exc:
        logger.exception("Resend request failed for %s", recipient)
        return False, _friendly_mail_error(exc)


def _resend_error_message(body: str) -> str | None:
    """Extract a human-readable message from a Resend error body."""
    if not body:
        return None
    try:
        data = json.loads(body)
        if isinstance(data, dict):
            for key in ('message', 'error', 'msg'):
                val = data.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
            # Resend sometimes nests under 'error'
            err = data.get('error')
            if isinstance(err, dict):
                for key in ('message', 'msg'):
                    val = err.get(key)
                    if isinstance(val, str) and val.strip():
                        return val.strip()
    except (ValueError, TypeError):
        pass
    text = body.strip()
    return text[:200] if text else None


def _friendly_mail_error(exc: Exception) -> str:
    name = type(exc).__name__
    text = str(exc)
    lowered = (name + ' ' + text).lower()
    if any(k in lowered for k in ('authentication', 'auth', 'username', 'login', 'password', '535', '534')):
        return (
            "Email server rejected the login credentials. "
            "Set a valid EMAIL_HOST_USER / EMAIL_HOST_PASSWORD (Gmail App Password) and redeploy."
        )
    if any(k in lowered for k in ('disconnected', 'connection', 'timed out', 'timeout', 'refused', 'network')):
        return (
            "Could not connect to the email server. "
            "Check EMAIL_HOST / EMAIL_PORT / EMAIL_USE_TLS and that outbound SMTP is allowed."
        )
    if any(k in lowered for k in ('recipient', '550', '551', '552', '553', 'relay')):
        return "The email server refused this recipient address."
    return f"Could not send email ({name}). Check server email settings."


def smtp_configured() -> bool:
    return bool(settings.EMAIL_HOST_USER and settings.EMAIL_HOST_PASSWORD)
