"""Nanchang Gas customer portal client."""

import asyncio
import base64
import json
import secrets
import string
from dataclasses import dataclass
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout
from cryptography.hazmat.primitives import padding, serialization
from cryptography.hazmat.primitives.asymmetric import padding as rsa_padding
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .readings import Reading, read_account

ORIGIN = "https://ncgas.qjcode.com"
TIMEOUT = ClientTimeout(total=20)
SESSION_CODES = {"110", "120", "401"}


class PortalError(Exception):
    """The portal request failed."""


class InvalidAuth(PortalError):
    """The portal refused the supplied credentials."""


class SessionExpired(PortalError):
    """The portal needs a new authenticated session."""


@dataclass
class PortalSession:
    """Ephemeral keys and tokens for one login."""

    private_key: rsa.RSAPrivateKey
    public_key: rsa.RSAPublicKey
    secret: str
    aes_key: bytes
    token: str = ""
    busy_token: str = ""


def encrypt_payload(data: dict[str, Any], session: PortalSession) -> dict[str, str]:
    """Encode a request in the customer portal's wire format."""
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    padder = padding.PKCS7(128).padder()
    encryptor = Cipher(algorithms.AES(session.aes_key), modes.ECB()).encryptor()
    ciphertext = encryptor.update(padder.update(raw) + padder.finalize())
    wrapped_key = session.public_key.encrypt(session.aes_key, rsa_padding.PKCS1v15())
    return {
        "data": base64.b64encode(ciphertext + encryptor.finalize()).decode(),
        "key": base64.b64encode(wrapped_key).decode(),
    }


def decrypt_payload(envelope: dict[str, Any], session: PortalSession) -> Any:
    """Decode a response encrypted for this client session."""
    key = session.private_key.decrypt(
        base64.b64decode(envelope["key"]), rsa_padding.PKCS1v15()
    )
    ciphertext = base64.b64decode(envelope["data"].replace("%0A", ""))
    decryptor = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    unpadder = padding.PKCS7(128).unpadder()
    plaintext = decryptor.update(ciphertext) + decryptor.finalize()
    return json.loads(unpadder.update(plaintext) + unpadder.finalize())


class NcGasClient:
    """Use the same password login and read-only queries as the customer portal."""

    def __init__(self, http: ClientSession, username: str, password: str) -> None:
        self._http = http
        self._username = username
        self._password = password
        self._session: PortalSession | None = None

    async def _request(
        self,
        method: str,
        path: str,
        data: dict[str, Any] | None = None,
        *,
        encrypted: bool = False,
        meter: bool = False,
        login: bool = False,
    ) -> Any:
        session = self._session
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
            "Referer": f"{ORIGIN}/",
            "part": "WECHAT",
            "fromDomainId": "30",
            "openId": "",
            "busyToken": session.busy_token if session else "",
        }
        if not meter:
            headers["secret"] = session.secret if session else ""
            headers["token"] = session.token if session else ""
        if method == "POST":
            headers["Origin"] = ORIGIN
        try:
            if encrypted:
                assert session is not None
                data = encrypt_payload(data or {}, session)
            async with self._http.request(
                method,
                f"{ORIGIN}{path}",
                headers=headers,
                json=data,
                timeout=TIMEOUT,
                allow_redirects=False,
            ) as response:
                if response.status in (401, 403) and session and session.token:
                    raise SessionExpired("Portal session expired")
                if response.status != 200:
                    raise PortalError(f"HTTP {response.status} from {path}")
                result = await response.json()
            if not isinstance(result, dict):
                raise TypeError("Expected an object")
            if result.get("key"):
                if session is None:
                    raise ValueError("Missing session keys")
                result = decrypt_payload(result, session)
            code = str(result.get("code", ""))
            if code in SESSION_CODES:
                raise SessionExpired("Portal session expired")
            if result.get("success") is True or code in {"0", "200"}:
                return result.get("obj")
            if login and result.get("success") is False and code:
                raise InvalidAuth("Portal refused password login")
            raise PortalError(f"Unsuccessful response from {path}")
        except (
            ClientError,
            TimeoutError,
            ValueError,
            AttributeError,
            TypeError,
            KeyError,
        ) as err:
            raise PortalError(f"Could not read response from {path}") from err

    async def _login(self) -> None:
        self._session = None
        private_key = await asyncio.to_thread(rsa.generate_private_key, 65537, 1024)
        public_key = private_key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        exchange = await self._request(
            "POST",
            "/api/sec/serverKey",
            {"key": base64.b64encode(public_key).decode(), "data": ""},
        )
        try:
            server_key = serialization.load_der_public_key(
                base64.b64decode(exchange["data"])
            )
            if not isinstance(server_key, rsa.RSAPublicKey) or not exchange["key"]:
                raise ValueError("Invalid server key")
            aes_key = "".join(
                secrets.choice(string.ascii_letters + string.digits) for _ in range(16)
            ).encode()
            self._session = PortalSession(
                private_key, server_key, exchange["key"], aes_key
            )
            await self._refresh_busy_token()
            result = await self._request(
                "POST",
                "/api/login/doLoginByPwd",
                {
                    "mobile": self._username,
                    "password": self._password,
                    "wechatProId": "",
                },
                encrypted=True,
                login=True,
            )
            if not isinstance(result["token"], str) or not result["token"]:
                raise ValueError("Missing login token")
            self._session.token = result["token"]
            await self._refresh_busy_token()
        except (KeyError, ValueError, TypeError) as err:
            raise PortalError("Invalid portal login response") from err

    async def _refresh_busy_token(self) -> None:
        token = await self._request("GET", "/api/app/busyToken")
        if not isinstance(token, str) or not token:
            raise PortalError("Missing portal business token")
        assert self._session is not None
        self._session.busy_token = token

    async def _account_numbers(self) -> set[str]:
        groups = await self._request(
            "POST", "/api/gascard/getDomainCarData", encrypted=True
        )
        try:
            return {
                str(card["consNo"])
                for group in groups
                for card in group["datas"]
                if str(card["domainId"]) == "30" and card["consNo"]
            }
        except (KeyError, TypeError) as err:
            raise PortalError("Invalid bound account response") from err

    async def _prepare(self) -> set[str]:
        if self._session and self._session.token:
            await self._refresh_busy_token()
        else:
            await self._login()
        return await self._account_numbers()

    async def validate(self) -> bool:
        """Check login and discover the account's own bound gas numbers."""
        return bool(await self._prepare())

    async def fetch(self) -> dict[str, dict[str, Reading]]:
        """Read the bound accounts, renewing an expired login once."""
        try:
            return await self._fetch()
        except SessionExpired:
            self._session = None
            return await self._fetch()

    async def _fetch(self) -> dict[str, dict[str, Reading]]:
        numbers = await self._prepare()
        try:
            return {
                number: await read_account(self, number) for number in sorted(numbers)
            }
        except (KeyError, TypeError, ValueError, AttributeError) as err:
            raise PortalError("Invalid billing or meter response") from err

    async def bill(self, number: str) -> Any:
        """Get the settlement summary and billing history for a bound account."""
        return await self._request(
            "POST", "/api/micro/bill/ncBill", {"consNo": number}, encrypted=True
        )

    async def meter_balance(self, number: str) -> Any:
        """Get the balance shown on the smart meter usage page."""
        return await self._request(
            "POST", "/api/micro/bill/arrearage", {"consNo": number}, encrypted=True
        )

    async def last_meter_reading(self, number: str) -> dict:
        """Read the last registered reading for a manually read meter."""
        try:
            reading = await self._request(
                "POST", "/api/readMeter/lastNum", {"consNo": number}, encrypted=True
            )
        except SessionExpired:
            raise
        except PortalError:
            return {}
        return reading if isinstance(reading, dict) else {}

    async def monthly_meter_usage(self, number: str, year: int) -> list[dict]:
        """Read monthly amounts used as inputs for the cost estimate."""
        try:
            rows = await self.meter(
                "gasMonthConsumptionList",
                number,
                startTime=f"{year}-01-01 00:00:00",
                endTime=f"{year}-12-31 23:59:59",
            )
        except SessionExpired:
            raise
        except PortalError:
            return []
        return rows if isinstance(rows, list) else []

    async def meter(self, endpoint: str, number: str, **parameters: str) -> Any:
        """Read a bound meter through the authenticated business session."""
        return await self._request(
            "POST",
            f"/ncgasApi/nbMeter/{endpoint}",
            {"consNo": number, **parameters},
            meter=True,
        )
