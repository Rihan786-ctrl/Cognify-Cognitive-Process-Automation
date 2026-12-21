from dataclasses import dataclass
from typing import Any

import requests

from frontend.config import API_BASE_URL


@dataclass(frozen=True)
class APIResult:
    success: bool
    data: Any = None
    error: str | None = None
    status_code: int | None = None


class CognifyAPI:
    def __init__(self, token: str | None = None) -> None:
        self.base_url = API_BASE_URL
        self.token = token

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _request(self, method: str, endpoint: str, **kwargs: Any) -> APIResult:
        custom_headers = kwargs.pop("headers", {})
        headers = {**self._headers(), **custom_headers}
        try:
            response = requests.request(
                method=method,
                url=f"{self.base_url}{endpoint}",
                headers=headers,
                timeout=20,
                **kwargs,
            )
        except requests.exceptions.Timeout:
            return APIResult(
                success=False,
                error="The backend request timed out. Please try again.",
            )
        except requests.exceptions.ConnectionError:
            return APIResult(
                success=False,
                error="Cannot connect to Cognify. Check that the backend is running.",
            )
        except requests.exceptions.RequestException:
            return APIResult(
                success=False,
                error="An API communication error occurred. Please try again.",
            )

        if response.status_code >= 400:
            try:
                body = response.json()
            except ValueError:
                body = None
            return APIResult(
                success=False,
                error=_error_message(body),
                status_code=response.status_code,
            )

        if response.status_code == 204:
            return APIResult(success=True, status_code=response.status_code)
        try:
            data = response.json()
        except ValueError:
            return APIResult(
                success=False,
                error="The backend returned an invalid response.",
                status_code=response.status_code,
            )
        return APIResult(
            success=True,
            data=data,
            status_code=response.status_code,
        )

    def register(self, name: str, email: str, password: str) -> APIResult:
        return self._request(
            "POST",
            "/auth/register",
            json={"name": name, "email": email, "password": password},
        )

    def login(self, email: str, password: str) -> APIResult:
        return self._request(
            "POST",
            "/auth/token",
            data={"username": email, "password": password},
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )

    def get_profile(self) -> APIResult:
        return self._request("GET", "/auth/me")

    def send_message(
        self,
        message: str,
        conversation_id: str | None = None,
    ) -> APIResult:
        payload: dict[str, str] = {"message": message}
        if conversation_id is not None:
            payload["conversation_id"] = conversation_id
        return self._request("POST", "/chat", json=payload)

    def get_tickets(self) -> APIResult:
        return self._request("GET", "/tickets")

    def get_my_tickets(self) -> APIResult:
        return self._request("GET", "/customers/me/tickets")

    def get_conversations(
        self,
        *,
        offset: int = 0,
        limit: int = 100,
    ) -> APIResult:
        return self._request(
            "GET",
            "/conversations",
            params={"offset": offset, "limit": limit},
        )

    def get_conversation(self, conversation_id: str) -> APIResult:
        return self._request("GET", f"/conversations/{conversation_id}")


def _error_message(body: Any) -> str:
    if isinstance(body, dict):
        detail = body.get("detail")
        if isinstance(detail, str):
            return detail
        if isinstance(detail, list):
            messages = [
                item.get("msg")
                for item in detail
                if isinstance(item, dict) and isinstance(item.get("msg"), str)
            ]
            if messages:
                return "; ".join(messages)
    return "The backend could not complete the request."
