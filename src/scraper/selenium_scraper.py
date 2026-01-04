"""
Selenium-based DAWSON Tax Court Scraper

Uses Selenium WebDriver to interact with DAWSON's JavaScript-heavy interface.

CRITICAL CONSTRAINT:
    DAWSON serves PDFs via temporary AWS S3 signed URLs that expire within minutes.
    All PDF downloads MUST happen immediately when the URL is obtained.
    Never store URLs for later retrieval - always download on first access.
"""

import time
from datetime import date
from pathlib import Path
from typing import Optional

import httpx
from selenium import webdriver
from selenium.common.exceptions import (
    NoSuchElementException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

from .dawson import OpinionType, TaxCourtOpinion


class DAWSONSeleniumScraper:
    """
    Selenium-based scraper for DAWSON Tax Court system.

    Uses a real browser to handle DAWSON's JavaScript-heavy interface.

    CRITICAL: DAWSON serves PDFs via temporary AWS S3 signed URLs.
    These URLs:
        - Are 1000+ characters long
        - Expire within MINUTES
        - Cannot be stored for later retrieval

    Therefore, download_opinion() MUST download the PDF immediately.
    Never store the URL - always download on first access.
    """

    BASE_URL = "https://dawson.ustaxcourt.gov"
    REQUEST_DELAY = 1.5  # Seconds between actions (be polite)
    PAGE_LOAD_TIMEOUT = 30  # Seconds to wait for page loads

    def __init__(
        self,
        headless: bool = True,
        download_dir: str = "./downloads",
    ):
        """
        Initialize the Selenium-based DAWSON scraper.

        Args:
            headless: Run browser in headless mode (no visible window)
            download_dir: Directory to save downloaded PDFs
        """
        self.download_dir = Path(download_dir)
        self.download_dir.mkdir(parents=True, exist_ok=True)

        self._headless = headless
        self._driver: Optional[webdriver.Chrome] = None
        self._http_client = httpx.Client(
            headers={
                "User-Agent": "TaxCourtScraper/1.0 (CourtListener; https://courtlistener.com)"
            },
            follow_redirects=True,
            timeout=60.0,
        )
        self._last_action_time: Optional[float] = None

    def _init_driver(self) -> webdriver.Chrome:
        """Initialize the Chrome WebDriver with appropriate options."""
        if self._driver is not None:
            return self._driver

        options = Options()

        if self._headless:
            options.add_argument("--headless=new")

        # Standard options for stability
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-dev-shm-usage")
        options.add_argument("--disable-gpu")
        options.add_argument("--window-size=1920,1080")

        # Set a realistic user agent
        options.add_argument(
            "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )

        # Disable automation flags to appear more like a regular browser
        options.add_experimental_option("excludeSwitches", ["enable-automation"])
        options.add_experimental_option("useAutomationExtension", False)

        try:
            service = Service(ChromeDriverManager().install())
            self._driver = webdriver.Chrome(service=service, options=options)
            self._driver.set_page_load_timeout(self.PAGE_LOAD_TIMEOUT)
        except WebDriverException as e:
            raise RuntimeError(f"Failed to initialize Chrome WebDriver: {e}") from e

        return self._driver

    def _rate_limit(self) -> None:
        """Enforce delay between actions to be respectful to the server."""
        if self._last_action_time is not None:
            elapsed = time.time() - self._last_action_time
            if elapsed < self.REQUEST_DELAY:
                time.sleep(self.REQUEST_DELAY - elapsed)
        self._last_action_time = time.time()

    def _wait_for_element(
        self,
        by: By,
        value: str,
        timeout: int = 10,
        clickable: bool = False,
    ):
        """
        Wait for an element to be present or clickable.

        Args:
            by: Selenium By locator type
            value: Locator value
            timeout: Maximum seconds to wait
            clickable: If True, wait for element to be clickable

        Returns:
            The located WebElement

        Raises:
            TimeoutException: If element not found within timeout
        """
        driver = self._init_driver()
        wait = WebDriverWait(driver, timeout)

        if clickable:
            condition = EC.element_to_be_clickable((by, value))
        else:
            condition = EC.presence_of_element_located((by, value))

        return wait.until(condition)

    def search_opinions(
        self,
        start_date: date,
        end_date: Optional[date] = None,
        opinion_type: Optional[OpinionType] = None,
    ) -> list[TaxCourtOpinion]:
        """
        Search for Tax Court opinions within a date range.

        Args:
            start_date: Earliest filing date to include
            end_date: Latest filing date (defaults to start_date for single day)
            opinion_type: Filter by opinion type (REGULAR, MEMORANDUM, etc.)

        Returns:
            List of TaxCourtOpinion objects (PDFs not yet downloaded)

        Raises:
            TimeoutException: If page elements don't load
            WebDriverException: If browser interaction fails
        """
        if end_date is None:
            end_date = start_date

        driver = self._init_driver()
        self._rate_limit()

        opinions: list[TaxCourtOpinion] = []

        try:
            # Navigate to DAWSON's opinion search page
            driver.get(f"{self.BASE_URL}/public-search/opinion")
            self._rate_limit()

            # Wait for the search form to load
            self._wait_for_element(By.CSS_SELECTOR, "form, [data-testid='search-form']")

            # TODO: Implement actual form interaction
            # This will involve:
            # 1. Finding and filling date inputs
            # 2. Selecting opinion type if specified
            # 3. Submitting the search
            # 4. Parsing results table
            # 5. Extracting document IDs and metadata

            # Example of what the parsing would look like:
            # results = driver.find_elements(By.CSS_SELECTOR, ".opinion-result")
            # for result in results:
            #     opinion = self._parse_result_row(result)
            #     opinions.append(opinion)

            raise NotImplementedError(
                "DAWSON search form interaction not yet implemented. "
                "Requires analysis of actual DAWSON page structure."
            )

        except TimeoutException as e:
            raise TimeoutException(
                f"Timed out waiting for DAWSON search page to load: {e}"
            ) from e
        except NoSuchElementException as e:
            raise NoSuchElementException(
                f"Required element not found on DAWSON page: {e}"
            ) from e

        return opinions

    def _extract_pdf_url(self, opinion: TaxCourtOpinion) -> str:
        """
        Navigate to opinion page and extract the temporary PDF URL.

        WARNING: The returned URL expires within MINUTES. Download immediately!

        Args:
            opinion: Opinion with document_id to look up

        Returns:
            Temporary AWS S3 signed URL for the PDF

        Raises:
            ValueError: If PDF link cannot be found
            TimeoutException: If page doesn't load
        """
        driver = self._init_driver()
        self._rate_limit()

        try:
            # Navigate to the document page
            doc_url = f"{self.BASE_URL}/case-detail/{opinion.docket_number}"
            driver.get(doc_url)
            self._rate_limit()

            # Wait for document links to load
            self._wait_for_element(By.CSS_SELECTOR, "a[href*='.pdf'], .document-link")

            # TODO: Find the specific document by document_id and extract URL
            # The URL will be a temporary AWS S3 signed URL like:
            # https://s3.amazonaws.com/ustc-documents/...?X-Amz-...

            raise NotImplementedError(
                "PDF URL extraction not yet implemented. "
                "Requires analysis of actual DAWSON document page structure."
            )

        except TimeoutException as e:
            raise TimeoutException(
                f"Timed out waiting for document page to load: {e}"
            ) from e
        except NoSuchElementException as e:
            raise ValueError(
                f"Could not find PDF link for document {opinion.document_id}: {e}"
            ) from e

    def download_opinion(self, opinion: TaxCourtOpinion) -> Path:
        """
        Download the PDF for an opinion IMMEDIATELY.

        CRITICAL: This method must download the PDF right away because DAWSON's
        AWS signed URLs expire within minutes. Never store the URL for later -
        always download on first access.

        The download flow:
            1. Navigate to document page in browser
            2. Extract temporary PDF URL (valid for ~minutes)
            3. Download PDF immediately via HTTP client
            4. Save to disk with permanent filename based on document_id
            5. Update opinion.pdf_path

        Args:
            opinion: The opinion to download

        Returns:
            Path to the downloaded PDF file

        Raises:
            ValueError: If document_id is missing or PDF link not found
            httpx.HTTPError: If download fails
            TimeoutException: If page doesn't load
        """
        if not opinion.document_id:
            raise ValueError("Cannot download opinion without document_id")

        # Step 1 & 2: Get temporary URL (expires in minutes!)
        temp_url = self._extract_pdf_url(opinion)

        # Step 3: Download IMMEDIATELY - URL will expire soon
        self._rate_limit()
        try:
            response = self._http_client.get(temp_url)
            response.raise_for_status()
        except httpx.HTTPStatusError as e:
            raise httpx.HTTPStatusError(
                f"Failed to download PDF (URL may have expired): {e}",
                request=e.request,
                response=e.response,
            ) from e
        except httpx.RequestError as e:
            raise httpx.RequestError(
                f"Network error downloading PDF: {e}",
                request=e.request,
            ) from e

        # Step 4: Save with permanent filename using document_id
        filename = f"{opinion.document_id}.pdf"
        pdf_path = self.download_dir / filename
        pdf_path.write_bytes(response.content)

        # Step 5: Update the opinion object
        opinion.pdf_path = pdf_path

        return pdf_path

    def get_todays_opinions(self) -> list[TaxCourtOpinion]:
        """
        Convenience method to get all opinions filed today.

        Returns:
            List of today's TaxCourtOpinion objects
        """
        today = date.today()
        return self.search_opinions(start_date=today, end_date=today)

    def close(self) -> None:
        """Clean up browser and HTTP client resources."""
        if self._driver is not None:
            try:
                self._driver.quit()
            except WebDriverException:
                pass  # Browser may already be closed
            self._driver = None

        self._http_client.close()

    def __enter__(self) -> "DAWSONSeleniumScraper":
        """Context manager entry."""
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        """Context manager exit - ensures browser is closed."""
        self.close()
