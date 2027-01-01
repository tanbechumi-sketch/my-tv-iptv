#!/usr/bin/env python3
"""
Automated IPTV playlist aggregator & live-probed verifier for CCTV + Provincial Satellite channels.
Fetches curated upstream sources, probes every stream URL concurrently for real HTTP 200
reachability & latency, discards dead/timed-out streams, sorts fastest-first, attaches EPG & logos,
and outputs clean M3U / TXT playlists ready for Android TV players.
"""

from __future__ import annotations

import concurrent.futures
import ipaddress
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
OUTPUT_DIR = ROOT / "output"

BEIJING_TZ = timezone(timedelta(hours=8))
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"

NOISE_PATTERNS = [
    r"\[.*?\]",
    r"\(.*?\)",
    r"（.*?）",
    r"【.*?】",
    r"\b(?:hd|fhd|uhd|1080p|720p|50fps|60fps|hevc|h265|ipv6|ipv4|v6|v4|sd)\b",
    r"(?:高清|超清|超高清|蓝光|标清|流畅|测试|备用|备|主|电信|联通|移动|广电)",
]

# Skip placeholder MP4 promo/notice clips that some aggregators inject
BLOCKED_URL_PATTERNS = (
    "vd2.bdstatic.com",
    "about1080p.mp4",
    "kwimgs.com",
)


@dataclass(frozen=True)
class StreamEntry:
    url: str
    is_ipv6: bool
    priority: int
    source_name: str
    latency_ms: int = 9999


def fetch_text(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    for enc in ("utf-8", "utf-8-sig", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def clean_url(raw_url: str) -> str | None:
    url = raw_url.strip()
    if not url or url.startswith("#"):
        return None
    if "$" in url:
        url = url.split("$", 1)[0].strip()
    if any(b in url for b in BLOCKED_URL_PATTERNS):
        return None
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return None
    host = parsed.hostname
    if not host or host in ("localhost", "127.0.0.1", "::1"):
        return None
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast:
            return None
    except ValueError:
        pass
    return url


def is_ipv6_literal(url: str) -> bool:
    host = urllib.parse.urlparse(url).hostname or ""
    try:
        return ipaddress.ip_address(host).version == 6
    except ValueError:
        return False


def probe_stream(entry: StreamEntry, timeout: float = 4.0) -> StreamEntry | None:
    """Verify the stream URL actually returns HTTP 200 and non-HTML video/M3U8 data."""
    if entry.is_ipv6:
        # GitHub Actions runners are IPv4-only, so IPv6 literals cannot be probed here.
        return None
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(
        entry.url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "*/*",
        },
    )
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            if resp.status != 200:
                return None
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text/html" in ctype:
                return None
            chunk = resp.read(512)
            if not chunk:
                return None
            # Reject HTML error pages disguised as 200 OK
            head_lower = chunk[:200].lower()
            if b"<html" in head_lower or b"<!doctype html" in head_lower:
                return None
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            return StreamEntry(
                url=entry.url,
                is_ipv6=entry.is_ipv6,
                priority=entry.priority,
                source_name=entry.source_name,
                latency_ms=elapsed_ms,
            )
    except Exception:
        return None


def normalize_name(raw_name: str) -> str:
    name = raw_name.strip().lower()
    is_cctv4k = bool(re.search(r"cctv[\s\-_]*4k", name))
    name = re.sub(r"[\s\-_]+\d+(?:\.\d+)?m\d*[a-z]*$", "", name, flags=re.IGNORECASE)
    for pat in NOISE_PATTERNS:
        name = re.sub(pat, "", name, flags=re.IGNORECASE)
    name = re.sub(r"[\s\-_·•.:：|/]+", "", name)
    if is_cctv4k:
        return "cctv4k"
    return name


def build_alias_index(channels_cfg: dict) -> dict[str, str]:
    alias_map: dict[str, str] = {}
    for group in channels_cfg["groups"]:
        for ch in group["channels"]:
            canonical = ch["name"]
            for alias in [canonical, ch["tvg_name"], *ch.get("aliases", [])]:
                key = normalize_name(alias)
                if key:
                    alias_map[key] = canonical
    return alias_map


def match_channel(raw_name: str, alias_map: dict[str, str]) -> str | None:
    key = normalize_name(raw_name)
    if not key:
        return None
    if key in alias_map:
        return alias_map[key]

    m = re.match(r"^cctv(\d+)(\+?)", key)
    if m:
        cctv_key = f"cctv{m.group(1)}{m.group(2)}"
        if cctv_key in alias_map:
            return alias_map[cctv_key]

    idx = key.find("卫视")
    if idx != -1:
        candidate = key[: idx + 2]
        if candidate in alias_map:
            return alias_map[candidate]

    return None


def parse_playlist(text: str) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    current_name: str | None = None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            title = line.rsplit(",", 1)[-1].strip() if "," in line else ""
            if not title:
                m = re.search(r'tvg-name="([^"]+)"', line)
                title = m.group(1).strip() if m else ""
            current_name = title
        elif line.startswith("#"):
            continue
        elif current_name is not None:
            items.append((current_name, line))
            current_name = None
        elif "," in line and not line.endswith("#genre#"):
            name_part, url_part = line.split(",", 1)
            if url_part.strip().startswith(("http://", "https://")):
                items.append((name_part.strip(), url_part.strip()))

    return items


def write_m3u(
    path: Path,
    channels_cfg: dict,
    selected: dict[str, list[StreamEntry]],
    epg_url: str,
    logo_base: str,
) -> int:
    lines = [f'#EXTM3U x-tvg-url="{epg_url}"']
    total_streams = 0

    for group in channels_cfg["groups"]:
        group_name = group["name"]
        for ch in group["channels"]:
            cname = ch["name"]
            entries = selected.get(cname, [])
            if not entries:
                continue
            tvg_name = ch["tvg_name"]
            logo_url = f"{logo_base}{ch['logo']}"
            for entry in entries:
                lines.append(
                    f'#EXTINF:-1 tvg-id="{tvg_name}" tvg-name="{tvg_name}" '
                    f'tvg-logo="{logo_url}" group-title="{group_name}",{cname}'
                )
                lines.append(entry.url)
                total_streams += 1

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return total_streams


def write_txt(
    path: Path,
    channels_cfg: dict,
    selected: dict[str, list[StreamEntry]],
) -> int:
    lines: list[str] = []
    total_streams = 0

    for group in channels_cfg["groups"]:
        group_lines: list[str] = []
        for ch in group["channels"]:
            cname = ch["name"]
            for entry in selected.get(cname, []):
                group_lines.append(f"{cname},{entry.url}")
                total_streams += 1
        if group_lines:
            lines.append(f"{group['name']},#genre#")
            lines.extend(group_lines)
            lines.append("")

    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return total_streams


CHINA_PRIORITY_HINTS = (
    "cmsrict.com",
    "gitv_live",
    "bestv.cn",
    "cztv.com",
    "mgtv.com",
    "zohi.tv",
    "chinamobile.com",
    "tsfile/live",
    "txiptv",
    "pltv",
    "hls.cntv",
    ".cn/",
)


def china_priority_rank(url: str) -> int:
    lowered = url.lower()
    if any(hint in lowered for hint in CHINA_PRIORITY_HINTS):
        return 0
    return 1


def main() -> int:
    sources_cfg = json.loads((CONFIG_DIR / "sources.json").read_text(encoding="utf-8"))
    channels_cfg = json.loads((CONFIG_DIR / "channels.json").read_text(encoding="utf-8"))
    alias_map = build_alias_index(channels_cfg)

    candidates: dict[str, list[StreamEntry]] = {}
    seen_per_channel: dict[str, set[str]] = {}
    source_stats: list[dict] = []

    for src in sources_cfg["sources"]:
        src_name = src["name"]
        src_url = src["url"]
        priority = int(src.get("priority", 10))
        matched_count = 0
        status = "ok"
        error_msg = ""

        try:
            text = fetch_text(src_url)
            pairs = parse_playlist(text)
            for raw_name, raw_url in pairs:
                canonical = match_channel(raw_name, alias_map)
                if not canonical:
                    continue
                url = clean_url(raw_url)
                if not url:
                    continue
                seen = seen_per_channel.setdefault(canonical, set())
                if url in seen:
                    continue
                seen.add(url)
                candidates.setdefault(canonical, []).append(
                    StreamEntry(
                        url=url,
                        is_ipv6=is_ipv6_literal(url),
                        priority=priority,
                        source_name=src_name,
                    )
                )
                matched_count += 1
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            status = "error"
            error_msg = str(exc)
            print(f"[WARN] Failed to fetch {src_name}: {exc}", file=sys.stderr)

        source_stats.append(
            {
                "name": src_name,
                "status": status,
                "matched_streams": matched_count,
                "error": error_msg,
            }
        )
        print(f"[{status.upper()}] {src_name}: +{matched_count} candidate streams")

    # Deduplicate across all channels for concurrent probing
    unique_entries: dict[str, StreamEntry] = {}
    for entries in candidates.values():
        for e in entries:
            if not e.is_ipv6 and e.url not in unique_entries:
                unique_entries[e.url] = e

    timeout = float(sources_cfg.get("probe_timeout_seconds", 4))
    workers = int(sources_cfg.get("probe_workers", 40))
    print(f"Probing {len(unique_entries)} unique streams concurrently (timeout={timeout}s)...")

    alive_by_url: dict[str, StreamEntry] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        future_map = {ex.submit(probe_stream, e, timeout): url for url, e in unique_entries.items()}
        for fut in concurrent.futures.as_completed(future_map):
            res = fut.result()
            if res is not None:
                alive_by_url[res.url] = res

    print(f"Alive streams verified: {len(alive_by_url)} / {len(unique_entries)}")

    max_total = int(sources_cfg.get("max_urls_per_channel", 6))
    selected_live: dict[str, list[StreamEntry]] = {}
    selected_v6: dict[str, list[StreamEntry]] = {}

    for group in channels_cfg["groups"]:
        for ch in group["channels"]:
            cname = ch["name"]
            entries = candidates.get(cname, [])
            verified = [alive_by_url[e.url] for e in entries if e.url in alive_by_url]
            # Sort: China domestic CDN/ISP streams first, HTTP before HTTPS (for Android 5.1 TLS), then lowest latency
            verified.sort(
                key=lambda e: (
                    china_priority_rank(e.url),
                    0 if e.url.startswith("http://") else 1,
                    e.latency_ms,
                    e.priority,
                )
            )
            if verified:
                selected_live[cname] = verified[:max_total]

            v6_entries = [e for e in entries if e.is_ipv6][:4]
            if v6_entries:
                selected_v6[cname] = v6_entries

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    epg_url = sources_cfg["epg_url"]
    logo_base = sources_cfg["logo_base"]

    total_live = write_m3u(OUTPUT_DIR / "live.m3u", channels_cfg, selected_live, epg_url, logo_base)
    write_txt(OUTPUT_DIR / "live.txt", channels_cfg, selected_live)
    write_m3u(OUTPUT_DIR / "ipv4.m3u", channels_cfg, selected_live, epg_url, logo_base)
    total_v6 = write_m3u(OUTPUT_DIR / "ipv6.m3u", channels_cfg, selected_v6, epg_url, logo_base)

    now_bj = datetime.now(BEIJING_TZ).strftime("%Y-%m-%d %H:%M:%S (UTC+8)")
    all_channel_names = [ch["name"] for g in channels_cfg["groups"] for ch in g["channels"]]
    covered = [c for c in all_channel_names if c in selected_live]
    missing = [c for c in all_channel_names if c not in selected_live]

    status_payload = {
        "updated_at": now_bj,
        "total_channels_configured": len(all_channel_names),
        "channels_covered": len(covered),
        "channels_missing": missing,
        "total_streams_verified_live": total_live,
        "total_streams_ipv6": total_v6,
        "sources": source_stats,
    }
    (OUTPUT_DIR / "status.json").write_text(
        json.dumps(status_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    report_lines = [
        "# 直播源更新状态报告（全量实测验活）",
        "",
        f"- **最近更新时间**：{now_bj}",
        f"- **实测可用频道**：{len(covered)} / {len(all_channel_names)}",
        f"- **实测可用线路 (`live.m3u`) 条数**：{total_live}（已剔除超时与死链，按响应速度排序，HTTP 优先兼容老安卓 5.1）",
        "",
        "## 频道明细",
        "",
        "| 分组 | 频道 | 实测可用源数 | 最快响应 (ms) |",
        "| --- | --- | ---: | ---: |",
    ]
    for group in channels_cfg["groups"]:
        for ch in group["channels"]:
            cname = ch["name"]
            items = selected_live.get(cname, [])
            best_ms = f"{items[0].latency_ms}" if items else "-"
            report_lines.append(f"| {group['name']} | {cname} | {len(items)} | {best_ms} |")

    (OUTPUT_DIR / "REPORT.md").write_text("\n".join(report_lines) + "\n", encoding="utf-8")

    print(f"\nDone! Verified live {len(covered)}/{len(all_channel_names)} channels ({total_live} streams).")
    if missing:
        print(f"Missing channels: {', '.join(missing)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
