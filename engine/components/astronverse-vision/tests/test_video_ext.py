"""Unit tests for VideoExt (11 video operation instructions)."""

import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
for extra in (
    ROOT / "engine/shared/astronverse-baseline/src",
    ROOT / "engine/shared/astronverse-actionlib/src",
    ROOT / "engine/components/astronverse-vision/src",
):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

for mod_name in ("keyring", "loguru"):
    if mod_name not in sys.modules:
        stub = types.ModuleType(mod_name)
        if mod_name == "loguru":
            stub.logger = types.SimpleNamespace(
                info=lambda *a, **k: None,
                warning=lambda *a, **k: None,
                error=lambda *a, **k: None,
                debug=lambda *a, **k: None,
            )
        sys.modules[mod_name] = stub

from astronverse.vision.video_ext import VideoExt  # noqa: E402


class TestVideoExt(unittest.TestCase):
    def test_all_11_video_ext_instructions(self):
        with tempfile.TemporaryDirectory() as tmp:
            v1 = os.path.join(tmp, "v1.mp4")
            v2 = os.path.join(tmp, "v2.mp4")
            intro = os.path.join(tmp, "intro.mp4")
            outro = os.path.join(tmp, "outro.mp4")
            wm = os.path.join(tmp, "wm.png")
            for p in (v1, v2, intro, outro, wm):
                with open(p, "wb") as f:
                    f.write(b"dummy-media-bytes")

            recorded_cmds = []

            def fake_runner(args):
                recorded_cmds.append(args)
                exe = os.path.basename(args[0])
                if "ffprobe" in exe:
                    if "-show_entries" in args:
                        return 0, "125.5\n", ""
                    return 0, json.dumps({"streams": [{"codec_type": "video"}]}), ""
                return 0, "", ""

            # 1. check_video_integrity
            chk = VideoExt.check_video_integrity(video_path=v1, deep_decode=True, _runner=fake_runner)
            self.assertTrue(chk["valid"])
            self.assertFalse(chk["corrupted"])

            # 2. add_image_watermark
            out_wm = os.path.join(tmp, "wm_out.mp4")
            VideoExt.add_image_watermark(video_path=v1, watermark_image=wm, output_path=out_wm, _runner=fake_runner)
            self.assertIn("overlay=W-w-16:H-h-16", " ".join(recorded_cmds[-1]))

            # 3. get_video_duration
            dur = VideoExt.get_video_duration(video_path=v1, _runner=fake_runner)
            self.assertAlmostEqual(dur["seconds"], 125.5)
            self.assertEqual(dur["formatted"], "00:02:06")

            # 4. split_video
            VideoExt.split_video(video_path=v1, output_path=os.path.join(tmp, "clip.mp4"), start_time="00:00:05", duration=10, _runner=fake_runner)
            self.assertIn("-ss", recorded_cmds[-1])
            self.assertIn("-t", recorded_cmds[-1])

            # 5. remove_audio
            VideoExt.remove_audio(video_path=v1, output_path=os.path.join(tmp, "muted.mp4"), _runner=fake_runner)
            self.assertIn("-an", recorded_cmds[-1])

            # 6. extract_audio
            VideoExt.extract_audio(video_path=v1, output_path=os.path.join(tmp, "audio.mp3"), _runner=fake_runner)
            self.assertIn("-vn", recorded_cmds[-1])

            # 7. video_to_gif
            VideoExt.video_to_gif(video_path=v1, output_path=os.path.join(tmp, "out.gif"), fps=12, width=320, _runner=fake_runner)
            self.assertIn("fps=12,scale=320:-1:flags=lanczos", " ".join(recorded_cmds[-1]))

            # 8. change_video_speed (4.0x -> chained atempo=2.0,atempo=2.0)
            VideoExt.change_video_speed(video_path=v1, output_path=os.path.join(tmp, "fast.mp4"), speed=4.0, _runner=fake_runner)
            self.assertIn("atempo=2.0,atempo=2.0", " ".join(recorded_cmds[-1]))

            # 9, 10, 11. batch_add_outro, batch_add_intro, concat_videos
            outros = VideoExt.batch_add_outro(video_paths=[v1, v2], outro_video_path=outro, output_dir=os.path.join(tmp, "outros"), _runner=fake_runner)
            self.assertEqual(len(outros), 2)
            intros = VideoExt.batch_add_intro(video_paths=[v1, v2], intro_video_path=intro, output_dir=os.path.join(tmp, "intros"), _runner=fake_runner)
            self.assertEqual(len(intros), 2)
            joined = VideoExt.concat_videos(video_paths=[v1, v2], output_path=os.path.join(tmp, "joined.mp4"), _runner=fake_runner)
            self.assertTrue(joined.endswith("joined.mp4"))


if __name__ == "__main__":
    unittest.main()
