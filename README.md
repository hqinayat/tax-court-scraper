# Tax Court Scraper

A Python scraper for US Tax Court opinions from DAWSON (dawson.ustaxcourt.gov).

## Why This Exists

CourtListener's Tax Court coverage stopped at Volume 152 T.C. (2019) due to DAWSON's AWS signed URLs exceeding database limits. This scraper fills that 5+ year gap.

## The Problem

DAWSON serves PDFs via temporary AWS S3 signed URLs:
- URLs are 1000+ characters long
- URLs expire within minutes
- CourtListener's database limit: 500 characters

## Our Solution

1. Download PDFs immediately when URLs are received
2. Store document UUIDs (36 chars) instead of URLs
3. Extract and preserve metadata separately

## Quick Start
```bash
# Install
pip install -e .

# Get today's opinions
tax-court-scraper today --selenium --download

# Search for opinions
tax-court-scraper search --start-date 2024-01-01 --type memo --download
```

## Opinion Types

| Type | Citation | Authority Weight |
|------|----------|-----------------|
| Regular | 164 T.C. 123 | 5 (highest) |
| Memorandum | T.C. Memo. 2025-52 | 4 |
| Summary | T.C. Summary 2025-10 | 2 |
| Bench | (oral) | 1 (lowest) |
