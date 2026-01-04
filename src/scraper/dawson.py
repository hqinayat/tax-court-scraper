"""
DAWSON Tax Court Scraper

Scrapes US Tax Court opinions from DAWSON (dawson.ustaxcourt.gov).

CRITICAL CONSTRAINT:
    DAWSON serves PDFs via temporary AWS S3 signed URLs that expire within minutes.
    These URLs are 1000+ characters long and cannot be stored for later use.
    All PDF downloads MUST happen immediately when the URL is obtained.
    Never store URLs for later retrieval - always download on first access.
"""

import re
import time
from dataclasses import dataclass
from datetime import date
from enum import Enum
from pathlib import Path
from typing import Optional

import httpx


class OpinionType(Enum):
    """
    Tax Court opinion types with their precedential weight.

    Higher weight = stronger precedential authority.
    """
    REGULAR = 5      # Full T.C. opinions (e.g., "164 T.C. 123")
    MEMORANDUM = 4   # T.C. Memo opinions (e.g., "T.C. Memo. 2025-52")
    SUMMARY = 2      # Summary opinions (e.g., "T.C. Summary 2025-10")
    BENCH = 1        # Oral bench opinions (no written citation)


@dataclass
class TaxCourtOpinion:
    """
    Represents a Tax Court opinion with its metadata.

    Note: We store document_id (a permanent 36-character UUID) instead of the
    PDF URL because DAWSON's AWS signed URLs expire within minutes.
    """
    docket_number: str
    document_id: str  # Permanent UUID (36 chars) - NOT the expiring URL
    citation: Optional[str]
    case_name: str
    date_filed: Optional[date]
    opinion_type: OpinionType
    judge: str
    pdf_path: Optional[Path]


class TaxCourtCitationParser:
    """
    Parses Tax Court citation formats.

    Supports:
        - Regular: "164 T.C. 123"
        - Memorandum: "T.C. Memo. 2025-52"
        - Summary: "T.C. Summary 2025-10"
    """

    # Pattern for regular T.C. citations: "164 T.C. 123"
    REGULAR_PATTERN = re.compile(r"(\d+)\s+T\.?C\.?\s+(\d+)")

    # Pattern for memorandum citations: "T.C. Memo. 2025-52"
    MEMO_PATTERN = re.compile(r"T\.?C\.?\s+Memo\.?\s+(\d{4})-(\d+)", re.IGNORECASE)

    # Pattern for summary citations: "T.C. Summary 2025-10"
    SUMMARY_PATTERN = re.compile(r"T\.?C\.?\s+Summary\s+(\d{4})-(\d+)", re.IGNORECASE)

    def parse(self, text: str) -> Optional[tuple[str, OpinionType]]:
        """
        Parse a citation string and return (normalized_citation, opinion_type).

        Args:
            text: Raw citation text to parse

        Returns:
            Tuple of (normalized citation string, OpinionType) or None if no match
        """
        # Try regular T.C. citation
        match = self.REGULAR_PATTERN.search(text)
        if match:
            volume, page = match.groups()
            return f"{volume} T.C. {page}", OpinionType.REGULAR

        # Try memorandum citation
        match = self.MEMO_PATTERN.search(text)
        if match:
            year, number = match.groups()
            return f"T.C. Memo. {year}-{number}", OpinionType.MEMORANDUM

        # Try summary citation
        match = self.SUMMARY_PATTERN.search(text)
        if match:
            year, number = match.groups()
            return f"T.C. Summary {year}-{number}", OpinionType.SUMMARY

        return None

    def extract_all(self, text: str) -> list[tuple[str, OpinionType]]:
        """
        Extract all citations from a block of text.

        Args:
            text: Text that may contain multiple citations

        Returns:
            List of (normalized citation, OpinionType) tuples
        """
        results = []

        for match in self.REGULAR_PATTERN.finditer(text):
            volume, page = match.groups()
            results.append((f"{volume} T.C. {page}", OpinionType.REGULAR))

        for match in self.MEMO_PATTERN.finditer(text):
            year, number = match.groups()
            results.append((f"T.C. Memo. {year}-{number}", OpinionType.MEMORANDUM))

        for match in self.SUMMARY_PATTERN.finditer(text):
            year, number = match.groups()
            results.append((f"T.C. Summary {year}-{number}", OpinionType.SUMMARY))

        return results


class DAWSONScraper:
    """
    Scraper for the DAWSON Tax Court system (dawson.ustaxcourt.gov).

    CRITICAL: DAWSON serves PDFs via temporary AWS S3 signed URLs.
    These URLs:
        - Are 1000+ characters long
        - Expire within MINUTES
        - Cannot be stored for later retrieval

    Therefore, download_opinion() MUST download the PDF immediately.
    Never store the URL - always download on first access.
    """

    BASE_URL = "https://public-api-blue.dawson.ustaxcourt.gov"
    REQUEST_DELAY = 1.5  # Seconds between requests (be polite)

    def __init__(self, download_dir: Optional[Path] = None):
        """
        Initialize the DAWSON scraper.

        Args:
            download_dir: Directory to save downloaded PDFs. Defaults to ./downloads
        """
        self.download_dir = download_dir or Path("./downloads")
        self.download_dir.mkdir(parents=True, exist_ok=True)

        self._last_request_time: Optional[float] = None
        self._client = httpx.Client(
            headers={
                "User-Agent": "TaxCourtScraper/1.0 (CourtListener; https://courtlistener.com)"
            },
            follow_redirects=True,
            timeout=30.0,
        )
        self._citation_parser = TaxCourtCitationParser()

    def _rate_limit(self) -> None:
        """Enforce delay between requests to be respectful to the server."""
        if self._last_request_time is not None:
            elapsed = time.time() - self._last_request_time
            if elapsed < self.REQUEST_DELAY:
                time.sleep(self.REQUEST_DELAY - elapsed)
        self._last_request_time = time.time()

    # Map OpinionType to DAWSON API type codes
    OPINION_TYPE_MAP = {
        OpinionType.REGULAR: "TCOP",
        OpinionType.MEMORANDUM: "MOP",
        OpinionType.SUMMARY: "SOP",
    }

    # Reverse map for parsing API responses
    API_TYPE_MAP = {
        "TCOP": OpinionType.REGULAR,
        "MOP": OpinionType.MEMORANDUM,
        "SOP": OpinionType.SUMMARY,
        "Memorandum": OpinionType.MEMORANDUM,
        "T.C.": OpinionType.REGULAR,
        "Summary": OpinionType.SUMMARY,
    }

    def _parse_opinion_from_api(self, data: dict) -> TaxCourtOpinion:
        """
        Parse a single opinion from API response data.

        Args:
            data: Dictionary containing opinion data from the API

        Returns:
            TaxCourtOpinion object
        """
        # Parse the date
        date_filed = None
        if data.get("filingDate"):
            try:
                date_filed = date.fromisoformat(data["filingDate"][:10])
            except (ValueError, TypeError):
                pass

        # Determine opinion type
        opinion_type_str = data.get("documentType", "")
        opinion_type = self.API_TYPE_MAP.get(opinion_type_str, OpinionType.MEMORANDUM)

        # Parse citation if available
        citation = None
        if data.get("citation"):
            parsed = self._citation_parser.parse(data["citation"])
            if parsed:
                citation, opinion_type = parsed

        return TaxCourtOpinion(
            docket_number=data.get("docketNumber", ""),
            document_id=data.get("docketEntryId", ""),
            citation=citation,
            case_name=data.get("caseName", data.get("caseCaption", "")),
            date_filed=date_filed,
            opinion_type=opinion_type,
            judge=data.get("judge", data.get("signedJudgeName", "")),
            pdf_path=None,
        )

    def search_opinions(
        self,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        opinion_type: Optional[OpinionType] = None,
        judge: Optional[str] = None,
    ) -> list[TaxCourtOpinion]:
        """
        Search for Tax Court opinions matching the given criteria.

        Args:
            start_date: Earliest filing date to include
            end_date: Latest filing date to include
            opinion_type: Filter by opinion type (REGULAR, MEMORANDUM, etc.)
            judge: Filter by judge name

        Returns:
            List of TaxCourtOpinion objects (without PDFs downloaded yet)
        """
        self._rate_limit()

        # Build opinion types list
        if opinion_type:
            api_type = self.OPINION_TYPE_MAP.get(opinion_type)
            opinion_types = api_type if api_type else "MOP,TCOP,SOP"
        else:
            opinion_types = "MOP,TCOP,SOP"

        # Build query parameters
        params = {"opinionTypes": opinion_types}

        if start_date:
            params["startDate"] = start_date.isoformat()
        if end_date:
            params["endDate"] = end_date.isoformat()
        if judge:
            params["judge"] = judge

        # Fetch search results
        url = f"{self.BASE_URL}/public-api/opinion-search"
        response = self._client.get(url, params=params)
        response.raise_for_status()

        # Parse results
        results = response.json()
        opinions = []

        # Handle both list response and paginated response
        items = results if isinstance(results, list) else results.get("results", results.get("opinions", []))

        for item in items:
            try:
                opinion = self._parse_opinion_from_api(item)
                opinions.append(opinion)
            except (KeyError, ValueError):
                continue

        return opinions

    def get_todays_opinions(self) -> list[TaxCourtOpinion]:
        """
        Get all opinions filed today.

        Returns:
            List of TaxCourtOpinion objects for today's opinions
        """
        self._rate_limit()

        url = f"{self.BASE_URL}/public-api/todays-opinions"
        response = self._client.get(url)
        response.raise_for_status()

        results = response.json()
        opinions = []

        # Handle both list response and nested response
        items = results if isinstance(results, list) else results.get("results", results.get("opinions", []))

        for item in items:
            try:
                opinion = self._parse_opinion_from_api(item)
                opinions.append(opinion)
            except (KeyError, ValueError):
                continue

        return opinions

    def get_document_url(self, docket_number: str, docket_entry_id: str) -> str:
        """
        Get the temporary download URL for a document.

        WARNING: The returned URL expires within MINUTES. You must download
        the document immediately after calling this method.

        Args:
            docket_number: The case docket number (e.g., "12345-21")
            docket_entry_id: The permanent document entry UUID

        Returns:
            Temporary AWS S3 signed URL (valid for only a few minutes)
        """
        self._rate_limit()

        url = f"{self.BASE_URL}/public-api/{docket_number}/{docket_entry_id}/public-document-download-url"
        response = self._client.get(url)
        response.raise_for_status()

        # API returns the temporary S3 URL
        data = response.json()
        if isinstance(data, str):
            return data
        return data.get("url", data.get("downloadUrl", ""))

    def download_opinion(self, opinion: TaxCourtOpinion) -> Path:
        """
        Download the PDF for an opinion IMMEDIATELY.

        CRITICAL: This method must download the PDF right away because DAWSON's
        AWS signed URLs expire within minutes. Never store the URL for later -
        always download on first access.

        The download flow:
            1. Get temporary URL from DAWSON (valid for ~minutes)
            2. Download PDF immediately
            3. Save to disk with permanent filename based on document_id
            4. Update opinion.pdf_path

        Args:
            opinion: The opinion to download

        Returns:
            Path to the downloaded PDF file

        Raises:
            httpx.HTTPError: If download fails
            ValueError: If document_id or docket_number is missing
        """
        if not opinion.document_id:
            raise ValueError("Cannot download opinion without document_id")
        if not opinion.docket_number:
            raise ValueError("Cannot download opinion without docket_number")

        # Step 1: Get temporary URL (expires in minutes!)
        temp_url = self.get_document_url(opinion.docket_number, opinion.document_id)

        # Step 2: Download IMMEDIATELY - URL will expire soon
        self._rate_limit()
        response = self._client.get(temp_url)
        response.raise_for_status()

        # Step 3: Save with permanent filename using document_id
        filename = f"{opinion.document_id}.pdf"
        pdf_path = self.download_dir / filename
        pdf_path.write_bytes(response.content)

        # Step 4: Update the opinion object
        opinion.pdf_path = pdf_path

        return pdf_path

    def close(self) -> None:
        """Close the HTTP client."""
        self._client.close()

    def __enter__(self) -> "DAWSONScraper":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
