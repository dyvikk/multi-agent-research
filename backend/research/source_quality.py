"""Source classification and weighting. Everything here is a transparent heuristic:
edit the tables and constants as you learn. A table hit is a consistent default, not a
guarantee that a particular page is good; 'unknown' means untagged, not bad."""
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Optional
from urllib.parse import urlparse

from backend.schemas import SourceQuality as Q

_TABLE: dict[str, Q] = {}


def _add(q: Q, *domains: str) -> None:
    for d in domains:
        _TABLE[d] = q


_add(Q.primary_data, "bls.gov", "census.gov", "oecd.org", "imf.org", "worldbank.org", "who.int", "sec.gov",
     "data.gov", "eurostat.ec.europa.eu", "mospi.gov.in", "rbi.org.in", "ilo.org", "un.org", "iea.org",
     "ember-energy.org", "irena.org", "nasa.gov", "noaa.gov")
_add(Q.peer_reviewed, "nature.com", "science.org", "thelancet.com", "nejm.org", "jamanetwork.com", "bmj.com",
     "pnas.org", "plos.org", "cell.com", "ncbi.nlm.nih.gov", "cochranelibrary.com",  # ncbi: mostly peer-reviewed
     "springer.com", "frontiersin.org", "wiley.com", "tandfonline.com", "sagepub.com",
     "sciencedirect.com", "oup.com", "cambridge.org", "mdpi.com")
_add(Q.preprint, "arxiv.org", "ssrn.com", "biorxiv.org", "medrxiv.org", "nber.org", "researchgate.net")
_add(Q.news, "reuters.com", "apnews.com", "bbc.com", "bbc.co.uk", "nytimes.com", "wsj.com", "ft.com",
     "bloomberg.com", "theguardian.com", "washingtonpost.com", "economist.com", "thehindu.com")
_add(Q.institutional, "rand.org", "brookings.edu", "pewresearch.org", "mayoclinic.org", "nih.gov")
_add(Q.vendor, "mckinsey.com", "bcg.com", "gartner.com", "forrester.com", "deloitte.com", "accenture.com",
     "pwc.com", "kpmg.com", "idc.com", "salesforce.com", "ibm.com", "microsoft.com", "google.com")
_add(Q.blog, "medium.com", "substack.com", "wordpress.com", "blogspot.com", "quora.com", "reddit.com",
     "linkedin.com", "tumblr.com")

_VENDOR_PATH = ("/pricing", "/press-release", "/press/", "/whitepaper", "/white-paper", "/case-study",
                "/case-studies", "/products/", "/solutions/")
_VENDOR_FILE_RE = re.compile(
    r"(?:^|[/_-])(?:mgi|mckinsey|bcg|gartner|forrester|deloitte|accenture|pwc|kpmg)(?:[/_.-]|$)"
)

QUALITY_WEIGHT = {Q.primary_data: 1.0, Q.peer_reviewed: 0.95, Q.institutional: 0.7, Q.preprint: 0.6,
                  Q.news: 0.5, Q.vendor: 0.35, Q.unknown: 0.3, Q.blog: 0.25}


def domain_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def classify_domain(url: str) -> Q:
    host, path = domain_of(url), urlparse(url).path.lower()
    if _VENDOR_FILE_RE.search(path) and path.endswith(".pdf"):
        return Q.vendor
    for d, q in _TABLE.items():
        if host == d or host.endswith("." + d):
            return q
    if host.endswith(".gov") or ".gov." in host:
        return Q.primary_data
    if host.endswith(".edu") or ".edu." in host or re.search(r"\.ac\.[a-z]{2}$", host):
        return Q.institutional
    if host.startswith(("blog.", "medium.")) or "/blog" in path:
        return Q.blog
    if any(h in path for h in _VENDOR_PATH):
        return Q.vendor
    return Q.unknown


def parse_date(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    s = s.strip()
    for parse in (lambda x: datetime.fromisoformat(x.replace("Z", "+00:00")), parsedate_to_datetime):
        try:
            d = parse(s)
            return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d
        except (ValueError, TypeError):
            continue
    return None


def recency_factor(published: Optional[datetime], now: Optional[datetime] = None) -> float:
    if published is None:
        return 0.9  # unknown date: small penalty, not a large one
    ref = now or datetime.now(timezone.utc).replace(tzinfo=None)
    age_years = (ref - published).days / 365.25
    return 1.0 if age_years <= 2 else 0.85 if age_years <= 5 else 0.7


def source_weight(quality: Q, published_date: Optional[str], has_full_text: bool,
                  n_injection_flags: int = 0, now: Optional[datetime] = None) -> float:
    """Heuristic weight in [0,1]: source type x recency x full-text x injection penalty.
    Not a probability of being correct."""
    w = QUALITY_WEIGHT[quality] * recency_factor(parse_date(published_date), now)
    w *= 1.0 if has_full_text else 0.8
    w *= 0.7 if n_injection_flags else 1.0
    return round(w, 3)
