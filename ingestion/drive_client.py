#!/usr/bin/env python3
"""Minimal Google Drive v3 client (urllib, supportsAllDrives).

Auth options, in order:
  1. GOOGLE_DRIVE_ACCESS_TOKEN env var (any valid OAuth2 bearer token —
     easiest for a personal script: `gcloud auth print-access-token`).
  2. Service account JSON at GOOGLE_APPLICATION_CREDENTIALS (or
     --service-account PATH) via google-auth if installed; the account
     must be shared onto the corpus folders.
Folder IDs default to the live corpus layout (PENDING/COMPLETED/FAILED
are siblings); override with env or CLI flags.
"""
import json
import mimetypes
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

API = "https://www.googleapis.com/drive/v3"

PENDING_FOLDER_ID = os.environ.get("CORPUS_PENDING_FOLDER_ID", "1fU4SWfgfGgAAXm_o04mkZr-4strzWKFC")
COMPLETED_FOLDER_ID = os.environ.get("CORPUS_COMPLETED_FOLDER_ID", "19zBcbMJhNH9iH16Anjvwr6L5ozgoN6TV")
FAILED_FOLDER_ID = os.environ.get("CORPUS_FAILED_FOLDER_ID", "17_2ARea4uVnaIBw98WQA4MKWbYiIZerH")
FOLDER_MIME = "application/vnd.google-apps.folder"


class DriveError(RuntimeError):
    pass


def _access_token(service_account: str = None) -> str:
    token = os.environ.get("GOOGLE_DRIVE_ACCESS_TOKEN") or os.environ.get("GOOGLE_ACCESS_TOKEN")
    if token:
        return token
    creds_path = service_account or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if creds_path:
        try:
            from google.oauth2 import service_account as sa
            from google.auth.transport.requests import Request
        except ImportError as e:
            raise DriveError(
                "service-account auth needs `pip install google-auth requests`; "
                f"or set GOOGLE_DRIVE_ACCESS_TOKEN ({e})")
        creds = sa.Credentials.from_service_account_file(
            creds_path, scopes=["https://www.googleapis.com/auth/drive"])
        creds.refresh(Request())
        return creds.token
    raise DriveError(
        "no Drive credentials: set GOOGLE_DRIVE_ACCESS_TOKEN "
        "(e.g. from `gcloud auth print-access-token`) or "
        "GOOGLE_APPLICATION_CREDENTIALS to a service-account JSON shared "
        "onto the corpus folders")


class DriveClient:
    def __init__(self, token: str = None, service_account: str = None, retries: int = 4):
        self.token = token or _access_token(service_account)
        self.retries = retries

    def _request(self, method, url, data=None, headers=None):
        last = None
        for attempt in range(self.retries):
            req = urllib.request.Request(url, data=data, method=method)
            req.add_header("Authorization", f"Bearer {self.token}")
            for k, v in (headers or {}).items():
                req.add_header(k, v)
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    return resp.read(), resp.headers
            except urllib.error.HTTPError as e:
                last = e
                body = e.read().decode("utf-8", "replace")[:1000]
                quota = e.code == 403 and (
                    "rateLimitExceeded" in body
                    or "userRateLimitExceeded" in body
                    or "Quota exceeded" in body)
                retryable = e.code in (429, 500, 502, 503, 504) or quota
                if retryable and attempt < self.retries - 1:
                    # Drive quota windows are per-minute; brief backoff is
                    # not enough for 403 quota errors, so wait longer.
                    time.sleep(10 * (2 ** attempt) if quota else 2 ** attempt)
                    continue
                raise DriveError(f"{method} {url} -> HTTP {e.code}: {body[:500]}") from e
        raise DriveError(str(last))

    def _json(self, method, path, payload=None, params=None):
        url = API + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(payload).encode() if payload is not None else None
        raw, _ = self._request(method, url, data,
                                {"Content-Type": "application/json"} if data else {})
        return json.loads(raw) if raw else {}

    # ── listing / lookup ─────────────────────────────────────────────
    def list_folder(self, folder_id: str) -> list:
        files, token = [], None
        fields = "files(id,name,mimeType,parents,size,md5Checksum,modifiedTime),nextPageToken"
        while True:
            params = {
                "q": f"'{folder_id}' in parents and trashed = false",
                "fields": fields, "pageSize": 1000,
                "supportsAllDrives": "true", "includeItemsFromAllDrives": "true",
                "orderBy": "name",
            }
            if token:
                params["pageToken"] = token
            resp = self._json("GET", "/files", params=params)
            files.extend(resp.get("files", []))
            token = resp.get("nextPageToken")
            if not token:
                return files

    def find_folder(self, parent_id: str, name: str):
        for f in self.list_folder(parent_id):
            if f["name"] == name and f.get("mimeType") == FOLDER_MIME:
                return f["id"]
        return None

    def ensure_folder(self, parent_id: str, name: str) -> str:
        existing = self.find_folder(parent_id, name)
        if existing:
            return existing
        resp = self._json("POST", "/files", {
            "name": name, "mimeType": FOLDER_MIME, "parents": [parent_id],
        }, params={"supportsAllDrives": "true"})
        return resp["id"]

    def names_in(self, folder_id: str) -> set:
        return {f["name"] for f in self.list_folder(folder_id)}

    # ── content ──────────────────────────────────────────────────────
    def download(self, file_id: str) -> bytes:
        url = f"{API}/files/{file_id}?alt=media&supportsAllDrives=true"
        data, _ = self._request("GET", url)
        return data

    def upload_text(self, folder_id: str, name: str, text: str,
                    mime_type: str = "text/plain") -> str:
        body = text.encode("utf-8")
        boundary = "corpus-ingestion-" + uuid.uuid4().hex
        meta = json.dumps({"name": name, "parents": [folder_id]}).encode()
        payload = (
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode()
            + meta
            + f"\r\n--{boundary}\r\nContent-Type: {mime_type}\r\n\r\n".encode()
            + body
            + f"\r\n--{boundary}--\r\n".encode())
        url = ("https://www.googleapis.com/upload/drive/v3/files"
               "?uploadType=multipart&supportsAllDrives=true")
        raw, _ = self._request("POST", url, payload,
                               {"Content-Type": f"multipart/related; boundary={boundary}"})
        return json.loads(raw)["id"]

    # ── move (add + remove parent in ONE update = atomic-ish) ───────
    def move(self, file_id: str, dest_folder_id: str, current_parent: str,
             new_name: str = None) -> dict:
        # Drive v3 expects addParents/removeParents as QUERY parameters,
        # not JSON body fields. Putting them in the body is silently
        # ignored by Drive (the file stays in its old folder), so verify
        # the returned parents before callers treat the move as done.
        payload = {"name": new_name} if new_name else None
        resp = self._json(
            "PATCH", f"/files/{file_id}", payload,
            params={"supportsAllDrives": "true",
                    "fields": "id,name,parents",
                    "addParents": dest_folder_id,
                    "removeParents": current_parent})
        parents = resp.get("parents") or []
        if parents and (dest_folder_id not in parents
                        or current_parent in parents):
            raise DriveError(
                f"move verification failed for file {file_id}: "
                f"expected parents to include {dest_folder_id} and exclude "
                f"{current_parent}, got {parents}")
        return resp

    @staticmethod
    def conflict_free_name(name: str, existing: set) -> str:
        """Preserve the original filename; on conflict append a timestamp."""
        if name not in existing:
            return name
        stem, dot, ext = name.rpartition(".")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        candidate = f"{stem}-{stamp}.{ext}" if dot else f"{name}-{stamp}"
        n = 2
        base = candidate
        while candidate in existing:
            candidate = f"{base[:-len(ext)-1] if dot else base}-{n}.{ext}" if dot else f"{base}-{n}"
            n += 1
        return candidate


# mime guessing for registry rows
def guess_mime(name: str) -> str:
    mime, _ = mimetypes.guess_type(name)
    return mime or "application/octet-stream"
