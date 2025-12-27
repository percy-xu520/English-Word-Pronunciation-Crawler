"""
剑桥词典 + 有道词典 双源发音爬虫
- 剑桥词典优先，失败重试 10 次
- 剑桥失败后自动切换有道词典，重试 3 次
- 全部失败才记录到 missing_words
"""

import os
import re
import asyncio
import random
from urllib.parse import urljoin, quote
from typing import Optional, List, Tuple

import aiohttp
import aiofiles
import pandas as pd
from bs4 import BeautifulSoup

# ============== Jupyter 兼容处理 ==============
import nest_asyncio
nest_asyncio.apply()

# ============== 剑桥词典配置 ==============
CAMBRIDGE_BASE = "https://dictionary.cambridge.org"
CAMBRIDGE_SEARCH_URL = CAMBRIDGE_BASE + "/dictionary/english/{}"

# ============== 有道词典配置 ==============
# type=0: 美式, type=1: 英式
YOUDAO_VOICE_URL = "https://dict.youdao.com/dictvoice?audio={word}&type={type}"

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

YOUDAO_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://dict.youdao.com/",
}

# ============== 配置参数 ==============
MAX_CONCURRENT = 5
REQUEST_DELAY = (0.3, 0.8)
BATCH_DELAY = 2.0
BATCH_SIZE = 20
TIMEOUT = 20
MIN_FILE_SIZE = 1024

# ⭐ 重试次数配置
CAMBRIDGE_RETRY_TIMES = 10  # 剑桥词典重试次数
YOUDAO_RETRY_TIMES = 3      # 有道词典重试次数
RETRY_DELAY = 1.0           # 重试间隔


def _safe_filename(s: str) -> str:
    s = s.strip()
    s = re.sub(r"[^\w\-\.]+", "_", s)
    return s or "audio"


def _classify_accent(text: str, classes: str) -> Optional[str]:
    t = (text or "").lower()
    c = (classes or "").lower()
    if re.search(r"\buk\b", t) or "british" in t or " uk " in f" {c} ":
        return "uk"
    if re.search(r"\bus\b", t) or "american" in t or " us " in f" {c} ":
        return "us"
    return None


def _first_entry_container(soup: BeautifulSoup):
    entry = soup.select_one(".entry-body__el")
    if entry:
        return entry
    entry = soup.select_one(".entry-body")
    if entry:
        return entry
    return soup


def _extract_all_uk_us_mp3_from_entry(entry_soup: BeautifulSoup) -> dict:
    """从主词条 entry 中提取所有 UK/US mp3 URL"""
    found = {"uk": [], "us": []}

    pron_blocks = entry_soup.select(".pron-info")
    if not pron_blocks:
        pron_blocks = entry_soup.select("audio")

    for blk in pron_blocks:
        audio = blk if blk.name == "audio" else blk.select_one("audio")
        if not audio:
            continue

        blk_text = " ".join(blk.stripped_strings) if hasattr(blk, "stripped_strings") else ""
        blk_classes = " ".join(blk.get("class", [])) if hasattr(blk, "get") else ""
        aria = audio.get("aria-label", "") or ""
        audio_classes = " ".join(audio.get("class", []))
        hint_text = f"{blk_text} {aria}"
        hint_classes = f"{blk_classes} {audio_classes}"

        accent = _classify_accent(hint_text, hint_classes)

        if accent is None:
            parent = blk.parent
            for _ in range(2):
                if not parent:
                    break
                p_text = " ".join(parent.stripped_strings)
                p_cls = " ".join(parent.get("class", []))
                accent = _classify_accent(p_text, p_cls)
                if accent:
                    break
                parent = parent.parent

        if accent not in ("uk", "us"):
            continue

        sources = audio.select('source[src$=".mp3"], source[src*=".mp3"]')
        if not sources:
            src_val = audio.get("src")
            if src_val:
                mp3_url = urljoin(CAMBRIDGE_BASE, src_val)
                if ".mp3" in mp3_url.lower():
                    found[accent].append(mp3_url)
            continue

        for s in sources:
            src_val = s.get("src")
            if not src_val:
                continue
            mp3_url = urljoin(CAMBRIDGE_BASE, src_val)
            if ".mp3" not in mp3_url.lower():
                continue
            found[accent].append(mp3_url)

    for k in ("uk", "us"):
        seen = set()
        uniq = []
        for u in found[k]:
            if u not in seen:
                seen.add(u)
                uniq.append(u)
        found[k] = uniq

    return found


class DualSourceCrawler:
    """双源爬虫：剑桥词典 + 有道词典备用"""

    def __init__(
        self,
        max_concurrent: int = MAX_CONCURRENT,
        request_delay: tuple = REQUEST_DELAY,
    ):
        self.semaphore = asyncio.Semaphore(max_concurrent)
        self.request_delay = request_delay
        self.session: Optional[aiohttp.ClientSession] = None

        # 统计
        self.crawled: List[str] = []
        self.missing: List[str] = []
        self.cambridge_success: List[str] = []  # 剑桥成功的
        self.youdao_success: List[str] = []     # 有道成功的
        self.progress_lock = asyncio.Lock()
        self.counter = 0
        self.total = 0

    async def __aenter__(self):
        connector = aiohttp.TCPConnector(
            limit=MAX_CONCURRENT * 2,
            limit_per_host=MAX_CONCURRENT,
            keepalive_timeout=30,
        )
        timeout = aiohttp.ClientTimeout(total=TIMEOUT)
        self.session = aiohttp.ClientSession(
            connector=connector,
            timeout=timeout,
        )
        return self

    async def __aexit__(self, *args):
        if self.session:
            await self.session.close()

    # ==================== 剑桥词典方法 ====================
    
    async def _cambridge_fetch_html(self, url: str) -> Optional[str]:
        """获取剑桥词典页面 HTML"""
        for attempt in range(CAMBRIDGE_RETRY_TIMES):
            try:
                async with self.session.get(url, headers=DEFAULT_HEADERS) as resp:
                    if resp.status == 200:
                        return await resp.text()
                    elif resp.status == 404:
                        return None
                    elif resp.status == 429:
                        await asyncio.sleep(RETRY_DELAY * (attempt + 2))
                    else:
                        if attempt < CAMBRIDGE_RETRY_TIMES - 1:
                            await asyncio.sleep(RETRY_DELAY)
            except asyncio.TimeoutError:
                if attempt < CAMBRIDGE_RETRY_TIMES - 1:
                    await asyncio.sleep(RETRY_DELAY)
            except Exception:
                if attempt < CAMBRIDGE_RETRY_TIMES - 1:
                    await asyncio.sleep(RETRY_DELAY)
        return None

    async def _cambridge_download_mp3(self, url: str, out_path: str) -> bool:
        """从剑桥词典下载 MP3，重试 10 次"""
        for attempt in range(CAMBRIDGE_RETRY_TIMES):
            try:
                async with self.session.get(url, headers=DEFAULT_HEADERS) as resp:
                    if resp.status != 200:
                        if attempt < CAMBRIDGE_RETRY_TIMES - 1:
                            await asyncio.sleep(0.5)
                            continue
                        return False
                    
                    content = await resp.read()
                    
                    if len(content) < MIN_FILE_SIZE:
                        if attempt < CAMBRIDGE_RETRY_TIMES - 1:
                            await asyncio.sleep(0.5)
                            continue
                        return False
                    
                    os.makedirs(os.path.dirname(out_path), exist_ok=True)
                    async with aiofiles.open(out_path, "wb") as f:
                        await f.write(content)
                    
                    if os.path.isfile(out_path) and os.path.getsize(out_path) >= MIN_FILE_SIZE:
                        return True
                    else:
                        if attempt < CAMBRIDGE_RETRY_TIMES - 1:
                            await asyncio.sleep(0.5)
                            continue
                        return False
                        
            except Exception:
                if attempt < CAMBRIDGE_RETRY_TIMES - 1:
                    await asyncio.sleep(0.5)
                    continue
                return False
        
        return False

    async def _cambridge_fetch_word(self, word: str) -> dict:
        """获取单词的剑桥发音 URL"""
        word = word.strip()
        if not word:
            return {"term": word, "mp3": {"uk": [], "us": []}}

        url = CAMBRIDGE_SEARCH_URL.format(quote(word))
        html = await self._cambridge_fetch_html(url)

        if not html:
            return {"term": word, "mp3": {"uk": [], "us": []}}

        soup = BeautifulSoup(html, "html.parser")
        entry = _first_entry_container(soup)
        mp3s = _extract_all_uk_us_mp3_from_entry(entry)

        return {"term": word, "mp3": mp3s}

    # ==================== 有道词典方法 ====================
    
    async def _youdao_download_mp3(self, word: str, accent: str, out_path: str) -> bool:
        """
        从有道词典下载 MP3，重试 3 次
        accent: "uk" 或 "us"
        """
        # type=1 英式, type=0 美式
        youdao_type = 1 if accent == "uk" else 0
        url = YOUDAO_VOICE_URL.format(word=word, type=youdao_type)
        
        for attempt in range(YOUDAO_RETRY_TIMES):
            try:
                async with self.session.get(url, headers=YOUDAO_HEADERS) as resp:
                    if resp.status != 200:
                        if attempt < YOUDAO_RETRY_TIMES - 1:
                            await asyncio.sleep(0.5)
                            continue
                        return False
                    
                    content_type = resp.headers.get("Content-Type", "")
                    if "audio" not in content_type and "mpeg" not in content_type:
                        if attempt < YOUDAO_RETRY_TIMES - 1:
                            await asyncio.sleep(0.5)
                            continue
                        return False
                    
                    content = await resp.read()
                    
                    if len(content) < MIN_FILE_SIZE:
                        if attempt < YOUDAO_RETRY_TIMES - 1:
                            await asyncio.sleep(0.5)
                            continue
                        return False
                    
                    os.makedirs(os.path.dirname(out_path), exist_ok=True)
                    async with aiofiles.open(out_path, "wb") as f:
                        await f.write(content)
                    
                    if os.path.isfile(out_path) and os.path.getsize(out_path) >= MIN_FILE_SIZE:
                        return True
                    else:
                        if attempt < YOUDAO_RETRY_TIMES - 1:
                            await asyncio.sleep(0.5)
                            continue
                        return False
                        
            except Exception:
                if attempt < YOUDAO_RETRY_TIMES - 1:
                    await asyncio.sleep(0.5)
                    continue
                return False
        
        return False

    # ==================== 主处理逻辑 ====================
    
    async def process_word(
        self,
        word: str,
        uk_dir: str,
        us_dir: str,
        require_both: bool = False,
    ) -> Tuple[bool, str]:
        """
        处理单个单词：
        1. 先尝试剑桥词典（10次重试）
        2. 失败则尝试有道词典（3次重试）
        3. 返回 (是否成功, 来源)
        """
        async with self.semaphore:
            safe = _safe_filename(word)
            uk_path = os.path.join(uk_dir, f"{safe}_uk.mp3")
            us_path = os.path.join(us_dir, f"{safe}_us.mp3")
            
            uk_success = False
            us_success = False
            source = "none"
            
            try:
                # ========== 第一步：尝试剑桥词典 ==========
                info = await self._cambridge_fetch_word(word)
                uk_urls = info["mp3"]["uk"]
                us_urls = info["mp3"]["us"]
                
                if uk_urls or us_urls:
                    # 有 URL，尝试下载
                    if uk_urls:
                        uk_success = await self._cambridge_download_mp3(uk_urls[0], uk_path)
                    if us_urls:
                        us_success = await self._cambridge_download_mp3(us_urls[0], us_path)
                    
                    if uk_success or us_success:
                        source = "cambridge"
                
                # ========== 第二步：剑桥失败，尝试有道词典 ==========
                if not uk_success or not us_success:
                    # UK 没成功，用有道补
                    if not uk_success:
                        uk_success = await self._youdao_download_mp3(word, "uk", uk_path)
                        if uk_success and source == "none":
                            source = "youdao"
                        elif uk_success and source == "cambridge":
                            source = "cambridge+youdao"
                    
                    # US 没成功，用有道补
                    if not us_success:
                        us_success = await self._youdao_download_mp3(word, "us", us_path)
                        if us_success and source == "none":
                            source = "youdao"
                        elif us_success and source == "cambridge":
                            source = "cambridge+youdao"
                
                # ========== 判断最终结果 ==========
                download_ok = uk_success or us_success
                
                async with self.progress_lock:
                    self.counter += 1
                    
                    if download_ok:
                        self.crawled.append(word)
                        if "cambridge" in source and "youdao" not in source:
                            self.cambridge_success.append(word)
                        elif "youdao" in source:
                            self.youdao_success.append(word)
                        
                        uk_mark = "✓" if uk_success else "✗"
                        us_mark = "✓" if us_success else "✗"
                        source_mark = f"[{source}]"
                        print(f"[{self.counter}/{self.total}] ✅ {word} (UK:{uk_mark} US:{us_mark}) {source_mark}")
                    else:
                        self.missing.append(word)
                        print(f"[{self.counter}/{self.total}] ❌ {word} (all sources failed)")
                
                return download_ok, source

            except Exception as e:
                async with self.progress_lock:
                    self.counter += 1
                    self.missing.append(word)
                    print(f"[{self.counter}/{self.total}] ⚠️ {word} error: {e}")
                return False, "error"
            finally:
                await asyncio.sleep(random.uniform(*self.request_delay))


async def run_async(
    input_csv: str = "all_words.csv",
    column_names: Optional[List[str]] = None,
    base_dir: str = "data",
    require_both_accents: bool = False,
):
    """异步主函数：支持一次跑多个列"""
    df = pd.read_csv(input_csv, encoding="utf-8-sig")

    if column_names is None:
        column_names = [f"4.3-{i}" for i in range(1, 4)]

    valid_cols = [c for c in column_names if c in df.columns]
    missing_cols = [c for c in column_names if c not in df.columns]
    
    if missing_cols:
        print(f"⚠️ 以下列在 CSV 中不存在，已跳过: {missing_cols}")
    
    if not valid_cols:
        raise ValueError("没有有效的列可处理")

    for col in valid_cols:
        words = (
            df[col]
            .dropna()
            .astype(str)
            .str.strip()
        )
        words = [w for w in words if w]

        sheet_dir = os.path.join(base_dir, col)
        uk_dir = os.path.join(sheet_dir, "英式")
        us_dir = os.path.join(sheet_dir, "美式")
        os.makedirs(uk_dir, exist_ok=True)
        os.makedirs(us_dir, exist_ok=True)

        print("\n" + "=" * 70)
        print(f"📌 开始爬取列：{col} | 单词数：{len(words)}")
        print(f"⚙️  剑桥重试: {CAMBRIDGE_RETRY_TIMES}次 | 有道重试: {YOUDAO_RETRY_TIMES}次")
        print(f"⚙️  并发数: {MAX_CONCURRENT}, 批次大小: {BATCH_SIZE}")
        print("=" * 70)

        async with DualSourceCrawler() as crawler:
            crawler.total = len(words)

            for i in range(0, len(words), BATCH_SIZE):
                batch = words[i:i + BATCH_SIZE]
                batch_num = i // BATCH_SIZE + 1
                total_batches = (len(words) + BATCH_SIZE - 1) // BATCH_SIZE

                print(f"\n📦 {col} - 批次 {batch_num}/{total_batches} ({len(batch)} 个单词)")
                tasks = [
                    crawler.process_word(w, uk_dir, us_dir, require_both_accents)
                    for w in batch
                ]
                await asyncio.gather(*tasks)

                if i + BATCH_SIZE < len(words):
                    print(f"⏳ 批次间休息 {BATCH_DELAY}s...")
                    await asyncio.sleep(BATCH_DELAY)

            # 输出结果 CSV
            result_df = pd.DataFrame({
                "crawled_words": pd.Series(crawler.crawled),
                "missing_words": pd.Series(crawler.missing),
            })
            result_csv_path = os.path.join(sheet_dir, f"crawl_result_{col}.csv")
            result_df.to_csv(result_csv_path, index=False, encoding="utf-8-sig")

            # 验证实际文件数量
            uk_files = len([f for f in os.listdir(uk_dir) if f.endswith('.mp3')]) if os.path.isdir(uk_dir) else 0
            us_files = len([f for f in os.listdir(us_dir) if f.endswith('.mp3')]) if os.path.isdir(us_dir) else 0

            print("\n" + "-" * 70)
            print(f"✅ {col} 完成！")
            print(f"   📊 总成功: {len(crawler.crawled)} | 总失败: {len(crawler.missing)}")
            print(f"   🔵 剑桥成功: {len(crawler.cambridge_success)} | 🟡 有道补充: {len(crawler.youdao_success)}")
            print(f"   📁 实际文件数：英式 {uk_files} 个 | 美式 {us_files} 个")
            print(f"   📄 结果 CSV: {result_csv_path}")
            print("-" * 70)


def run(
    input_csv: str = "all_words.csv",
    base_dir: str = "data",
    require_both_accents: bool = False,
    column_names: Optional[List[str]] = None,
):
    """
    主入口函数
    
    Args:
        input_csv: CSV 文件路径
        base_dir: 数据保存目录
        require_both_accents: 是否要求 UK 和 US 都成功
        column_names: 要处理的列名列表，None 则自动检测
    """
    asyncio.run(run_async(
        input_csv=input_csv,
        column_names=column_names,
        base_dir=base_dir,
        require_both_accents=require_both_accents,
    ))


if __name__ == "__main__":
    run()