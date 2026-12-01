#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Self-contained MPEG-TS (H.264 Annex-B + AAC ADTS) to ISO Base Media MP4 (+faststart)
remuxer and lightweight ffmpeg/ffprobe CLI shim.

When a user's Mac does not have Homebrew `ffmpeg` installed, `yt-dlp` downloads HLS
(`.m3u8`) streams as raw MPEG-TS (`0x47` sync bytes) into `.mp4` files, which HTML5
`<video>` (Safari / WKWebView / Chrome) and QuickTime cannot play directly.
This module losslessly remuxes MPEG-TS into a standard ISO MP4 (`ftyp` + `moov` + `mdat`)
playable in all browsers and QuickTime Player.
"""
from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Tuple

ADTS_SAMPLE_RATES = [
    96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050,
    16000, 12000, 11025, 8000, 7350, 44100, 44100, 44100,
]


def is_mpeg_ts_file(path: Path) -> bool:
    """Return True if `path` starts with MPEG-TS 188-byte sync packets (0x47)."""
    try:
        with open(path, "rb") as f:
            head = f.read(188 * 3)
        if len(head) >= 188 and head[0] == 0x47:
            if len(head) < 376 or head[188] == 0x47:
                return True
    except OSError:
        pass
    return False


def _box(box_type: bytes, payload: bytes) -> bytes:
    size = 8 + len(payload)
    if size <= 0xFFFFFFFF:
        return struct.pack(">I4s", size, box_type) + payload
    return struct.pack(">I4sQ", 1, box_type, 16 + len(payload)) + payload


def _full_box(box_type: bytes, version: int, flags: int, payload: bytes) -> bytes:
    vf = ((version & 0xFF) << 24) | (flags & 0xFFFFFF)
    return _box(box_type, struct.pack(">I", vf) + payload)


def _parse_pts_dts(pes: bytes) -> Tuple[Optional[int], Optional[int], int]:
    """Return (pts, dts, payload_offset) from a PES packet."""
    if len(pes) < 9 or pes[0:3] != b"\x00\x00\x01":
        return None, None, 0
    flags = pes[7]
    hdr_len = pes[8]
    payload_offset = 9 + hdr_len
    pts = None
    dts = None
    if (flags & 0x80) and len(pes) >= 14:
        b0, b1, b2, b3, b4 = pes[9:14]
        pts = (
            (((b0 >> 1) & 0x07) << 30)
            | (b1 << 22)
            | (((b2 >> 1) & 0x7F) << 15)
            | (b3 << 7)
            | ((b4 >> 1) & 0x7F)
        )
        dts = pts
    if (flags & 0x40) and len(pes) >= 19:
        b0, b1, b2, b3, b4 = pes[14:19]
        dts = (
            (((b0 >> 1) & 0x07) << 30)
            | (b1 << 22)
            | (((b2 >> 1) & 0x7F) << 15)
            | (b3 << 7)
            | ((b4 >> 1) & 0x7F)
        )
    return pts, dts, min(payload_offset, len(pes))


_ANNEXB_START_RE = re.compile(b"\x00\x00\x00?\x01")


def _split_annexb_nals(es: bytes) -> List[bytes]:
    matches = list(_ANNEXB_START_RE.finditer(es))
    if not matches:
        return []
    nals: List[bytes] = []
    for idx, m in enumerate(matches):
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(es)
        nal = es[start:end]
        if nal:
            nals.append(nal)
    return nals


def _parse_sps_dimensions(sps: bytes) -> Tuple[int, int]:
    """Parse width and height from H.264 SPS NAL unit (with sensible fallback)."""
    try:
        # Remove emulation prevention bytes 00 00 03 -> 00 00
        rbsp = bytearray()
        i = 1
        while i < len(sps):
            if i + 2 < len(sps) and sps[i] == 0 and sps[i + 1] == 0 and sps[i + 2] == 3:
                rbsp.append(0)
                rbsp.append(0)
                i += 3
            else:
                rbsp.append(sps[i])
                i += 1

        bits = "".join(f"{b:08b}" for b in rbsp)
        pos = 0

        def read_bits(n: int) -> int:
            nonlocal pos
            v = int(bits[pos : pos + n], 2)
            pos += n
            return v

        def read_ue() -> int:
            nonlocal pos
            zeros = 0
            while pos < len(bits) and bits[pos] == "0":
                zeros += 1
                pos += 1
            pos += 1
            if zeros == 0:
                return 0
            return (1 << zeros) - 1 + read_bits(zeros)

        def read_se() -> int:
            v = read_ue()
            return ((v + 1) >> 1) if (v & 1) else -(v >> 1)

        profile_idc = read_bits(8)
        read_bits(16)  # constraint flags + level_idc
        read_ue()  # seq_parameter_set_id
        chroma_format_idc = 1
        if profile_idc in (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135):
            chroma_format_idc = read_ue()
            if chroma_format_idc == 3:
                read_bits(1)
            read_ue()
            read_ue()
            read_bits(1)
            seq_scaling_matrix_present = read_bits(1)
            if seq_scaling_matrix_present:
                count = 8 if chroma_format_idc != 3 else 12
                for _ in range(count):
                    if read_bits(1):
                        size = 16 if _ < 6 else 64
                        last_scale = 8
                        next_scale = 8
                        for _j in range(size):
                            if next_scale != 0:
                                delta = read_se()
                                next_scale = (last_scale + delta + 256) % 256
                            last_scale = last_scale if next_scale == 0 else next_scale

        read_ue()  # log2_max_frame_num_minus4
        pic_order_cnt_type = read_ue()
        if pic_order_cnt_type == 0:
            read_ue()
        elif pic_order_cnt_type == 1:
            read_bits(1)
            read_se()
            read_se()
            n_ref = read_ue()
            for _ in range(n_ref):
                read_se()
        read_ue()  # max_num_ref_frames
        read_bits(1)  # gaps_in_frame_num_value_allowed_flag
        pic_width_in_mbs_minus1 = read_ue()
        pic_height_in_map_units_minus1 = read_ue()
        frame_mbs_only_flag = read_bits(1)
        if not frame_mbs_only_flag:
            read_bits(1)
        read_bits(1)  # direct_8x8_inference_flag
        frame_cropping_flag = read_bits(1)
        crop_left = crop_right = crop_top = crop_bottom = 0
        if frame_cropping_flag:
            crop_left = read_ue()
            crop_right = read_ue()
            crop_top = read_ue()
            crop_bottom = read_ue()

        width = (pic_width_in_mbs_minus1 + 1) * 16
        height = (2 - frame_mbs_only_flag) * (pic_height_in_map_units_minus1 + 1) * 16
        sub_w = 1 if chroma_format_idc in (0, 3) else 2
        sub_h = (1 if chroma_format_idc != 1 else 2) * (2 - frame_mbs_only_flag)
        width -= (crop_left + crop_right) * sub_w
        height -= (crop_top + crop_bottom) * sub_h
        if 64 <= width <= 8192 and 64 <= height <= 8192:
            return width, height
    except Exception:
        pass
    return 960, 546


def _build_stts(deltas: List[int]) -> bytes:
    if not deltas:
        return _full_box(b"stts", 0, 0, struct.pack(">I", 0))
    runs: List[Tuple[int, int]] = []
    cur_d = max(1, deltas[0])
    count = 1
    for d in deltas[1:]:
        d = max(1, d)
        if d == cur_d:
            count += 1
        else:
            runs.append((count, cur_d))
            cur_d = d
            count = 1
    runs.append((count, cur_d))
    body = bytearray(struct.pack(">I", len(runs)))
    for c, d in runs:
        body.extend(struct.pack(">II", c, d))
    return _full_box(b"stts", 0, 0, bytes(body))


def _build_ctts(offsets: List[int]) -> bytes:
    runs: List[Tuple[int, int]] = []
    if offsets:
        cur_o = offsets[0]
        count = 1
        for o in offsets[1:]:
            if o == cur_o:
                count += 1
            else:
                runs.append((count, cur_o))
                cur_o = o
                count = 1
        runs.append((count, cur_o))
    body = bytearray(struct.pack(">I", len(runs)))
    version = 0 if all(o >= 0 for _, o in runs) else 1
    fmt = ">II" if version == 0 else ">Ii"
    for c, o in runs:
        body.extend(struct.pack(fmt, c, int(o)))
    return _full_box(b"ctts", version, 0, bytes(body))


def _build_Esds(audio_specific_config: bytes, avg_bitrate: int = 128000) -> bytes:
    dec_specific = bytes([0x05, len(audio_specific_config)]) + audio_specific_config
    # DecoderConfigDescriptor (tag 0x04): objectTypeIndication=0x40 (AAC), streamType=0x15 (audio)
    dec_cfg_body = (
        bytes([0x40, 0x15, 0x00, 0x00, 0x00])
        + struct.pack(">II", avg_bitrate, avg_bitrate)
        + dec_specific
    )
    dec_cfg = bytes([0x04, len(dec_cfg_body)]) + dec_cfg_body
    sl_cfg = bytes([0x06, 0x01, 0x02])
    es_desc_body = struct.pack(">HB", 1, 0) + dec_cfg + sl_cfg
    es_desc = bytes([0x03, len(es_desc_body)]) + es_desc_body
    return _full_box(b"esds", 0, 0, es_desc)


def remux_ts_to_mp4(src_path: Path, dst_path: Path) -> bool:
    """
    Losslessly remux an MPEG-TS file (`src_path`) containing H.264 + AAC ADTS
    into a standard ISO Base Media MP4 (`dst_path`) with `+faststart` (`moov` before `mdat`).
    """
    if not src_path.is_file() or not is_mpeg_ts_file(src_path):
        return False

    try:
        from media_downloader.ffmpeg import ffmpeg_path

        ff_bin = ffmpeg_path()
    except Exception:
        ff_bin = None

    if ff_bin and os.path.realpath(ff_bin) != os.path.realpath(__file__):
        ff_tmp = dst_path.with_suffix(".ff_remux_tmp.mp4")
        try:
            res = subprocess.run(
                [
                    ff_bin,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(src_path),
                    "-c",
                    "copy",
                    "-bsf:a",
                    "aac_adtstoasc",
                    "-movflags",
                    "+faststart",
                    str(ff_tmp),
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=180,
            )
            if (
                res.returncode == 0
                and ff_tmp.is_file()
                and ff_tmp.stat().st_size > 1024
                and not is_mpeg_ts_file(ff_tmp)
            ):
                ff_tmp.replace(dst_path)
                return True
        except Exception:
            pass
        finally:
            ff_tmp.unlink(missing_ok=True)

    raw = src_path.read_bytes()
    n_pkts = len(raw) // 188
    if n_pkts < 2 or raw[0] != 0x47:
        return False

    video_pid: Optional[int] = None
    audio_pid: Optional[int] = None

    # Pre-scan PES start packets to dynamically detect video_pid (stream_id 0xE0..0xEF)
    # and audio_pid (stream_id 0xC0..0xDF), falling back to 0x0100 / 0x0101.
    for i in range(min(n_pkts, 4000)):
        off = i * 188
        if raw[off] != 0x47:
            continue
        b1 = raw[off + 1]
        pusi = (b1 >> 6) & 1
        if not pusi:
            continue
        pid = ((b1 & 0x1F) << 8) | raw[off + 2]
        if pid in (0x0000, 0x0001, 0x0011, 0x1FFF):
            continue
        afc = (raw[off + 3] >> 4) & 3
        pos = 4
        if afc in (2, 3):
            pos += 1 + raw[off + 4]
        if pos + 4 >= 188 or not (afc & 1):
            continue
        if raw[off + pos : off + pos + 3] == b"\x00\x00\x01":
            sid = raw[off + pos + 3]
            if 0xE0 <= sid <= 0xEF and video_pid is None:
                video_pid = pid
            elif 0xC0 <= sid <= 0xDF and audio_pid is None:
                audio_pid = pid
            if video_pid is not None and audio_pid is not None:
                break

    if video_pid is None:
        video_pid = 0x0100
    if audio_pid is None:
        audio_pid = 0x0101 if video_pid != 0x0101 else 0x0100

    v_pes_chunks: List[bytes] = []
    a_pes_chunks: List[bytes] = []
    v_cur = bytearray()
    a_cur = bytearray()

    for i in range(n_pkts):
        off = i * 188
        if raw[off] != 0x47:
            continue
        b1 = raw[off + 1]
        pusi = (b1 >> 6) & 1
        pid = ((b1 & 0x1F) << 8) | raw[off + 2]
        afc = (raw[off + 3] >> 4) & 3
        if pid not in (video_pid, audio_pid):
            continue
        pos = 4
        if afc in (2, 3):
            pos += 1 + raw[off + 4]
        if pos >= 188 or not (afc & 1):
            continue
        payload = raw[off + pos : off + 188]
        if pid == video_pid:
            if pusi:
                if v_cur:
                    v_pes_chunks.append(bytes(v_cur))
                v_cur = bytearray(payload)
            else:
                v_cur.extend(payload)
        elif pid == audio_pid:
            if pusi:
                if a_cur:
                    a_pes_chunks.append(bytes(a_cur))
                a_cur = bytearray(payload)
            else:
                a_cur.extend(payload)

    if v_cur:
        v_pes_chunks.append(bytes(v_cur))
    if a_cur:
        a_pes_chunks.append(bytes(a_cur))

    sps: Optional[bytes] = None
    pps: Optional[bytes] = None
    # Video samples: (dts, pts, is_keyframe, avcc_bytes)
    v_samples: List[Tuple[int, int, bool, bytes]] = []

    last_dts = 0
    for pes in v_pes_chunks:
        pts, dts, pay_off = _parse_pts_dts(pes)
        if dts is None:
            dts = last_dts + 3600
        if pts is None:
            pts = dts
        last_dts = dts
        nals = _split_annexb_nals(pes[pay_off:])
        sample_buf = bytearray()
        is_key = False
        has_slice = False
        for nal in nals:
            ntype = nal[0] & 0x1F
            if ntype == 7:
                if sps is None:
                    sps = nal
                continue
            if ntype == 8:
                if pps is None:
                    pps = nal
                continue
            if ntype == 9:
                # Drop Annex-B AUD
                continue
            if ntype == 5:
                is_key = True
                has_slice = True
            elif ntype in (1, 2, 3, 4):
                has_slice = True
            sample_buf.extend(struct.pack(">I", len(nal)))
            sample_buf.extend(nal)
        if has_slice and sample_buf:
            v_samples.append((dts, pts, is_key, bytes(sample_buf)))

    if not v_samples or not sps or not pps:
        return False

    # Audio ADTS extraction
    a_frames: List[bytes] = []
    audio_sample_rate = 44100
    audio_channels = 2
    audio_spec_cfg = b"\x12\x10"  # AAC-LC 44.1kHz stereo default

    adts_stream = bytearray()
    for pes in a_pes_chunks:
        _, _, pay_off = _parse_pts_dts(pes)
        adts_stream.extend(pes[pay_off:])

    apos = 0
    alen = len(adts_stream)
    parsed_audio_header = False
    while apos + 7 <= alen:
        if adts_stream[apos] != 0xFF or (adts_stream[apos + 1] & 0xF0) != 0xF0:
            apos += 1
            continue
        protection_absent = adts_stream[apos + 1] & 0x01
        hdr_size = 7 if protection_absent else 9
        frame_len = (
            ((adts_stream[apos + 3] & 0x03) << 11)
            | (adts_stream[apos + 4] << 3)
            | ((adts_stream[apos + 5] >> 5) & 0x07)
        )
        if frame_len <= hdr_size or apos + frame_len > alen:
            break
        if not parsed_audio_header:
            profile_minus1 = (adts_stream[apos + 2] >> 6) & 0x03
            audio_obj_type = profile_minus1 + 1
            sf_index = (adts_stream[apos + 2] >> 2) & 0x0F
            ch_cfg = ((adts_stream[apos + 2] & 0x01) << 2) | ((adts_stream[apos + 3] >> 6) & 0x03)
            audio_sample_rate = ADTS_SAMPLE_RATES[sf_index]
            audio_channels = ch_cfg or 2
            asc_val = (audio_obj_type << 11) | (sf_index << 7) | (ch_cfg << 3)
            audio_spec_cfg = struct.pack(">H", asc_val)
            parsed_audio_header = True
        a_frames.append(bytes(adts_stream[apos + hdr_size : apos + frame_len]))
        apos += frame_len

    width, height = _parse_sps_dimensions(sps)
    v_timescale = 90000

    # Video timing deltas & ctts offsets
    v_deltas: List[int] = []
    v_ctts: List[int] = []
    v_sizes: List[int] = []
    v_keyframes: List[int] = []
    for idx, (dts, pts, is_key, data) in enumerate(v_samples):
        if idx + 1 < len(v_samples):
            delta = v_samples[idx + 1][0] - dts
            if delta <= 0 or delta > 90000 * 5:
                delta = 3600
        else:
            delta = v_deltas[-1] if v_deltas else 3600
        v_deltas.append(delta)
        v_ctts.append(pts - dts)
        v_sizes.append(len(data))
        if is_key:
            v_keyframes.append(idx + 1)

    v_duration_90k = sum(v_deltas)
    movie_timescale = 1000
    movie_duration_ms = int(v_duration_90k * 1000 / v_timescale)

    # Build ftyp
    ftyp = _box(
        b"ftyp",
        b"isom" + struct.pack(">I", 0x200) + b"isomiso2avc1mp41",
    )

    def build_moov(v_offsets: List[int], a_offsets: List[int]) -> bytes:
        # mvhd
        mvhd_payload = (
            struct.pack(">IIII", 0, 0, movie_timescale, movie_duration_ms)
            + struct.pack(">IH", 0x00010000, 0x0100)
            + b"\x00" * 10
            + struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)
            + b"\x00" * 24
            + struct.pack(">I", 3)
        )
        mvhd = _full_box(b"mvhd", 0, 0, mvhd_payload)

        # Video trak
        v_tkhd_payload = (
            struct.pack(">III", 0, 0, 1)
            + struct.pack(">I", 0)
            + struct.pack(">I", movie_duration_ms)
            + b"\x00" * 8
            + struct.pack(">HHHH", 0, 0, 0, 0)
            + struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)
            + struct.pack(">II", width << 16, height << 16)
        )
        v_tkhd = _full_box(b"tkhd", 0, 3, v_tkhd_payload)
        v_mdhd = _full_box(
            b"mdhd",
            0,
            0,
            struct.pack(">IIIIHH", 0, 0, v_timescale, v_duration_90k, 0x55C4, 0),
        )
        v_hdlr = _full_box(
            b"hdlr",
            0,
            0,
            struct.pack(">I4sIII", 0, b"vide", 0, 0, 0) + b"VideoHandler\x00",
        )
        v_vmhd = _full_box(b"vmhd", 0, 1, struct.pack(">HHHH", 0, 0, 0, 0))
        dref = _full_box(b"dref", 0, 0, struct.pack(">I", 1) + _full_box(b"url ", 0, 1, b""))
        dinf = _box(b"dinf", dref)

        avcc_body = (
            bytes([1, sps[1], sps[2], sps[3], 0xFF, 0xE1])
            + struct.pack(">H", len(sps))
            + sps
            + bytes([1])
            + struct.pack(">H", len(pps))
            + pps
        )
        avcc = _box(b"avcC", avcc_body)
        avc1_body = (
            b"\x00" * 6
            + struct.pack(">H", 1)
            + b"\x00" * 16
            + struct.pack(">HHIIIH", width, height, 0x00480000, 0x00480000, 0, 1)
            + b"\x00" * 32
            + struct.pack(">Hh", 0x0018, -1)
            + avcc
        )
        v_stsd = _full_box(b"stsd", 0, 0, struct.pack(">I", 1) + _box(b"avc1", avc1_body))
        v_stts = _build_stts(v_deltas)
        v_ctts_box = _build_ctts(v_ctts)
        v_stss = _full_box(
            b"stss",
            0,
            0,
            struct.pack(f">I{len(v_keyframes)}I", len(v_keyframes), *v_keyframes),
        )
        v_stsc = _full_box(b"stsc", 0, 0, struct.pack(">IIII", 1, 1, 1, 1))
        v_stsz = _full_box(
            b"stsz",
            0,
            0,
            struct.pack(f">II{len(v_sizes)}I", 0, len(v_sizes), *v_sizes),
        )
        v_co64 = _full_box(
            b"co64",
            0,
            0,
            struct.pack(f">I{len(v_offsets)}Q", len(v_offsets), *v_offsets),
        )
        v_stbl = _box(b"stbl", v_stsd + v_stts + v_ctts_box + v_stss + v_stsc + v_stsz + v_co64)
        v_minf = _box(b"minf", v_vmhd + dinf + v_stbl)
        v_mdia = _box(b"mdia", v_mdhd + v_hdlr + v_minf)
        v_trak = _box(b"trak", v_tkhd + v_mdia)

        tracks = [v_trak]

        # Audio trak
        if a_frames:
            a_duration = len(a_frames) * 1024
            a_duration_ms = int(a_duration * 1000 / audio_sample_rate)
            a_tkhd_payload = (
                struct.pack(">III", 0, 0, 2)
                + struct.pack(">I", 0)
                + struct.pack(">I", a_duration_ms)
                + b"\x00" * 8
                + struct.pack(">HHHH", 0, 0, 0x0100, 0)
                + struct.pack(">9I", 0x00010000, 0, 0, 0, 0x00010000, 0, 0, 0, 0x40000000)
                + struct.pack(">II", 0, 0)
            )
            a_tkhd = _full_box(b"tkhd", 0, 3, a_tkhd_payload)
            a_mdhd = _full_box(
                b"mdhd",
                0,
                0,
                struct.pack(">IIIIHH", 0, 0, audio_sample_rate, a_duration, 0x55C4, 0),
            )
            a_hdlr = _full_box(
                b"hdlr",
                0,
                0,
                struct.pack(">I4sIII", 0, b"soun", 0, 0, 0) + b"SoundHandler\x00",
            )
            a_smhd = _full_box(b"smhd", 0, 0, struct.pack(">HH", 0, 0))
            mp4a_body = (
                b"\x00" * 6
                + struct.pack(">H", 1)
                + b"\x00" * 8
                + struct.pack(">HHHH", audio_channels, 16, 0, 0)
                + struct.pack(">I", audio_sample_rate << 16)
                + _build_Esds(audio_spec_cfg)
            )
            a_stsd = _full_box(b"stsd", 0, 0, struct.pack(">I", 1) + _box(b"mp4a", mp4a_body))
            a_stts = _full_box(b"stts", 0, 0, struct.pack(">III", 1, len(a_frames), 1024))
            a_stsc = _full_box(b"stsc", 0, 0, struct.pack(">IIII", 1, 1, 1, 1))
            a_sizes = [len(f) for f in a_frames]
            a_stsz = _full_box(
                b"stsz",
                0,
                0,
                struct.pack(f">II{len(a_sizes)}I", 0, len(a_sizes), *a_sizes),
            )
            a_co64 = _full_box(
                b"co64",
                0,
                0,
                struct.pack(f">I{len(a_offsets)}Q", len(a_offsets), *a_offsets),
            )
            a_stbl = _box(b"stbl", a_stsd + a_stts + a_stsc + a_stsz + a_co64)
            a_minf = _box(b"minf", a_smhd + dinf + a_stbl)
            a_mdia = _box(b"mdia", a_mdhd + a_hdlr + a_minf)
            a_trak = _box(b"trak", a_tkhd + a_mdia)
            tracks.append(a_trak)

        return _box(b"moov", mvhd + b"".join(tracks))

    # First pass to compute exact moov size (co64 uses fixed 8-byte offsets so moov size is invariant!)
    dummy_moov = build_moov([0] * len(v_samples), [0] * len(a_frames))
    mdat_header_size = 16  # 64-bit mdat header
    data_start = len(ftyp) + len(dummy_moov) + mdat_header_size

    v_offsets: List[int] = []
    a_offsets: List[int] = []
    cur_offset = data_start
    for _, _, _, vdata in v_samples:
        v_offsets.append(cur_offset)
        cur_offset += len(vdata)
    for adata in a_frames:
        a_offsets.append(cur_offset)
        cur_offset += len(adata)

    final_moov = build_moov(v_offsets, a_offsets)
    total_mdat_size = mdat_header_size + (cur_offset - data_start)

    tmp_dst = dst_path.with_suffix(".remux_tmp.mp4")
    with open(tmp_dst, "wb") as out:
        out.write(ftyp)
        out.write(final_moov)
        out.write(struct.pack(">I4sQ", 1, b"mdat", total_mdat_size))
        for _, _, _, vdata in v_samples:
            out.write(vdata)
        for adata in a_frames:
            out.write(adata)

    if os.path.isfile("/usr/bin/avconvert") and os.access("/usr/bin/avconvert", os.X_OK):
        av_dst = dst_path.with_suffix(".avconvert_tmp.mp4")
        try:
            res = subprocess.run(
                [
                    "/usr/bin/avconvert",
                    "--preset",
                    "PresetPassthrough",
                    "--source",
                    str(tmp_dst),
                    "--output",
                    str(av_dst),
                    "--replace",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=120,
            )
            if res.returncode == 0 and av_dst.exists() and av_dst.stat().st_size > 0:
                tmp_dst.unlink(missing_ok=True)
                av_dst.replace(dst_path)
                return True
        except Exception:
            pass
        finally:
            av_dst.unlink(missing_ok=True)

    tmp_dst.replace(dst_path)
    return True


def _cli_main(argv: List[str]) -> int:
    # Check if a real system ffmpeg exists outside our wrapper
    for real_bin in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
        if os.path.isfile(real_bin) and os.access(real_bin, os.X_OK):
            if os.path.realpath(real_bin) != os.path.realpath(__file__):
                return subprocess.call([real_bin, *argv[1:]])

    if "-version" in argv or "--version" in argv:
        print("ffmpeg version 6.1.1-mwb-sidecar Copyright (c) 2000-2024 the FFmpeg developers")
        return 0

    # Parse -i <input> ... <output>
    inputs: List[str] = []
    i = 1
    while i < len(argv):
        if argv[i] == "-i" and i + 1 < len(argv):
            inputs.append(argv[i + 1])
            i += 2
        else:
            i += 1

    if not inputs:
        return 0

    output = argv[-1]
    in_path = Path(inputs[0])
    out_path = Path(output)

    # Frame extraction for cover thumbnail (e.g. -frames:v 1 out.jpg)
    if out_path.suffix.lower() in (".jpg", ".jpeg", ".png"):
        if is_mpeg_ts_file(in_path):
            remux_ts_to_mp4(in_path, in_path)
        try:
            import cv2  # type: ignore

            cap = cv2.VideoCapture(str(in_path))
            ok, frame = cap.read()
            cap.release()
            if ok and frame is not None:
                cv2.imwrite(str(out_path), frame)
                return 0
        except Exception:
            pass
        return 1

    # Video remux (MPEG-TS -> MP4 or copy)
    if is_mpeg_ts_file(in_path):
        ok = remux_ts_to_mp4(in_path, out_path)
        return 0 if ok else 1

    if in_path.exists() and in_path.resolve() != out_path.resolve():
        shutil.copyfile(in_path, out_path)
    return 0


if __name__ == "__main__":
    sys.exit(_cli_main(sys.argv))
