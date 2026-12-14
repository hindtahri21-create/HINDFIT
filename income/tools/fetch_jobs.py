#!/usr/bin/env python3
"""Free opportunity finder for Hind Income Agent.

Runs on GitHub Actions (free for public repositories). Uses only public,
key-free sources. No AI, no paid service. Every record keeps its source URL.

Sources and their published usage rules:
  - Remotive    https://remotive.com/api/remote-jobs   (max ~4 fetches/day, link back required)
  - Arbeitnow   https://www.arbeitnow.com/api/job-board-api
  - Jobicy      https://jobicy.com/api/v2/remote-jobs   (about once per hour)
  - RemoteOK    https://remoteok.com/api                (link back required)
  - Himalayas   https://himalayas.app/jobs/api
  - Freelancer  https://www.freelancer.com/api/projects/0.1/projects/active/
Usage: python fetch_jobs.py path/to/opportunities.json
"""
import datetime as dt
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request

UA = "HindIncomeAgent/1.0 (personal job search; github.com/hindtahri21-create/HINDFIT)"
NOW = dt.datetime.now(dt.timezone.utc)
ISO = NOW.strftime("%Y-%m-%dT%H:%M:%SZ")
MAX_AGE_DAYS = 60

# relevance: must hit at least one of these in title/tags to be kept
MUST = re.compile(r"catia|siemens\s*nx|\bnx\b|unigraphics|\bcad\b|\bbiw\b|body.in.white|mechanical design|design engineer|"
                  r"\b3d model|technical drawing|\b2d drawing|drafting|draftsman|solidworks|creo|step file|"
                  r"concepteur|dessinateur|conception m[eé]canique|projeteur", re.I)
POINTS = [
    (re.compile(r"catia", re.I), 30, "CATIA"),
    (re.compile(r"siemens\s*nx|\bnx\b|unigraphics|ug-?nx", re.I), 25, "Siemens NX"),
    (re.compile(r"\bbiw\b|body.in.white", re.I), 20, "BIW"),
    (re.compile(r"plastic|trim|injection|plastique|garniture", re.I), 15, "plastic parts / trims"),
    (re.compile(r"automotive|automobile|vehicle|v[eé]hicule", re.I), 10, "automotive"),
    (re.compile(r"\bcad\b|3d model|2d drawing|technical drawing|drafting|step file|solidworks|creo", re.I), 10, "CAD / drawings"),
    (re.compile(r"mechanical design|design engineer|designer|concepteur|dessinateur", re.I), 10, "mechanical design"),
    (re.compile(r"documentation|technical writ", re.I), 5, "technical documentation"),
]
# titles that are never a fit (software, media, civil/building, chips...)
EXCLUDE = re.compile(
    r"software|developer|firmware|c\+\+|cloud|devops|front.?end|back.?end|full.?stack|roblox|wordpress|video|youtube|fashion|garment|"
    r"tech pack|\bbra\b|marketing|sales|data scien|physical design|optical|architect\b|kalkulator|coach|civil|\bmep\b|blueprint|"
    r"interior design|home design|house|barn|revit|tekla|steel detailing|timber|sketch|portrait|pencil|game|website|web design|logo|"
    r"animation|render|quote generator|\bai\b|training", re.I)
# Freelancer tags almost every drawing job as CAD, so its title must name real mechanical/CAD work
FREELANCE_TITLE = re.compile(r"catia|\bnx\b|siemens|solidworks|creo|inventor|\bcad\b|3d model|mechanical|sheet metal|step|"
                             r"technical drawing|2d drawing|detailing|enclosure|prototype|part design|assembly|plastic|automotive|"
                             r"motorcycle|drawings?\b|documentation", re.I)
MIN_SCORE = 35
BONUS = [
    (re.compile(r"visa sponsor|sponsorship|relocation (package|support|assistance)|we (will )?relocate|work permit (support|provided)", re.I), 10, "offers visa/relocation support"),
    (re.compile(r"worldwide|anywhere|global remote|work from anywhere", re.I), 5, "open worldwide"),
]
PENALTY = [
    (re.compile(r"\bsenior\b|\blead\b|principal|staff engineer|1[0-9]\+?\s*years|[7-9]\+?\s*years", re.I), -12, "asks for a senior level"),
    (re.compile(r"us citizen|security clearance|green card|must be (located|based) in the (us|united states)|eu work permit|eu citizen", re.I), -25, "has residency/clearance limits"),
    (re.compile(r"deutsch|german (c1|b2|fluent|native)|fluent german", re.I), -15, "needs German"),
]


def get(url, tries=2):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(3 * (i + 1))
    raise err


def clean(text, n=420):
    t = re.sub(r"<[^>]+>", " ", html.unescape(str(text or "")))
    t = re.sub(r"\s+", " ", t).strip()
    return (t[: n - 1] + "…") if len(t) > n else t


def score(title, body, remote):
    text = f"{title} {body}"
    s, hits, gaps = 20, [], []
    for rx, pts, label in POINTS:
        if rx.search(text):
            s += pts
            hits.append(label)
    for rx, pts, label in BONUS:
        if rx.search(text):
            s += pts
            hits.append(label)
    for rx, pts, label in PENALTY:
        if rx.search(text):
            s += pts
            gaps.append(label)
    if remote:
        s += 5
    return max(5, min(85, s)), hits, gaps


def reasons(hits, gaps, source, extra=""):
    r = f"Matched: {', '.join(hits) if hits else 'general CAD keywords'}."
    if gaps:
        r += f" Watch out: {', '.join(gaps)}."
    r += f" Found automatically on {source} (keyword match, not AI) — read the posting before applying.{extra}"
    return r


def parse_date(v):
    if v is None or v == "":
        return None
    try:
        if isinstance(v, (int, float)) or str(v).isdigit():
            return dt.datetime.fromtimestamp(int(v), dt.timezone.utc)
        return dt.datetime.fromisoformat(str(v).replace("Z", "+00:00")).astimezone(dt.timezone.utc)
    except Exception:  # noqa: BLE001
        return None


def job(source, sid, title, org, location, remote, url, posted, body, salary="", tags=""):
    if not url or not str(url).startswith("https://"):
        return None
    if EXCLUDE.search(str(title)) or not MUST.search(f"{title} {tags}"):
        return None
    d = parse_date(posted)
    if d and (NOW - d).days > 30:
        return None
    sc, hits, gaps = score(title, body, remote)
    if sc < MIN_SCORE:
        return None
    return {
        "id": f"{source[:3].lower()}-{re.sub(r'[^A-Za-z0-9]', '', str(sid))[:40]}",
        "kind": "job", "title": clean(title, 140), "org": clean(org, 80), "location": clean(location, 80) or ("Remote" if remote else ""),
        "remote": bool(remote), "url": url, "found": ISO, "posted": d.strftime("%Y-%m-%d") if d else "",
        "salary": clean(salary, 60), "contact": "", "score": sc, "reasons": reasons(hits, gaps, source),
        "desc": clean(body), "risk": "medium — unverified automatic match", "status": "new", "source": f"auto:{source}",
    }


def remotive():
    j = get("https://remotive.com/api/remote-jobs?search=cad&limit=50")
    for x in j.get("jobs", []):
        yield job("Remotive", x.get("id"), x.get("title"), x.get("company_name"), x.get("candidate_required_location"), True,
                  x.get("url"), x.get("publication_date"), x.get("description", ""), x.get("salary", ""), " ".join(x.get("tags") or []))


def arbeitnow():
    boards = [("https://www.arbeitnow.com", p) for p in (1, 2, 3, 4, 5)] + [("https://www.arbeitnow.co.uk", p) for p in (1, 2)] + \
             [(f"https://www.arbeitnow.{tld}", 1) for tld in ("fr", "nl", "ch")]
    for base, page in boards:
        try:
            j = get(f"{base}/api/job-board-api?page={page}")
        except Exception:  # noqa: BLE001  (one country board down must not stop the others)
            continue
        for x in j.get("data", []):
            body = f"{' '.join(x.get('tags') or [])} {x.get('description', '')}"
            yield job("Arbeitnow", x.get("slug"), x.get("title"), x.get("company_name"), x.get("location"), x.get("remote"),
                      x.get("url"), x.get("created_at"), body, "", " ".join(x.get("tags") or []))
        time.sleep(2)


def jobicy():
    for tag in ("cad", "mechanical", "engineering", "design", "automotive"):
        j = get(f"https://jobicy.com/api/v2/remote-jobs?count=50&tag={tag}")
        for x in j.get("jobs", []):
            sal = f"{x.get('annualSalaryMin', '')}-{x.get('annualSalaryMax', '')} {x.get('salaryCurrency', '')}".strip(" -")
            yield job("Jobicy", x.get("id"), x.get("jobTitle"), x.get("companyName"), x.get("jobGeo"), True,
                      x.get("url"), x.get("pubDate"), f"{x.get('jobExcerpt', '')} {x.get('jobDescription', '')}", sal, " ".join(x.get("jobIndustry") or []) if isinstance(x.get("jobIndustry"), list) else str(x.get("jobIndustry") or ""))
        time.sleep(2)


def remoteok():
    j = get("https://remoteok.com/api")
    for x in j[1:] if isinstance(j, list) else []:
        body = f"{' '.join(x.get('tags') or [])} {x.get('description', '')}"
        sal = f"{x.get('salary_min') or ''}-{x.get('salary_max') or ''} USD".strip(" -") if x.get("salary_min") else ""
        yield job("RemoteOK", x.get("id"), x.get("position"), x.get("company"), x.get("location"), True,
                  x.get("url"), x.get("epoch") or x.get("date"), body, sal, " ".join(x.get("tags") or []))


def himalayas():
    j = get("https://himalayas.app/jobs/api?limit=100&offset=0")
    for x in j.get("jobs", []):
        body = f"{' '.join(x.get('categories') or [])} {x.get('excerpt', '')} {x.get('description', '')}"
        url = x.get("applicationLink") or x.get("guid") or ""
        yield job("Himalayas", x.get("guid") or x.get("title"), x.get("title"), x.get("companyName"),
                  ", ".join(x.get("locationRestrictions") or []) or "Remote", True, url, x.get("pubDate"), body, "", " ".join(x.get("categories") or []))


FREELANCE_QUERIES = ["catia", "siemens nx", "cad drawing", "solidworks drawing", "3d cad model", "step file", "technical drawing",
                    "technical documentation", "sheet metal design", "plastic part design", "automotive design", "2d drafting"]


def freelancer():
    seen = set()
    for q in FREELANCE_QUERIES:
        qs = urllib.parse.urlencode({"query": q, "limit": 30, "full_description": "true", "job_details": "true", "compact": "true", "jobs": "true"})
        j = get(f"https://www.freelancer.com/api/projects/0.1/projects/active/?{qs}")
        for p in (j.get("result") or {}).get("projects", []):
            pid = p.get("id")
            if pid in seen:
                continue
            seen.add(pid)
            d = parse_date(p.get("time_submitted"))
            if d and (NOW - d).days > 14:
                continue
            title, body = p.get("title", ""), p.get("description") or p.get("preview_description") or ""
            skills = " ".join(j.get("name", "") for j in (p.get("jobs") or []) if isinstance(j, dict))
            if EXCLUDE.search(title) or not FREELANCE_TITLE.search(title) or not MUST.search(f"{title} {skills}"):
                continue
            b = p.get("budget") or {}
            cur = ((p.get("currency") or {}).get("code")) or "USD"
            lo, hi = b.get("minimum") or 0, b.get("maximum") or b.get("minimum") or 0
            pay = round((lo + hi) / 2) if hi else lo
            bids = ((p.get("bid_stats") or {}).get("bid_count"))
            sc, hits, gaps = score(f"{title} {skills}", body, True)
            if sc < MIN_SCORE:
                continue
            typ = "hourly" if p.get("type") == "hourly" else "fixed price"
            yield {
                "id": f"fl-{pid}", "kind": "freelance", "title": clean(title, 140), "org": "Freelancer.com client",
                "location": "Remote", "remote": True, "url": f"https://www.freelancer.com/projects/{p.get('seo_url')}",
                "found": ISO, "posted": d.strftime("%Y-%m-%d") if d else "", "salary": f"{lo}–{hi} {cur} ({typ})",
                "payment": pay if typ == "fixed price" else 0, "feePct": 10, "hours": 0, "contact": "", "score": sc,
                "reasons": reasons(hits, gaps, "Freelancer.com", f" Budget {lo}–{hi} {cur} {typ}" + (f", {bids} bids so far." if bids is not None else ".")),
                "desc": clean(body), "risk": "medium — check the client's payment verification on Freelancer", "status": "new",
                "source": "auto:Freelancer.com",
            }
        time.sleep(2)


# Remotive asks for at most 4 fetches a day: only every 6th hour. The others are fine hourly.
REMOTIVE_NOW = NOW.hour % 6 == 0
SOURCES = ([("Remotive", remotive)] if REMOTIVE_NOW else []) + [("Arbeitnow", arbeitnow), ("Jobicy", jobicy), ("RemoteOK", remoteok),
           ("Himalayas", himalayas), ("Freelancer.com", freelancer)]


def main(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        data = {"opps": [], "logs": []}
    opps = data.get("opps", [])
    urls = {o.get("url") for o in opps}
    ids = {o.get("id") for o in opps}
    counts, errors, added = {}, [], 0
    for name, fn in SOURCES:
        n = 0
        try:
            for rec in fn():
                if not rec or rec["url"] in urls or rec["id"] in ids:
                    continue
                opps.append(rec)
                urls.add(rec["url"])
                ids.add(rec["id"])
                n += 1
        except Exception as e:  # noqa: BLE001
            errors.append(f"{name}: {type(e).__name__}")
        counts[name] = n
        added += n
    # re-check automatic entries against the current rules
    opps = [o for o in opps if not str(o.get("source", "")).startswith("auto:") or
            (not EXCLUDE.search(o.get("title", "")) and o.get("score", 0) >= MIN_SCORE and
             (o.get("kind") != "freelance" or FREELANCE_TITLE.search(o.get("title", ""))))]
    # keep the file small: drop entries older than MAX_AGE_DAYS
    keep = []
    for o in opps:
        d = parse_date(o.get("found"))
        if d is None or (NOW - d).days <= MAX_AGE_DAYS:
            keep.append(o)
    data["opps"] = keep
    data["updated"] = ISO
    msg = "Free sources: " + ", ".join(f"{k} +{v}" for k, v in counts.items())
    if errors:
        msg += " · not reachable: " + ", ".join(errors)
    logs = data.get("logs", [])
    logs.append({"id": "a-" + NOW.strftime("%Y%m%d-%H%M"), "t": ISO, "agent": "Free job search (GitHub)", "msg": msg, "src": "worker"})
    data["logs"] = logs[-30:]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(msg)
    print(f"added {added}, total {len(keep)}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "income/data/opportunities.json")
