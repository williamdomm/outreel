"""Read a lead's public website (FR-A2): title, description, products, photos and a mailbox.

One page is read per lead, the website it was imported with, through the guarded fetcher of
`outreel_studio.webpage` (public addresses only, size limits, no cookies) with ``robots.txt``
honoured. No LLM is involved. Text from the page is cut short and stripped of control
characters, and email addresses are removed from the copy: the only address kept is a business
mailbox (`pick_email`), never one that looks like a person's.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Iterable
from itertools import islice

import httpx2
from pydantic import EmailStr, TypeAdapter

from outreel_studio.webpage import MAX_CANDIDATES, PageProduct, TemporaryFetchError, fetch_page

from .leads import SiteData, SiteProduct, ascii_domain

logger = logging.getLogger(__name__)

MAX_TEXT = 4_000
"""Most characters of body text stored per lead (about 1k tokens)."""
MAX_PRODUCTS = 20
"""Most products stored per lead."""
MAX_URL = 2_000
"""Longer photo URLs are dropped."""

ROLE_MAILBOXES = frozenset(
    {
        "business",
        "care",
        "contact",
        "customercare",
        "customerservice",
        "enquiries",
        "hello",
        "help",
        "hi",
        "info",
        "inquiries",
        "mail",
        "marketing",
        "office",
        "orders",
        "partnerships",
        "press",
        "sales",
        "service",
        "shop",
        "store",
        "support",
        "team",
        "wholesale",
    }
)
"""Mailbox names that belong to a business rather than to a person."""

NAME_SUFFIXES = ROLE_MAILBOXES | {"official", "online"}
"""What may follow the business name in a mailbox, as in ``acmeshop@``."""

_EMAIL_ADAPTER: TypeAdapter[str] = TypeAdapter(EmailStr)
_SURROGATE = re.compile(r"[\ud800-\udfff]")
_ADDRESS = re.compile(r"[\w.%+-]{1,64}@[\w.-]{0,252}\w")


def clean_line(text: str, limit: int) -> str:
    """Puts web text on one line without control characters, cut to ``limit`` characters.

    Halves of a broken surrogate pair go too: they cannot be stored or printed as UTF-8.
    """
    spaced = " ".join(text.split())
    kept = "".join(c for c in spaced if unicodedata.category(c) not in {"Cc", "Cf", "Cs"})
    return " ".join(kept.split())[:limit]


def clean_copy(text: str, limit: int) -> str:
    """As `clean_line`, with every email address replaced by ``[email]``."""
    return _ADDRESS.sub("[email]", clean_line(text, len(text)))[:limit]


def _clean_text(text: str) -> str:
    """Body text without control characters or email addresses, cut to `MAX_TEXT`."""
    lines = (clean_copy(line, MAX_TEXT) for line in text.splitlines())
    return "\n".join(line for line in lines if line)[:MAX_TEXT]


def pick_email(emails: Iterable[str], domain: str) -> str | None:
    """Picks the public business mailbox of a website.

    Accepted are a role mailbox (`ROLE_MAILBOXES`, such as ``info@``) at the lead's own
    domain, then a mailbox there or at another provider that is the business name, alone or
    followed by one of `NAME_SUFFIXES` (such as ``acmeshop@mail.example`` for
    ``acme.example``). Any other address may be a person's or
    another company's and is left out.

    Args:
        emails: Addresses shown on the page, best first.
        domain: The lead's normalised domain.

    Returns:
        The mailbox, or ``None``.
    """
    home = domain
    if domain.count(".") > 1:  # info@acme.example is also the mailbox of shop.acme.example
        home = domain.removeprefix("shop.").removeprefix("store.")
    brand = re.sub(r"[^a-z0-9]", "", home.split(".")[0])
    named: str | None = None
    for candidate in emails:
        try:
            email = _EMAIL_ADAPTER.validate_python(candidate).lower()
            mailbox, _, host = email.rpartition("@")
            host = ascii_domain(host)
        except ValueError:
            continue
        own = host == home or host.endswith(f".{home}")
        if own and mailbox.split("+")[0] in ROLE_MAILBOXES:
            return email
        name = re.sub(r"[^a-z0-9]", "", mailbox)
        if (
            named is None
            and len(brand) >= 4
            and name.startswith(brand)
            and name.removeprefix(brand) in {"", *NAME_SUFFIXES}
        ):
            named = email
    return named


def _photos(urls: Iterable[str]) -> list[str]:
    """The first `MAX_CANDIDATES` photo URLs of sane length and without broken characters."""
    usable = (url for url in urls if len(url) <= MAX_URL and not _SURROGATE.search(url))
    return list(islice(usable, MAX_CANDIDATES))


def _product(product: PageProduct) -> SiteProduct:
    """A page's product with every field cleaned and cut."""
    return SiteProduct(
        name=clean_copy(product.name, 200),
        description=clean_copy(product.description, 500),
        brand=clean_copy(product.brand, 100),
        price=clean_copy(product.price, 50),
        image_urls=_photos(product.image_urls),
    )


def read_site(website: str, domain: str, client: httpx2.Client) -> SiteData:
    """Reads a lead's website.

    A website without a scheme is tried with ``https`` first and then with ``http``.

    Args:
        website: The website as imported.
        domain: Its normalised domain.
        client: Client from `outreel_studio.webpage.open_client` with ``honour_robots=True``.

    Returns:
        What the page says.

    Raises:
        outreel_studio.webpage.TemporaryFetchError: The site cannot be reached now.
        outreel_studio.webpage.FetchError: The page is refused (``robots.txt``, not a public
            address), missing or not HTML.
    """
    if "://" in website:
        page = fetch_page(website, client)
    else:
        try:
            page = fetch_page(f"https://{website}", client)
        except TemporaryFetchError as exc:
            logger.info("%s; trying http", exc)
            page = fetch_page(f"http://{website}", client)
    products = [_product(product) for product in page.products[:MAX_PRODUCTS]]
    return SiteData(
        url=clean_line(page.url, MAX_URL),
        title=clean_copy(page.title, 300),
        description=clean_copy(page.description, 1000),
        text=_clean_text(page.body),
        products=[product for product in products if product.name],
        image_urls=_photos(page.image_urls),
        email=pick_email(page.emails, domain),
    )
