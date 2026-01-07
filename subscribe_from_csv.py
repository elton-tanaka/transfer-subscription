import csv
import time
from typing import List, Set, Tuple

from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

# Minimal scope to manage subscriptions (OAuth will prompt in browser)
SCOPES = ["https://www.googleapis.com/auth/youtube"]

CSV_PATH = "subscriptions.csv"
CSV_CHANNEL_ID_HEADER = "ID do canal"  # matches your CSV header
THROTTLE_SECONDS = 0.35


def load_channel_ids_from_csv(path: str, header: str) -> List[str]:
    """
    Reads channel IDs from a CSV exported by YouTube/Takeout style:
    ID do canal, URL do canal, Título do canal
    Returns a de-duplicated list preserving original order.
    Handles UTF-8 BOM safely.
    """
    raw_ids: List[str] = []

    # utf-8-sig removes BOM if present
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)

        # If the header doesn't match exactly, try a best-effort fallback
        # (e.g. different casing or extra spaces)
        fieldnames = reader.fieldnames or []
        header_map = {fn.strip().lower(): fn for fn in fieldnames}

        resolved_header = header
        if header not in fieldnames:
            key = header.strip().lower()
            if key in header_map:
                resolved_header = header_map[key]
            else:
                raise ValueError(
                    f"Could not find header '{header}' in CSV. Found headers: {fieldnames}"
                )

        for row in reader:
            cid = (row.get(resolved_header) or "").strip()
            if cid:
                raw_ids.append(cid)

    # De-dupe while preserving order
    seen: Set[str] = set()
    unique: List[str] = []
    for cid in raw_ids:
        if cid not in seen:
            seen.add(cid)
            unique.append(cid)

    return unique


def youtube_client(client_secrets_path: str = "client_secret.json"):
    flow = InstalledAppFlow.from_client_secrets_file(client_secrets_path, SCOPES)
    creds = flow.run_local_server(port=0)
    return build("youtube", "v3", credentials=creds)


def subscribe_to_channel(youtube, channel_id: str):
    body = {
        "snippet": {
            "resourceId": {
                "kind": "youtube#channel",
                "channelId": channel_id,
            }
        }
    }
    return youtube.subscriptions().insert(part="snippet", body=body).execute()


def is_already_subscribed_error(e: HttpError) -> bool:
    """
    YouTube returns different errors depending on state.
    We treat common cases as "skip": already subscribed / duplicate / invalid request.
    """
    status = getattr(e.resp, "status", None)
    if status in (400, 409):
        return True

    # Sometimes error details include reasons like 'subscriptionDuplicate'
    try:
        content = e.content.decode("utf-8", errors="ignore") if getattr(e, "content", None) else ""
        lowered = content.lower()
        if "subscriptionduplicate" in lowered or "already subscribed" in lowered:
            return True
    except Exception:
        pass

    return False


def main():
    channel_ids = load_channel_ids_from_csv(CSV_PATH, CSV_CHANNEL_ID_HEADER)

    # Optional sanity filter: Channel IDs are usually "UC..." (not required, but helps)
    channel_ids = [cid for cid in channel_ids if cid.startswith("UC")]

    if not channel_ids:
        raise SystemExit("No channel IDs found in the CSV (after filtering).")

    print(f"Loaded {len(channel_ids)} unique channel IDs from {CSV_PATH}")

    yt = youtube_client()

    ok = 0
    skipped = 0
    failed: List[Tuple[str, str]] = []

    for idx, cid in enumerate(channel_ids, start=1):
        try:
            subscribe_to_channel(yt, cid)
            ok += 1
            print(f"[{idx}/{len(channel_ids)}] OK    {cid}")
            time.sleep(THROTTLE_SECONDS)
        except HttpError as e:
            if is_already_subscribed_error(e):
                skipped += 1
                print(f"[{idx}/{len(channel_ids)}] SKIP  {cid} (already subscribed / duplicate)")
                time.sleep(0.15)
            else:
                status = getattr(e.resp, "status", None)
                content = e.content.decode("utf-8", errors="ignore") if getattr(e, "content", None) else str(e)
                failed.append((cid, f"HTTP {status}: {content[:200]}"))
                print(f"[{idx}/{len(channel_ids)}] FAIL  {cid} (HTTP {status})")
                time.sleep(1.0)

    print("\nDone.")
    print(f"  Subscribed: {ok}")
    print(f"  Skipped:    {skipped}")
    print(f"  Failed:     {len(failed)}")

    if failed:
        print("\nFailures (first 20):")
        for cid, err in failed[:20]:
            print(f"  - {cid} -> {err}")


if __name__ == "__main__":
    main()
