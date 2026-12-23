"""Read the code the API mailed, for the smoke scripts to verify the accounts they open.

The API must send its mail to Mailpit (`SMTP_HOST=mailpit`, or `localhost` outside
Docker), never to a real provider: the addresses are made up.
"""

import asyncio
import re

import httpx

MAILPIT_URL = "http://127.0.0.1:8025"


async def mailed_code(http: httpx.AsyncClient, email: str, mailpit_url: str) -> str:
    for _ in range(40):
        found = await http.get(f"{mailpit_url}/api/v1/search", params={"query": f"to:{email}"})
        for summary in found.json()["messages"]:
            mail = await http.get(f"{mailpit_url}/api/v1/message/{summary['ID']}")
            code = re.search(r"^[0-9]{6}\s*$", mail.json()["Text"], re.MULTILINE)
            if code is not None:
                return code.group().strip()
        await asyncio.sleep(0.25)
    raise SystemExit(f"no verification mail for {email} in Mailpit at {mailpit_url}")
