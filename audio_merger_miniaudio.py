"""
音频合并工具 - 使用 miniaudio（纯 Python，正确处理静音）
"""

import os
import re
import array
from typing import List, Optional, Tuple

import pandas as pd

# 尝试导入 miniaudio，如果没有则提示安装
try:
    import miniaudio
    HAS_MINIAUDIO = True
except ImportError:
    HAS_MINIAUDIO = False
    print("⚠️ 请先安装 miniaudio: pip install miniaudio")

# ============== 配置参数 ==============
SILENCE_DURATION_MS = 300  # 静音时长（毫秒）
SAMPLE_RATE = 44100        # 采样率
CHANNELS = 2               # 声道数（立体声）


def _safe_filename(s: str) -> str:
    """生成安全的文件名"""
    s = s.strip()
    s = re.sub(r"[^\w\-\.]+", "_", s)
    return s or "audio"


def find_audio_file(word: str, audio_dir: str, accent: str) -> Optional[str]:
    """查找单词对应的音频文件（大小写不敏感）"""
    if not os.path.isdir(audio_dir):
        return None
    
    safe = _safe_filename(word)
    
    possible_names = [
        f"{safe}_{accent}.mp3",
        f"{safe}.mp3",
        f"{word}_{accent}.mp3",
        f"{word}.mp3",
        f"{safe.lower()}_{accent}.mp3",
        f"{safe.lower()}.mp3",
        f"{word.lower()}_{accent}.mp3",
        f"{word.lower()}.mp3",
    ]
    
    for name in possible_names:
        path = os.path.join(audio_dir, name)
        if os.path.isfile(path):
            return path
    
    try:
        all_files = os.listdir(audio_dir)
        word_lower = safe.lower()
        
        for filename in all_files:
            if not filename.endswith('.mp3'):
                continue
            
            name_lower = filename.lower()
            
            if name_lower == f"{word_lower}_{accent}.mp3":
                return os.path.join(audio_dir, filename)
            
            if name_lower == f"{word_lower}.mp3":
                return os.path.join(audio_dir, filename)
                
    except OSError:
        pass
    
    return None


def decode_mp3_to_pcm(file_path: str) -> Tuple[array.array, int, int]:
    """
    解码 MP3 文件为 PCM 数据
    返回: (PCM 数据, 采样率, 声道数)
    """
    decoded = miniaudio.decode_file(file_path)
    return decoded.samples, decoded.sample_rate, decoded.nchannels


def create_silence_pcm(duration_ms: int, sample_rate: int = SAMPLE_RATE, channels: int = CHANNELS) -> array.array:
    """创建静音 PCM 数据"""
    num_samples = int(sample_rate * duration_ms / 1000) * channels
    return array.array('h', [0] * num_samples)  # 16-bit signed int


def merge_pcm_data(pcm_list: List[array.array], silence_pcm: array.array) -> array.array:
    """合并多个 PCM 数据，中间插入静音"""
    if not pcm_list:
        return array.array('h')
    
    result = array.array('h')
    
    for i, pcm in enumerate(pcm_list):
        if i > 0:
            result.extend(silence_pcm)
        result.extend(pcm)
    
    return result


def resample_to_stereo(samples: array.array, original_channels: int, target_channels: int = 2) -> array.array:
    """将单声道转为立体声，或保持立体声"""
    if original_channels == target_channels:
        return samples
    
    if original_channels == 1 and target_channels == 2:
        # 单声道转立体声：复制每个采样点
        result = array.array('h')
        for sample in samples:
            result.append(sample)
            result.append(sample)
        return result
    
    if original_channels == 2 and target_channels == 1:
        # 立体声转单声道：取平均
        result = array.array('h')
        for i in range(0, len(samples), 2):
            avg = (samples[i] + samples[i + 1]) // 2
            result.append(avg)
        return result
    
    return samples


def merge_mp3_files(
    audio_paths: List[str],
    output_path: str,
    silence_ms: int = SILENCE_DURATION_MS,
) -> Tuple[bool, int, int]:
    """
    合并多个 MP3 文件，输出为 WAV 格式
    
    Returns:
        (是否成功, 成功合并数, 失败数)
    """
    if not audio_paths:
        return False, 0, 0
    
    if not HAS_MINIAUDIO:
        print("❌ 需要安装 miniaudio: pip install miniaudio")
        return False, 0, len(audio_paths)
    
    pcm_list = []
    success_count = 0
    fail_count = 0
    
    for path in audio_paths:
        try:
            if not os.path.isfile(path):
                fail_count += 1
                continue
            
            samples, sample_rate, channels = decode_mp3_to_pcm(path)
            
            # 转换为 array.array 格式
            if isinstance(samples, array.array):
                pcm = samples
            else:
                pcm = array.array('h', samples)
            
            # 统一转为立体声
            pcm = resample_to_stereo(pcm, channels, CHANNELS)
            
            pcm_list.append(pcm)
            success_count += 1
            
        except Exception as e:
            fail_count += 1
            continue
    
    if success_count == 0:
        return False, 0, fail_count
    
    # 创建静音
    silence_pcm = create_silence_pcm(silence_ms, SAMPLE_RATE, CHANNELS)
    
    # 合并所有 PCM 数据
    merged_pcm = merge_pcm_data(pcm_list, silence_pcm)
    
    # 输出为 WAV 文件
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    
    # 将输出路径改为 .wav
    if output_path.endswith('.mp3'):
        output_path = output_path[:-4] + '.wav'
    
    # 写入 WAV 文件
    write_wav(output_path, merged_pcm, SAMPLE_RATE, CHANNELS)
    
    return True, success_count, fail_count


def write_wav(file_path: str, samples: array.array, sample_rate: int, channels: int):
    """写入 WAV 文件"""
    import struct
    
    # WAV 文件参数
    bits_per_sample = 16
    byte_rate = sample_rate * channels * bits_per_sample // 8
    block_align = channels * bits_per_sample // 8
    data_size = len(samples) * 2  # 16-bit = 2 bytes per sample
    
    with open(file_path, 'wb') as f:
        # RIFF 头
        f.write(b'RIFF')
        f.write(struct.pack('<I', 36 + data_size))  # 文件大小 - 8
        f.write(b'WAVE')
        
        # fmt 块
        f.write(b'fmt ')
        f.write(struct.pack('<I', 16))  # fmt 块大小
        f.write(struct.pack('<H', 1))   # 音频格式 (1 = PCM)
        f.write(struct.pack('<H', channels))
        f.write(struct.pack('<I', sample_rate))
        f.write(struct.pack('<I', byte_rate))
        f.write(struct.pack('<H', block_align))
        f.write(struct.pack('<H', bits_per_sample))
        
        # data 块
        f.write(b'data')
        f.write(struct.pack('<I', data_size))
        f.write(samples.tobytes())


def process_column(
    df: pd.DataFrame,
    column_name: str,
    data_dir: str = "data",
    output_dir: str = "voice_data",
    silence_ms: int = SILENCE_DURATION_MS,
) -> dict:
    """处理单个列"""
    if column_name not in df.columns:
        return {
            "column": column_name,
            "status": "error",
            "message": f"列 {column_name} 不存在",
        }
    
    words = (
        df[column_name]
        .dropna()
        .astype(str)
        .str.strip()
        .tolist()
    )
    words = [w for w in words if w]
    
    if not words:
        return {
            "column": column_name,
            "status": "skip",
            "message": "没有单词",
        }
    
    # 源文件目录（原始音频）
    column_dir = os.path.join(data_dir, column_name)
    uk_source_dir = os.path.join(column_dir, "英式")
    us_source_dir = os.path.join(column_dir, "美式")
    
    # 输出目录（合并后的音频）- 保存到 voice_data 目录
    uk_output_dir = os.path.join(output_dir, "英式")
    us_output_dir = os.path.join(output_dir, "美式")
    
    results = {"column": column_name, "uk": {}, "us": {}}
    
    # 处理英式
    if os.path.isdir(uk_source_dir):
        uk_audio_paths = []
        uk_missing = []
        
        for word in words:
            path = find_audio_file(word, uk_source_dir, "uk")
            if path:
                uk_audio_paths.append(path)
            else:
                uk_missing.append(word)
        
        if uk_audio_paths:
            os.makedirs(uk_output_dir, exist_ok=True)
            output_path = os.path.join(uk_output_dir, f"{column_name}_英式合集.wav")
            
            success, merged, failed = merge_mp3_files(
                uk_audio_paths, output_path, silence_ms
            )
            
            results["uk"] = {
                "success": success,
                "merged": merged,
                "missing": len(uk_missing),
                "missing_words": uk_missing[:10],
                "output": output_path if success else None,
            }
        else:
            results["uk"] = {"success": False, "message": "没有找到任何音频文件"}
    else:
        results["uk"] = {"success": False, "message": f"目录不存在: {uk_source_dir}"}
    
    # 处理美式
    if os.path.isdir(us_source_dir):
        us_audio_paths = []
        us_missing = []
        
        for word in words:
            path = find_audio_file(word, us_source_dir, "us")
            if path:
                us_audio_paths.append(path)
            else:
                us_missing.append(word)
        
        if us_audio_paths:
            os.makedirs(us_output_dir, exist_ok=True)
            output_path = os.path.join(us_output_dir, f"{column_name}_美式合集.wav")
            
            success, merged, failed = merge_mp3_files(
                us_audio_paths, output_path, silence_ms
            )
            
            results["us"] = {
                "success": success,
                "merged": merged,
                "missing": len(us_missing),
                "missing_words": us_missing[:10],
                "output": output_path if success else None,
            }
        else:
            results["us"] = {"success": False, "message": "没有找到任何音频文件"}
    else:
        results["us"] = {"success": False, "message": f"目录不存在: {us_source_dir}"}
    
    return results


def merge_all(
    csv_path: str = "all_words.csv",
    data_dir: str = "data",
    output_dir: str = "voice_data",
    silence_ms: int = SILENCE_DURATION_MS,
    columns: Optional[List[str]] = None,
):
    """
    合并所有列的音频
    
    Args:
        csv_path: CSV 文件路径
        data_dir: 原始音频数据目录
        output_dir: 合并后音频输出目录
        silence_ms: 单词间静音毫秒数
        columns: 指定要处理的列，None 表示自动检测
    """
    if not HAS_MINIAUDIO:
        print("❌ 请先安装 miniaudio:")
        print("   pip install miniaudio")
        return
    
    # 创建输出目录
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(os.path.join(output_dir, "英式"), exist_ok=True)
    os.makedirs(os.path.join(output_dir, "美式"), exist_ok=True)
    
    print(f"📖 读取 CSV: {csv_path}")
    df = pd.read_csv(csv_path, encoding="utf-8-sig")
    
    if columns is None:
        all_columns = []
        for col in df.columns:
            col_dir = os.path.join(data_dir, col)
            if os.path.isdir(col_dir):
                all_columns.append(col)
        columns = sorted(all_columns)
    
    if not columns:
        print("❌ 没有找到任何可处理的列")
        return
    
    print(f"📊 找到 {len(columns)} 个列需要处理: {', '.join(columns)}")
    print(f"⚙️  单词间隔: {silence_ms}ms")
    print(f"📂 源目录: {data_dir}/")
    print(f"📁 输出目录: {output_dir}/")
    print(f"📝 输出格式: WAV（无损）")
    print("=" * 60)
    
    all_results = []
    
    for i, col in enumerate(columns, 1):
        print(f"\n[{i}/{len(columns)}] 处理 {col}...")
        
        result = process_column(df, col, data_dir, output_dir, silence_ms)
        all_results.append(result)
        
        uk_info = result.get("uk", {})
        us_info = result.get("us", {})
        
        if uk_info.get("success"):
            print(f"   🇬🇧 英式: ✅ 合并 {uk_info.get('merged', 0)} 个音频")
            if uk_info.get("missing", 0) > 0:
                print(f"      ⚠️ 缺失 {uk_info['missing']} 个: {uk_info.get('missing_words', [])[:5]}...")
        else:
            print(f"   🇬🇧 英式: ❌ {uk_info.get('message', '失败')}")
        
        if us_info.get("success"):
            print(f"   🇺🇸 美式: ✅ 合并 {us_info.get('merged', 0)} 个音频")
            if us_info.get("missing", 0) > 0:
                print(f"      ⚠️ 缺失 {us_info['missing']} 个: {us_info.get('missing_words', [])[:5]}...")
        else:
            print(f"   🇺🇸 美式: ❌ {us_info.get('message', '失败')}")
    
    # 汇总
    print("\n" + "=" * 60)
    print("📊 汇总报告")
    print("=" * 60)
    
    uk_success = sum(1 for r in all_results if r.get("uk", {}).get("success"))
    us_success = sum(1 for r in all_results if r.get("us", {}).get("success"))
    
    print(f"🇬🇧 英式合集: {uk_success}/{len(columns)} 成功")
    print(f"🇺🇸 美式合集: {us_success}/{len(columns)} 成功")
    
    print(f"\n📁 输出目录: {output_dir}/")
    print(f"   └── 英式/<列名>_英式合集.wav")
    print(f"   └── 美式/<列名>_美式合集.wav")
    
    print("\n🎉 完成！")
    
    return all_results


if __name__ == "__main__":
    merge_all(
        csv_path="all_words.csv",
        data_dir="data",
        output_dir="voice_data",
        silence_ms=500,
    )