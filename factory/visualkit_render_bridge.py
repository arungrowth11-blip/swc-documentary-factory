"""Bridge: render one visualkit clip from JSON spec in the selected Python environment."""
import json
import math
import sys
import threading
import traceback
from pathlib import Path

RENDER_TIMEOUT_SECONDS = 180


def _apply_subtle_camera_motion(clip, duration, camera_motion):
    if not camera_motion:
        return
    try:
        if isinstance(camera_motion, dict):
            if camera_motion.get("enabled", True) is False:
                return
            zoom_end = float(camera_motion.get("zoom_end", 1.015))
        elif camera_motion is True:
            zoom_end = 1.015
        else:
            raise ValueError("camera_motion must be a boolean or object")
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError("camera-motion duration must be positive and finite")
        if not math.isfinite(zoom_end) or not 1.0 <= zoom_end <= 1.03:
            raise ValueError("camera-motion zoom_end must be between 1.0 and 1.03")

        from visualkit.models.keyframes import Easing, PropertyCurve

        clip.keyframes = {
            "zoom": PropertyCurve.from_points(
                [(0.0, 1.0), (duration, zoom_end)],
                easing=Easing.EASE_IN_OUT,
            )
        }
    except (ImportError, TypeError, ValueError, AttributeError) as exc:
        print(f"[bridge] camera motion skipped: {exc}", file=sys.stderr)


def main(spec_path: str, output_path: str) -> int:
    try:
        spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"[bridge] spec load failed: {exc}", file=sys.stderr)
        return 1
    if not isinstance(spec, dict):
        print("[bridge] spec must be a JSON object", file=sys.stderr)
        return 1

    try:
        from visualkit import CodedVisualClip, TextClip, TextStyle, Time, Timeline
    except Exception as exc:
        print(f"[bridge] visualkit import failed: {exc}", file=sys.stderr)
        return 1

    try:
        try:
            duration = float(spec.get("duration", 8.0))
            if not math.isfinite(duration) or duration <= 0:
                raise ValueError("duration must be positive and finite")
        except (TypeError, ValueError) as exc:
            print(f"[bridge] invalid duration; using 8 seconds: {exc}", file=sys.stderr)
            duration = 8.0
        clip_type = spec.get("type", "text")
        timeline = Timeline()

        if clip_type == "text":
            text = str(spec.get("text") or "")
            style_dict = spec.get("style", {})
            if not isinstance(style_dict, dict):
                print("[bridge] invalid text style; using defaults", file=sys.stderr)
                style_dict = {}
            try:
                text_style = (
                    TextStyle(**style_dict)
                    if style_dict
                    else TextStyle(font_size=72, color="#FFFFFF")
                )
            except Exception as exc:
                print(f"[bridge] text style fallback: {exc}", file=sys.stderr)
                text_style = TextStyle(font_size=72, color="#FFFFFF")

            clip = TextClip(
                id="viz",
                text=text,
                duration=Time.from_seconds(duration),
                style=text_style,
            )
            _apply_subtle_camera_motion(
                clip,
                duration,
                spec.get("camera_motion", True),
            )
        elif clip_type == "coded":
            clip = CodedVisualClip(
                id="viz",
                source=spec["source"],
                duration=Time.from_seconds(duration),
            )
            variables = spec.get("variables", {})
            if not isinstance(variables, dict):
                print("[bridge] invalid variables; ignoring them", file=sys.stderr)
                variables = {}
            for key, value in variables.items():
                try:
                    clip.set_variable(key, value)
                except Exception as exc:
                    print(f"[bridge] set_variable({key}) failed: {exc}", file=sys.stderr)
            _apply_subtle_camera_motion(
                clip,
                duration,
                spec.get("camera_motion", False),
            )
        else:
            print(f"[bridge] unknown type: {clip_type}", file=sys.stderr)
            return 1

        timeline.add_clip(clip, track_index=0)
        render_result = {"ok": False, "error": None}

        def do_export():
            try:
                timeline.export_to_video(output_path, resolution=(1920, 1080))
                render_result["ok"] = True
            except Exception as exc:
                render_result["error"] = str(exc)

        render_thread = threading.Thread(target=do_export, daemon=True)
        render_thread.start()
        render_thread.join(timeout=RENDER_TIMEOUT_SECONDS)
        if render_thread.is_alive():
            print("[bridge] TIMEOUT: shot took >180s, killing", file=sys.stderr)
            return 1
        if not render_result["ok"]:
            print(f"[bridge] FAILED: {render_result['error']}", file=sys.stderr)
            return 1

        output = Path(output_path)
        if output.exists() and output.stat().st_size > 1000:
            print(f"[bridge] OK: {output_path} ({output.stat().st_size} bytes)")
            return 0
        print("[bridge] output missing or too small", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"[bridge] render failed: {exc}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        return 1


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(
            "Usage: visualkit_render_bridge.py <spec_json> <output_mp4>",
            file=sys.stderr,
        )
        sys.exit(2)
    sys.exit(main(sys.argv[1], sys.argv[2]))
