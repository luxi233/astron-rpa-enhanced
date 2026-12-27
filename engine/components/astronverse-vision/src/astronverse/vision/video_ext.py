"""视频操作指令集（11 条指令）.

Clean-room FFmpeg/FFprobe-based implementation in astronverse-vision:
1. VideoExt.check_video_integrity — 检测视频是否损坏
2. VideoExt.add_image_watermark   — 视频加图片水印
3. VideoExt.get_video_duration    — 获取视频时长
4. VideoExt.split_video           — 切分视频
5. VideoExt.remove_audio          — 去除视频原声
6. VideoExt.extract_audio         — 视频提取音频
7. VideoExt.video_to_gif          — 视频转 GIF
8. VideoExt.change_video_speed    — 调整视频速度
9. VideoExt.batch_add_outro       — 批量加片尾
10. VideoExt.batch_add_intro      — 批量加片头
11. VideoExt.concat_videos        — 拼接视频
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from astronverse.actionlib.atomic import atomicMg

_RunnerType = Callable[[List[str]], Tuple[int, str, str]]


def _resolve_binary(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    if name == "ffmpeg":
        try:
            import imageio_ffmpeg  # type: ignore

            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            pass
    return name


def _run_cmd(args: List[str], _runner: Optional[_RunnerType] = None) -> Tuple[int, str, str]:
    if _runner is not None:
        return _runner(args)
    try:
        proc = subprocess.run(args, capture_output=True, text=True, check=False)
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"Required media binary not found: {args[0]}. Please install FFmpeg.") from exc


def _ensure_parent(path: str) -> str:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    return path


def _overlay_expr(position: str, margin: int = 16) -> str:
    m = max(0, int(margin))
    pos = str(position or "bottom_right").strip().lower()
    if pos in ("top_left", "左上"):
        return f"{m}:{m}"
    if pos in ("top_right", "右上"):
        return f"W-w-{m}:{m}"
    if pos in ("bottom_left", "左下"):
        return f"{m}:H-h-{m}"
    if pos in ("center", "居中"):
        return "(W-w)/2:(H-h)/2"
    return f"W-w-{m}:H-h-{m}"


def _build_atempo_chain(speed: float) -> str:
    """Build chained FFmpeg atempo filters (each stage in [0.5, 2.0])."""
    s = float(speed)
    if s <= 0:
        raise ValueError("speed must be > 0")
    stages: List[str] = []
    while s > 2.0:
        stages.append("atempo=2.0")
        s /= 2.0
    while s < 0.5:
        stages.append("atempo=0.5")
        s /= 0.5
    stages.append(f"atempo={round(s, 4)}")
    return ",".join(stages)


class VideoExt:
    """视频操作指令集（11 条）."""

    # 1. 检测视频是否损坏
    @staticmethod
    @atomicMg.atomic("VideoExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def check_video_integrity(
        video_path: str,
        deep_decode: bool = False,
        _runner: Optional[_RunnerType] = None,
    ) -> Dict[str, Any]:
        if not os.path.isfile(video_path):
            return {"valid": False, "corrupted": True, "reason": "file_not_found", "path": video_path}
        if os.path.getsize(video_path) == 0:
            return {"valid": False, "corrupted": True, "reason": "empty_file", "path": video_path}

        ffprobe = _resolve_binary("ffprobe")
        rc, out, err = _run_cmd(
            [ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", video_path],
            _runner=_runner,
        )
        if rc != 0:
            return {"valid": False, "corrupted": True, "reason": err.strip() or "ffprobe_failed", "path": video_path}
        try:
            info = json.loads(out or "{}")
            streams = info.get("streams", [])
            has_video = any(s.get("codec_type") == "video" for s in streams)
            if not has_video:
                return {"valid": False, "corrupted": True, "reason": "no_video_stream", "path": video_path}
        except Exception as exc:
            return {"valid": False, "corrupted": True, "reason": f"invalid_probe_json: {exc}", "path": video_path}

        if deep_decode:
            ffmpeg = _resolve_binary("ffmpeg")
            rc2, _, err2 = _run_cmd([ffmpeg, "-v", "error", "-i", video_path, "-f", "null", "-"], _runner=_runner)
            if rc2 != 0 or err2.strip():
                return {"valid": False, "corrupted": True, "reason": err2.strip() or "decode_error", "path": video_path}

        return {"valid": True, "corrupted": False, "reason": "", "path": video_path}

    # 2. 视频加图片水印
    @staticmethod
    @atomicMg.atomic("VideoExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def add_image_watermark(
        video_path: str,
        watermark_image: str,
        output_path: str,
        position: str = "bottom_right",
        margin: int = 16,
        _runner: Optional[_RunnerType] = None,
    ) -> str:
        _ensure_parent(output_path)
        ffmpeg = _resolve_binary("ffmpeg")
        overlay = _overlay_expr(position, margin=margin)
        rc, _, err = _run_cmd(
            [
                ffmpeg, "-y", "-i", video_path, "-i", watermark_image,
                "-filter_complex", f"overlay={overlay}",
                "-codec:a", "copy", output_path,
            ],
            _runner=_runner,
        )
        if rc != 0:
            raise RuntimeError(f"Failed to add image watermark: {err}")
        return output_path

    # 3. 获取视频时长
    @staticmethod
    @atomicMg.atomic("VideoExt", inputList=[], outputList=[atomicMg.param("result", types="Dict")])
    def get_video_duration(
        video_path: str,
        _runner: Optional[_RunnerType] = None,
    ) -> Dict[str, Any]:
        ffprobe = _resolve_binary("ffprobe")
        rc, out, err = _run_cmd(
            [
                ffprobe, "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                video_path,
            ],
            _runner=_runner,
        )
        if rc != 0:
            raise RuntimeError(f"Failed to probe video duration: {err}")
        seconds = float(out.strip())
        mins, sec_rem = divmod(int(round(seconds)), 60)
        hrs, mins = divmod(mins, 60)
        return {
            "seconds": round(seconds, 3),
            "formatted": f"{hrs:02d}:{mins:02d}:{sec_rem:02d}",
        }

    # 4. 切分视频
    @staticmethod
    @atomicMg.atomic("VideoExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def split_video(
        video_path: str,
        output_path: str,
        start_time: str = "00:00:00",
        end_time: Optional[str] = None,
        duration: Optional[float] = None,
        reencode: bool = False,
        _runner: Optional[_RunnerType] = None,
    ) -> str:
        _ensure_parent(output_path)
        ffmpeg = _resolve_binary("ffmpeg")
        cmd = [ffmpeg, "-y", "-ss", str(start_time), "-i", video_path]
        if duration is not None and float(duration) > 0:
            cmd.extend(["-t", str(duration)])
        elif end_time:
            cmd.extend(["-to", str(end_time)])
        if not reencode:
            cmd.extend(["-c", "copy"])
        cmd.append(output_path)
        rc, _, err = _run_cmd(cmd, _runner=_runner)
        if rc != 0:
            raise RuntimeError(f"Failed to split video: {err}")
        return output_path

    # 5. 去除视频原声
    @staticmethod
    @atomicMg.atomic("VideoExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def remove_audio(
        video_path: str,
        output_path: str,
        _runner: Optional[_RunnerType] = None,
    ) -> str:
        _ensure_parent(output_path)
        ffmpeg = _resolve_binary("ffmpeg")
        rc, _, err = _run_cmd(
            [ffmpeg, "-y", "-i", video_path, "-c:v", "copy", "-an", output_path],
            _runner=_runner,
        )
        if rc != 0:
            raise RuntimeError(f"Failed to remove audio: {err}")
        return output_path

    # 6. 视频提取音频
    @staticmethod
    @atomicMg.atomic("VideoExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def extract_audio(
        video_path: str,
        output_path: str,
        audio_codec: str = "",
        bitrate: str = "192k",
        _runner: Optional[_RunnerType] = None,
    ) -> str:
        _ensure_parent(output_path)
        ffmpeg = _resolve_binary("ffmpeg")
        cmd = [ffmpeg, "-y", "-i", video_path, "-vn"]
        if audio_codec:
            cmd.extend(["-acodec", str(audio_codec)])
        if bitrate:
            cmd.extend(["-b:a", str(bitrate)])
        cmd.append(output_path)
        rc, _, err = _run_cmd(cmd, _runner=_runner)
        if rc != 0:
            raise RuntimeError(f"Failed to extract audio: {err}")
        return output_path

    # 7. 视频转 GIF
    @staticmethod
    @atomicMg.atomic("VideoExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def video_to_gif(
        video_path: str,
        output_path: str,
        fps: int = 10,
        width: int = 480,
        start_time: Optional[str] = None,
        duration: Optional[float] = None,
        _runner: Optional[_RunnerType] = None,
    ) -> str:
        _ensure_parent(output_path)
        ffmpeg = _resolve_binary("ffmpeg")
        cmd = [ffmpeg, "-y"]
        if start_time:
            cmd.extend(["-ss", str(start_time)])
        cmd.extend(["-i", video_path])
        if duration is not None and float(duration) > 0:
            cmd.extend(["-t", str(duration)])
        vf = f"fps={max(1, int(fps))},scale={int(width)}:-1:flags=lanczos"
        cmd.extend(["-vf", vf, output_path])
        rc, _, err = _run_cmd(cmd, _runner=_runner)
        if rc != 0:
            raise RuntimeError(f"Failed to convert video to GIF: {err}")
        return output_path

    # 8. 调整视频速度
    @staticmethod
    @atomicMg.atomic("VideoExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def change_video_speed(
        video_path: str,
        output_path: str,
        speed: float = 2.0,
        keep_audio: bool = True,
        _runner: Optional[_RunnerType] = None,
    ) -> str:
        s = float(speed)
        if s <= 0:
            raise ValueError("speed must be > 0")
        _ensure_parent(output_path)
        ffmpeg = _resolve_binary("ffmpeg")
        pts = round(1.0 / s, 6)
        if keep_audio:
            atempo = _build_atempo_chain(s)
            cmd = [
                ffmpeg, "-y", "-i", video_path,
                "-filter_complex", f"[0:v]setpts={pts}*PTS[v];[0:a]{atempo}[a]",
                "-map", "[v]", "-map", "[a]", output_path,
            ]
        else:
            cmd = [ffmpeg, "-y", "-i", video_path, "-vf", f"setpts={pts}*PTS", "-an", output_path]
        rc, _, err = _run_cmd(cmd, _runner=_runner)
        if rc != 0:
            raise RuntimeError(f"Failed to change video speed: {err}")
        return output_path

    # 9. 批量加片尾
    @staticmethod
    @atomicMg.atomic("VideoExt", inputList=[], outputList=[atomicMg.param("output_files", types="List")])
    def batch_add_outro(
        video_paths: Sequence[str],
        outro_video_path: str,
        output_dir: str,
        suffix: str = "_with_outro",
        _runner: Optional[_RunnerType] = None,
    ) -> List[str]:
        os.makedirs(output_dir, exist_ok=True)
        outputs: List[str] = []
        for vp in (video_paths or []):
            stem, ext = os.path.splitext(os.path.basename(vp))
            out_path = os.path.join(output_dir, f"{stem}{suffix}{ext or '.mp4'}")
            VideoExt.concat_videos(video_paths=[vp, outro_video_path], output_path=out_path, _runner=_runner)
            outputs.append(out_path)
        return outputs

    # 10. 批量加片头
    @staticmethod
    @atomicMg.atomic("VideoExt", inputList=[], outputList=[atomicMg.param("output_files", types="List")])
    def batch_add_intro(
        video_paths: Sequence[str],
        intro_video_path: str,
        output_dir: str,
        suffix: str = "_with_intro",
        _runner: Optional[_RunnerType] = None,
    ) -> List[str]:
        os.makedirs(output_dir, exist_ok=True)
        outputs: List[str] = []
        for vp in (video_paths or []):
            stem, ext = os.path.splitext(os.path.basename(vp))
            out_path = os.path.join(output_dir, f"{stem}{suffix}{ext or '.mp4'}")
            VideoExt.concat_videos(video_paths=[intro_video_path, vp], output_path=out_path, _runner=_runner)
            outputs.append(out_path)
        return outputs

    # 11. 拼接视频
    @staticmethod
    @atomicMg.atomic("VideoExt", inputList=[], outputList=[atomicMg.param("output_path", types="Str")])
    def concat_videos(
        video_paths: Sequence[str],
        output_path: str,
        reencode: bool = False,
        _runner: Optional[_RunnerType] = None,
    ) -> str:
        paths = list(video_paths or [])
        if len(paths) < 2:
            raise ValueError("concat_videos requires at least 2 video files")
        _ensure_parent(output_path)
        ffmpeg = _resolve_binary("ffmpeg")
        with tempfile.NamedTemporaryFile("w", suffix=".txt", encoding="utf-8", delete=False) as tf:
            list_file = tf.name
            for p in paths:
                escaped = os.path.abspath(p).replace("'", "'\\''")
                tf.write(f"file '{escaped}'\n")
        try:
            cmd = [ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", list_file]
            if not reencode:
                cmd.extend(["-c", "copy"])
            cmd.append(output_path)
            rc, _, err = _run_cmd(cmd, _runner=_runner)
            if rc != 0:
                raise RuntimeError(f"Failed to concatenate videos: {err}")
        finally:
            if os.path.isfile(list_file):
                os.remove(list_file)
        return output_path
