"""Source keys for portable chat archives; clients choose stable slugs."""

CHAT_PLATFORM_PATTERN = r"\A[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*\Z"
CHAT_PLATFORM_MAX_LENGTH = 20
RESERVED_UPLOAD_PLATFORMS = frozenset({"email"})
