"""Контракт клиента, который управляет Steam-аккаунтами и забирает раздачи."""

from abc import ABC, abstractmethod
from dataclasses import dataclass


class ClaimerError(Exception):
    """Клиент недоступен или вернул ошибку."""


@dataclass(frozen=True)
class ClaimResult:
    status: str  # "claimed", "already_owned" или "failed"
    error: str | None = None
    raw_response: str | None = None


@dataclass(frozen=True)
class AccountLiveStatus:
    asf_status: str
    required_input: str | None = None


class Claimer(ABC):
    @abstractmethod
    def ping(self) -> None:
        """Бросить ClaimerError, если клиент недоступен."""

    @abstractmethod
    def add_bot(self, bot_name: str, login: str, password: str) -> None: ...

    @abstractmethod
    def start_bot(self, bot_name: str) -> None: ...

    @abstractmethod
    def stop_bot(self, bot_name: str) -> None: ...

    @abstractmethod
    def delete_bot(self, bot_name: str) -> None:
        """Удалить бота. Если его уже нет, это не ошибка."""

    @abstractmethod
    def submit_input(self, bot_name: str, input_type: str, value: str) -> None:
        """Передать код или пароль. ValueError - значение некорректно или отклонено."""

    @abstractmethod
    def get_statuses(self) -> dict[str, AccountLiveStatus]: ...

    @abstractmethod
    def claim(self, bot_name: str, app_id: int, package_id: int | None) -> ClaimResult: ...
