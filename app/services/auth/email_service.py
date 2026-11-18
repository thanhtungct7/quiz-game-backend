import asyncio
import html
import smtplib
import ssl
from email.message import EmailMessage
from typing import Protocol
from urllib.parse import quote

from app.core.config import Settings


class EmailService(Protocol):
    async def send_password_reset(
        self,
        recipient: str,
        reset_token: str,
    ) -> None:
        """Send an email to the recipient with the provided reset token."""


class SmtpEmailService:
    def __init__(self, config: Settings) -> None:
        self.config = config

    async def send_password_reset(
        self,
        recipient: str,
        reset_token: str,
    ) -> None:
        encoded_token = quote(reset_token, safe="")
        reset_url = str(self.config.password_reset_url)
        separator = "&" if "?" in reset_url else "?"
        reset_link = f"{reset_url}{separator}token={encoded_token}"

        expire_minutes = self.config.password_reset_expire_minutes

        message = EmailMessage()
        message["Subject"] = "Đặt lại mật khẩu Quiz Game của bạn"
        message["From"] = str(self.config.smtp_from_email)
        message["To"] = recipient

        # The code leads and the link trails, because the link is not tappable in the mailbox
        # that matters: Gmail allows only a handful of schemes (http, https, mailto, ftp) in an
        # href and strips the rest, so `quizgame://` arrives as plain text on the phone as well
        # as the desktop. The anchor below is kept for the clients that do honour a custom
        # scheme, but nothing in the wording may promise a tap.
        message.set_content(
            "Bạn vừa yêu cầu đặt lại mật khẩu Quiz Game.\n\n"
            'Mở app > Quên mật khẩu > "Đã có mã đặt lại? Nhập tại đây", rồi dán mã này:\n\n'
            f"{reset_token}\n\n"
            f"Mã có hiệu lực trong {expire_minutes} phút. Nếu bạn yêu cầu một mã mới, "
            "mã này sẽ hết hiệu lực ngay.\n\n"
            "Liên kết dưới đây mở thẳng màn đặt lại, nhưng Gmail để nó ở dạng chữ chứ không "
            "bấm được; khi đó hãy chép nó vào thanh địa chỉ Chrome trên điện thoại.\n"
            f"{reset_link}\n\n"
            "Nếu bạn không yêu cầu đặt lại mật khẩu, hãy bỏ qua email này.\n"
        )
        safe_link = html.escape(reset_link, quote=True)
        safe_code = html.escape(reset_token)
        # `word-break` because the code is 43 unbroken characters and would otherwise run off a
        # phone screen; `user-select: all` so one tap selects the whole of it and nothing around it.
        message.add_alternative(
            f"""
<html>
  <body>
    <p>Bạn vừa yêu cầu đặt lại mật khẩu Quiz Game.</p>
    <p>Mở app &gt; Quên mật khẩu &gt; "Đã có mã đặt lại? Nhập tại đây", rồi dán mã này:</p>
    <p style="font-family: monospace; font-size: 16px; word-break: break-all;
              user-select: all; background: #f2f2f2; padding: 12px; border-radius: 6px;">
      {safe_code}
    </p>
    <p>Mã có hiệu lực trong {expire_minutes} phút. Nếu bạn yêu cầu một mã mới, mã này sẽ hết
       hiệu lực ngay.</p>
    <p>Liên kết dưới đây mở thẳng màn đặt lại. Gmail thường để nó ở dạng chữ chứ không bấm
       được; khi đó hãy chép nó vào thanh địa chỉ Chrome trên điện thoại.</p>
    <p><a href="{safe_link}" style="word-break: break-all;">{safe_link}</a></p>
    <p>Nếu bạn không yêu cầu đặt lại mật khẩu, hãy bỏ qua email này.</p>
  </body>
</html>
""",
            subtype="html",
        )

        # smtplib is blocking; run the connect/login/send on a worker thread so
        # it doesn't stall the event loop for the duration of the SMTP roundtrip.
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
