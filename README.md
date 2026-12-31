# 我的专属自动更新 IPTV 直播源（my-tv-iptv）

专为 **KTC 50JD 01（T50K4 / 京东OS）** 及各类 Android TV / 电视盒子定制的免费高清电视直播源仓库：

- **频道精选**：央视全套（含 **CCTV-5 体育、CCTV-5+ 体育赛事、CCTV-6 电影、CCTV-4K 超高清**）+ 全国 34 个省级卫视，共 53 个主流频道，无杂乱垃圾台。
- **IPv6 优先 + IPv4 兜底**：每个频道默认优先排列多条高清 IPv6 源，并附带 IPv4 备用源；当某条线路卡顿或失效时，电视播放器可自动切换下一条。
- **全自动更新**：通过 GitHub Actions 每 6 小时自动聚合更新并提交到 `output/`，电视端只需填一次订阅链接即可长期免维护。
- **自带 EPG 节目单与高清台标**：支持在播放器中查看当前/预告节目单。

---

## 一、电视端直接可用的订阅链接

> 国内电视直接访问 `raw.githubusercontent.com` 有时会较慢，**推荐优先填「国内加速链接」**。

### 1. 主力推荐版（IPv6 优先 + IPv4 兜底，含节目单与台标）
* **国内加速（jsDelivr，推荐）**：
  ```text
  https://fastly.jsdelivr.net/gh/tanbechumi-sketch/my-tv-iptv@main/output/live.m3u
  ```
* **国内加速（gh-proxy 备用）**：
  ```text
  https://gh-proxy.com/https://raw.githubusercontent.com/tanbechumi-sketch/my-tv-iptv/main/output/live.m3u
  ```
* **GitHub 直连**：
  ```text
  https://raw.githubusercontent.com/tanbechumi-sketch/my-tv-iptv/main/output/live.m3u
  ```

### 2. 其他格式（按需选用）
| 版本 | 适用场景 | 订阅链接（jsDelivr 加速） |
| --- | --- | --- |
| **TXT 兼容版** | TVBox / 影视仓 / 老版 my-tv | `https://fastly.jsdelivr.net/gh/tanbechumi-sketch/my-tv-iptv@main/output/live.txt` |
| **纯 IPv6 版** | 家里已开 IPv6 且只想用纯 IPv6 源 | `https://fastly.jsdelivr.net/gh/tanbechumi-sketch/my-tv-iptv@main/output/ipv6.m3u` |
| **纯 IPv4 版** | 手机热点或无 IPv6 网络环境 | `https://fastly.jsdelivr.net/gh/tanbechumi-sketch/my-tv-iptv@main/output/ipv4.m3u` |

实时频道覆盖统计见：[output/REPORT.md](./output/REPORT.md)

---

## 二、KTC 50JD 01（T50K4）安装与配置步骤

### 第 1 步：下载免费开源电视播放器 APK
推荐在电脑或手机上前往以下任一开源项目下载最新版 `.apk`：
1. **首选：[mytv-android Releases](https://github.com/mytv-android/mytv-android/releases)**（界面美观、支持遥控器选台、开机自启、多内核切换、自动换源）
2. **备选：[horsemail/yourtv Releases](https://github.com/horsemail/yourtv/releases)**（同时支持 IPTV 源与网页直播源）
3. **免源兜底：[WebViewTvLive Releases](https://github.com/hxh19950701/WebViewTvLive/releases)**（直连央视/卫视官网网页直播，不需要填订阅链接，适合当备用）

### 第 2 步：把 APK 装到 KTC T50K4 电视上
1. 将下载好的 `.apk` 文件拷贝到 U 盘根目录（建议 FAT32 格式 U 盘）。
2. 在电视上打开 **设置 → 安全与隐私 / 账号与安全 → 允许安装未知来源应用**（不同版本京东OS 名称略有差异）。
3. 将 U 盘插到电视背面的 USB 接口，打开电视自带的「媒体中心 / 文件管理」，找到 `.apk` 文件按遥控器确认键安装。
4. *如果电视自带文件管理隐藏了 `.apk` 文件*：可在手机安装「甲壳虫 ADB 助手」，在电视「设置 → 关于本机」里连续点击版本号开启「开发者模式 / ADB 调试」，手机和电视连同一个 Wi-Fi 后直接局域网推送安装。

### 第 3 步：填入你的专属订阅链接
1. 打开装好的 **电视直播（mytv-android）**。
2. 按遥控器 **菜单键 / 确认键** 进入 **设置 → 订阅源管理**。
3. 选择「新增订阅源」（也可以扫码用手机浏览器直接把链接粘贴推送到电视，不用遥控器一个个敲字母！）。
4. 填入上面的 **主力推荐版链接**，保存并刷新，即可直接按上下键换台看 CCTV-1~17（含 CCTV-5/5+/6）及各大卫视。
5. 建议在播放器设置中开启：**「开机自启动」** 和 **「播放失败自动切换下一线路」**。

---

## 三、自定义与手动更新

* **增删频道**：编辑 [`config/channels.json`](./config/channels.json)
* **增删上游源**：编辑 [`config/sources.json`](./config/sources.json)
* **手动立即更新**：打开本仓库顶部的 **Actions → Auto Update IPTV Playlists → Run workflow**
