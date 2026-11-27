"""Optional DOI resolution against Crossref and DataCite.

Offline by default.  When ``--online`` is passed, a DOI is resolved to confirm
the record exists and to detect a metadata mismatch (wrong title, wrong year).
Network failure is a reported fact, never a failed run: the caller gets
``status: "unavailable"`` and the offline verdict stands.

No API key, no scraping, one request per identifier, a 6 second timeout, and the
politeness header Crossref asks for.
"""
import json
import urllib.error
import urllib.parse
import urllib.request

UA = "citefix/1.0 (citation verification; mailto:noreply@example.org)"
TIMEOUT = 6


def resolve_doi(doi, timeout=TIMEOUT):
    doi = (doi or "").strip()
    if not doi:
        return {"status": "skipped", "reason": "no doi"}
    for source, url in (
        ("crossref", "https://api.crossref.org/works/" + urllib.parse.quote(doi)),
        ("datacite", "https://api.datacite.org/dois/" + urllib.parse.quote(doi)),
    ):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA,
                                                      "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                continue
            return {"status": "unavailable", "source": source, "reason": "HTTP %s" % exc.code}
        except Exception as exc:
            return {"status": "unavailable", "source": source,
                    "reason": "%s: %s" % (type(exc).__name__, exc)}
        meta = _normalise(source, payload)
        meta.update({"status": "resolved", "source": source})
        return meta
    return {"status": "not_found", "reason": "not registered with Crossref or DataCite"}


def _normalise(source, payload):
    if source == "crossref":
        m = payload.get("message") or {}
        authors = []
        for a in (m.get("author") or [])[:8]:
            fam, giv = a.get("family", ""), a.get("given", "")
            authors.append((fam + ", " + giv).strip(", ") or a.get("name", ""))
        year = None
        for key in ("published-print", "published-online", "issued", "created"):
            parts = ((m.get(key) or {}).get("date-parts") or [[None]])[0]
            if parts and parts[0]:
                year = parts[0]
                break
        return {"title": (m.get("title") or [""])[0], "container": (m.get("container-title") or [""])[0],
                "year": year, "volume": m.get("volume"), "issue": m.get("issue"),
                "pages": m.get("page"), "authors": authors, "doi": m.get("DOI")}
    attrs = payload.get("data", {}).get("attributes", {})
    return {
        "title": ((attrs.get("titles") or [{}])[0] or {}).get("title", ""),
        "container": (attrs.get("container") or {}).get("title") if isinstance(attrs.get("container"), dict) else "",
        "year": attrs.get("publicationYear"),
        "volume": attrs.get("volume"), "issue": attrs.get("issue"),
        "pages": attrs.get("page"),
        "authors": [c.get("name", "") for c in (attrs.get("creators") or [])[:8]],
        "doi": attrs.get("doi"),
    }
