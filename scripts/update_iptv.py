#!/usr/bin/env python3
"""
Automated IPTV playlist aggregator & cleaner for CCTV + Provincial Satellite channels.
Prioritizes IPv6 streams with IPv4 fallbacks, deduplicates URLs, attaches EPG & logos,
and outputs M3U / TXT playlists ready for Android TV players (mytv-android, yourtv, etc.).
"""

from __future__ import annotations

import ipaddress
import json
import re
import sys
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


@dataclass(frozen=True)
class StreamEntry:
    url: str
    is_ipv6: bool
    priority: int
    source_name: str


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
    # Remove trailing display tags like "$IPv6高清" used in TXT playlists
    if "$" in url:
        url = url.split("$", 1)[0].strip()
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https", "rtmp", "rtsp"):
        return None
    host = parsed.hostname
    if not host:
        return None
    if host in ("localhost", "127.0.0.1", "::1"):
        return None
    # Filter private LAN IPv4/IPv6 addresses (e.g. local udpxy 192.168.x.x)
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast:
            return None
    except ValueError:
        pass
    return url


def detect_is_ipv6(url: str, ip_hint: str, raw_title: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname or ""
    try:
        ip = ipaddress.ip_address(host)
        return ip.version == 6
    except ValueError:
        pass
    if ip_hint == "ipv6":
        return True
    if ip_hint == "ipv4":
        return False
    lowered = f"{url} {raw_title}".lower()
    if "ipv6" in lowered or ".v6." in lowered:
        return True
    return False


def normalize_name(raw_name: str) -> str:
    name = raw_name.strip().lower()
    # Keep "4k" if it's specifically CCTV-4K
    is_cctv4k = bool(re.search(r"cctv[\s\-_]*4k", name))
    # Strip bitrate/resolution suffixes like "_8m1080", "_5.5m1080hevc" before removing underscores
    name = re.sub(r"[\s\-_]+\d+(?:\.\d+)?m\d*[a-z]*$", "", name, flags=re.IGNORECASE)
    for pat in NOISE_PATTERNS:
        name = re.sub(pat, "", name, flags=re.IGNORECASE)
    # Remove whitespace, dashes, underscores, dots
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

    # Exact CCTV number fallback (e.g., "cctv5体育赛事" -> cctv5+, "cctv13新闻频道" -> cctv13)
    m = re.match(r"^cctv(\d+)(\+?)", key)
    if m:
        num, plus = m.group(1), m.group(2)
        cctv_key = f"cctv{num}{plus}"
        if cctv_key in alias_map:
            return alias_map[cctv_key]

    # Satellite channel prefix fallback (e.g., "湖南卫视4k" -> "湖南卫视")
    for suffix in ("卫视",):
        idx = key.find(suffix)
        if idx != -1:
            candidate = key[: idx + len(suffix)]
            if candidate in alias_map:
                return alias_map[candidate]

    return None


def parse_playlist(text: str) -> list[tuple[str, str]]:
    """Parse both M3U/M3U8 and TXT ('Name,URL') playlists into (raw_name, raw_url) pairs."""
    items: list[tuple[str, str]] = []
    lines = text.splitlines()
    current_name: str | None = None

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            # Extract tvg-name or trailing channel title after comma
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
            if url_part.strip().startswith(("http://", "https://", "rtmp://", "rtsp://")):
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


def main() -> int:
    sources_cfg = json.loads((CONFIG_DIR / "sources.json").read_text(encoding="utf-8"))
    channels_cfg = json.loads((CONFIG_DIR / "channels.json").read_text(encoding="utf-8"))
    alias_map = build_alias_index(channels_cfg)

    collected: dict[str, list[StreamEntry]] = {}
    seen_per_channel: dict[str, set[str]] = {}
    source_stats: list[dict] = []

    for src in sources_cfg["sources"]:
        src_name = src["name"]
        src_url = src["url"]
        ip_hint = src.get("ip_hint", "auto")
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
                is_v6 = detect_is_ipv6(url, ip_hint, raw_name)
                collected.setdefault(canonical, []).append(
                    StreamEntry(
                        url=url,
                        is_ipv6=is_v6,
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
        print(f"[{status.upper()}] {src_name}: +{matched_count} streams")

    max_v6 = int(sources_cfg.get("max_ipv6_per_channel", 5))
    max_v4 = int(sources_cfg.get("max_ipv4_per_channel", 3))
    max_total = int(sources_cfg.get("max_urls_per_channel", 8))

    selected_all: dict[str, list[StreamEntry]] = {}
    selected_v6: dict[str, list[StreamEntry]] = {}
    selected_v4: dict[str, list[StreamEntry]] = {}

    for group in channels_cfg["groups"]:
        for ch in group["channels"]:
            cname = ch["name"]
            entries = collected.get(cname, [])
            v6_list = sorted([e for e in entries if e.is_ipv6], key=lambda e: e.priority)[:max_v6]
            v4_list = sorted([e for e in entries if not e.is_ipv6], key=lambda e: e.priority)[:max_v4]

            # IPv6 first, IPv4 fallback
            merged = (v6_list + v4_list)[:max_total]
            if merged:
                selected_all[cname] = merged
            if v6_list:
                selected_v6[cname] = v6_list
            if v4_list:
                selected_v4[cname] = v4_list

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    epg_url = sources_cfg["epg_url"]
    logo_base = sources_cfg["logo_base"]

    total_all = write_m3u(OUTPUT_DIR / "live.m3u", channels_cfg, selected_all, epg_url, logo_base)
    write_txt(OUTPUT_DIR / "live.txt", channels_cfg, selected_all)
    total_v6 = write_m3u(OUTPUT_DIR / "ipv6.m3u", channels_cfg, selected_v6, epg_url, logo_base)
    total_v4 = write_m3u(OUTPUT_DIR / "ipv4.m3u", channels_cfg, selected_v4, epg_url, logo_base)

    now_bj = datetime.now(BEIJING_TZ).strftime("%Y-%m-%d %H:%M:%S (UTC+8)")
    all_channel_names = [ch["name"] for g in channels_cfg["groups"] for ch in g["channels"]]
    covered = [c for c in all_channel_names if c in selected_all]
    missing = [c for c in all_channel_names if c not in selected_all]

    status_payload = {
        "updated_at": now_bj,
        "total_channels_configured": len(all_channel_names),
        "channels_covered": len(covered),
        "channels_missing": missing,
        "total_streams_live": total_all,
        "total_streams_ipv6": total_v6,
        "total_streams_ipv4": total_v4,
        "sources": source_stats,
    }
    (OUTPUT_DIR / "status.json").write_text(
        json.dumps(status_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    report_lines = [
        "# 直播源更新状态报告",
        "",
        f"- **最近更新时间**：{now_bj}",
        f"- **覆盖频道**：{len(covered)} / {len(all_channel_names)}",
        f"- **主力源 (`live.m3u`) 条数**：{total_all}（IPv6: {total_v6}，IPv4: {total_v4}）",
        "",
        "## 频道明细",
        "",
        "| 分组 | 频道 | IPv6 源数 | IPv4 源数 | 合计 |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for group in channels_cfg["groups"]:
        for ch in group["channels"]:
            cname = ch["name"]
            v6_n = len(selected_v6.get(cname, []))
            v4_n = len(selected_v4.get(cname, []))
            tot_n = len(selected_all.get(cname, []))
            report_lines.append(f"| {group['name']} | {cname} | {v6_n} | {v4_n} | {tot_n} |")

    (OUTPUT_DIR / "REPORT.md").write_text("\n".join(report_lines) + "\n", encoding="utf-8")

    print(
        f"\nDone! Covered {len(covered)}/{len(all_channel_names)} channels "
        f"(live={total_all}, ipv6={total_v6}, ipv4={total_v4})."
    )
    if missing:
        print(f"Missing channels: {', '.join(missing)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
