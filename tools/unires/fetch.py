import fcntl
import hashlib
import os
import re
import signal
import subprocess
import sys
import time
from urllib.parse import unquote, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from . import config, extract
from .db import log, now, tx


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
    if url.startswith("local:"):
        r = con.execute("SELECT id FROM sources WHERE url=?", (url,)).fetchone()
        if not r:
            raise FetchError("Eigene Datei unbekannt. Zuerst: ./research doc import DATEI")
        return r["id"]
    if not re.fullmatch(r"https?://[^\s/]+\S*", url):
        raise FetchError(f"Keine gültige einzelne URL: {url[:120]!r}")
    if (plain := unquote(url)) != url and con.execute("SELECT 1 FROM sources WHERE url=?", (plain,)).fetchone():
        url = plain  # dieselbe Adresse steht schon unkodiert in der Liste
    con.execute(
        "INSERT INTO sources(url,university_id,type,title,created_at) VALUES(?,?,?,?,?) "
        "ON CONFLICT(url) DO UPDATE SET university_id=COALESCE(sources.university_id,excluded.university_id),"
        "type=COALESCE(excluded.type,sources.type), title=COALESCE(sources.title,excluded.title)",
        (url, uni_id, type_, title, now()))
    return con.execute("SELECT id FROM sources WHERE url=?", (url,)).fetchone()[0]


def platform_text(url: str, text: str) -> str | None:
    """Auf Dokumentenplattformen nur Titel und öffentlich gezeigter Inhalt, ohne Namen von Hochladenden und fremde Vorschläge."""
    if not urlsplit(url).netloc.endswith("scribd.com") or "/document/" not in url:
        return None
    lines = text.splitlines()
    title = next((ln for ln in lines if ln.strip()), "")
    start = next((i for i, ln in enumerate(lines) if ln.startswith(("Als PDF", "Download as"))), None)
    if start is None:
        return None
    end = next((i for i, ln in enumerate(lines) if i > start and ln.startswith(("Das könnte Ihnen auch gefallen", "You might also like"))), len(lines))
    body = [ln for ln in lines[start + 1:end] if ln.strip() not in ("Herunterladen", "Download")]
    return "\n".join([title, *body]) if len(" ".join(body)) > 200 else None


def _has_login(html: bytes, text: str) -> bool:
    return b'type="password"' in html.lower().replace(b"'", b'"') and len(text) < 1500


def _is_roster(text: str) -> bool:
    """Noten- und Teilnehmerlisten enthalten Daten von Studierenden und werden nie gespeichert."""
    words = text.split()
    ids = sum(bool(re.fullmatch(r"\d{6,8}", w)) for w in words)
    return ids >= 15 and ids / len(words) > .15


def fetch(con, url, uni_id=None, type_=None, render=False, refresh=False, force_ocr=False) -> dict:
    sid = add_source(con, url, uni_id, type_)
    row = _row(con, sid)
    if row["text_path"] and (config.TEXTS / row["text_path"]).exists() and not (refresh or force_ocr or render):
        con.execute("UPDATE sources SET hits=hits+1 WHERE id=?", (sid,))
        return {**row, "cached": True}
    try:
        with HostGate(urlsplit(url).netloc):
            code, ctype, body = _http(url)
            if "pdf" in ctype and 0 < (at := body[:2048].find(b"%PDF")):
                body = body[at:]  # die IU liefert mitgespeicherte HTTP-Kopfzeilen vor der PDF aus
            is_pdf = body[:1024].lstrip().startswith(b"%PDF")
            is_xlsx = not is_pdf and body[:4] == b"PK\x03\x04" and ("excel" in ctype or "spreadsheet" in ctype or ".xlsx" in url.lower())
            is_html = not is_pdf and ("html" in ctype or body[:200].lstrip().lower().startswith((b"<!doctype", b"<html")))
            method, title, text = "pdf" if is_pdf else "http", None, ""
            if is_html:
                if urlsplit(url).path.lower().endswith(".pdf"):
                    raise FetchError("PDF erwartet, aber Webseite erhalten (Login oder Fehlerseite)")
                title, text = extract.extract_html(body)
                if render or len(text) < 400:
                    body, method = _render(url), "playwright"
                    title, text = extract.extract_html(body)
                if _has_login(body, text):
                    raise FetchError("Anmeldung erforderlich")
                shown = platform_text(url, text)
                if shown:
                    body, is_html, ctype, method = shown.encode(), False, "text/plain", "platform"
        sha = hashlib.sha256(body).hexdigest()
        doc = con.execute("SELECT * FROM documents WHERE sha256=?", (sha,)).fetchone()
        if doc and (config.TEXTS / doc["text_path"]).exists() and not force_ocr:
            pages = None  # gleiche Datei unter anderer Adresse
        else:
            path = config.DOCUMENTS / doc["path"] if doc else config.DOWNLOADS / f"{sha}.{'pdf' if is_pdf else 'xlsx' if is_xlsx else 'html' if is_html else 'txt'}"
            if not path.exists():
                tmp = path.with_suffix(".part")
                tmp.write_bytes(body)
                tmp.replace(path)
            if is_pdf:
                pages = extract.extract_pdf(path, force_ocr)
            elif is_xlsx:
                pages = extract.extract_xlsx(path)
            elif is_html:
                pages = [{"page": 1, "method": method, "text": text}]
            elif ctype.startswith("text/"):
                pages = [{"page": 1, "method": "text", "text": body.decode("utf-8", "replace")}]
            else:
                path.unlink(missing_ok=True)
                raise FetchError(f"Dateityp nicht unterstützt: {ctype or 'unbekannt'}")
            if _is_roster(" ".join(p["text"] for p in pages)):
                path.unlink(missing_ok=True)
                raise FetchError("Vermutlich Teilnehmer- oder Notenliste mit Matrikelnummern, nicht gespeichert")
            if not any(p["text"].strip() for p in pages):
                raise FetchError("Kein Text extrahierbar")
    except (FetchError, RuntimeError) as e:
        # Ein fehlgeschlagener Neuabruf darf eine bereits gute Fassung nicht entwerten.
        with tx(con):
            con.execute("UPDATE sources SET status=CASE WHEN document_id IS NULL THEN 'failed' ELSE status END,"
                        "error=?,fetched_at=?,access=CASE WHEN document_id IS NULL THEN ? ELSE access END WHERE id=?",
                        (str(e), now(), "login_required" if "Anmeldung" in str(e) or "Login" in str(e) else "unavailable", sid))
        raise FetchError(str(e)) from e
    with tx(con):
        if pages is not None:
            name = extract.save_text(sha, pages)
            con.execute(
                "INSERT INTO documents(sha256,path,text_path,content_type,pages,ocr_pages,title,type,university_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(sha256) DO UPDATE SET text_path=excluded.text_path,ocr_pages=excluded.ocr_pages",
                (sha, str(path.relative_to(config.DOCUMENTS)), name, ctype.split(";")[0], len(pages), sum(p["method"] == "ocr" for p in pages),
                 title or row["title"], type_ or row["type"], uni_id or row["university_id"], now()))
        did = con.execute("SELECT id FROM documents WHERE sha256=?", (sha,)).fetchone()[0]
        con.execute("UPDATE sources SET status=CASE WHEN status='analyzed' AND document_id=? THEN 'analyzed' ELSE 'fetched' END,"
                    "document_id=?,http_status=?,method=?,error=NULL,fetched_at=?,title=COALESCE(title,?),access=? WHERE id=?",
                    (did, did, code, method, now(), title or None, "downloaded" if is_pdf else "publicly_readable", sid))
        log(con, f"Abgerufen: {url}", uni_id or row["university_id"])
    return {**_row(con, sid), "cached": False, "duplicate": pages is None}


def import_local(con, file, uni_id: int, type_: str, title: str | None) -> dict:
    """Eigene Datei des Nutzers übernehmen. Das Original bleibt unverändert liegen."""
    body = file.read_bytes()
    if not body[:1024].lstrip().startswith(b"%PDF"):
        raise FetchError("Nur PDF-Dateien. Fotos vorher als PDF sichern")
    sha = hashlib.sha256(body).hexdigest()
    url = f"local:{sha[:16]}"
    if con.execute("SELECT 1 FROM documents WHERE sha256=?", (sha,)).fetchone():
        r = con.execute("SELECT id FROM sources WHERE document_id=(SELECT id FROM documents WHERE sha256=?) ORDER BY id LIMIT 1", (sha,)).fetchone()
        return {**_row(con, r["id"]), "duplicate": True}
    path = config.DOWNLOADS / f"{sha}.pdf"
    path.write_bytes(body)
    pages = extract.extract_pdf(path, False)
    if _is_roster(" ".join(p["text"] for p in pages)):
        path.unlink()
        raise FetchError("Vermutlich Teilnehmer- oder Notenliste mit Matrikelnummern, nicht gespeichert")
    title = title or file.stem
    with tx(con):
        did = con.execute("INSERT INTO documents(sha256,path,text_path,content_type,pages,ocr_pages,title,type,university_id,rights,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                          (sha, str(path.relative_to(config.DOCUMENTS)), extract.save_text(sha, pages), "application/pdf", len(pages),
                           sum(p["method"] == "ocr" for p in pages), title, type_, uni_id, "restricted", now())).lastrowid
        sid = con.execute("INSERT INTO sources(url,university_id,type,title,status,document_id,method,note,fetched_at,created_at) VALUES(?,?,?,?,'fetched',?,'local',?,?,?)",
                          (url, uni_id, type_, title, did, "Vom Nutzer bereitgestellt", now(), now())).lastrowid
        log(con, f"Eigene Datei übernommen: {title}", uni_id)
    return {**_row(con, sid), "duplicate": False}


def _row(con, sid) -> dict:
    return dict(con.execute("SELECT s.*,d.text_path,d.path,d.pages,d.ocr_pages,d.sha256 FROM sources s "
                            "LEFT JOIN documents d ON d.id=s.document_id WHERE s.id=?", (sid,)).fetchone())
