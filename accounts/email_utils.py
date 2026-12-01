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
        return False, _friendly_mail_error(exc) + " " + _config_diag()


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
        # Gmail often drops the connection during AUTH when the app password is wrong/expired.
        if 'smtp' in lowered or 'gmail' in lowered or name.startswith('SMTP'):
            return (
                "Email login failed (server closed the connection — usually a bad Gmail App Password). "
                "In Vercel set EMAIL_HOST_USER and EMAIL_HOST_PASSWORD (16-char App Password from "
                "Google Account → Security → 2-Step Verification → App passwords), then redeploy."
            )
        return (
            "Could not connect to the email server. "
            "Check EMAIL_HOST / EMAIL_PORT / EMAIL_USE_TLS and that outbound SMTP is allowed."
        )
    if any(k in lowered for k in ('recipient', '550', '551', '552', '553', 'relay')):
        return "The email server refused this recipient address."
    return f"Could not send email ({name}). Check server email settings."


def _config_diag() -> str:
    """Short, non-secret config snapshot to show in the UI on send failure."""
    user = getattr(settings, 'EMAIL_HOST_USER', '') or ''
    pw = getattr(settings, 'EMAIL_HOST_PASSWORD', '') or ''
    host = getattr(settings, 'EMAIL_HOST', '')
    port = getattr(settings, 'EMAIL_PORT', '')
    resend = bool(getattr(settings, 'RESEND_API_KEY', ''))
    return (
        f"[host={host}:{port}, user={'set' if user else 'MISSING'}"
        f"({len(user)}ch), password={'set' if pw else 'MISSING'}({len(pw)}ch),"
        f" resend={'yes' if resend else 'no'}]"
    )


def smtp_configured() -> bool:
    return bool(settings.EMAIL_HOST_USER and settings.EMAIL_HOST_PASSWORD)


def find_users_for_reset(email: str, portal: str):
    """
    Find auth users eligible for a password-reset email for a portal.
    portal: 'teacher' | 'student' | 'parent' | 'admin'

    Matches either the User.email or the linked profile email, and does not
    require User.role to be set when a matching profile exists (login allows
    that). Deduplicates by user pk.
    """
    from django.contrib.auth import get_user_model
    from django.db.models import Q

    User = get_user_model()
    email = (email or '').strip()
    if not email:
        return User.objects.none()

    email_q = Q(email__iexact=email)

    if portal == 'teacher':
        from academics.models import TeacherProfile
        by_role = User.objects.filter(email_q, role='teacher')
        linked = User.objects.filter(teacher_profile__isnull=False).filter(
            Q(email__iexact=email) | Q(teacher_profile__email__iexact=email)
        )
        # Profiles whose email matches even if user.email is empty
        profile_users = User.objects.filter(
            teacher_profile__email__iexact=email,
            teacher_profile__isnull=False,
        )
        return (by_role | linked | profile_users).distinct()

    if portal == 'student':
        from academics.models import StudentProfile
        by_role = User.objects.filter(email_q, role='student')
        # StudentProfile.user has no custom related_name → reverse is "studentprofile"
        linked = User.objects.filter(studentprofile__isnull=False).filter(
            Q(email__iexact=email) | Q(studentprofile__email__iexact=email)
        )
        return (by_role | linked).distinct()

    if portal == 'parent':
        from academics.models import ParentProfile
        by_role = User.objects.filter(email_q, role='parent')
        linked = User.objects.filter(parent_profile__isnull=False).filter(
            Q(email__iexact=email) | Q(parent_profile__email__iexact=email)
        )
        return (by_role | linked).distinct()

    # admin
    return User.objects.filter(email_q).filter(
        Q(is_superuser=True) | Q(role__in=['admin', 'admin_manager', 'principal'])
    ).distinct()
