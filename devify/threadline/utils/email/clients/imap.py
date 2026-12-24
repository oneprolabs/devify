"""
IMAP Client for connecting to and fetching emails from IMAP servers

Pure IMAP client without email parsing logic
"""

import imaplib
import logging
import re
import socket
import ssl
from typing import Dict, Generator

from billiard.exceptions import SoftTimeLimitExceeded
from django.utils.translation import gettext_lazy as _

logger = logging.getLogger(__name__)


def _strict_ssl_context() -> ssl.SSLContext:
    """The default: modern ciphers, verified certificate, checked hostname."""
    return ssl.create_default_context()


def _relaxed_ssl_context() -> ssl.SSLContext:
    """
    The same, minus OpenSSL's refusal to talk to dated servers.

    OpenSSL 3 defaults to security level 2, which rejects key exchange
    without forward secrecy. Some providers — 139.com among them — offer
    only plain-RSA suites over TLS 1.2 and no STARTTLS on 143, so the
    alternative to accepting that suite is sending the password in clear
    text. Level 1 takes the weaker suite while still verifying the
    certificate and the hostname.
    """
    context = ssl.create_default_context()
    try:
        context.set_ciphers("DEFAULT@SECLEVEL=1")
    except ssl.SSLError:  # pragma: no cover - depends on the OpenSSL build
        logger.warning("Could not lower the TLS security level")
    return context


class IMAPSyncError(Exception):
    """A sanitized synchronization failure, never raw IMAP payload."""


class IMAPConnectionLost(IMAPSyncError):
    pass


class IMAPClient:
    """
    Pure IMAP client for connecting to and fetching emails from IMAP servers.
    Handles only connection management and email retrieval, no parsing.
    """

    IMAP_SSL_DEFAULT_PORT = 993
    IMAP_DEFAULT_PORT = 143
    SOCKET_TIMEOUT = 20
    DEFAULT_EMAIL_FOLDER = 'INBOX'
    SEARCH_CRITERIA_UNSEEN = 'UNSEEN'
    SEARCH_CRITERIA_FROM = 'FROM'
    SEARCH_CRITERIA_SUBJECT = 'SUBJECT'
    SEARCH_CRITERIA_SINCE = 'SINCE'
    SEARCH_CRITERIA_ALL = 'ALL'
    FILTER_PREFIX_UNREAD = 'unread'
    FILTER_PREFIX_FROM = 'from:'
    FILTER_PREFIX_SUBJECT = 'subject:'
    FILTER_PREFIX_SINCE = 'since:'
    IMAP_DATE_FORMAT = '%d-%b-%Y'

    def __init__(
        self,
        imap_config: Dict,
        filter_config: Dict,
        user_context: str = None
    ):
        """
        Initialize IMAP client with configuration.

        Args:
            imap_config: IMAP connection configuration
            filter_config: Email filtering configuration
            user_context: User context for logging (e.g., "user@example.com"
                         or "User ID: 123")
        """
        self.imap_config = imap_config
        self.filter_config = filter_config
        self.user_context = user_context or "Unknown user"
        self._imap_client = None
        self._search_criteria = None

    @property
    def imap_client(self):
        """
        Get or initialize IMAP client connection.
        """
        if self._imap_client is None:
            self._imap_client = self._connect_and_login_imap()

        return self._imap_client

    def _connect_and_login_imap(self):
        """
        Internal method to connect and login to IMAP server.
        """
        # Validate required configuration before attempting connection
        username = self.imap_config.get('username')
        password = self.imap_config.get('password')

        if not self.imap_host:
            error_msg = (
                f"[{self.user_context}] IMAP configuration error: "
                f"'imap_host' is missing or empty. "
                f"Please configure your IMAP server address in Settings."
            )
            logger.error(error_msg)
            raise ValueError(error_msg)

        if not username:
            error_msg = (
                f"[{self.user_context}] IMAP configuration error: "
                f"'username' is missing or empty. "
                f"Please configure your IMAP username in Settings."
            )
            logger.error(error_msg)
            raise ValueError(error_msg)

        if not password:
            error_msg = (
                f"[{self.user_context}] IMAP configuration error: "
                f"'password' is missing or empty. "
                f"Please configure your IMAP password in Settings."
            )
            logger.error(error_msg)
            raise ValueError(error_msg)

        client = None
        try:
            logger.info(
                f"[{self.user_context}] Connecting to IMAP server: "
                f"{self.imap_host}:{self.imap_port} "
                f"(SSL: {self.use_ssl})"
            )
            client = (
                self._connect_ssl()
                if self.use_ssl
                else imaplib.IMAP4(
                    self.imap_host, self.imap_port,
                    timeout=self.SOCKET_TIMEOUT,
                )
            )

            logger.info(f"Attempting login as: {username}")
            client.login(username, password)

            logger.info(
                f"[{self.user_context}] Successfully connected "
                "to IMAP server: "
                f"{self.imap_host}:{self.imap_port}"
            )
            return client

        except SoftTimeLimitExceeded:
            if client is not None:
                try:
                    client.shutdown()
                except (OSError, imaplib.IMAP4.error):
                    pass
            raise
        except imaplib.IMAP4.error as e:
            raise ValueError(
                self._explain(
                    _("Signed in to %(host)s but the mailbox refused the "
                      "credentials.") % {"host": self.imap_host},
                    [
                        _("The username or the password is wrong."),
                        _("The provider wants an app-specific password or "
                          "authorisation code rather than the one you log "
                          "in to the website with."),
                        _("IMAP has not been switched on for this mailbox, "
                          "or the account is locked."),
                    ],
                    [
                        _("Check the username: most providers want the full "
                          "address, not the part before the @."),
                        _("Generate an authorisation code in the mailbox's "
                          "own settings and paste that as the password."),
                        _("Confirm IMAP is enabled in the provider's client "
                          "settings, then verify again."),
                    ],
                    detail=str(e),
                )
            ) from e

        except ssl.SSLError as e:
            # The server answered, but the two sides could not agree on how
            # to encrypt. That is a different problem from an unreachable
            # host, and the remedy is different too.
            raise ConnectionError(
                self._explain(
                    _("Reached %(host)s:%(port)s but could not establish an "
                      "encrypted connection.")
                    % {"host": self.imap_host, "port": self.imap_port},
                    [
                        _("The server only offers outdated encryption that "
                          "this client rejects by default."),
                        _("The port is right for the other mode: 993 is for "
                          "SSL, 143 is for plain or STARTTLS."),
                        _("The server's certificate does not match its "
                          "address, which a proxy in between can cause."),
                    ],
                    [
                        _("Try the other combination — SSL on port 993, or "
                          "SSL off on port 143."),
                        _("Confirm the server address against the "
                          "provider's own IMAP instructions."),
                        _("If this keeps happening, send us the server "
                          "address and we will look at it."),
                    ],
                    detail=str(e),
                )
            ) from e

        except (socket.timeout, TimeoutError) as e:
            raise ConnectionError(
                self._explain(
                    _("No answer from %(host)s:%(port)s before the attempt "
                      "timed out.")
                    % {"host": self.imap_host, "port": self.imap_port},
                    [
                        _("The server is slow or temporarily down."),
                        _("A firewall is dropping the connection instead of "
                          "refusing it."),
                    ],
                    [
                        _("Wait a moment and verify again."),
                        _("If the mailbox is on an internal network, it has "
                          "to be reachable from this service."),
                    ],
                    detail=str(e),
                )
            ) from e

        except (ConnectionRefusedError, socket.gaierror, OSError) as e:
            raise ConnectionError(
                self._explain(
                    _("Could not reach %(host)s:%(port)s at all.")
                    % {"host": self.imap_host, "port": self.imap_port},
                    [
                        _("The server address is misspelled, or that host "
                          "does not serve IMAP."),
                        _("The port is closed — most providers use 993 with "
                          "SSL, or 143 without."),
                        _("A firewall between this service and the mailbox "
                          "is blocking it."),
                    ],
                    [
                        _("Copy the server address and port from the "
                          "provider's IMAP instructions."),
                        _("Try 993 with SSL on; if that fails, 143 with SSL "
                          "off."),
                    ],
                    detail=str(e),
                )
            ) from e

        except Exception as e:
            # Anything the branches above did not name still gets the
            # mailbox and server attached before it travels on, so the log
            # says which connection failed.
            logger.error(
                f"[{self.user_context}] Unexpected error connecting to "
                f"{self.imap_host}:{self.imap_port}: {type(e).__name__}: {e}"
            )
            raise

    def _connect_ssl(self):
        """
        Connect with full-strength TLS, and only weaken it if the server
        leaves no choice.

        Almost every server negotiates the strict settings, and those keep
        them. Retrying with a lower security level is reserved for the ones
        that would otherwise fail outright, and it is logged so the weaker
        connection is never silent.
        """
        try:
            return imaplib.IMAP4_SSL(
                self.imap_host,
                self.imap_port,
                ssl_context=_strict_ssl_context(),
                timeout=self.SOCKET_TIMEOUT,
            )
        except ssl.SSLError as strict_error:
            logger.warning(
                f"[{self.user_context}] {self.imap_host} refused a modern "
                f"TLS handshake ({strict_error}); retrying with a lower "
                f"security level"
            )
            client = imaplib.IMAP4_SSL(
                self.imap_host,
                self.imap_port,
                ssl_context=_relaxed_ssl_context(),
                timeout=self.SOCKET_TIMEOUT,
            )
            logger.warning(
                f"[{self.user_context}] Connected to {self.imap_host} over "
                f"TLS without forward secrecy"
            )
            return client

    def _explain(self, symptom, causes, remedies, detail=""):
        """
        The shape every connection error takes: what happened, why it
        might have happened, and what to try. A raw exception string tells
        the reader nothing they can act on, so it goes last and only as
        supporting detail.
        """
        lines = [str(symptom), "", str(_("Possible causes:"))]
        lines += [f"  - {cause}" for cause in causes]
        lines += ["", str(_("What to try:"))]
        lines += [f"  - {remedy}" for remedy in remedies]
        if detail:
            lines += ["", f"{_('Technical detail')}: {detail}"]
        message = "\n".join(lines)
        logger.error(f"[{self.user_context}] {message}")
        return message

    def connect(self) -> bool:
        """
        Connect to IMAP server and login (for compatibility).
        """
        if self._imap_client is None:
            self._imap_client = self._connect_and_login_imap()
        return self._imap_client is not None

    def disconnect(self, abort=False):
        client, self._imap_client = self._imap_client, None
        if client is None:
            return
        try:
            if abort:
                # A partial literal cannot be drained safely using LOGOUT.
                client.shutdown()
            else:
                client.logout()
        except SoftTimeLimitExceeded:
            try:
                client.shutdown()
            except (OSError, imaplib.IMAP4.error):
                pass
            raise
        except Exception:
            logger.warning("IMAP connection cleanup failed")

    @property
    def imap_host(self) -> str:
        """
        Return IMAP host from configuration directly.
        """
        return self.imap_config.get('imap_host')

    @property
    def imap_port(self) -> int:
        """
        Get IMAP port from configuration.
        """
        return self.imap_config.get(
            'imap_ssl_port', self.IMAP_SSL_DEFAULT_PORT
        )

    @property
    def use_ssl(self) -> bool:
        """
        Determine if SSL should be used.
        """
        return (
            self.imap_port == self.IMAP_SSL_DEFAULT_PORT or
            self.imap_config.get('use_ssl', True)
        )

    @property
    def folder(self) -> str:
        """
        Get the email folder to scan.
        """
        return self.filter_config.get(
            'folder', self.imap_config.get('folder', self.DEFAULT_EMAIL_FOLDER)
        )

    @property
    def search_criteria(self) -> str:
        """
        Build IMAP search criteria based on filter configuration.
        """
        # Return immediately if already set (not None or empty)
        if self._search_criteria:
            return self._search_criteria

        filters = self.filter_config.get('filters', [])
        criteria = [
            c
            for f in filters
            for c in self._process_filter_item(f)
        ]

        subject_any = self.filter_config.get('subject_any') or []
        if subject_any:
            criteria.append(self._build_subject_any(subject_any))

        # Priority: use 'since' from config, then 'max_age_days'
        since_date = self.filter_config.get('since')
        if since_date:
            criteria.append(
                f'{self.SEARCH_CRITERIA_SINCE} "{since_date}"'
            )
        else:
            max_age_days = self.filter_config.get('max_age_days')
            if max_age_days:
                since_date = self._get_since_date(max_age_days)
                criteria.append(
                    f'{self.SEARCH_CRITERIA_SINCE} "{since_date}"'
                )

        self._search_criteria = (
            ' '.join(criteria) if criteria else self.SEARCH_CRITERIA_ALL
        )
        return self._search_criteria

    @staticmethod
    def _build_subject_any(terms: list) -> str:
        """
        Match a subject against any of several words.

        IMAP joins criteria with AND, so listing the words plainly would
        demand a subject containing all of them and match nothing. OR is
        binary and goes in front, which is why N words need N-1 of them
        nested.
        """
        clauses = [f'SUBJECT "{term}"' for term in terms if term]
        if not clauses:
            return ''

        expression = clauses[-1]
        for clause in reversed(clauses[:-1]):
            expression = f'OR {clause} {expression}'
        return expression

    def _process_filter_item(self, filter_item: str) -> list:
        """
        Process individual filter item.
        """
        criteria = []
        if filter_item.startswith(self.FILTER_PREFIX_UNREAD):
            criteria.append(self.SEARCH_CRITERIA_UNSEEN)
        elif filter_item.startswith(self.FILTER_PREFIX_FROM):
            sender = filter_item.split(':', 1)[1]
            criteria.append(f'{self.SEARCH_CRITERIA_FROM} "{sender}"')
        elif filter_item.startswith(self.FILTER_PREFIX_SUBJECT):
            subject = filter_item.split(':', 1)[1]
            criteria.append(f'{self.SEARCH_CRITERIA_SUBJECT} "{subject}"')
        elif filter_item.startswith(self.FILTER_PREFIX_SINCE):
            date = filter_item.split(':', 1)[1]
            criteria.append(f'{self.SEARCH_CRITERIA_SINCE} "{date}"')
        return criteria

    def _get_since_date(self, max_age_days: int) -> str:
        """
        Get since date string for IMAP search.
        """
        from datetime import datetime, timedelta
        since_date = (
            datetime.now() - timedelta(days=max_age_days)
        ).strftime(self.IMAP_DATE_FORMAT)
        return since_date

    def _delete_email(self, message_number):
        """
        Delete email from IMAP server after fetching

        Args:
            message_number: IMAP message number to delete
        """
        try:
            self.imap_client.store(
                message_number,
                '+FLAGS',
                '\\Deleted'
            )

            self.imap_client.expunge()

            logger.info(
                f"[{self.user_context}] Deleted email {message_number} "
                f"from server"
            )
        except SoftTimeLimitExceeded:
            raise
        except Exception as e:
            logger.error(
                f"[{self.user_context}] Failed to delete email "
                f"{message_number}: {e}"
            )

    def select_mailbox(self):
        status, _ = self.imap_client.select(
            self.folder, readonly=not self.imap_config.get(
                "delete_after_fetch", False
            )
        )
        if status != "OK":
            raise IMAPSyncError("IMAP mailbox selection failed")

    def _search(self, uid=False):
        criteria = self.search_criteria
        charset = None
        if any(ord(char) > 127 for char in criteria):
            criteria = criteria.encode("utf-8")
            charset = "UTF-8"
        if uid:
            args = ("CHARSET", charset, criteria) if charset else (criteria,)
            status, numbers = self.imap_client.uid("SEARCH", *args)
        else:
            status, numbers = self.imap_client.search(charset, criteria)
        if status != "OK" or not numbers or numbers[0] is None:
            # A rejected filter must not turn into a full-mailbox download.
            raise IMAPSyncError("IMAP search failed")
        return numbers[0].split()

    def uidvalidity(self):
        _, values = self.imap_client.response("UIDVALIDITY")
        if not values or values[0] is None:
            raise IMAPSyncError("IMAP UIDVALIDITY unavailable")
        try:
            value = int(values[0])
        except (ValueError, TypeError):
            raise IMAPSyncError("IMAP UIDVALIDITY invalid") from None
        if not 0 < value <= 0xffffffff:
            raise IMAPSyncError("IMAP UIDVALIDITY invalid")
        return value

    def search_uids(self):
        try:
            numbers = sorted({int(uid) for uid in self._search(uid=True)})
        except (ValueError, TypeError):
            raise IMAPSyncError("IMAP search returned invalid UIDs") from None
        if any(not 0 < uid <= 0xffffffff for uid in numbers):
            raise IMAPSyncError("IMAP search returned invalid UIDs")
        return numbers

    def fetch_uid(self, uid, header=False):
        section = "HEADER" if header else ""
        try:
            status, data = self.imap_client.uid(
                "FETCH", str(uid), f"(UID BODY.PEEK[{section}])"
            )
            if status != "OK":
                raise IMAPSyncError("IMAP message fetch rejected")
            data = data or []
            for index, item in enumerate(data):
                if isinstance(item, tuple) and len(item) == 2:
                    envelope = item[0]
                    # Some servers send the UID after the literal.
                    if (
                        index + 1 < len(data)
                        and isinstance(data[index + 1], bytes)
                        and data[index + 1].startswith(b" ")
                    ):
                        envelope += b" " + data[index + 1]
                    match = re.search(rb"\bUID (\d+)\b", envelope)
                    if match and int(match.group(1)) == uid:
                        if isinstance(item[1], bytes):
                            return item[1]
            raise IMAPConnectionLost("IMAP incomplete fetch response")
        except SoftTimeLimitExceeded:
            self.disconnect(abort=True)
            raise
        except (imaplib.IMAP4.abort, OSError, IMAPConnectionLost):
            self.disconnect(abort=True)
            raise IMAPConnectionLost(
                "IMAP connection lost during fetch"
            ) from None
        except imaplib.IMAP4.error:
            self.disconnect(abort=True)
            raise IMAPConnectionLost(
                "IMAP command failed during fetch"
            ) from None

    def delete_uid(self, uid):
        """Honor the existing setting only after a durable save."""
        status, _ = self.imap_client.uid(
            "STORE", str(uid), "+FLAGS.SILENT", "\\Deleted"
        )
        if status != "OK":
            raise IMAPSyncError("IMAP deletion rejected")
        if "UIDPLUS" in self.imap_client.capabilities:
            status, _ = self.imap_client.uid("EXPUNGE", str(uid))
        # Without UIDPLUS, leave the exact UID marked deleted. A global
        # EXPUNGE could permanently remove unrelated messages.
        if status != "OK":
            raise IMAPSyncError("IMAP deletion rejected")

    def scan_emails(self) -> Generator[bytes, None, None]:
        """Legacy caller: stop immediately when the protocol is interrupted."""
        abort = True
        try:
            self.select_mailbox()
            for message_number in self._search():
                status, data = self.imap_client.fetch(
                    message_number, "(BODY.PEEK[])"
                )
                if (
                    status != "OK" or not data
                    or not isinstance(data[0], tuple)
                ):
                    raise IMAPSyncError("IMAP message fetch rejected")
                yield data[0][1]
                if self.imap_config.get("delete_after_fetch", False):
                    self._delete_email(message_number)
            abort = False
        except SoftTimeLimitExceeded:
            raise
        except (imaplib.IMAP4.error, OSError):
            raise IMAPSyncError("IMAP connection lost during fetch") from None
        finally:
            self.disconnect(abort=abort)

    def __enter__(self):
        """
        Context manager entry.
        """
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """
        Context manager exit.
        """
        self.disconnect()
