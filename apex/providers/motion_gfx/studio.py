from __future__ import annotations

import base64
import html
import json
import math
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional

from PIL import Image, ImageDraw, ImageFont

from apex.core.schema import CtaMode, EngineType, ShotSpec, VisualBible


class BroadcastMotionStudio:
    """Self-contained broadcast graphics templates with deterministic frame stepping."""

    TEMPLATES = {"title_card", "evidence_highlight", "data_chart", "timeline_sequence", "map_callout"}
    ALLOWED = TEMPLATES | {"cta_hybrid_overlay"}

    @staticmethod
    def _palette(visual_bible: VisualBible) -> dict[str, str]:
        colors: list[str] = []
        for value in visual_bible.color_palette:
            import re
            match = re.search(r"#[0-9A-Fa-f]{6}", value)
            if match:
                colors.append(match.group(0))
        defaults = ["#0B0D10", "#D4AF37", "#3A4A5A", "#E8C382"]
        while len(colors) < 4:
            colors.append(defaults[len(colors)])
        return {"obsidian": colors[0], "gold": colors[1], "slate": colors[2], "tungsten": colors[3]}

    @staticmethod
    def _font_face(fonts_dir: Optional[Path]) -> str:
        if fonts_dir is None:
            fonts_dir = Path.cwd() / "assets" / "fonts"
        candidates = [Path(fonts_dir) / "Inter-Variable.ttf", Path(fonts_dir) / "PlayfairDisplay-Variable.ttf"]
        for path in candidates:
            if path.is_file():
                try:
                    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
                    family = "InterLocal" if "Inter" in path.name else "PlayfairLocal"
                    return f"@font-face{{font-family:{family};src:url(data:font/ttf;base64,{encoded}) format('truetype');font-weight:100 900;}}"
                except OSError:
                    continue
        return ""

    @staticmethod
    def _safe_json(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, default=str).replace("</", "<\\/")

    @staticmethod
    def _template_markup(template: str, payload: dict[str, Any], palette: dict[str, str]) -> str:
        title = html.escape(str(payload.get("title") or payload.get("act") or "Sovereign Wealth Corp"))
        subtitle = html.escape(str(payload.get("subtitle") or payload.get("narration_en") or ""))
        source_id = html.escape(str(payload.get("source_id") or ""))
        gold, slate = palette["gold"], palette["slate"]
        if template == "title_card":
            return f'<section class="scene title"><div class="kicker">SWC / INVESTIGATION</div><h1>{title}</h1><div class="divider"></div><p>{subtitle}</p></section>'
        if template == "evidence_highlight":
            quote = html.escape(str(payload.get("quote") or payload.get("text") or subtitle or "Verified archival evidence"))
            return f'<section class="scene evidence"><div class="paper"><small>ARCHIVAL RECORD / VERIFIED EXTRACT</small><h2>{quote}</h2><div class="highlight"></div></div><div class="source">SOURCE&nbsp; {source_id or "SOURCE RECORD"}</div></section>'
        if template == "data_chart":
            if not source_id:
                raise ValueError("data_chart requires a verified source_id badge.")
            points = payload.get("points", [])
            safe_points = [item for item in points if isinstance(item, dict) and isinstance(item.get("value"), (int, float))]
            if not safe_points:
                raise ValueError("data_chart requires numeric, source-verified motion_data.points.")
            bars = "".join(
                f'<div class="bar-row"><label>{html.escape(str(item.get("label", "")))}</label><div class="bar-track"><i data-value="{float(item["value"])}"></i></div><b>{html.escape(str(item["value"]))}{html.escape(str(payload.get("unit", "")))}</b></div>'
                for item in safe_points
            )
            return f'<section class="scene chart"><h2>{title}</h2><div class="bars">{bars}</div><div class="source">SOURCE&nbsp; {source_id or "UNVERIFIED — DO NOT RENDER"}</div></section>'
        if template == "timeline_sequence":
            events = payload.get("events", [])
            if not isinstance(events, list) or not events:
                raise ValueError("timeline_sequence requires motion_data.events.")
            nodes = "".join(
                f'<article><strong>{html.escape(str(item.get("year", "")))}</strong><span>{html.escape(str(item.get("label", "")))}</span></article>'
                for item in events if isinstance(item, dict)
            )
            if not nodes:
                raise ValueError("timeline_sequence events must contain year/label objects.")
            return f'<section class="scene timeline"><h2>{title}</h2><div class="track">{nodes}</div></section>'
        if template == "map_callout":
            origin = payload.get("origin", {})
            destination = payload.get("destination", {})
            def coords(item: Any) -> tuple[float, float]:
                if not isinstance(item, dict):
                    raise ValueError("map_callout origin/destination must be coordinate objects.")
                lat, lon = float(item.get("lat", 0)), float(item.get("lon", item.get("long", 0)))
                if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                    raise ValueError("map_callout coordinate is out of bounds.")
                return lat, lon
            a, b = coords(origin), coords(destination)
            x1, y1 = 280 + (a[1] + 180) * 3.0, 300 - a[0] * 2.5
            x2, y2 = 280 + (b[1] + 180) * 3.0, 300 - b[0] * 2.5
            label_a = html.escape(str(origin.get("label", "Origin")))
            label_b = html.escape(str(destination.get("label", "Destination")))
            return f'<section class="scene map"><h2>{title}</h2><svg viewBox="0 0 1640 600" role="img"><path class="land" d="M100 250 L210 140 350 170 420 250 360 330 260 310 180 390 100 330 Z M560 130 L690 170 760 250 720 370 640 420 590 320 Z M900 170 L1040 120 1200 190 1320 160 1490 250 1420 370 1280 350 1170 450 1020 390 940 300 Z" /><path class="route" d="M{x1:.1f},{y1:.1f} Q{(x1+x2)/2:.1f},{min(y1,y2)-140:.1f} {x2:.1f},{y2:.1f}"/><circle class="pin" cx="{x1:.1f}" cy="{y1:.1f}" r="14"/><circle class="pin" cx="{x2:.1f}" cy="{y2:.1f}" r="14"/></svg><div class="map-label origin">{label_a}</div><div class="map-label destination">{label_b}</div></section>'
        if template == "cta_hybrid_overlay":
            return f'<section class="scene cta"><div class="cta-logo">SWC</div><h2>{title}</h2><p>{subtitle}</p><div class="cta-safe">END-SCREEN SAFE ZONE</div></section>'
        raise ValueError(f"Unsupported motion template: {template}")

    def build_html(self, shot: ShotSpec, visual_bible: VisualBible, *, fonts_dir: Optional[Path] = None) -> str:
        template = shot.motion_template
        if template not in self.ALLOWED:
            raise ValueError(f"Shot {shot.shot_id} has unsupported motion template {template!r}.")
        palette = self._palette(visual_bible)
        payload = dict(shot.motion_data)
        payload.setdefault("title", shot.act)
        payload.setdefault("narration_en", shot.narration_en)
        source_ids = payload.get("source_ids", [])
        if payload.get("source_id") is None and isinstance(source_ids, list) and source_ids:
            payload["source_id"] = source_ids[0]
        markup = self._template_markup(template, payload, palette)
        font_face = self._font_face(fonts_dir)
        data = self._safe_json({"template": template, "duration": shot.duration_sec, "fps": visual_bible.fps})
        return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(shot.shot_id)} · {html.escape(template)}</title>
<style>
{font_face}
:root{{--obsidian:{palette['obsidian']};--gold:{palette['gold']};--slate:{palette['slate']};--tungsten:{palette['tungsten']};--progress:0}}
*{{box-sizing:border-box}}html,body{{margin:0;width:100%;height:100%;overflow:hidden;background:var(--obsidian);color:#f3eee3;font-family:InterLocal,Arial,sans-serif}}
body{{background:radial-gradient(ellipse at 50% 45%,#26303a 0%,var(--obsidian) 72%)}}
.scene{{position:relative;width:100vw;height:100vh;padding:8vh 9vw;overflow:hidden}}
h1,h2,p{{margin:0}}h1{{font-family:PlayfairLocal,Georgia,serif;font-size:clamp(56px,6vw,116px);font-weight:500;line-height:1.04;max-width:78vw}}
h2{{font-family:PlayfairLocal,Georgia,serif;font-size:clamp(46px,4vw,82px);font-weight:500}}
p{{font-size:clamp(20px,1.5vw,30px);color:#c6c4be;line-height:1.5;max-width:72vw;margin-top:2vh}}
.kicker,.source,.cta-safe{{letter-spacing:.24em;font-size:16px;color:var(--gold);text-transform:uppercase}}
.divider{{width:0;height:4px;background:var(--gold);margin:4vh 0 3vh;transform-origin:left;box-shadow:0 0 22px #d4af3766}}
.title{{display:flex;flex-direction:column;justify-content:center}}
.evidence{{display:flex;align-items:center;justify-content:center;perspective:1200px}}
.paper{{position:relative;width:74%;min-height:46%;padding:6vh 6vw;background:linear-gradient(135deg,#e9e3d3,#bdb5a4);color:#171b20;transform:rotateY(-5deg) rotateX(2deg);box-shadow:0 35px 100px #0009}}
.paper small{{letter-spacing:.18em;color:#6a6255}}.paper h2{{margin-top:4vh;color:#1b2025;max-width:100%}}
.highlight{{position:absolute;left:5vw;top:55%;height:1.3em;width:0;background:#d4af3788;mix-blend-mode:multiply;z-index:-1}}
.source{{position:absolute;right:7vw;bottom:7vh}}
.chart{{display:flex;flex-direction:column;justify-content:center;gap:6vh}}
.bars{{display:flex;flex-direction:column;gap:3vh;max-width:75vw;margin-top:2vh}}
.bar-row{{display:grid;grid-template-columns:24% 1fr 12%;align-items:center;gap:2vw;font-size:22px}}
.bar-track{{height:28px;background:#ffffff16;border:1px solid #ffffff20}}.bar-track i{{display:block;height:100%;width:0;background:linear-gradient(90deg,var(--slate),var(--gold));}}
.timeline{{display:flex;flex-direction:column;justify-content:center;gap:7vh}}.track{{position:relative;display:flex;gap:3vw;align-items:flex-start;margin-top:10vh}}.track:before{{content:"";position:absolute;top:18px;left:0;right:0;height:2px;background:#ffffff33}}
.track article{{position:relative;z-index:1;display:flex;flex-direction:column;gap:20px;max-width:20%;opacity:.25;transform:translateY(18px)}}
.track article:before{{content:"";width:22px;height:22px;background:var(--gold);border-radius:50%;box-shadow:0 0 25px #d4af3788}}
.track strong{{font-size:32px;color:var(--gold)}}.track span{{font-size:22px;line-height:1.3}}
.map h2{{position:absolute;top:8vh;left:9vw}}.map svg{{position:absolute;width:88vw;height:65vh;left:6vw;top:20vh}}
.land{{fill:#28343f;stroke:#42515f;stroke-width:4}}.route{{fill:none;stroke:var(--gold);stroke-width:5;stroke-dasharray:18 16;stroke-dashoffset:calc(600px * (1 - var(--progress)));filter:drop-shadow(0 0 10px #d4af37)}}.pin{{fill:var(--gold);stroke:#fff1cc;stroke-width:3;filter:drop-shadow(0 0 14px #d4af37)}}
.map-label{{position:absolute;bottom:12vh;color:var(--gold);font-size:22px;letter-spacing:.08em}}.origin{{left:10vw}}.destination{{right:10vw}}
.cta{{display:flex;align-items:center;justify-content:center;flex-direction:column;text-align:center}}.cta-logo{{font-family:PlayfairLocal,Georgia,serif;font-size:150px;letter-spacing:.12em;color:var(--gold);text-shadow:0 0 40px #d4af3755}}
.cta h2{{margin-top:3vh}}.cta-safe{{position:absolute;left:24%;right:24%;bottom:8vh;border:1px dashed #d4af3777;padding:18px}}
</style></head><body>{markup}
<script>
const __APEX={data};
window.__setTime=function(t){{
 const duration=Math.max(0.001,__APEX.duration||1);const p=Math.max(0,Math.min(1,t/duration));
 document.documentElement.style.setProperty('--progress',p);
 const template=__APEX.template;
 if(template==='title_card'){{const line=document.querySelector('.divider');if(line)line.style.width=(p*55)+'vw';}}
 if(template==='evidence_highlight'){{const line=document.querySelector('.highlight');if(line)line.style.width=(p*68)+'%';}}
 if(template==='data_chart'){{document.querySelectorAll('.bar-row').forEach((row,i)=>{{const bar=row.querySelector('i');const values=[...document.querySelectorAll('.bar-row i')].map(x=>Number(x.dataset.value)||0);const max=Math.max(1,...values);bar.style.width=(Math.max(0,Number(bar.dataset.value)||0)/max*p*100)+'%';}});}}
 if(template==='timeline_sequence'){{document.querySelectorAll('.track article').forEach((item,i)=>{{item.style.opacity=p>i/Math.max(1,document.querySelectorAll('.track article').length)?1:.25;item.style.transform='translateY('+(p>i/Math.max(1,document.querySelectorAll('.track article').length)?0:18)+'px)';}});}}
}};
window.__setTime(0);
</script></body></html>"""

    @staticmethod
    def _load_font(fonts_dir: Optional[Path], size: int, serif: bool = False) -> ImageFont.ImageFont:
        root = Path(fonts_dir) if fonts_dir is not None else Path.cwd() / "assets" / "fonts"
        choices = ["PlayfairDisplay-Variable.ttf", "PlayfairDisplay.ttf"] if serif else ["Inter-Variable.ttf", "Inter.ttf"]
        for name in choices:
            path = root / name
            if path.is_file():
                try:
                    return ImageFont.truetype(str(path), size=size)
                except OSError:
                    pass
        try:
            return ImageFont.truetype("DejaVuSerif.ttf" if serif else "DejaVuSans.ttf", size=size)
        except OSError:
            return ImageFont.load_default()

    def _fallback_frames(self, shot: ShotSpec, visual_bible: VisualBible, output: Path,
                         fonts_dir: Optional[Path], ffmpeg: str) -> Path:
        palette = self._palette(visual_bible)
        bg, gold = palette["obsidian"], palette["gold"]
        width, height, fps = visual_bible.width, visual_bible.height, visual_bible.fps
        seconds = max(1.0, shot.duration_sec)
        frame_count = max(1, int(math.ceil(seconds * fps)))
        root = output.parent
        with tempfile.TemporaryDirectory(prefix="apex_motion_frames_", dir=str(root)) as temp_dir:
            frame_dir = Path(temp_dir)
            title = str(shot.motion_data.get("title") or shot.act)
            subtitle = str(shot.motion_data.get("subtitle") or shot.narration_en)
            title_font = self._load_font(fonts_dir, max(44, width // 20), serif=True)
            body_font = self._load_font(fonts_dir, max(20, width // 75))
            for frame in range(frame_count):
                progress = frame / max(1, frame_count - 1)
                image = Image.new("RGB", (width, height), bg)
                draw = ImageDraw.Draw(image)
                for y in range(height):
                    shade = int(18 + 25 * (1 - y / height))
                    draw.line((0, y, width, y), fill=(11, 13, min(45, shade)))
                template = shot.motion_template
                draw.text((int(width * .09), int(height * .14)), "SWC  /  INVESTIGATION", font=body_font, fill=gold)
                if template == "evidence_highlight":
                    quote = str(shot.motion_data.get("quote") or shot.motion_data.get("text") or subtitle)[:220]
                    draw.rounded_rectangle((int(width * .10), int(height * .28), int(width * .88), int(height * .76)),
                        radius=18, fill="#E5DFD0", outline=gold, width=3)
                    draw.text((int(width * .14), int(height * .35)), "ARCHIVAL RECORD  /  VERIFIED EXTRACT",
                        font=body_font, fill="#504B43")
                    draw.multiline_text((int(width * .14), int(height * .46)), quote, font=title_font,
                        fill="#171B20", spacing=14, width=int(width * .66))
                    draw.rectangle((int(width * .14), int(height * .67),
                        int(width * (.14 + .66 * progress)), int(height * .70)), fill="#D4AF3788")
                    source = str(shot.motion_data.get("source_id", "SOURCE RECORD"))
                    draw.text((int(width * .70), int(height * .80)), source, font=body_font, fill=gold)
                elif template == "data_chart":
                    points = shot.motion_data.get("points", [])
                    values = [float(item.get("value", 0)) for item in points if isinstance(item, dict)]
                    maximum = max([abs(value) for value in values] + [1.0])
                    for index, item in enumerate(points[:7]):
                        if not isinstance(item, dict):
                            continue
                        y = int(height * (.31 + index * .075))
                        label = str(item.get("label", ""))[:32]
                        value = float(item.get("value", 0))
                        draw.text((int(width * .12), y), label, font=body_font, fill="#F3EEE3")
                        bar_x = int(width * .34)
                        bar_width = int(width * .45 * min(1.0, abs(value) / maximum) * progress)
                        draw.rectangle((bar_x, y, bar_x + bar_width, y + 24), fill=gold)
                        draw.text((int(width * .82), y), str(item.get("value")) + str(shot.motion_data.get("unit", "")),
                            font=body_font, fill="#F3EEE3")
                    draw.text((int(width * .72), int(height * .82)), str(shot.motion_data.get("source_id", "")),
                        font=body_font, fill=gold)
                elif template == "timeline_sequence":
                    events = shot.motion_data.get("events", [])
                    left, right = int(width * .12), int(width * .88)
                    y = int(height * .53)
                    draw.line((left, y, int(left + (right-left)*progress), y), fill=gold, width=5)
                    count = max(1, len(events))
                    for index, item in enumerate(events[:8]):
                        x = int(left + (right-left) * index / max(1, count-1))
                        draw.ellipse((x-12, y-12, x+12, y+12), fill=gold if progress >= index/max(1,count-1) else "#56616A")
                        draw.text((x-36, y+36), str(item.get("year", "")), font=body_font, fill=gold)
                        draw.multiline_text((x-48, y+76), str(item.get("label", ""))[:48], font=body_font, fill="#F3EEE3", spacing=4)
                elif template == "map_callout":
                    origin = shot.motion_data.get("origin", {})
                    destination = shot.motion_data.get("destination", {})
                    draw.rounded_rectangle((int(width*.12), int(height*.27), int(width*.88), int(height*.76)),
                        radius=36, fill="#18232C", outline="#3A4A5A", width=3)
                    start_x, start_y = int(width*.28), int(height*.56)
                    end_x, end_y = int(width*.72), int(height*.42)
                    draw.arc((start_x, start_y-160, end_x, end_y+110), 180, 360, fill=gold, width=5)
                    draw.ellipse((start_x-15,start_y-15,start_x+15,start_y+15),fill=gold)
                    draw.ellipse((end_x-15,end_y-15,end_x+15,end_y+15),fill=gold)
                    draw.text((start_x-70,start_y+34),str(origin.get("label","Origin")),font=body_font,fill="#F3EEE3")
                    draw.text((end_x-70,end_y+34),str(destination.get("label","Destination")),font=body_font,fill="#F3EEE3")
                elif template == "cta_hybrid_overlay":
                    draw.text((int(width*.38), int(height*.29)), "SWC", font=title_font, fill=gold)
                    draw.text((int(width*.24), int(height*.56)), title[:72], font=title_font, fill="#F3EEE3")
                    draw.rectangle((int(width*.24), int(height*.76), int(width*.76), int(height*.86)),
                        outline=gold, width=3)
                else:
                    draw.text((int(width * .09), int(height * .35)), title[:100], font=title_font, fill="#F3EEE3")
                    draw.rectangle((int(width * .09), int(height * .55),
                        int(width * (.09 + .58 * progress)), int(height * .55 + 5)), fill=gold)
                    draw.text((int(width * .09), int(height * .60)), subtitle[:180], font=body_font, fill="#C6C4BE")
                draw.text((int(width * .09), int(height * .93)), "SOVEREIGN WEALTH CORP  /  DOCUMENTARY GRAPHICS",
                          font=body_font, fill=gold)
                image.save(frame_dir / f"frame_{frame:06d}.png", format="PNG")
            completed = subprocess.run(
                [ffmpeg, "-nostdin", "-y", "-loglevel", "error", "-framerate", str(fps),
                 "-i", str(frame_dir / "frame_%06d.png"), "-frames:v", str(frame_count),
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(fps), "-movflags", "+faststart", str(output)],
                capture_output=True, text=True, check=False,
            )
            if completed.returncode != 0 or not output.is_file():
                raise RuntimeError(f"Pillow/FFmpeg motion fallback failed: {completed.stderr[-800:]}")
        return output

    def _playwright_render(self, shot: ShotSpec, html_path: Path, output: Path,
                           ffmpeg: str) -> Path:
        from playwright.sync_api import sync_playwright

        fps = shot.duration_sec
        frame_rate = 24
        frame_count = max(1, int(math.ceil(max(1.0, fps) * frame_rate)))
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
            page.set_content(html_path.read_text(encoding="utf-8"), wait_until="load")
            process = subprocess.Popen(
                [ffmpeg, "-nostdin", "-y", "-loglevel", "error", "-f", "image2pipe", "-vcodec", "png",
                 "-framerate", str(frame_rate), "-i", "-", "-frames:v", str(frame_count),
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(frame_rate), "-movflags", "+faststart", str(output)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            try:
                if process.stdin is None:
                    raise RuntimeError("FFmpeg frame input pipe could not be opened.")
                for frame in range(frame_count):
                    page.evaluate("t => window.__setTime(t)", frame / frame_rate)
                    process.stdin.write(page.screenshot(type="png"))
                process.stdin.close()
                stderr = process.stderr.read().decode("utf-8", "replace") if process.stderr else ""
                code = process.wait()
                if code != 0 or not output.is_file():
                    raise RuntimeError(f"Playwright/FFmpeg renderer failed: {stderr[-800:]}")
            except BaseException:
                process.kill()
                process.wait()
                raise
            finally:
                browser.close()
        return output

    def render_motion_shot(self, shot: ShotSpec, visual_bible: VisualBible, out_mp4: Path,
                           fonts_dir: Optional[Path] = None) -> Path:
        if shot.engine != EngineType.MOTION_3D:
            raise ValueError(f"Shot {shot.shot_id} is not an MOTION_3D shot.")
        output = Path(out_mp4)
        output.parent.mkdir(parents=True, exist_ok=True)
        html_path = output.with_suffix(".html")
        html_path.write_text(self.build_html(shot, visual_bible, fonts_dir=fonts_dir), encoding="utf-8")
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("ffmpeg is required to encode a motion graphics MP4; standalone HTML was saved.")
        if visual_bible.width != 1920 or visual_bible.height != 1080:
            raise ValueError("BroadcastMotionStudio requires 1920x1080 VisualBible dimensions.")
        try:
            return self._playwright_render(shot, html_path, output, ffmpeg)
        except (ImportError, OSError, RuntimeError, Exception):
            return self._fallback_frames(shot, visual_bible, output, fonts_dir, ffmpeg)
