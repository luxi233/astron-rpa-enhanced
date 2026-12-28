"""Zero-dependency OS-native OCR bridge (Windows WinRT Windows.Media.Ocr & macOS Vision framework)."""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Any

from astronverse.actionlib import AtomicLevel
from astronverse.actionlib.atomic import atomicMg

_WINRT_OCR_PS = r"""
param([string]$ImagePath, [string]$LangTag, [int]$MaxDim)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]
function AwaitOp($op, $resType) {
    $asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.IsGenericMethod })[0]
    $task = $asTask.MakeGenericMethod($resType).Invoke($null, @($op))
    $task.Wait() | Out-Null
    return $task.Result
}
$file = AwaitOp ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImagePath)) ([Windows.Storage.StorageFile])
$stream = AwaitOp ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = AwaitOp ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$w = [int]$decoder.PixelWidth
$h = [int]$decoder.PixelHeight
$limit = [Math]::Min($MaxDim, [int][Windows.Media.Ocr.OcrEngine]::MaxImageDimension)
$scaled = $false
if ($w -gt $limit -or $h -gt $limit) {
    $ratio = [Math]::Min($limit / $w, $limit / $h)
    $tx = New-Object Windows.Graphics.Imaging.BitmapTransform
    $tx.ScaledWidth = [uint32][Math]::Max(1, [int]($w * $ratio))
    $tx.ScaledHeight = [uint32][Math]::Max(1, [int]($h * $ratio))
    $bmp = AwaitOp ($decoder.GetSoftwareBitmapAsync([Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8, [Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied, $tx, [Windows.Graphics.Imaging.ExifOrientationMode]::RespectExifOrientation, [Windows.Graphics.Imaging.ColorManagementMode]::ColorManageToSRgb)) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $scaled = $true
} else {
    $bmp = AwaitOp ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
}
$engine = $null
if ($LangTag -and $LangTag -ne 'auto') {
    try { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language($LangTag))) } catch {}
}
if (-not $engine) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
$res = AwaitOp ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
$lines = @()
foreach ($ln in $res.Lines) {
    $words = @()
    foreach ($wd in $ln.Words) {
        $r = $wd.BoundingRect
        $words += @{ text = $wd.Text; bbox = @([Math]::Round($r.X,1), [Math]::Round($r.Y,1), [Math]::Round($r.Width,1), [Math]::Round($r.Height,1)) }
    }
    $lines += @{ text = $ln.Text; words = $words }
}
@{ engine = 'winrt_ocr'; language = $engine.RecognizerLanguage.LanguageTag; width = $w; height = $h; scaled = $scaled; text = $res.Text; lines = $lines } | ConvertTo-Json -Depth 6 -Compress
"""

_MACOS_VISION_JXA = r"""
ObjC.import('Foundation');
ObjC.import('AppKit');
ObjC.import('Vision');
function run(argv) {
  var path = argv[0];
  var lang = argv.length > 1 ? argv[1] : 'zh-Hans';
  var img = $.NSImage.alloc.initWithContentsOfFile(path);
  if (!img) return JSON.stringify({ engine: 'macos_vision', available: false, error: 'failed to load image', lines: [], text: '' });
  var cgImg = img.CGImageForProposedRectContextHints(null, null, null);
  var w = img.size.width;
  var h = img.size.height;
  var req = $.VNRecognizeTextRequest.alloc.init;
  req.recognitionLevel = $.VNRequestTextRecognitionLevelAccurate;
  req.usesLanguageCorrection = true;
  if (lang && lang !== 'auto') {
    req.recognitionLanguages = $([lang, 'en-US']);
  }
  var handler = $.VNImageRequestHandler.alloc.initWithCGImageOptions(cgImg, $({}));
  handler.performRequestsError($([req]), null);
  var results = req.results;
  var lines = [];
  var count = results ? results.count : 0;
  for (var i = 0; i < count; i++) {
    var obs = results.objectAtIndex(i);
    var cands = obs.topCandidates(1);
    if (cands && cands.count > 0) {
      var top = cands.objectAtIndex(0);
      var bb = obs.boundingBox;
      var x = Math.round(bb.origin.x * w * 10) / 10;
      var y = Math.round((1.0 - bb.origin.y - bb.size.height) * h * 10) / 10;
      var bw = Math.round(bb.size.width * w * 10) / 10;
      var bh = Math.round(bb.size.height * h * 10) / 10;
      lines.push({ text: ObjC.unwrap(top.string), confidence: Math.round(top.confidence * 1000) / 1000, bbox: [x, y, bw, bh], words: [] });
    }
  }
  var fullText = lines.map(function(it) { return it.text; }).join('\n');
  return JSON.stringify({ engine: 'macos_vision', available: true, language: lang, width: Math.round(w), height: Math.round(h), scaled: false, text: fullText, lines: lines });
}
"""


def _read_image_size(path: Path) -> tuple[int, int]:
    try:
        from PIL import Image

        with Image.open(path) as img:
            return img.size
    except Exception:
        return (0, 0)


class NativeSystemOcrExt:
    """Zero-dependency OS-native OCR (Windows WinRT OcrEngine / macOS Vision) with line & word bboxes."""

    @staticmethod
    @atomicMg.atomic(
        "NativeSystemOcrExt",
        inputList=[
            atomicMg.param("image_path", types="Str"),
            atomicMg.param("language", types="Str", required=False),
            atomicMg.param("max_dimension", types="Int", required=False, level=AtomicLevel.ADVANCED),
        ],
        outputList=[atomicMg.param("ocr_result", types="Dict")],
    )
    def recognize_image_native(
        image_path: str,
        language: str = "zh-Hans",
        max_dimension: int = 2560,
    ) -> dict[str, Any]:
        """Recognize text and bounding boxes using OS-native OCR (WinRT on Windows, Vision on macOS)."""
        src = Path(image_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Image not found: {image_path}")

        w, h = _read_image_size(src)
        sys_name = platform.system().lower()

        if sys_name == "windows":
            ps_exe = shutil.which("powershell.exe") or shutil.which("pwsh.exe") or "powershell.exe"
            try:
                proc = subprocess.run(
                    [ps_exe, "-NoProfile", "-NonInteractive", "-Command", _WINRT_OCR_PS, str(src), language, str(int(max_dimension))],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    data = json.loads(proc.stdout.strip())
                    data["available"] = True
                    return data
                err_msg = (proc.stderr or proc.stdout).strip()[:400]
            except (subprocess.TimeoutExpired, OSError) as exc:
                err_msg = str(exc)
            return {
                "engine": "winrt_ocr",
                "available": False,
                "language": language,
                "width": w,
                "height": h,
                "scaled": False,
                "text": "",
                "lines": [],
                "error": err_msg,
            }

        if sys_name == "darwin" and shutil.which("osascript"):
            try:
                proc = subprocess.run(
                    ["osascript", "-l", "JavaScript", "-e", _MACOS_VISION_JXA, str(src), language],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    data = json.loads(proc.stdout.strip().splitlines()[-1])
                    if data.get("available"):
                        return data
            except (subprocess.TimeoutExpired, OSError, json.JSONDecodeError):
                pass

        # Graceful fallback to rapidocr_onnxruntime if installed
        try:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore

            ocr = RapidOCR()
            res, _ = ocr(str(src))
            lines = []
            for item in res or []:
                box, txt, score = item[0], item[1], float(item[2])
                xs = [p[0] for p in box]
                ys = [p[1] for p in box]
                lines.append(
                    {
                        "text": txt,
                        "confidence": round(score, 3),
                        "bbox": [round(min(xs), 1), round(min(ys), 1), round(max(xs) - min(xs), 1), round(max(ys) - min(ys), 1)],
                        "words": [],
                    }
                )
            return {
                "engine": "rapidocr_fallback",
                "available": True,
                "language": language,
                "width": w,
                "height": h,
                "scaled": False,
                "text": "\n".join(ln["text"] for ln in lines),
                "lines": lines,
            }
        except Exception as exc:
            return {
                "engine": f"{sys_name}_unavailable",
                "available": False,
                "language": language,
                "width": w,
                "height": h,
                "scaled": False,
                "text": "",
                "lines": [],
                "error": str(exc),
            }

    @staticmethod
    @atomicMg.atomic(
        "NativeSystemOcrExt",
        inputList=[],
        outputList=[atomicMg.param("languages_info", types="Dict")],
    )
    def list_native_ocr_languages() -> dict[str, Any]:
        """List available OS-native OCR languages on the current machine."""
        sys_name = platform.system().lower()
        if sys_name == "windows":
            ps_exe = shutil.which("powershell.exe") or shutil.which("pwsh.exe") or "powershell.exe"
            cmd = (
                "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
                "$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]; "
                "[Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag } | ConvertTo-Json -Compress"
            )
            proc = subprocess.run([ps_exe, "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True, text=True, timeout=15)
            if proc.returncode == 0 and proc.stdout.strip():
                parsed = json.loads(proc.stdout.strip())
                langs = parsed if isinstance(parsed, list) else [parsed]
                return {"platform": "windows", "engine": "winrt_ocr", "languages": langs}
        if sys_name == "darwin":
            return {"platform": "darwin", "engine": "macos_vision", "languages": ["zh-Hans", "zh-Hant", "en-US", "ja-JP", "ko-KR"]}
        return {"platform": sys_name, "engine": "fallback", "languages": ["zh-Hans", "en-US"]}
