#!/usr/bin/env python3
"""lit-search 1214 - OPTIONAL live smoke test against the real PubMed / Europe PMC endpoints.

NOT part of CI or the test suites; run it by hand on a host that has outbound HTTPS to eutils.ncbi.nlm.nih.gov and www.ebi.ac.uk:

    cd services/digital-employee && /workspace/m3m4-venv/bin/python ../../scripts/lit_search_live_smoke_1214_v1.py
    # optional: LIT_SEARCH_NCBI_API_KEY_FILE=/path/to/key  LIT_SEARCH_CONTACT_EMAIL=team@example.org  LIT_SEARCH_SOURCES=pubmed

One fixed synthetic query, through the same sanitiser / client / scrubber as the service.  Prints counts and status words ONLY (no titles, no abstracts,
no URLs, never the key).  Exit code 0 = at least one article came back, 1 = none / unavailable.
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace

SERVICE = Path(__file__).resolve().parents[1] / "services" / "digital-employee"
sys.path.insert(0, str(SERVICE))

QUERY = "hemoglobin A1c diagnostic criteria guideline"          # synthetic, medical terms only


def main() -> int:
    from app.llm import lit_search as ls

    settings = SimpleNamespace(
        lit_search_enabled=True,
        lit_search_sources=os.environ.get("LIT_SEARCH_SOURCES", "pubmed,europepmc"),
        lit_search_max_results=int(os.environ.get("LIT_SEARCH_MAX_RESULTS", "5")),
        lit_search_timeout_seconds=float(os.environ.get("LIT_SEARCH_TIMEOUT_SECONDS", "12")),
        lit_search_cache_ttl_seconds=0.0,
        lit_search_ncbi_api_key_file=os.environ.get("LIT_SEARCH_NCBI_API_KEY_FILE", ""),
        lit_search_contact_email=os.environ.get("LIT_SEARCH_CONTACT_EMAIL", ""),
        lit_search_rate_per_second=float(os.environ.get("LIT_SEARCH_RATE_PER_SECOND", "3")),
        lit_search_https_proxy=os.environ.get("LIT_SEARCH_HTTPS_PROXY", ""),
    )
    out = asyncio.run(ls.run(settings, {"query": QUERY}))
    print(f"status={out.status} query_status={out.check.status if out.check else '-'} results={len(out.items)} latency_ms={out.latency_ms}")
    print("source_status=" + ",".join(f"{k}:{v}" for k, v in sorted(out.source_status.items())))
    print(f"with_pmid={sum(1 for i in out.items if i.get('pmid'))} with_abstract={sum(1 for i in out.items if i.get('snippet'))} "
          f"guidelines={sum(1 for i in out.items if i.get('guideline'))} preprints={sum(1 for i in out.items if i.get('preprint'))} "
          f"with_date={sum(1 for i in out.items if i.get('pub_date'))} injection_dropped={out.injection_dropped}")
    return 0 if out.items else 1


if __name__ == "__main__":
    sys.exit(main())
