import asyncio
import smtplib
import ssl
from email.message import EmailMessage
from typing import Protocol

from app.core.config import Settings


class EmailService(Protocol):
    async def send_password_reset(
        self,
        recipient: str,
        reset_token: str,
    ) -> None:
        """Send an email to the recipient with the provided reset token."""

    async def send_email_verification(
        self, recipient: str, code: str, expire_minutes: int
    ) -> None:
        """Send the code that proves the recipient reads this mailbox."""


class SmtpEmailService:
    def __init__(self, config: Settings) -> None:
        self.config = config

    async def send_password_reset(
        self,
        recipient: str,
        reset_token: str,
    ) -> None:
        expire_minutes = self.config.password_reset_expire_minutes

        message = EmailMessage()
        message["Subject"] = "Đặt lại mật khẩu Quiz Game của bạn"
        message["From"] = str(self.config.smtp_from_email)
        message["To"] = recipient

        message.set_content(
            "Bạn vừa yêu cầu đặt lại mật khẩu Quiz Game.\n\n"
            'Mở app > Quên mật khẩu > "Đã có mã đặt lại? Nhập tại đây", rồi dán mã này:\n\n'
            f"{reset_token}\n\n"
            f"Mã có hiệu lực trong {expire_minutes} phút. "
            "Tuyệt đối không chia sẻ mã này với bất kỳ ai.\n"
            "Nếu bạn không yêu cầu đặt lại mật khẩu, hãy bỏ qua email này.\n"
        )
        message.add_alternative(
            f"""
<html>
  <body style="font-family: sans-serif; text-align: center; padding: 20px;">
    <h2>Bạn vừa yêu cầu đặt lại mật khẩu Quiz Game.</h2>
    <p>Nhập mã xác thực 6 chữ số dưới đây vào trong ứng dụng:</p>
    <div style="font-size: 32px; font-weight:bold; letter-spacing: 8px; color: #2563EB;
                background: #F3F4F6; padding: 16px; border-radius: 8px; margin: 24px auto;
                max-width: 300px;">
      {reset_token}
    </div>
    <p>Mã có hiệu lực trong {expire_minutes} phút. Tuyệt đối không chia sẻ mã này với bất kỳ ai.</p>
    <p>Nếu bạn không yêu cầu đặt lại mật khẩu, hãy bỏ qua email này.</p>
  </body>
</html>
""",
            subtype="html",
        )

        # smtplib is blocking; run the connect/login/send on a worker thread so
        # it doesn't stall the event loop for the duration of the SMTP roundtrip.
        await asyncio.to_thread(self._send_sync, message)

    async def send_email_verification(
        self, recipient: str, code: str, expire_minutes: int
    ) -> None:
        message = EmailMessage()
        message["Subject"] = "Mã xác minh email Quiz Game của bạn"
        message["From"] = str(self.config.smtp_from_email)
        message["To"] = recipient
        message.set_content(
            "Nhập mã này trong app Quiz Game để xác minh email và hoàn tất đăng ký:\n\n"
            f"{code}\n\n"
            f"Mã có hiệu lực trong {expire_minutes} phút. "
            "Tuyệt đối không chia sẻ mã này với bất kỳ ai.\n"
            "Nếu bạn không đăng ký Quiz Game, hãy bỏ qua email này.\n"
        )
        message.add_alternative(
            f"""
<html>
  <body style="font-family: sans-serif; text-align: center; padding: 20px;">
    <h2>Xác minh email Quiz Game</h2>
    <p>Nhập mã 6 chữ số dưới đây vào ứng dụng để hoàn tất đăng ký:</p>
    <div style="font-size: 32px; font-weight:bold; letter-spacing: 8px; color: #2563EB;
                background: #F3F4F6; padding: 16px; border-radius: 8px; margin: 24px auto;
                max-width: 300px;">
      {code}
    </div>
    <p>Mã có hiệu lực trong {expire_minutes} phút. Tuyệt đối không chia sẻ mã này với bất kỳ ai.</p>
    <p>Nếu bạn không đăng ký Quiz Game, hãy bỏ qua email này.</p>
  </body>
</html>
""",
            subtype="html",
        )
        await asyncio.to_thread(self._send_sync, message)

    def _send_sync(self, message: EmailMessage) -> None:
        context = ssl.create_default_context()

        if self.config.smtp_use_ssl:
            with smtplib.SMTP_SSL(
                self.config.smtp_host,
                self.config.smtp_port,
                timeout=self.config.smtp_timeout_seconds,
                context=context,
            ) as server:
                self._authenticate_and_send(server, message)
        else:
            with smtplib.SMTP(
                self.config.smtp_host,
                self.config.smtp_port,
                timeout=self.config.smtp_timeout_seconds,
            ) as server:
                if self.config.smtp_start_tls:
                    server.ehlo()
                    server.starttls(context=context)
                    server.ehlo()
                self._authenticate_and_send(server, message)

    def _authenticate_and_send(
        self,
        server: smtplib.SMTP,
        message: EmailMessage,
    ) -> None:
        if self.config.smtp_username is not None:
            password = self.config.smtp_password
            if password is None:
                raise ValueError("SMTP password is missing")

            server.login(
                self.config.smtp_username,
                password.get_secret_value(),
            )

        server.send_message(message)
