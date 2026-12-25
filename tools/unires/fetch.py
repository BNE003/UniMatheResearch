import fcntl
import hashlib
import os
import re
import signal
import subprocess
import sys
import time
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from . import config, extract
from .db import now, tx


class FetchError(Exception):
    pass


class HostGate:
    """Ein Abruf je Host gleichzeitig und mit Mindestabstand, auch über Prozesse hinweg."""

    def __init__(self, host: str):
        self.path = config.LOCKS / (hashlib.sha1(host.encode()).hexdigest()[:16] + ".lock")

    def __enter__(self):
        self.f = open(self.path, "a+")
        fcntl.flock(self.f, fcntl.LOCK_EX)
        self.f.seek(0)
        last = float(self.f.read() or 0)
        time.sleep(min(config.HOST_DELAY_S, max(0.0, last + config.HOST_DELAY_S - time.time())))
        return self

    def __exit__(self, *_):
        self.f.seek(0)
        self.f.truncate()
        self.f.write(str(time.time()))
        self.f.close()


def _robots_ok(client: httpx.Client, url: str) -> bool:
    p = urlsplit(url)
    cache = config.LOCKS / (hashlib.sha1(p.netloc.encode()).hexdigest()[:16] + ".robots")
    if not cache.exists() or time.time() - cache.stat().st_mtime > 86400:
        try:
            r = client.get(f"{p.scheme}://{p.netloc}/robots.txt")
            # Fehlende robots.txt bedeutet: keine Einschränkung.
            is_txt = r.status_code == 200 and "html" not in r.headers.get("content-type", "")
            cache.write_text(r.text if is_txt else "")
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            raise FetchError(f"Server nicht erreichbar: {e}") from e  # sofort aufgeben statt minutenlang warten
        except httpx.HTTPError:
            return True
    rp = RobotFileParser()
    rp.parse(cache.read_text().splitlines())
    return rp.can_fetch(config.USER_AGENT, url)


def _http(url: str) -> tuple[int, str, bytes]:
    with httpx.Client(headers={"User-Agent": config.USER_AGENT, "Accept-Language": "de,en;q=0.7"},
                      follow_redirects=True, timeout=httpx.Timeout(30, connect=10)) as client:
        if not _robots_ok(client, url):
            raise FetchError("robots.txt untersagt den Abruf")
        for attempt in range(3):
            try:
                with client.stream("GET", url) as r:
                    if r.status_code in (429, 502, 503, 504) and attempt < 2:
                        wait = r.headers.get("retry-after", "")
                        time.sleep(min(20, int(wait) if wait.isdigit() else 3 * (attempt + 1)))
                        continue
                    if r.status_code >= 400:
                        raise FetchError(f"HTTP {r.status_code}")
                    buf = bytearray()
                    for chunk in r.iter_bytes():
                        buf += chunk
                        if len(buf) > config.MAX_BYTES:
                            raise FetchError("Datei größer als 80 MB")
                    return r.status_code, r.headers.get("content-type", ""), bytes(buf)
            except httpx.TransportError as e:
                if attempt == 2:
                    raise FetchError(f"Netzwerkfehler: {e}") from e
                time.sleep(2 * (attempt + 1))
    raise FetchError("Server dauerhaft nicht erreichbar")


def _render(url: str) -> bytes:
    """Eigener Prozess je Versuch: Abstürze und Hänger des Browsers bleiben folgenlos."""
    last = ""
    for variant in ("full", "shell", "full"):
        proc = subprocess.Popen([sys.executable, "-I", str(config.ROOT / "tools" / "render.py"), url, variant],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        try:
            html, err = proc.communicate(timeout=45)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            last = "Zeitlimit"
            continue
        if proc.returncode == 0 and html:
            return html
        last = (err.decode(errors="replace").strip().splitlines() or ["unbekannt"])[-1][:200]
        if proc.returncode == 3:  # HTTP-Fehler: Wiederholen hilft nicht
            raise FetchError(last)
    raise FetchError(f"Browserfehler nach 3 Versuchen: {last}")


def add_source(con, url, uni_id=None, type_=None, title=None) -> int:
    if not re.fullmatch(r"https?://[^\s/]+\S*", url):
        raise FetchError(f"Keine gültige einzelne URL: {url[:120]!r}")
    con.execute(
        "INSERT INTO sources(url,university_id,type,title,created_at) VALUES(?,?,?,?,?) "
        "ON CONFLICT(url) DO UPDATE SET university_id=COALESCE(sources.university_id,excluded.university_id),"
        "type=COALESCE(excluded.type,sources.type), title=COALESCE(sources.title,excluded.title)",
        (url, uni_id, type_, title, now()))
    return con.execute("SELECT id FROM sources WHERE url=?", (url,)).fetchone()[0]


def fetch(con, url, uni_id=None, type_=None, render=False, refresh=False, force_ocr=False) -> dict:
    sid = add_source(con, url, uni_id, type_)
    row = con.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
    if row["text_path"] and (config.TEXTS / row["text_path"]).exists() and not (refresh or force_ocr or render):
        return {**dict(row), "cached": True}
    try:
        with HostGate(urlsplit(url).netloc):
            code, ctype, body = _http(url)
            is_pdf = body[:1024].lstrip().startswith(b"%PDF")
            is_html = not is_pdf and ("html" in ctype or body[:200].lstrip().lower().startswith((b"<!doctype", b"<html")))
            method, title = "http", None
            if is_html:
                title, text = extract.extract_html(body)
                if render or len(text) < 400:
                    body, method = _render(url), "playwright"
                    title, text = extract.extract_html(body)
        sha = hashlib.sha256(body).hexdigest()
        ext = "pdf" if is_pdf else "html" if is_html else "bin"
        path = config.DOWNLOADS / f"{sha}.{ext}"
        if not path.exists():
            tmp = path.with_suffix(".part")
            tmp.write_bytes(body)
            tmp.replace(path)
        if is_pdf:
            pages = extract.extract_pdf(path, force_ocr)
        elif is_html:
            pages = [{"page": 1, "method": method, "text": text}]
        elif ctype.startswith("text/"):
            pages = [{"page": 1, "method": "text", "text": body.decode("utf-8", "replace")}]
        else:
            raise FetchError(f"Dateityp nicht unterstützt: {ctype or 'unbekannt'}")
        if not any(p["text"].strip() for p in pages):
            raise FetchError("Kein Text extrahierbar")
    except (FetchError, RuntimeError) as e:
        # Ein fehlgeschlagener Neuabruf darf eine bereits gute Fassung nicht entwerten.
        with tx(con):
            con.execute("UPDATE sources SET status=CASE WHEN text_path IS NULL THEN 'failed' ELSE status END,"
                        "error=?,fetched_at=? WHERE id=?", (str(e), now(), sid))
        raise FetchError(str(e)) from e
    name = extract.save_text(sha, pages)
    ocr = sum(p["method"] == "ocr" for p in pages)
    with tx(con):
        con.execute(
            "UPDATE sources SET status=CASE WHEN status='analyzed' AND sha256=? THEN 'analyzed' ELSE 'fetched' END,"
            "http_status=?,content_type=?,sha256=?,local_path=?,text_path=?,pages=?,ocr_pages=?,method=?,"
            "error=NULL,fetched_at=?,title=COALESCE(title,?) WHERE id=?",
            (sha, code, ctype, sha, path.name, name, len(pages), ocr, "pdf" if is_pdf else method, now(), title or None, sid))
    return {**dict(con.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()), "cached": False}
