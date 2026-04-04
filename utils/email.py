import logging
from flask import current_app
from flask_mail import Mail, Message

mail   = Mail()
logger = logging.getLogger(__name__)


# ─── HTML Template ────────────────────────────────────────────────────────────
def _base_email_html(title: str, heading: str,
                     body_html: str, footer_note: str = '') -> str:
    """
    Returns a branded HTML email shell.
    Uses .format() with named placeholders — safe against stray braces
    in body_html (CSS, JSON, etc.).
    """
    template = """
    <!DOCTYPE html>
    <html lang="en">
    <head>
      <meta charset="UTF-8"/>
      <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
      <title>{title}</title>
    </head>
    <body style="margin:0;padding:0;background:#f4f4f4;font-family:Arial,sans-serif;">
      <table width="100%" cellpadding="0" cellspacing="0"
             style="background:#f4f4f4;padding:40px 0;">
        <tr><td align="center">
          <table width="600" cellpadding="0" cellspacing="0"
                 style="background:#ffffff;border-radius:12px;
                        overflow:hidden;box-shadow:0 2px 8px rgba(0,0,0,0.08);">

            <!-- Header -->
            <tr>
              <td style="background:#1a6b3c;padding:32px 40px;text-align:center;">
                <h1 style="margin:0;color:#ffffff;font-size:22px;letter-spacing:1px;">
                  Palestine Tourism
                </h1>
              </td>
            </tr>

            <!-- Body -->
            <tr>
              <td style="padding:40px;">
                <h2 style="color:#1a6b3c;font-size:20px;margin:0 0 16px;">
                  {heading}
                </h2>
                {body_html}
              </td>
            </tr>

            <!-- Footer -->
            <tr>
              <td style="background:#f9f9f9;padding:20px 40px;
                         text-align:center;border-top:1px solid #eeeeee;">
                <p style="margin:0;font-size:12px;color:#999999;">
                  {footer_note}
                </p>
              </td>
            </tr>

          </table>
        </td></tr>
      </table>
    </body>
    </html>
    """
    return template.format(
        title       = title,
        heading     = heading,
        body_html   = body_html,
        footer_note = footer_note or (
            "This email was sent by Palestine Tourism Platform. "
            "If you did not request this, please ignore it."
        )
    )


# ─── Internal Send Helper ─────────────────────────────────────────────────────
def _send(subject: str, recipients: list[str],
          html_body: str, text_body: str) -> bool:
    """
    Sends an email. Returns True on success, False on failure.
    All send logic is centralised here — callers never touch flask_mail directly.
    """
    try:
        msg            = Message(subject=subject,
                                 sender=current_app.config['MAIL_DEFAULT_SENDER'],
                                 recipients=recipients)
        msg.html       = html_body
        msg.body       = text_body
        mail.send(msg)
        return True
    except Exception as e:
        logger.error("[email] Failed to send to %s recipients: %s",
                     len(recipients), e)
        return False


# =============================================================================
# send_verification_email
# =============================================================================
def send_verification_email(user_email: str, raw_token: str) -> bool:
    """
    Sends an email verification link to the user.

    Token generation and DB storage are handled in auth.py BEFORE calling this.
    This function only builds and sends the email.

    Args:
        user_email: Recipient email address.
        raw_token:  The unhashed token generated in auth.py — embedded in the URL.

    Returns:
        True if email was sent successfully, False otherwise.
    """
    # Build verify URL using config-based frontend URL
    # Avoids coupling to Flask route names — works even with a separate frontend
    frontend_url = current_app.config.get('FRONTEND_URL', 'http://localhost:5000')
    verify_url   = f"{frontend_url}/auth/verify_email/{raw_token}"

    expiry_hours = current_app.config.get('VERIFY_TOKEN_EXPIRY_HOURS', 24)
    expiry_label = (
        f"{expiry_hours} hour{'s' if expiry_hours != 1 else ''}"
    )

    body_html = """
      <p style="color:#333333;font-size:15px;line-height:1.7;">
        Thank you for registering with Palestine Tourism!
        Please verify your email address by clicking the button below.
      </p>
      <div style="text-align:center;margin:32px 0;">
        <a href="{verify_url}"
           style="background:#1a6b3c;color:#ffffff;padding:14px 32px;
                  border-radius:8px;text-decoration:none;font-size:15px;
                  font-weight:bold;display:inline-block;">
          Verify My Email
        </a>
      </div>
      <p style="color:#777777;font-size:13px;line-height:1.6;">
        Or copy and paste this link into your browser:<br/>
        <a href="{verify_url}" style="color:#1a6b3c;word-break:break-all;">
          {verify_url}
        </a>
      </p>
      <p style="color:#e74c3c;font-size:13px;">
        This link expires in <strong>{expiry_label}</strong>.
      </p>
    """.format(verify_url=verify_url, expiry_label=expiry_label)

    html_body = _base_email_html(
        title       = "Verify Your Email — Palestine Tourism",
        heading     = "Confirm Your Email Address",
        body_html   = body_html,
        footer_note = ("You're receiving this because you registered "
                       "on Palestine Tourism.")
    )

    text_body = (
        f"Please verify your email by visiting:\n{verify_url}\n\n"
        f"This link expires in {expiry_label}."
    )

    success = _send(
        subject    = "Verify Your Email — Palestine Tourism",
        recipients = [user_email],
        html_body  = html_body,
        text_body  = text_body,
    )

    if success:
        logger.info("[email] Verification email sent to user (masked: %s****)",
                    user_email[:3])
    return success


# =============================================================================
# send_password_reset_email
# =============================================================================
def send_password_reset_email(user_email: str, raw_token: str) -> bool:
    """
    Sends a password reset link to the user.

    Token generation and DB storage are handled in auth.py BEFORE calling this.
    This function only builds and sends the email.

    Args:
        user_email: Recipient email address.
        raw_token:  The unhashed token generated in auth.py — embedded in the URL.

    Returns:
        True if email was sent successfully, False otherwise.
    """
    frontend_url = current_app.config.get('FRONTEND_URL', 'http://localhost:5000')
    reset_url    = f"{frontend_url}/reset-password?token={raw_token}&email={user_email}"

    expiry_hours = current_app.config.get('RESET_TOKEN_EXPIRY_HOURS', 1)
    expiry_label = (
        f"{expiry_hours} hour{'s' if expiry_hours != 1 else ''}"
    )

    body_html = """
      <p style="color:#333333;font-size:15px;line-height:1.7;">
        We received a request to reset your password.
        Click the button below to set a new password.
      </p>
      <div style="text-align:center;margin:32px 0;">
        <a href="{reset_url}"
           style="background:#1a6b3c;color:#ffffff;padding:14px 32px;
                  border-radius:8px;text-decoration:none;font-size:15px;
                  font-weight:bold;display:inline-block;">
          Reset My Password
        </a>
      </div>
      <p style="color:#777777;font-size:13px;line-height:1.6;">
        Or copy and paste this link into your browser:<br/>
        <a href="{reset_url}" style="color:#1a6b3c;word-break:break-all;">
          {reset_url}
        </a>
      </p>
      <p style="color:#e74c3c;font-size:13px;">
        This link expires in <strong>{expiry_label}</strong>.
        If you did not request a password reset, please ignore this email.
      </p>
    """.format(reset_url=reset_url, expiry_label=expiry_label)

    html_body = _base_email_html(
        title       = "Password Reset — Palestine Tourism",
        heading     = "Reset Your Password",
        body_html   = body_html,
        footer_note = (
            "You're receiving this because a password reset was requested "
            "for your Palestine Tourism account."
        )
    )

    text_body = (
        f"Reset your password by visiting:\n{reset_url}\n\n"
        f"This link expires in {expiry_label}.\n"
        f"If you did not request this, please ignore this email."
    )

    success = _send(
        subject    = "Password Reset — Palestine Tourism",
        recipients = [user_email],
        html_body  = html_body,
        text_body  = text_body,
    )

    if success:
        logger.info("[email] Password reset email sent to user (masked: %s****)",
                    user_email[:3])
    return success