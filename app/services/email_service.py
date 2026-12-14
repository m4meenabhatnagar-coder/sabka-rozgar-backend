import os
import smtplib
from email.message import EmailMessage


def send_otp_email(to_email: str, otp: str) -> bool:
    smtp_user = (os.getenv("SMTP_USER") or "").strip()
    smtp_pass = (os.getenv("SMTP_PASS") or "").strip()
    smtp_host = (os.getenv("SMTP_HOST") or "smtp.gmail.com").strip()
    smtp_port = int((os.getenv("SMTP_PORT") or "587").strip())

    if not smtp_user or not smtp_pass:
        print(f"[OTP_FALLBACK_LOG] To={to_email} | OTP={otp} (Set SMTP_USER & SMTP_PASS for real email)", flush=True)
        return False

    msg = EmailMessage()
    msg["Subject"] = f"Sabka Rozgar - Verification OTP: {otp}"
    msg["From"] = smtp_user
    msg["To"] = to_email
    msg.set_content(
        f"Namaste,\n\nAapka Sabka Rozgar email verification OTP hai: {otp}\n"
        f"Yeh OTP 10 minute ke liye valid hai.\n\n- Sabka Rozgar Team"
    )

    with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
        server.starttls()
        server.login(smtp_user, smtp_pass)
        server.send_message(msg)
    return True