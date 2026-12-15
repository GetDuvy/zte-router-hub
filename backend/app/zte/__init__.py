"""ZTE router protocol layer (auth, session lock, XML parser, tags, live/mock clients)."""

from app.zte.client import BaseZteClient, LiveZteClient

try:
    from app.zte.mock_client import MockZteClient
except ModuleNotFoundError:
    MockZteClient = None  # type: ignore[assignment,misc]

from app.zte.session import RouterSessionManager
from app.zte.tags import TAG_REGISTRY, get_tag, is_tag_supported, list_supported_modules

__all__ = [
    "BaseZteClient",
    "LiveZteClient",
    "MockZteClient",
    "RouterSessionManager",
    "TAG_REGISTRY",
    "get_tag",
    "is_tag_supported",
    "list_supported_modules",
]
