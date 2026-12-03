import asyncio
import csv
import lzma
import re
import zipfile
import zlib
from collections import Counter
from datetime import date
from io import BytesIO, StringIO
from pathlib import PurePosixPath
from urllib.parse import quote

import httpx

BASE_URL = "https://api.partner.market.yandex.ru"
REPORT_KINDS = frozenset(
    {"united-orders", "united-marketplace-services", "goods-realization"}
)

# The realization reference lists these document columns more than once. They
# aren't used for finance; if repeated, omit them rather than overwrite values.
_REALIZATION_DOCUMENT_COLUMNS = {
    "UPD_STATUS",
    "UPD_DATE",
    "UPD_NUMBER",
    "UKD_STATUS",
    "UKD_DATE",
    "UKD_NUMBER",
    "REDEEMED_PRICE",
}


class YandexMarketReportError(Exception):
    """A report request, generation, or import failed."""

    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class MarketFinanceClient:
    def __init__(self, api_key: str):
        self._api_key = api_key

    async def start_report(
        self,
        kind: str,
        business_id: int,
        campaign_id: int,
        date_from: date,
        date_to: date,
    ) -> str:
        _check_kind(kind)
        if business_id <= 0 or campaign_id <= 0:
            raise ValueError("business_id and campaign_id must be positive")
        if date_from > date_to:
            raise ValueError("date_from must not be after date_to")

        if kind == "goods-realization":
            body = {
                "campaignId": campaign_id,
                "year": date_from.year,
                "month": date_from.month,
            }
        else:
            body = {
                "businessId": business_id,
                "campaignIds": [campaign_id],
                "dateFrom": date_from.isoformat(),
                "dateTo": date_to.isoformat(),
            }
        async with httpx.AsyncClient(timeout=30.0) as client:
            result = await self._api_result(
                client,
                "POST",
                f"/v2/reports/{kind}/generate",
                params={"format": "CSV"},
                json=body,
            )
        report_id = result.get("reportId")
        if (
            not isinstance(report_id, str)
            or not report_id.strip()
            or len(report_id) > 255
        ):
            raise YandexMarketReportError("Market returned an invalid reportId")
        return report_id

    async def read_report(
        self, report_id: str, kind: str
    ) -> dict[str, list[dict[str, str]]] | None:
        """Poll once: None is pending; {} is an explicit terminal NO_DATA."""
        _check_kind(kind)
        if not report_id.strip() or len(report_id) > 255 or report_id in {".", ".."}:
            raise ValueError("Invalid report_id")
        async with httpx.AsyncClient(timeout=30.0) as client:
            result = await self._api_result(
                client, "GET", f"/v2/reports/info/{quote(report_id, safe='')}"
            )

        status, sub_status = result.get("status"), result.get("subStatus")
        if status in ("PENDING", "PROCESSING") and sub_status in (None, "NO_DATA"):
            return None
        if status in ("DONE", "FAILED") and sub_status == "NO_DATA":
            return {}
        if status != "DONE" or sub_status is not None:
            raise YandexMarketReportError(
                f"Market report not available (status={status!r}, subStatus={sub_status!r})"
            )

        link = result.get("file")
        if not isinstance(link, str):
            raise YandexMarketReportError("Ready Market report has no download URL")
        content = await _download(link)
        return await asyncio.to_thread(_parse_archive, content, kind)

    async def _api_result(
        self, client: httpx.AsyncClient, method: str, path: str, **kwargs
    ) -> dict:
        response = await _request(
            client,
            method,
            f"{BASE_URL}{path}",
            headers={"Api-Key": self._api_key},
            **kwargs,
        )
        _require_success(response)
        try:
            payload = response.json()
        except ValueError:
            raise YandexMarketReportError(
                "Market returned invalid JSON", status_code=response.status_code
            ) from None
        if (
            not isinstance(payload, dict)
            or payload.get("status") != "OK"
            or not isinstance(payload.get("result"), dict)
        ):
            raise YandexMarketReportError(
                "Market returned an invalid or unsuccessful response",
                status_code=response.status_code,
            )
        return payload["result"]


def _check_kind(kind: str) -> None:
    if kind not in REPORT_KINDS:
        raise ValueError(f"Unsupported Market report kind: {kind!r}")


async def _request(
    client: httpx.AsyncClient, method: str, url: str | httpx.URL, **kwargs
) -> httpx.Response:
    try:
        return await client.request(method, url, follow_redirects=False, **kwargs)
    except (httpx.RequestError, httpx.InvalidURL) as exc:
        # Do not log request headers or signed URLs, including in chained errors.
        raise YandexMarketReportError(
            f"Market report request failed: {type(exc).__name__}"
        ) from None


def _require_success(response: httpx.Response) -> None:
    if not response.is_success:
        raise YandexMarketReportError(
            f"Market report request returned HTTP {response.status_code}",
            status_code=response.status_code,
        )


async def _download(link: str) -> bytes:
    try:
        url = httpx.URL(link)
        # Use a separate client: no Partner API key, headers, or cookies.
        async with httpx.AsyncClient(timeout=30.0) as client:
            for _ in range(6):
                if url.scheme != "https" or not url.host or url.userinfo:
                    raise YandexMarketReportError(
                        "Market report download requires an HTTPS URL"
                    )
                response = await _request(client, "GET", url)
                if response.has_redirect_location:
                    url = url.join(response.headers["location"])
                    continue
                _require_success(response)
                return response.content
    except (httpx.InvalidURL, UnicodeError):
        raise YandexMarketReportError(
            "Market report download has an invalid URL"
        ) from None
    raise YandexMarketReportError("Too many Market report download redirects")


def _parse_archive(content: bytes, kind: str) -> dict[str, list[dict[str, str]]]:
    sheets = {}
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            if (
                sum(entry.file_size for entry in entries) > 128 * 1024 * 1024
                or len(entries) > 512
            ):
                raise YandexMarketReportError(
                    "Market report archive is too large; request a shorter period"
                )
            for entry in entries:
                path = PurePosixPath(entry.filename)
                if entry.is_dir() or path.suffix.lower() != ".csv":
                    continue
                if path.stem in sheets:
                    raise YandexMarketReportError(f"Duplicate CSV sheet: {path.stem}")
                sheets[path.stem] = _parse_csv(
                    archive.read(entry).decode("utf-8-sig"), path.stem, kind
                )
    except (
        zipfile.BadZipFile,
        UnicodeError,
        csv.Error,
        RuntimeError,
        OSError,
        EOFError,
        zlib.error,
        lzma.LZMAError,
    ) as exc:
        raise YandexMarketReportError(
            f"Invalid Market CSV archive: {type(exc).__name__}"
        ) from None
    if not sheets:
        raise YandexMarketReportError("Market report archive has no CSV sheets")
    return sheets


def _parse_csv(text: str, sheet: str, kind: str) -> list[dict[str, str]]:
    # The reference specifies column names, not a delimiter; detect it from
    # the header, never from amounts or quoted product names in data rows.
    first_line = next((line for line in StringIO(text) if line.strip()), "")
    delimiter = max((",", ";", "\t"), key=first_line.count)
    reader = csv.reader(StringIO(text, newline=""), delimiter=delimiter, strict=True)
    header = [column.strip() for column in next((line for line in reader if line), [])]
    duplicates = {column for column, count in Counter(header).items() if count > 1}
    allowed = _REALIZATION_DOCUMENT_COLUMNS if kind == "goods-realization" else set()
    if (
        not header
        or any(not re.fullmatch(r"[A-Z][A-Z0-9_]*", col) for col in header)
        or duplicates - allowed
    ):
        raise YandexMarketReportError(f"Invalid CSV header in {sheet}")
    rows = []
    for line in reader:
        if not line:
            continue
        if len(line) != len(header):
            raise YandexMarketReportError(
                f"Wrong CSV row width in {sheet} at line {reader.line_num}"
            )
        rows.append(
            {
                col: value
                for col, value in zip(header, line, strict=True)
                if col not in duplicates
            }
        )
    return rows
