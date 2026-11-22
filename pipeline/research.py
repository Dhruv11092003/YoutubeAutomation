"""Scholarly research engine: free bibliographic indexes, merged and ranked.

  Crossref         no key; best for DOI/metadata verification
  PubMed (NCBI)    no key needed (3 req/s); best for abstracts in psychology/neuroscience
  OpenAlex         FREE key strongly recommended (keyless budget is shared per IP and
                   is routinely exhausted on GitHub Actions); abstracts + citations
  Semantic Scholar optional free key; abstracts + TLDRs
Every result is normalised to a `Source`. Original peer-reviewed studies and
meta-analyses rank above reviews, encyclopedia entries and popular books.
"""
from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET

from . import log, net
from .settings import secret
from .source_manager import Source, merge

L = log.get(__name__)


def _openalex_abstract(inv: dict | None) -> str | None:
    if not inv:
        return None
    pos = []
    for word, idxs in inv.items():
        for i in idxs:
            pos.append((i, word))
    return " ".join(w for _, w in sorted(pos)) or None


def _strip_tags(s: str | None) -> str | None:
    return re.sub(r"<[^>]+>", " ", s).strip() if s else s


def crossref(query: str, rows: int = 8) -> list[Source]:
    try:
        d = net.get_json("https://api.crossref.org/works", {
            "query.bibliographic": query, "rows": rows,
            "select": "DOI,title,author,issued,container-title,type,is-referenced-by-count,abstract,URL"},
            min_interval=0.2)
    except Exception as exc:
        L.warning(f"crossref search failed: {exc}")
        return []
    out = []
    for it in d.get("message", {}).get("items", []):
        year = (it.get("issued", {}).get("date-parts") or [[None]])[0][0]
        out.append(Source(title=(it.get("title") or [""])[0], year=year, doi=it.get("DOI"), url=it.get("URL"),
                          authors=[f"{a.get('family', '')}, {a.get('given', '')}".strip(", ") for a in it.get("author", [])],
                          venue=(it.get("container-title") or [None])[0], kind=it.get("type"),
                          abstract=_strip_tags(it.get("abstract")), citations=it.get("is-referenced-by-count"),
                          found_via=["crossref"]))
    return out


def crossref_by_doi(doi: str) -> Source | None:
    try:
        it = net.get_json(f"https://api.crossref.org/works/{doi}", cache_hours=24 * 30, min_interval=0.2)["message"]
    except Exception:
        return None
    year = (it.get("issued", {}).get("date-parts") or [[None]])[0][0]
    return Source(title=(it.get("title") or [""])[0], year=year, doi=it.get("DOI"),
                  authors=[f"{a.get('family', '')}, {a.get('given', '')}".strip(", ") for a in it.get("author", [])],
                  venue=(it.get("container-title") or [None])[0], kind=it.get("type"), abstract=_strip_tags(it.get("abstract")),
                  citations=it.get("is-referenced-by-count"), found_via=["crossref"])


def openalex(query: str, rows: int = 8) -> list[Source]:
    key = secret("OPENALEX_API_KEY")
    params = {"search": query, "per-page": rows,
              "select": "doi,display_name,publication_year,cited_by_count,type,abstract_inverted_index,authorships,primary_location"}
    if key:
        params["api_key"] = key
    try:
        d = net.get_json("https://api.openalex.org/works", params, min_interval=0.4)
    except Exception as exc:
        L.warning(f"openalex search failed ({'with' if key else 'without'} key): {str(exc)[:160]}")
        return []
    if "results" not in d:
        L.warning(f"openalex returned no results: {str(d)[:160]}")
        return []
    out = []
    for it in d["results"]:
        venue = ((it.get("primary_location") or {}).get("source") or {}).get("display_name")
        out.append(Source(title=it.get("display_name") or "", year=it.get("publication_year"), doi=it.get("doi"),
                          authors=[a["author"]["display_name"] for a in it.get("authorships", []) if a.get("author")],
                          venue=venue, kind=it.get("type"), abstract=_openalex_abstract(it.get("abstract_inverted_index")),
                          citations=it.get("cited_by_count"), found_via=["openalex"]))
    return out


def pubmed(query: str, rows: int = 6) -> list[Source]:
    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
    try:
        ids = net.get_json(base + "esearch.fcgi", {"db": "pubmed", "term": query, "retmode": "json", "retmax": rows,
                                                    "sort": "relevance"}, min_interval=0.4)["esearchresult"]["idlist"]
    except Exception as exc:
        L.warning(f"pubmed search failed: {exc}")
        return []
    if not ids:
        return []
    import requests
    try:
        r = requests.get(base + "efetch.fcgi", params={"db": "pubmed", "id": ",".join(ids), "retmode": "xml"},
                         headers={"User-Agent": net.USER_AGENT}, timeout=30)
        r.raise_for_status()
        root = ET.fromstring(r.text)
    except Exception as exc:
        L.warning(f"pubmed fetch failed: {exc}")
        return []
    out = []
    for art in root.findall(".//PubmedArticle"):
        a = art.find(".//Article")
        if a is None:
            continue
        abstract = " ".join("".join(x.itertext()) for x in a.findall(".//AbstractText")) or None
        year = art.findtext(".//JournalIssue/PubDate/Year") or art.findtext(".//ArticleDate/Year")
        doi = next((i.text for i in art.findall(".//ArticleId") if i.get("IdType") == "doi"), None)
        pmid = art.findtext(".//PMID")
        types = [t.text or "" for t in a.findall(".//PublicationType")]
        kind = "review" if any("Review" in t for t in types) else "meta-analysis" if any("Meta-Analysis" in t for t in types) else "journal-article"
        out.append(Source(title="".join(a.find("ArticleTitle").itertext()) if a.find("ArticleTitle") is not None else "",
                          year=int(year) if year and year.isdigit() else None, doi=doi, pmid=pmid,
                          url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                          authors=[f"{x.findtext('LastName')}, {x.findtext('ForeName') or ''}".strip(", ")
                                   for x in a.findall(".//Author") if x.findtext("LastName")],
                          venue=a.findtext(".//Journal/Title"), kind=kind, abstract=abstract, found_via=["pubmed"]))
    return out


def semantic_scholar(query: str, rows: int = 6) -> list[Source]:
    key = secret("SEMANTIC_SCHOLAR_API_KEY")
    if not key:  # keyless requests from shared servers are always rate-limited: skip instead of wasting time
        return []
    try:
        d = net.get_json("https://api.semanticscholar.org/graph/v1/paper/search",
                         {"query": query, "limit": rows, "fields": "title,year,authors,abstract,externalIds,citationCount,venue,publicationTypes"},
                         headers={"x-api-key": key} if key else None, retries=1 if not key else 3, min_interval=1.1)
    except Exception as exc:
        L.info(f"semantic scholar unavailable ({str(exc)[:80]})")
        return []
    out = []
    for it in d.get("data", []):
        pt = it.get("publicationTypes") or []
        out.append(Source(title=it.get("title") or "", year=it.get("year"), doi=(it.get("externalIds") or {}).get("DOI"),
                          authors=[a.get("name", "") for a in it.get("authors", [])], venue=it.get("venue"),
                          kind="review" if "Review" in pt else "meta-analysis" if "MetaAnalysis" in pt else "journal-article",
                          abstract=it.get("abstract"), citations=it.get("citationCount"), found_via=["semantic_scholar"]))
    return out


WIKI_API = "https://en.wikipedia.org/w/api.php"


def focus_text(text: str, terms: list[str], chars: int) -> str:
    """The article's intro plus its paragraphs that mention the topic's terms, in article order, up to `chars`.
    The writer and the fact-checker both read exactly this text."""
    paras = [p.strip() for p in text.split("\n") if len(p.strip()) > 60]
    if not paras:
        return text[:chars]
    keys = [t.lower() for t in terms if len(t) > 3]
    score = {i: sum(p.lower().count(k) for k in keys) for i, p in enumerate(paras)}
    keep = {0, 1} | {i for i, _ in sorted(score.items(), key=lambda x: -x[1]) if score[i] > 0}
    out, size = [], 0
    for i in sorted(keep, key=lambda i: (i > 1, -score[i])):
        if size + len(paras[i]) > chars:
            continue
        out.append((i, paras[i]))
        size += len(paras[i]) + 1
    return "\n".join(p for _, p in sorted(out))


def wikipedia(query: str, rows: int = 3, chars: int = 4000, focus: list[str] | None = None) -> list[Source]:
    """Encyclopedia articles for 'how it is built / how it works' topics, fetched directly from Wikipedia (plain-text
    extracts). Used by the build-explainer format, where engineering and history facts rarely sit in paper abstracts."""
    try:
        hits = net.get_json(WIKI_API, {"action": "query", "list": "search", "srsearch": query, "srlimit": rows,
                                       "format": "json"}, min_interval=0.3).get("query", {}).get("search", [])
    except Exception as exc:
        L.warning(f"wikipedia search failed: {str(exc)[:160]}")
        return []
    out = []
    for h in hits:
        try:
            pages = net.get_json(WIKI_API, {"action": "query", "prop": "extracts|info", "explaintext": 1, "inprop": "url",
                                            "titles": h["title"], "redirects": 1, "format": "json"},
                                 min_interval=0.3).get("query", {}).get("pages", {})
        except Exception as exc:
            L.warning(f"wikipedia page failed: {str(exc)[:160]}")
            continue
        for pg in pages.values():
            text = (pg.get("extract") or "").strip()
            if len(text) < 400:
                continue
            text = "\n".join(line for line in text.splitlines() if line.strip() and not line.strip().startswith("=="))
            out.append(Source(title=pg.get("title", h["title"]), authors=["Wikipedia contributors"], year=None,
                              url=pg.get("fullurl") or f"https://en.wikipedia.org/wiki/{h['title'].replace(' ', '_')}",
                              venue="Wikipedia", kind="encyclopedia",
                              abstract=focus_text(text, (focus or []) + query.split(), chars), found_via=["wikipedia"]))
    return out


BAD_KINDS = {"reference-entry", "book", "posted-content", "dataset", "component", "peer-review", "editorial", "erratum", "other"}


def score_source(s: Source) -> float:
    sc = 0.0
    sc += {"journal-article": 3, "article": 3, "meta-analysis": 3.5, "review": 2}.get(s.kind or "", 0.5)
    sc -= 3 if (s.kind or "") in BAD_KINDS else 0
    sc += min(3.0, (s.citations or 0) ** 0.5 / 8)
    sc += 1.5 if s.abstract else 0
    sc += 0.5 * len(s.found_via)
    sc += 0.5 if s.doi else -1
    return sc


STOP = set("the a an of and or in on to for with by is are was were that this from as at be it its their how why what when".split())


def topic_terms(topic: str) -> list[str]:
    return [w for w in re.findall(r"[a-z]+", topic.lower()) if len(w) > 2 and w not in STOP]


def relevance(s: Source, context: str, terms: list[str]) -> tuple[float, int]:
    """(semantic similarity to the topic context, number of topic-name terms present in title/abstract)."""
    from .embeddings import cosine, local_embed
    text = f"{s.title or ''} {(s.abstract or '')[:900]}"
    low = text.lower()
    return cosine(local_embed(context), local_embed(text)), sum(1 for t in terms if t in low)


def is_relevant(sim: float, hits: int, terms: list[str]) -> bool:
    need = max(1, math.ceil(0.6 * len(terms)))
    return hits >= need or sim >= 0.30


def search(queries: list[str], per_source: int = 6, context: str | None = None, topic: str | None = None,
           citation: str | None = None) -> list[Source]:
    """Search all indexes. With `context`/`topic`, papers are ranked by RELEVANCE first and clearly unrelated
    ones are dropped. `citation` (e.g. "Johansson, Hall et al. (2005) ...") is looked up directly on Crossref,
    which matches citation strings well, so the original study is found even if keyword search misses it."""
    found: list[Source] = []
    if citation:
        found += crossref(citation[:250], 5)
    for q in queries:
        found += crossref(q, per_source)
        found += pubmed(q, per_source)
        found += openalex(q, per_source)
        found += semantic_scholar(q, per_source)
    merged = merge(found)
    for s in merged:  # backfill abstracts from Crossref-by-DOI when another index lacked one
        if not s.abstract and s.doi and "crossref" not in s.found_via:
            extra = crossref_by_doi(s.doi)
            if extra and extra.abstract:
                s.abstract = extra.abstract
    if not (context or topic):
        return sorted(merged, key=score_source, reverse=True)
    terms = topic_terms(topic or context)
    ctx = " ".join(x for x in (topic, context, citation) if x)
    scored = []
    for s in merged:
        sim, hits = relevance(s, ctx, terms)
        if not is_relevant(sim, hits, terms):
            continue
        scored.append((score_source(s) + 10 * sim + 1.5 * hits, s))
    return [s for _, s in sorted(scored, key=lambda x: x[0], reverse=True)]


def credibility(sources: list[Source]) -> float:
    """0-10: is there a solid peer-reviewed base for this topic?"""
    good = [s for s in sources if (s.kind or "") not in BAD_KINDS and s.doi]
    if not good:
        return 0.0
    top = sorted(good, key=score_source, reverse=True)[:5]
    cites = sum(min(500, s.citations or 0) for s in top) / 500
    return round(min(10.0, 2 * len(top) * 0.6 + 3 * min(1.0, cites) + 1.5 * sum(1 for s in top if s.abstract) / 5 * 2), 2)
