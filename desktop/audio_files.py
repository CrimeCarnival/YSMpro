"""Recording identity, export and merge operations shared by the desktop UI."""
import hashlib
import itertools
import os
from pathlib import Path
import re
import struct
import tempfile

import numpy as np


def safe_part(value):
    clean = re.sub(r'[\\/*?:"<>|\x00-\x1f]', '_', str(value)).strip(' .')
    return clean[:45] or '未命名'


def file_key(value):
    # Preserve readable paths while distinguishing sanitized and truncated names.
    return safe_part(value)[:24] + '-' + hashlib.sha256(value.encode()).hexdigest()[:10]


def cache_path(folder, take):
    directory = Path(folder) / ('book-' + file_key(take['book']))
    directory.mkdir(parents=True, exist_ok=True)
    return directory / (f"ch-{file_key(take['chapter'])}_{take['line_idx'] + 1}_"
                        f"{safe_part(take['role'])}_{safe_part(take['cv'])}.wav")


def publish(temp, target):
    """Publish a complete file without replacing an existing recording."""
    target = Path(target)
    for n in itertools.count(1):
        path = target if n == 1 else target.with_name(f"{target.stem} ({n}){target.suffix}")
        try:
            if os.name == 'nt':
                # Windows rename fails if the destination already exists.
                os.rename(temp, path)
            else:
                os.link(temp, path)
        except FileExistsError:
            continue
        return path


def append_markers_to_wav(filepath, markers, sample_rate):
    if not markers: return
    with open(filepath, 'r+b') as f:
        f.seek(0, 2)
        cue_chunk_data = struct.pack('<I', len(markers))
        for i, marker in enumerate(markers):
            sample_offset = int(marker['time'] * sample_rate)
            cue_chunk_data += struct.pack('<II4sIII', i+1, sample_offset, b'data', 0, 0, sample_offset)
        cue_chunk = b'cue ' + struct.pack('<I', len(cue_chunk_data)) + cue_chunk_data

        list_chunk_data = b'adtl'
        for i, marker in enumerate(markers):
            name_bytes = marker['name'].encode('utf-8') + b'\x00'
            if len(name_bytes) % 2 != 0: name_bytes += b'\x00'
            labl_chunk = b'labl' + struct.pack('<II', len(name_bytes) + 4, i+1) + name_bytes
            list_chunk_data += labl_chunk
        list_chunk = b'LIST' + struct.pack('<I', len(list_chunk_data)) + list_chunk_data

        f.write(cue_chunk)
        f.write(list_chunk)

        new_file_size = f.tell()
        f.seek(4, 0)
        f.write(struct.pack('<I', new_file_size - 8))


def write_wav(path, rate, samples, markers=()):
    from scipy.io import wavfile
    with tempfile.TemporaryDirectory(dir=Path(path).parent) as folder:
        temp = Path(folder) / 'audio.wav'
        wavfile.write(temp, rate, samples)
        append_markers_to_wav(temp, markers, rate)
        return publish(temp, path)


def chapter_number(title):
    match = re.search(r'\d+', title)
    return int(match.group()) if match else 0


def export_group(folder, key, takes, fmt, prefix):
    book, role, cv = key
    ordered = sorted(takes, key=lambda t: (chapter_number(t['chapter']), t['chapter'], t['line_idx']))
    rate = ordered[0]['sample_rate']
    if any(t['sample_rate'] != rate for t in ordered):
        raise ValueError("录音采样率不一致，无法导出")
    chapters = [t['chapter'] for t in ordered]
    if not prefix:
        def label(title):
            return str(chapter_number(title)).zfill(3) if re.search(r'\d+', title) else safe_part(title)
        prefix = label(chapters[0])
        if chapters[0] != chapters[-1]:
            prefix += '-' + label(chapters[-1])
    display_name = ordered[0].get('book_name') or book
    name = '_'.join(map(safe_part, [display_name, prefix, role, cv]))[:185]
    chunks, markers = [], []
    offset = 0
    last_chapter = None
    for take in ordered:
        if last_chapter is not None and take['chapter'] != last_chapter:
            markers.append({'name': f"【{take['chapter']}】开始", 'time': offset / rate})
            gap = np.zeros((int(rate * 1.5), 1), dtype=np.float32)
            chunks.append(gap)
            offset += len(gap)
        last_chapter = take['chapter']
        markers.append({'name': take['text'], 'time': offset / rate})
        chunks.extend([take['audio'], np.zeros((rate // 2, 1), dtype=np.float32)])
        offset += len(take['audio']) + rate // 2
    stereo = np.repeat(np.concatenate(chunks), 2, axis=1)
    wav_path = Path(folder) / (name + '.wav')
    if fmt == 'WAV':
        return write_wav(wav_path, rate, stereo, markers)
    if fmt != 'MP3':
        raise ValueError('未知导出格式')
    try:
        from pydub import AudioSegment
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            temp = Path(tmp) / 'audio.mp3'
            pcm = (np.clip(stereo, -1, 1) * 32767).astype('<i2')
            segment = AudioSegment(pcm.tobytes(), sample_width=2, frame_rate=rate, channels=2)
            segment.export(str(temp), format='mp3', bitrate='192k').close()
            if not temp.stat().st_size:
                raise ValueError('编码器没有生成音频')
            return publish(temp, wav_path.with_suffix('.mp3'))
    except Exception as error:
        fallback = write_wav(wav_path, rate, stereo, markers)
        raise RuntimeError(f"MP3 失败，已另存 WAV 到 {fallback}。请检查 FFmpeg。{str(error)[:150]}") from error


def merge_wavs(files, path):
    from scipy.io import wavfile
    chunks, markers = [], []
    rate = None
    offset = 0
    for file in files:
        sr, data = wavfile.read(file)
        if rate is None:
            rate = sr
        if sr != rate:
            raise ValueError(f"{Path(file).name} 为 {sr} Hz，首个文件为 {rate} Hz。请统一采样率后重试。")
        if chunks and chunks[0].dtype != data.dtype:
            raise ValueError(f"{Path(file).name} 的采样格式与首个文件不同，请先统一格式。")
        if not len(data):
            raise ValueError(f"{Path(file).name} 为空")
        if data.ndim == 1:
            data = np.column_stack([data, data])
        title = Path(file).stem
        markers.append({'name': f'【{title}】开始', 'time': offset / rate})
        markers.append({'name': f'【{title}】标记', 'time': offset / rate + 0.01})
        chunks.extend([data[:, :2], np.full((rate // 2, 2), 128 if data.dtype == np.uint8 else 0, dtype=data.dtype)])
        offset += len(data) + rate // 2
    return write_wav(path, rate, np.concatenate(chunks), markers)
