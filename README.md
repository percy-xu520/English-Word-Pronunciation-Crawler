# English Word Pronunciation Crawler 🎧

一个用于批量爬取英语单词发音并合并成音频合集的工具。

## ✨ 功能特点

- **双源爬取**：优先剑桥词典，失败自动切换有道词典
- **英美双音**：同时获取英式(UK)和美式(US)发音
- **异步并发**：高效爬取，支持断点续爬
- **音频合并**：按单词表顺序合并，支持自定义静音间隔
- **纯 Python**：音频合并无需 ffmpeg 依赖

## 📦 安装依赖

```bash
pip install aiohttp aiofiles pandas beautifulsoup4 nest_asyncio miniaudio
```

## 🚀 快速开始

### 1. 准备单词表

创建 `all_words.csv`，每列为一个单词组：

| 3.3-1 | 3.3-2 | 4.3-1 |
|-------|-------|-------|
| apple | book | cat |
| banana | desk | dog |
| ... | ... | ... |

### 2. 爬取发音

```python
from dual_source_crawler import run

run(
    input_csv="all_words.csv",
    column_names=["3.3-1", "3.3-2", "4.3-1"],  # 指定要爬取的列
    base_dir="data",
)
```

### 3. 合并音频

```python
from audio_merger_miniaudio import merge_all

merge_all(
    csv_path="all_words.csv",
    data_dir="data",
    output_dir="voice_data",
    silence_ms=1500,  # 单词间隔 1.5 秒
)
```

## 📁 目录结构

```
project/
├── all_words.csv              # 单词表
├── dual_source_crawler.py     # 爬虫脚本
├── audio_merger_miniaudio.py  # 音频合并脚本
├── data/                      # 原始音频
│   ├── 3.3-1/
│   │   ├── 英式/
│   │   │   ├── apple_uk.mp3
│   │   │   └── ...
│   │   ├── 美式/
│   │   │   ├── apple_us.mp3
│   │   │   └── ...
│   │   └── crawl_result_3.3-1.csv
│   └── ...
└── voice_data/                # 合并后的音频
    ├── 英式/
    │   ├── 3.3-1_英式合集.wav
    │   └── ...
    └── 美式/
        ├── 3.3-1_美式合集.wav
        └── ...
```

## ⚙️ 配置参数

### 爬虫配置 (`dual_source_crawler.py`)

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `MAX_CONCURRENT` | 5 | 最大并发数 |
| `CAMBRIDGE_RETRY_TIMES` | 10 | 剑桥词典重试次数 |
| `YOUDAO_RETRY_TIMES` | 3 | 有道词典重试次数 |
| `BATCH_SIZE` | 20 | 每批处理单词数 |

### 合并配置 (`audio_merger_miniaudio.py`)

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `silence_ms` | 300 | 单词间静音时长(毫秒) |
| `SAMPLE_RATE` | 44100 | 输出采样率 |

## 📝 输出说明

- **爬取结果**：每个列目录下生成 `crawl_result_<列名>.csv`，包含成功/失败单词列表
- **音频格式**：合并后输出为 WAV 格式（无损）

## ⚠️ 注意事项

1. 请合理设置并发数，避免对词典网站造成压力
2. 建议在稳定网络环境下运行
3. 部分生僻词可能两个词典都没有发音
4. 本项目单纯用于个人学习无任何商业盈利
5. 可以通过百度网盘直接获取剑19的3，4音频（目前这么多，等我背到5，8，11了再整理后面的，拿的时候记得给我点个小星星）
通过网盘分享的文件：雅思王语料库高质量音频
链接: https://pan.baidu.com/s/1Duv2pHfqhCjF0eQ8HBpmIg 提取码: 1234 
--来自百度网盘超级会员v3的分享

## 📄 License

MIT License
