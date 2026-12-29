from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import quote

import httpx

from apex.core.schema import (
    CameraMove, CinemaScenePrompt, DepthLayers, DirectorCheckResult,
    EngineType, MoodTag, ShotSpec, VisualBible,
)
from apex.core.vision_qa import VisionDirectorQA


_STOP_WORDS = {
    "the", "a", "an", "of", "in", "on", "for", "to", "and", "or", "with", "from",
    "by", "at", "as", "is", "are", "was", "were", "this", "that", "these", "those",
    "video", "footage", "shot", "scene", "show", "image", "cinematic",
}


class SmartStockEngine:
    """Project-deduplicated stock resolver with local vault first and protected Apify last."""

    MEDIA_EXTENSIONS = {".mp4", ".mov", ".webm", ".mkv", ".m4v", ".ogv", ".ogg"}

    def __init__(self, *, repo_root: Optional[Path] = None, http_client: Optional[httpx.Client] = None,
                 env: Optional[dict[str, str]] = None, cache_dir: Optional[Path] = None,
                 vision_qa: Optional[VisionDirectorQA] = None, router: Any = None) -> None:
        self.repo_root = Path(repo_root) if repo_root is not None else Path.cwd()
        self.http = http_client or httpx.Client(timeout=httpx.Timeout(35.0, connect=10.0), follow_redirects=True)
        self._owns_client = http_client is None
        self.env = dict(os.environ if env is None else env)
        self.cache_dir = Path(cache_dir) if cache_dir is not None else self.repo_root / ".apex_cache"
        self.vision_qa = vision_qa or VisionDirectorQA()
        self.router = router
        self.used_clip_hashes: set[str] = set()
        self.used_paths: set[str] = set()

    def close(self) -> None:
        if self._owns_client:
            self.http.close()

    @staticmethod
    def _tokens(text: str) -> set[str]:
        return {token.casefold() for token in re.findall(r"[a-z0-9]{3,}", text, flags=re.I)
                if token.casefold() not in _STOP_WORDS}

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _aspect_ok(width: int, height: int, visual_bible: VisualBible) -> bool:
        if width <= 0 or height <= 0:
            return False
        return width > height if visual_bible.aspect_ratio == "16:9" else height > width

    def _vault_candidates(self, shot: ShotSpec) -> list[dict[str, Any]]:
        wanted = self._tokens(" ".join(shot.search_queries) + " " + shot.narration_en)
        roots = [self.repo_root / "vault" / "pixabay", self.repo_root / "vault" / "pexels"]
        metadata: list[dict[str, Any]] = []
        index_root = self.repo_root / "vault_index"
        if index_root.exists():
            for index_file in index_root.rglob("*.json"):
                try:
                    payload = json.loads(index_file.read_text(encoding="utf-8"))
                    rows = payload if isinstance(payload, list) else payload.get("items", payload.get("assets", []))
                    if isinstance(rows, list):
                        metadata.extend(row for row in rows if isinstance(row, dict))
                except (OSError, ValueError, TypeError, AttributeError):
                    continue
        candidates: list[dict[str, Any]] = []
        for root in roots:
            if not root.exists():
                continue
            for path in root.rglob("*"):
                if not path.is_file() or path.suffix.lower() not in self.MEDIA_EXTENSIONS:
                    continue
                resolved = str(path.resolve())
                if resolved in self.used_paths:
                    continue
                info = next((row for row in metadata if str(row.get("path", row.get("local_path", ""))) in {str(path), resolved, path.name}), {})
                searchable = " ".join([path.name, str(info.get("title", "")), str(info.get("description", "")),
                    str(info.get("tags", "")), str(info.get("keywords", ""))])
                overlap = len(wanted & self._tokens(searchable))
                if wanted and overlap == 0:
                    continue
                try:
                    digest = self._sha256(path)
                except OSError:
                    continue
                if digest in self.used_clip_hashes:
                    continue
                candidates.append({"path": path, "source": "vault", "score": overlap, "hash": digest,
                    "description": searchable})
        candidates.sort(key=lambda item: (item["score"], item["path"].stat().st_size), reverse=True)
        return candidates

    def _get_json(self, url: str, *, headers: Optional[dict[str, str]] = None,
                  params: Optional[dict[str, Any]] = None) -> Any:
        response = self.http.get(url, headers=headers or {}, params=params)
        response.raise_for_status()
        return response.json()

    def _pixabay_candidates(self, query: str, visual_bible: VisualBible) -> list[dict[str, Any]]:
        key = self.env.get("PIXABAY_API_KEY", "").strip()
        if not key:
            return []
        data = self._get_json("https://pixabay.com/api/videos/",
            params={"key": key, "q": query, "per_page": 20, "safesearch": "true"})
        candidates: list[dict[str, Any]] = []
        for item in data.get("hits", []) if isinstance(data, dict) else []:
            videos = item.get("videos", {})
            selected = None
            for name in ("large", "medium", "small", "tiny"):
                variant = videos.get(name)
                if isinstance(variant, dict) and variant.get("url"):
                    width, height = int(variant.get("width", 0)), int(variant.get("height", 0))
                    if height >= 720 and self._aspect_ok(width, height, visual_bible):
                        selected = variant
                        break
            if selected:
                candidates.append({"url": selected["url"], "source": "pixabay",
                    "id": str(item.get("id", "")), "description": str(item.get("tags", query)),
                    "width": selected.get("width"), "height": selected.get("height")})
        return candidates

    def _coverr_candidates(self, query: str, visual_bible: VisualBible) -> list[dict[str, Any]]:
        key = self.env.get("COVERR_API_KEY", "").strip()
        if not key:
            return []
        data = self._get_json(self.env.get("COVERR_API_URL", "https://api.coverr.co/videos"),
            headers={"Authorization": f"Bearer {key}", "User-Agent": "APEX-Studio-Engine/2.0"},
            params={"query": query, "page": 1, "page_size": 20})
        rows = data.get("hits", data.get("videos", data.get("data", []))) if isinstance(data, dict) else []
        result: list[dict[str, Any]] = []
        for item in rows if isinstance(rows, list) else []:
            url = item.get("download_url") or item.get("url") or item.get("video_url")
            width, height = int(item.get("width", 0) or 0), int(item.get("height", 0) or 0)
            if url and (not width or not height or self._aspect_ok(width, height, visual_bible)):
                result.append({"url": url, "source": "coverr", "id": str(item.get("id", "")),
                    "description": str(item.get("title", item.get("description", query))),
                    "width": width, "height": height})
        return result

    def _wikimedia_candidates(self, query: str, visual_bible: VisualBible) -> list[dict[str, Any]]:
        data = self._get_json("https://commons.wikimedia.org/w/api.php",
            headers={"User-Agent": "APEX-Studio-Engine/2.0 (documentary media search)"},
            params={"action": "query", "generator": "search", "gsrsearch": f"{query} filetype:video",
                "gsrnamespace": 6, "gsrlimit": 20, "prop": "imageinfo", "iiprop": "url|size|extmetadata",
                "iiurlwidth": 1280, "format": "json"})
        pages = data.get("query", {}).get("pages", {}) if isinstance(data, dict) else {}
        result: list[dict[str, Any]] = []
        for item in pages.values() if isinstance(pages, dict) else []:
            info = (item.get("imageinfo") or [{}])[0]
            url = info.get("url") or info.get("thumburl")
            width, height = int(info.get("width", 0) or 0), int(info.get("height", 0) or 0)
            if url and Path(str(url).split("?", 1)[0]).suffix.lower() in self.MEDIA_EXTENSIONS and (
                not width or not height or self._aspect_ok(width, height, visual_bible)
            ):
                result.append({"url": url, "source": "wikimedia", "id": str(item.get("pageid", "")),
                    "description": str(item.get("title", query)), "width": width, "height": height,
                    "license": str(info.get("extmetadata", {}).get("LicenseShortName", {}).get("value", ""))})
        return result

    def _pexels_candidates(self, query: str, visual_bible: VisualBible) -> list[dict[str, Any]]:
        key = self.env.get("PEXELS_API_KEY", "").strip()
        if not key:
            return []
        data = self._get_json("https://api.pexels.com/videos/search",
            headers={"Authorization": key, "User-Agent": "APEX-Studio-Engine/2.0"},
            params={"query": query, "per_page": 20, "orientation": "landscape" if visual_bible.aspect_ratio == "16:9" else "portrait"})
        result: list[dict[str, Any]] = []
        for item in data.get("videos", []) if isinstance(data, dict) else []:
            files = item.get("video_files", [])
            files.sort(key=lambda x: int(x.get("height", 0) or 0), reverse=True)
            chosen = next((file for file in files if file.get("link") and int(file.get("height", 0) or 0) >= 720
                and self._aspect_ok(int(file.get("width", 0) or 0), int(file.get("height", 0) or 0), visual_bible)), None)
            if chosen:
                result.append({"url": chosen["link"], "source": "pexels_direct", "id": str(item.get("id", "")),
                    "description": str(item.get("url", query)), "width": chosen.get("width"), "height": chosen.get("height")})
        return result

    def _apify_candidates(self, query: str, visual_bible: VisualBible) -> list[dict[str, Any]]:
        token = self.env.get("APIFY_TOKEN", "").strip()
        if not token:
            return []
        cache_root = self.cache_dir / "stock_queries"
        cache_root.mkdir(parents=True, exist_ok=True)
        query_hash = hashlib.sha256(query.casefold().strip().encode("utf-8")).hexdigest()
        cache_file = cache_root / f"{query_hash}.json"
        if cache_file.exists():
            try:
                rows = json.loads(cache_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                rows = None
        else:
            rows = None
        if rows is None:
            endpoint = "https://api.apify.com/v2/acts/memo23~pexels-scraper/run-sync-get-dataset-items"
            response = self.http.post(endpoint, params={"token": token, "format": "json"},
                json={"searchQuery": query, "maxItems": 15, "orientation": "landscape" if visual_bible.aspect_ratio == "16:9" else "portrait"})
            response.raise_for_status()
            rows = response.json()
            temporary = cache_file.with_suffix(".tmp")
            temporary.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            temporary.replace(cache_file)
        result: list[dict[str, Any]] = []
        for item in rows if isinstance(rows, list) else []:
            url = item.get("videoUrl") or item.get("url") or item.get("downloadUrl")
            width, height = int(item.get("width", 0) or 0), int(item.get("height", 0) or 0)
            if url and (not width or not height or (height >= 720 and self._aspect_ok(width, height, visual_bible))):
                result.append({"url": url, "source": "apify_cached", "id": str(item.get("id", "")),
                    "description": str(item.get("description", query)), "width": width, "height": height})
        return result

    def _remote_candidates(self, shot: ShotSpec, visual_bible: VisualBible, *, allow_apify: bool = True) -> list[dict[str, Any]]:
        queries = shot.search_queries[:3] or [shot.narration_en]
        for query in queries:
            methods = [self._pixabay_candidates, self._coverr_candidates,
                self._wikimedia_candidates, self._pexels_candidates]
            if allow_apify:
                methods.append(self._apify_candidates)
            for method in methods:
                try:
                    candidates = method(query, visual_bible)
                except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError):
                    candidates = []
                if candidates:
                    return candidates
        return []

    def _download_candidate(self, candidate: dict[str, Any], out_dir: Path) -> Optional[Path]:
        if candidate.get("path"):
            path = Path(candidate["path"])
            return path if path.is_file() else None
        url = str(candidate.get("url", ""))
        if not url.startswith(("https://", "http://")):
            return None
        try:
            response = self.http.get(url, headers={"User-Agent": "APEX-Studio-Engine/2.0"})
            response.raise_for_status()
            data = response.content
        except httpx.HTTPError:
            return None
        if len(data) < 1024:
            return None
        suffix = Path(url.split("?", 1)[0]).suffix.lower()
        if suffix not in self.MEDIA_EXTENSIONS:
            suffix = ".mp4"
        digest = hashlib.sha256(data).hexdigest()
        if digest in self.used_clip_hashes:
            return None
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{candidate.get('source', 'stock')}_{digest[:16]}{suffix}"
        if not path.exists():
            temporary = path.with_suffix(path.suffix + ".tmp")
            temporary.write_bytes(data)
            temporary.replace(path)
        candidate["hash"] = digest
        return path

    @staticmethod
    def _fallback_scene(shot: ShotSpec, visual_bible: VisualBible) -> CinemaScenePrompt:
        description = (shot.narration_en + " " + " ".join(shot.search_queries)).strip()
        return CinemaScenePrompt(
            subject_and_action=("Cinematic documentary reconstruction of " + description)[:600],
            environment_and_props="A historically plausible, restrained financial documentary environment with physical archival props.",
            camera_lens_and_angle="35mm anamorphic lens, deliberate documentary framing, eye-level or low-angle composition.",
            lighting_and_atmosphere="Chiaroscuro low-key lighting with architectural shadows and restrained volumetric atmosphere.",
            depth_layers=DepthLayers(
                foreground="Softly defocused archival paper, glass edge, or architectural frame close to the lens.",
                midground="Primary documentary subject represented with realistic proportions and tactile material detail.",
                background="Deep layered architecture or distant financial district in controlled atmospheric perspective.",
            ),
            color_grade_notes="Follow the channel visual bible palette: " + ", ".join(visual_bible.color_palette),
            camera_move=CameraMove.SLOW_DOLLY_IN,
        )

    def _upgrade_to_parallax(self, shot: ShotSpec, visual_bible: VisualBible, reason: str) -> ShotSpec:
        payload = shot.model_dump()
        payload.update({"engine": EngineType.PARALLAX_25D, "scene_prompt": shot.scene_prompt or self._fallback_scene(shot, visual_bible),
            "asset_path": None, "motion_data": {**shot.motion_data, "stock_fallback_reason": reason}})
        return ShotSpec.model_validate(payload)

    def resolve_stock_shots(self, shots: list[ShotSpec], visual_bible: VisualBible, work_dir: Path) -> list[ShotSpec]:
        root = Path(work_dir)
        candidate_dir = root / "stock_candidates"
        stock_dir = root / "stock"
        resolved: dict[str, list[tuple[dict[str, Any], Path]]] = {}
        stock_shots = [shot for shot in shots if shot.engine == EngineType.STOCK_SEMANTIC]
        for shot in stock_shots:
            local = self._vault_candidates(shot)
            remote: list[dict[str, Any]] = []
            if len(local) < 3:
                remote = self._remote_candidates(shot, visual_bible, allow_apify=not bool(local))
            unique: list[dict[str, Any]] = []
            seen = {str(item.get("hash", "")) for item in local}
            for candidate in local + remote:
                marker = str(candidate.get("hash") or candidate.get("url") or candidate.get("id"))
                if marker and marker not in seen:
                    seen.add(marker)
                    unique.append(candidate)
                if len(unique) >= 3:
                    break
            downloaded: list[tuple[dict[str, Any], Path]] = []
            for candidate in unique:
                path = self._download_candidate(candidate, candidate_dir)
                if path is None:
                    continue
                digest = str(candidate.get("hash") or self._sha256(path))
                if digest in self.used_clip_hashes or str(path.resolve()) in self.used_paths:
                    continue
                candidate["hash"] = digest
                downloaded.append((candidate, path))
            resolved[shot.shot_id] = downloaded

        chosen: dict[str, tuple[dict[str, Any], Path]] = {}
        failures: dict[str, str] = {}
        maximum = max((len(items) for items in resolved.values()), default=0)
        for candidate_rank in range(maximum):
            pending = [shot for shot in stock_shots if shot.shot_id not in chosen and candidate_rank < len(resolved[shot.shot_id])]
            clones: list[ShotSpec] = []
            paths: dict[str, Path] = {}
            reverse: dict[str, str] = {}
            for index, shot in enumerate(pending, start=1):
                synthetic_id = f"S{(candidate_rank * 100 + index):03d}"
                clone_payload = shot.model_dump()
                clone_payload["shot_id"] = synthetic_id
                clones.append(ShotSpec.model_validate(clone_payload))
                paths[synthetic_id] = resolved[shot.shot_id][candidate_rank][1]
                reverse[synthetic_id] = shot.shot_id
            if not clones:
                continue
            if self.router is None:
                checks = {clone.shot_id: VisionDirectorQA._advisory_failure("no Vision router configured") for clone in clones}
            else:
                checks = self.vision_qa.audit_shots_in_batches(clones, paths, visual_bible, self.router, root / "stock_vision")
            for clone in clones:
                shot_id = reverse[clone.shot_id]
                check = checks.get(clone.shot_id)
                if check is not None and check.passed:
                    candidate, path = resolved[shot_id][candidate_rank]
                    digest = str(candidate["hash"])
                    resolved_path = str(path.resolve())
                    if digest in self.used_clip_hashes or resolved_path in self.used_paths:
                        failures[shot_id] = "Candidate clip was already assigned to another shot in this project."
                        continue
                    chosen[shot_id] = (candidate, path)
                    self.used_clip_hashes.add(digest)
                    self.used_paths.add(resolved_path)
                else:
                    failures[shot_id] = check.fix_instruction if check else "Vision QA returned no result."

        output: list[ShotSpec] = []
        for shot in shots:
            if shot.engine != EngineType.STOCK_SEMANTIC:
                output.append(shot)
                continue
            selected = chosen.get(shot.shot_id)
            if selected is None:
                reason = failures.get(shot.shot_id, "No relevant, unique stock candidate was found.")
                output.append(self._upgrade_to_parallax(shot, visual_bible, reason))
            else:
                candidate, path = selected
                payload = shot.model_dump()
                payload.update({"asset_path": str(path), "motion_data": {**shot.motion_data,
                    "stock_source": candidate.get("source"), "stock_asset_hash": candidate.get("hash"),
                    "stock_description": candidate.get("description", "")}})
                output.append(ShotSpec.model_validate(payload))
        return output
