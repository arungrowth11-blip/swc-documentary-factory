from __future__ import annotations

import json
import math
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx
from pydantic import BaseModel, Field, ValidationError, field_validator

from apex.core.editorial_linter import lint_script
from apex.core.schema import (
    CameraMove, CinemaScenePrompt, CtaMode, DepthLayers, EngineType, MoodTag, ShotSpec, ChannelConfig,
)


def _extract_shot_list(parsed: Any) -> list[dict]:
    """Unwrap director wrappers and return concrete shot objects."""
    if isinstance(parsed, list):
        return [item for item in parsed if isinstance(item, dict)]
    if not isinstance(parsed, dict):
        return []

    wrapper_keys = (
        "shots", "shotlist", "shot_list", "scenes", "storyboard",
        "timeline", "items", "data",
    )
    for key in wrapper_keys:
        if key in parsed:
            found = _extract_shot_list(parsed[key])
            if found:
                return found
    if any(key in parsed for key in ("shot_id", "narration", "narration_en")):
        return [parsed]
    for value in parsed.values():
        if isinstance(value, (dict, list)):
            found = _extract_shot_list(value)
            if found:
                return found
    return []

def _ensure_climax_shot(shots: list[ShotSpec]) -> list[ShotSpec]:
    """Promote a deterministic non-CTA peak shot when the director omits Climax."""
    if not shots or any(
        shot.mood == MoodTag.CLIMAX or "climax" in shot.act.lower()
        for shot in shots
    ):
        return shots

    eligible = [
        index for index, shot in enumerate(shots)
        if shot.engine != EngineType.REUSABLE_ASSET and shot.mood != MoodTag.CTA
    ]
    if not eligible:
        return shots

    second_half_start = len(shots) // 2
    hero_candidates = [
        index for index in eligible
        if index > 0
        and index >= second_half_start
        and shots[index].engine == EngineType.HERO_I2V
    ]
    if hero_candidates:
        selected_index = hero_candidates[-1]
    else:
        peak_candidates = [
            index for index in eligible
            if shots[index].mood in {MoodTag.REVEAL, MoodTag.TENSION}
        ]
        later_peak_candidates = [index for index in peak_candidates if index > 0]
        if later_peak_candidates:
            selected_index = later_peak_candidates[-1]
        elif peak_candidates:
            selected_index = peak_candidates[-1]
        else:
            later_candidates = [index for index in eligible if index > 0]
            selected_index = later_candidates[-1] if later_candidates else eligible[-1]

    promoted = shots[selected_index].model_copy(update={"mood": MoodTag.CLIMAX})
    result = list(shots)
    result[selected_index] = promoted
    print(
        f"[APEX Director] Auto-promoted shot {promoted.shot_id} "
        "to MoodTag.CLIMAX for 2.0s silence window"
    )
    return result


def _sanitize_director_preview(raw: Any) -> str:
    """Return a short parse diagnostic with likely credentials redacted."""
    preview = re.sub(r"[\x00-\x1f\x7f]+", " ", str(raw or ""))
    preview = re.sub(r"(?i)\bBearer\s+[^\s,;]+", "Bearer [REDACTED]", preview)
    preview = re.sub(
        r"(?i)\b(?:gh[pousr]_|github_pat_|hf_|sk-|xox[baprs]-)[A-Za-z0-9._-]{12,}\b",
        "[REDACTED]",
        preview,
    )
    preview = re.sub(
        r"(?i)\b(api[_-]?key|access[_-]?token|refresh[_-]?token|token|secret|password)\s*[:=]\s*[\"']?[^,\s\"'}]+",
        r"\1=[REDACTED]",
        preview,
    )
    return re.sub(r"\s+", " ", preview).strip()[:300]


class ResearchDossier(BaseModel):
    topic: str = Field(..., min_length=2)
    verified_facts: List[Dict[str, str]] = Field(default_factory=list)
    entities: List[str] = Field(default_factory=list)
    years: List[str] = Field(default_factory=list)

    @field_validator("verified_facts")
    @classmethod
    def validate_fact_shape(cls, facts: List[Dict[str, str]]) -> List[Dict[str, str]]:
        required = ("source_id", "claim", "source_name", "url")
        for fact in facts:
            if any(not str(fact.get(key, "")).strip() for key in required):
                raise ValueError("Each verified fact must include source_id, claim, source_name, and url.")
        return facts


def fetch_live_research(topic: str, http_client: Optional[httpx.Client] = None) -> ResearchDossier:
    """Retrieve public Wikipedia summaries as cited research leads; never fail hard on network loss."""
    topic = str(topic).strip()
    if not topic:
        raise ValueError("topic must not be empty")
    client = http_client or httpx.Client(timeout=httpx.Timeout(12.0, connect=5.0), follow_redirects=True)
    owns_client = http_client is None
    headers = {"User-Agent": "APEX-Studio-Engine/2.0 (https://github.com/arungrowth11-blip/swc-documentary-factory)"}
    facts: list[dict[str, str]] = []
    entities: list[str] = []
    years: set[str] = set()
    try:
        try:
            response = client.get("https://en.wikipedia.org/w/api.php",
                params={"action": "opensearch", "search": topic, "limit": 5, "namespace": 0, "format": "json"},
                headers=headers)
            response.raise_for_status()
            data = response.json()
            titles = data[1] if isinstance(data, list) and len(data) > 1 else []
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            titles = []
        for title in titles[:5]:
            try:
                summary = client.get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(str(title), safe='')}",
                    headers=headers)
                summary.raise_for_status()
                payload = summary.json()
                extract = re.sub(r"\s+", " ", str(payload.get("extract", ""))).strip()
                page_url = str(payload.get("content_urls", {}).get("desktop", {}).get("page", ""))
                source_name = str(payload.get("title") or title)
                if not extract or not page_url:
                    continue
                source_id = f"SRC_{len(facts) + 1:02d}"
                facts.append({"source_id": source_id, "claim": extract, "source_name": source_name, "url": page_url})
                entities.append(source_name)
                years.update(re.findall(r"\b(?:18|19|20)\d{2}\b", extract))
                for entity in re.findall(r"\b(?:[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,3})\b", extract):
                    if entity not in {"The", "This", "That", "However", "According", "From", "In", "It", "A", "An"} and entity not in entities:
                        entities.append(entity)
            except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
                continue
    finally:
        if owns_client:
            client.close()
    return ResearchDossier(topic=topic, verified_facts=facts, entities=list(dict.fromkeys(entities)), years=sorted(years))


class ScriptTournamentEngine:
    """Research-led multi-model script tournament and structured cinema direction."""
    MOTION_TEMPLATES = {"title_card", "evidence_highlight", "data_chart", "timeline_sequence", "map_callout"}

    def __init__(self, router: Any) -> None:
        self.router = router

    @staticmethod
    def _research_context(dossier: ResearchDossier) -> str:
        return json.dumps({"topic": dossier.topic, "verified_facts": dossier.verified_facts,
            "entities": dossier.entities, "years": dossier.years,
            "truth_ledger_rule": "Only state facts supported by these source records; clearly qualify unsupported claims."},
            ensure_ascii=False)


    @staticmethod
    def _extract_draft_text(raw: Any, router: Any) -> str:
        """Accept plain narration or JSON-wrapped drafts without treating JSON as narration."""
        if raw is None:
            return ""
        cleaned = str(raw).strip().lstrip("\ufeff")
        cleaned = re.sub(r"^\x60{3}(?:json|text)?\s*", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\s*\x60{3}$", "", cleaned).strip()
        if not cleaned:
            return ""

        payload: Any = None
        extractor = getattr(router, "extract_json_payload", None)
        if callable(extractor):
            try:
                payload = extractor(cleaned)
            except (ValueError, TypeError, json.JSONDecodeError):
                payload = None
        if payload is None:
            try:
                payload = json.loads(cleaned)
            except (ValueError, TypeError):
                payload = None

        def narration_value(value: Any) -> str:
            if isinstance(value, str):
                return value.strip()
            if isinstance(value, list):
                parts = [narration_value(item) for item in value]
                return "\n\n".join(part for part in parts if part)
            if isinstance(value, dict):
                for key in ("script_en", "narration", "draft", "script", "text", "content", "body"):
                    candidate = value.get(key)
                    if isinstance(candidate, (str, list, dict)):
                        extracted = narration_value(candidate)
                        if extracted:
                            return extracted
                for key in ("acts", "sections", "blocks", "paragraphs"):
                    candidate = value.get(key)
                    if isinstance(candidate, list):
                        extracted = narration_value(candidate)
                        if extracted:
                            return extracted
                return ""
            return ""

        extracted = narration_value(payload)
        if extracted:
            return extracted
        # Some providers prepend a short explanation before the narration. Remove only
        # a leading "Narration:" / "Script:" label; preserve ordinary prose verbatim.
        cleaned = re.sub(r"(?i)^\s*(?:complete\s+)?(?:english\s+)?(?:narration|script|draft)\s*:\s*", "", cleaned)
        return cleaned.strip()

    def run_script_tournament(self, topic: str, config: ChannelConfig, dossier: ResearchDossier, *,
                              skip_length_check: bool = False) -> dict[str, Any]:
        system_prompt = (
            "You are the APEX documentary writing room: investigative researcher, retention editor, and spoken-word writer. "
            "Write factual, source-attributed narration. Obey every channel scene_director_rule and banned_cliche. "
            "The first 65 words must contain a specific year, a concrete figure, and a contradiction/mechanism. "
            "Include at least three well-spaced curiosity questions. Do not invent interviews, credentials, or facts."
        )
        user_prompt = (
            f"Topic: {topic}\nChannel: {config.display_name}\nNiche: {config.niche}\n"
            f"Target duration: {config.target_duration_minutes} minutes.\n"
            f"Editorial rules: {json.dumps(config.scene_director_rules, ensure_ascii=False)}\n"
            f"Banned clichés: {json.dumps(config.banned_cliches, ensure_ascii=False)}\n"
            f"Verified truth ledger: {self._research_context(dossier)}\n"
            "Produce a complete English documentary narration draft with act headings and source attributions."
        )
        drafts = self.router.generate_tournament_drafts(system_prompt, user_prompt, max_competitors=3)
        evaluated: list[dict[str, Any]] = []
        for draft in drafts:
            text = self._extract_draft_text(draft.get("text", ""), self.router)
            if text:
                evaluated.append({"provider": str(draft.get("provider", "unknown")), "text": text,
                    "errors": lint_script(text, config, skip_length_check=skip_length_check)})
        if not evaluated:
            raise RuntimeError("The script tournament returned no non-empty candidate drafts.")
        evaluated.sort(key=lambda item: (len(item["errors"]), -len(item["text"].split())))
        winner = evaluated[0]
        judge_prompt = (
            "Act as Head Director Judge. Compare the candidates for opening retention hook, curiosity-loop spacing, "
            "factual density against the supplied truth ledger, and natural spoken rhythm. Return JSON only: "
            "{\"winner_provider\": string, \"script_en\": string, \"acts\": [string]} . "
            "You may merge strong passages, but do not add facts absent from the ledger. "
            f"Truth ledger: {self._research_context(dossier)}\nCandidates: "
            + json.dumps([{"provider": item["provider"], "text": item["text"]} for item in evaluated], ensure_ascii=False)
        )
        try:
            judged, judge_provider = self.router.generate_text(
                "You are a strict documentary head director. Output valid JSON only.",
                judge_prompt, preferred_providers=[item["provider"] for item in evaluated],
                expect_json=False, temperature=0.15, max_tokens=8000)
            judge_data = self.router.extract_json_payload(judged)
            if isinstance(judge_data, dict) and str(judge_data.get("script_en", "")).strip():
                winner = {"provider": str(judge_data.get("winner_provider") or judge_provider),
                    "text": str(judge_data["script_en"]).strip(),
                    "errors": lint_script(str(judge_data["script_en"]), config, skip_length_check=skip_length_check)}
                acts = judge_data.get("acts") if isinstance(judge_data.get("acts"), list) else []
            else:
                acts = []
        except (RuntimeError, ValueError, TypeError, KeyError):
            acts = []

        for _ in range(2):
            if not winner["errors"]:
                break
            rewrite_prompt = (
                "Rewrite the complete script, correcting every listed editorial failure and preserving supported facts. "
                "Return narration text only. Do not add unsupported claims.\n"
                f"Exact linter failures: {json.dumps(winner['errors'], ensure_ascii=False)}\n"
                f"Truth ledger: {self._research_context(dossier)}\nCurrent script follows\n{winner['text']}"
            )
            try:
                rewritten, used = self.router.generate_text(system_prompt, rewrite_prompt,
                    preferred_providers=[winner["provider"]], expect_json=False, temperature=0.35, max_tokens=8000)
            except RuntimeError:
                break
            if not rewritten.strip():
                break
            winner = {"provider": used, "text": rewritten.strip(),
                "errors": lint_script(rewritten, config, skip_length_check=skip_length_check)}

        if not acts:
            acts = [part.strip() for part in re.split(r"(?im)^\s*(?:act\s+[ivx0-9]+\s*[:—-]?|\#{1,3}\s+act\s+[^\n]+)\s*$", winner["text"]) if part.strip()]
            if not acts:
                acts = [winner["text"]]
        return {"script_en": winner["text"], "winner_provider": winner["provider"],
                "linter_warnings": list(winner["errors"]), "acts": acts}

    def translate_to_natural_hindi(self, narration_blocks: list[str], config: ChannelConfig) -> list[str]:
        if not narration_blocks:
            return []
        translated: list[str] = []
        system = (
            "Translate English documentary narration into natural, conversational Hindi. "
            "Keep proper nouns, company names, institution names, and tickers in English. "
            "Spell numbers naturally in Hindi words. Use a calm, authoritative documentary narrator voice. "
            "Preserve meaning and source qualifications; do not add facts. Return a JSON array with exactly one Hindi string per input block."
        )
        for offset in range(0, len(narration_blocks), 5):
            batch = narration_blocks[offset:offset + 5]
            prompt = "Translate these narration blocks one-to-one. Do not merge, split, omit, or reorder them.\n" + json.dumps(batch, ensure_ascii=False)
            raw, _provider = self.router.generate_text(system, prompt, expect_json=False, temperature=0.2, max_tokens=2500)
            data = self.router.extract_json_payload(raw)
            if not isinstance(data, list) or len(data) != len(batch) or any(not isinstance(item, str) or not item.strip() for item in data):
                raise ValueError(f"Hindi translation batch at index {offset} did not preserve the exact one-to-one block count.")
            translated.extend(item.strip() for item in data)
        if len(translated) != len(narration_blocks):
            raise RuntimeError("Hindi translation invariant failed: output block count differs from input.")
        return translated

    HIGH_OUTPUT_PROVIDER_ORDER = (
        "gemini", "groq", "openrouter", "deepseek", "cloudflare_llm",
        "mistral", "hf_router", "nvidia_nim", "sambanova", "krutrim",
    )

    @staticmethod
    def _coerce_raw_shot(raw: dict, idx: int, cursor_sec: float, config: ChannelConfig) -> dict:
        """Normalize common director aliases into a complete candidate while retaining strict ShotSpec validation."""
        if not isinstance(raw, dict):
            raise ValueError(f"Shot {idx} must be a JSON object.")
        item = dict(raw)

        def first_value(*keys: str) -> Any:
            for key in keys:
                value = item.get(key)
                if value is not None and str(value).strip():
                    return value
            return None

        def text_value(value: Any) -> str:
            if isinstance(value, str):
                return re.sub(r"\s+", " ", value).strip()
            if value is None:
                return ""
            return re.sub(r"\s+", " ", str(value)).strip()

        def finite_number(value: Any) -> Optional[float]:
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                return None
            if number != number or number in (float("inf"), float("-inf")):
                return None
            return number

        act = text_value(first_value("act", "beat", "section", "chapter")) or "Act 1"
        if len(act) < 3:
            act = "Act 1"

        mood_aliases = {
            "hook": "hook_intrigue", "intro": "hook_intrigue", "opening": "hook_intrigue",
            "suspense": "tension", "dramatic": "tension", "conflict": "tension",
            "analysis": "investigation", "evidence": "investigation", "explain": "investigation",
            "twist": "reveal", "shock": "reveal", "discovery": "reveal",
            "peak": "climax", "finale": "climax",
            "outro": "reflection", "conclusion": "reflection", "reframe": "reflection",
            "subscribe": "cta", "end": "cta",
        }
        mood_value = text_value(first_value("mood")).casefold().replace("-", "_").replace(" ", "_")
        valid_moods = {value.value for value in MoodTag}
        if mood_value not in valid_moods:
            mood_value = mood_aliases.get(mood_value, "")
        if not mood_value:
            act_token = act.casefold()
            if re.search(r"\bhook\b|\bintro\b|\bopening\b", act_token):
                mood_value = MoodTag.HOOK_INTRIGUE.value
            elif "tension" in act_token or "conflict" in act_token or "suspense" in act_token:
                mood_value = MoodTag.TENSION.value
            elif "reveal" in act_token or "twist" in act_token or "discover" in act_token:
                mood_value = MoodTag.REVEAL.value
            elif "climax" in act_token or "finale" in act_token:
                mood_value = MoodTag.CLIMAX.value
            elif "cta" in act_token or "subscribe" in act_token or "outro" in act_token:
                mood_value = MoodTag.CTA.value
            elif "reflect" in act_token or "conclusion" in act_token:
                mood_value = MoodTag.REFLECTION.value
            else:
                mood_value = MoodTag.INVESTIGATION.value

        engine_aliases = {
            "stock": EngineType.STOCK_SEMANTIC.value,
            "broll": EngineType.STOCK_SEMANTIC.value,
            "footage": EngineType.STOCK_SEMANTIC.value,
            "parallax": EngineType.PARALLAX_25D.value,
            "2.5d": EngineType.PARALLAX_25D.value,
            "still": EngineType.PARALLAX_25D.value,
            "flux": EngineType.PARALLAX_25D.value,
            "ai_image": EngineType.PARALLAX_25D.value,
            "motion": EngineType.MOTION_3D.value,
            "graphic": EngineType.MOTION_3D.value,
            "3d": EngineType.MOTION_3D.value,
            "chart": EngineType.MOTION_3D.value,
            "map": EngineType.MOTION_3D.value,
            "hero": EngineType.HERO_I2V.value,
            "i2v": EngineType.HERO_I2V.value,
            "ai_video": EngineType.HERO_I2V.value,
            "wan": EngineType.HERO_I2V.value,
            "cta": EngineType.REUSABLE_ASSET.value,
            "reusable": EngineType.REUSABLE_ASSET.value,
            "outro_asset": EngineType.REUSABLE_ASSET.value,
        }

        def normalize_engine(value: Any, default: str = EngineType.PARALLAX_25D.value) -> str:
            token = text_value(value).casefold().replace("-", "_").replace(" ", "_")
            valid = {entry.value for entry in EngineType}
            if token in valid:
                return token
            if token in engine_aliases:
                return engine_aliases[token]
            return default

        engine = normalize_engine(first_value("engine", "visual_engine"))
        fallback_engine = normalize_engine(
            first_value("fallback_engine"), EngineType.PARALLAX_25D.value
        )

        duration_value = finite_number(first_value("duration", "duration_sec"))
        duration = max(1.5, duration_value if duration_value is not None else 5.0)
        cursor = max(0.0, finite_number(cursor_sec) or 0.0)
        supplied_start = finite_number(first_value("start_sec", "start"))
        start_sec = max(cursor, supplied_start) if supplied_start is not None and supplied_start >= 0 else cursor
        supplied_end = finite_number(first_value("end_sec", "end"))
        end_sec = supplied_end if supplied_end is not None and supplied_end > start_sec else start_sec + duration
        if end_sec <= start_sec:
            end_sec = start_sec + max(1.5, duration)

        narration_en = text_value(first_value(
            "narration_en", "narration", "voiceover", "spoken_text", "text", "line"
        ))
        if len(narration_en) < 5:
            narration_en = "The documentary examines the evidence in this scene."
        narration_hi = text_value(first_value("narration_hi", "voiceover_hi", "hindi", "hindi_text")) or None

        scene_raw = item.get("scene_prompt")
        if hasattr(scene_raw, "model_dump"):
            scene_raw = scene_raw.model_dump()
        scene_data: dict[str, Any] = {}
        scene_source_text = ""
        if isinstance(scene_raw, dict):
            scene_data = dict(scene_raw)
        elif isinstance(scene_raw, str):
            scene_source_text = scene_raw.strip()

        labelled: dict[str, str] = {}
        if scene_source_text:
            label_pattern = re.compile(
                r"(?i)(Subject(?:/Action)?|Environment(?:/Props)?|Camera(?:/Lens)?|"
                r"Lighting(?:/Atmosphere)?|Foreground|Midground|Background|Color(?:/Grade)?)\s*:"
            )
            matches = list(label_pattern.finditer(scene_source_text))
            label_map = {
                "subject": "subject_and_action", "subject/action": "subject_and_action",
                "environment": "environment_and_props", "environment/props": "environment_and_props",
                "camera": "camera_lens_and_angle", "camera/lens": "camera_lens_and_angle",
                "lighting": "lighting_and_atmosphere", "lighting/atmosphere": "lighting_and_atmosphere",
                "foreground": "foreground", "midground": "midground", "background": "background",
                "color": "color_grade_notes", "color/grade": "color_grade_notes",
            }
            for position, match in enumerate(matches):
                start = match.end()
                end = matches[position + 1].start() if position + 1 < len(matches) else len(scene_source_text)
                label = label_map.get(match.group(1).casefold(), "")
                value = scene_source_text[start:end].strip(" \t\r\n;,.")
                if label and value:
                    labelled[label] = value

        bible = config.visual_bible
        subject_seed = text_value(
            scene_data.get("subject_and_action") or scene_data.get("subject") or
            labelled.get("subject_and_action") or scene_source_text or narration_en
        )
        if len(subject_seed) < 15:
            subject_seed = f"{subject_seed} shown as a coherent cinematic documentary subject in action."
        subject = subject_seed

        def enrich(value: Any, fallback: str, minimum: int) -> str:
            current = text_value(value)
            if len(current) < minimum:
                current = (current.rstrip(". ") + ". " if current else "") + fallback
            while len(current) < minimum:
                current += " documentary detail"
            return current

        environment = enrich(
            scene_data.get("environment_and_props") or scene_data.get("environment") or labelled.get("environment_and_props"),
            f"Documentary setting with archival props, coherent architecture, and {bible.era_and_texture}.",
            15,
        )
        camera = enrich(
            scene_data.get("camera_lens_and_angle") or scene_data.get("camera") or labelled.get("camera_lens_and_angle"),
            f"{bible.lens_signature}; deliberate documentary framing with clear subject scale.",
            12,
        )
        lighting = enrich(
            scene_data.get("lighting_and_atmosphere") or scene_data.get("lighting") or labelled.get("lighting_and_atmosphere"),
            f"{bible.lighting_signature}; motivated practical light, controlled shadow and atmospheric separation.",
            15,
        )
        nested_depth = scene_data.get("depth_layers")
        nested_depth = nested_depth if isinstance(nested_depth, dict) else {}
        foreground = enrich(
            nested_depth.get("foreground") or scene_data.get("foreground") or labelled.get("foreground"),
            "Softly blurred archival paper edges and a desk detail frame the near foreground.",
            8,
        )
        midground = enrich(
            nested_depth.get("midground") or scene_data.get("midground") or labelled.get("midground"),
            subject,
            8,
        )
        background = enrich(
            nested_depth.get("background") or scene_data.get("background") or labelled.get("background"),
            f"Distant architecture and atmospheric depth shaped by {bible.era_and_texture}.",
            8,
        )
        color_grade = enrich(
            scene_data.get("color_grade_notes") or scene_data.get("color_grade") or labelled.get("color_grade_notes"),
            f"Restrained {bible.style_name} grade with palette {', '.join(bible.color_palette)}.",
            10,
        )
        camera_value = text_value(scene_data.get("camera_move")).casefold().replace("-", "_").replace(" ", "_")
        try:
            camera_move = CameraMove(camera_value).value
        except ValueError:
            camera_move = CameraMove.SLOW_DOLLY_IN.value
        motion_description = enrich(
            scene_data.get("motion_description"),
            "Subtle cinematic movement with natural physical motion and a restrained camera drift.",
            10,
        )
        extra_negative = scene_data.get("extra_negative")
        if not isinstance(extra_negative, list):
            extra_negative = []
        scene_prompt = CinemaScenePrompt(
            subject_and_action=subject,
            environment_and_props=environment,
            camera_lens_and_angle=camera,
            lighting_and_atmosphere=lighting,
            depth_layers=DepthLayers(
                foreground=foreground, midground=midground, background=background
            ),
            color_grade_notes=color_grade,
            camera_move=camera_move,
            motion_description=motion_description,
            extra_negative=[text_value(value) for value in extra_negative if text_value(value)],
        ).model_dump()

        queries = item.get("search_queries")
        if not isinstance(queries, list):
            queries = []
        queries = [text_value(query) for query in queries if len(text_value(query).split()) >= 3]

        def phrase(value: str, suffix: str) -> str:
            words = re.findall(r"[\w'-]+", text_value(value), flags=re.UNICODE)
            phrase_text = " ".join(words[:12])
            if len(phrase_text.split()) < 3:
                phrase_text = f"{phrase_text} {suffix}".strip()
            if len(phrase_text.split()) < 3:
                phrase_text = f"documentary {suffix} archival scene"
            return phrase_text

        if engine == EngineType.STOCK_SEMANTIC.value:
            generated = [
                phrase(subject, "cinematic documentary footage"),
                phrase(environment, "cinematic environment establishing shot"),
                phrase(narration_en, "archival documentary evidence close-up"),
            ]
            for query in generated:
                if query not in queries:
                    queries.append(query)
            queries = queries[:3]

        motion_template = text_value(item.get("motion_template"))
        valid_templates = {
            "title_card", "evidence_highlight", "data_chart", "timeline_sequence", "map_callout"
        }
        if engine == EngineType.MOTION_3D.value and motion_template not in valid_templates:
            motion_template = "evidence_highlight"
        elif motion_template not in valid_templates:
            motion_template = None
        motion_data = item.get("motion_data")
        if not isinstance(motion_data, dict):
            motion_data = {}

        sfx_values = item.get("sfx_cues")
        if not isinstance(sfx_values, list):
            sfx_values = [sfx_values] if isinstance(sfx_values, str) else []
        j_cut = finite_number(item.get("j_cut_lead_sec"))
        if j_cut is None:
            j_cut = 0.0

        item.update({
            "shot_id": f"S{idx:03d}",
            "act": act,
            "mood": mood_value,
            "engine": engine,
            "fallback_engine": fallback_engine,
            "start_sec": round(start_sec, 6),
            "end_sec": round(end_sec, 6),
            "narration_en": narration_en,
            "narration_hi": narration_hi,
            "search_queries": queries,
            "scene_prompt": scene_prompt,
            "motion_template": motion_template,
            "motion_data": motion_data,
            "ambience_bed": text_value(item.get("ambience_bed")) or "subtle_room_tone",
            "sfx_cues": [text_value(value).casefold() for value in sfx_values if text_value(value)],
            "j_cut_lead_sec": min(1.5, max(0.0, j_cut)),
        })
        return item

    @staticmethod
    def _split_narration_chunks(script_en: str, chunk_count: int) -> list[str]:
        """Split ordered narration near sentence boundaries into the requested number of bounded chunks."""
        text = str(script_en or "").strip()
        if chunk_count <= 1 or not text:
            return [text]
        sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]
        if not sentences:
            sentences = [text]
        target_words = max(1, (len(text.split()) + chunk_count - 1) // chunk_count)
        units: list[str] = []
        for sentence in sentences:
            words = sentence.split()
            if len(words) > max(target_words * 1.4, target_words + 10):
                units.extend(
                    " ".join(words[offset:offset + target_words])
                    for offset in range(0, len(words), target_words)
                )
            else:
                units.append(sentence)
        while len(units) < chunk_count:
            longest_index = max(range(len(units)), key=lambda index: len(units[index].split()))
            words = units.pop(longest_index).split()
            if len(words) < 2:
                units.insert(longest_index, " ".join(words))
                break
            midpoint = max(1, len(words) // 2)
            units[longest_index:longest_index] = [
                " ".join(words[:midpoint]), " ".join(words[midpoint:])
            ]

        chunks: list[str] = []
        remaining_words = sum(len(unit.split()) for unit in units)
        for chunk_index in range(chunk_count):
            remaining_chunks = chunk_count - chunk_index
            target = max(1, (remaining_words + remaining_chunks - 1) // remaining_chunks)
            current: list[str] = []
            current_words = 0
            while units and (
                chunk_index == chunk_count - 1
                or not current
                or (current_words < target and len(units) > remaining_chunks - 1)
            ):
                unit = units.pop(0)
                current.append(unit)
                count = len(unit.split())
                current_words += count
                remaining_words -= count
            chunks.append(" ".join(current).strip())
        if units:
            chunks[-1] = (chunks[-1] + " " + " ".join(units)).strip()
        return [chunk for chunk in chunks if chunk]

    @staticmethod
    def _normalise_data_chart(item: dict[str, Any], dossier: ResearchDossier) -> None:
        """Keep data charts only when every plotted number is present in its cited fact."""
        if item.get("engine") != EngineType.MOTION_3D.value or item.get("motion_template") != "data_chart":
            return

        motion_data = item.get("motion_data")
        if not isinstance(motion_data, dict):
            motion_data = {}
        source_id = str(motion_data.get("source_id") or "").strip()
        fact_by_id = {
            str(fact.get("source_id", "")).strip(): fact
            for fact in dossier.verified_facts
            if str(fact.get("source_id", "")).strip()
        }
        fact = fact_by_id.get(source_id)
        reason = ""
        normalized_points: list[dict[str, Any]] = []

        if fact is None:
            reason = "data_chart source_id is missing or not present in the verified research dossier."
        else:
            claim = str(fact.get("claim", "")).strip()
            numeric_tokens: set[float] = set()
            for token in re.findall(
                r"(?<![A-Za-z0-9_.])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?(?![A-Za-z0-9_.])",
                claim,
            ):
                try:
                    numeric_tokens.add(float(token.replace(",", "").rstrip("%")))
                except ValueError:
                    continue
            points = motion_data.get("points")
            if not isinstance(points, list) or not 2 <= len(points) <= 7:
                reason = "data_chart requires between two and seven source-backed points."
            else:
                for point in points:
                    if not isinstance(point, dict) or not str(point.get("label") or "").strip():
                        reason = "each data_chart point must contain a non-empty label."
                        break
                    label = str(point["label"]).strip()
                    if label.casefold() not in claim.casefold():
                        reason = f"data_chart label {label!r} is not stated in verified source {source_id}."
                        break
                    raw_value = point.get("value")
                    if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float, str)):
                        reason = "each data_chart point must contain a finite numeric value."
                        break
                    try:
                        value = float(str(raw_value).replace(",", "").rstrip("%"))
                    except (TypeError, ValueError):
                        reason = "each data_chart point must contain a finite numeric value."
                        break
                    if not math.isfinite(value):
                        reason = "data_chart point values must be finite numbers."
                        break
                    if not any(math.isclose(value, source_value, rel_tol=1e-9, abs_tol=1e-9)
                               for source_value in numeric_tokens):
                        reason = (
                            f"data_chart value {raw_value!r} is not stated in verified source {source_id}."
                        )
                        break
                    normalized_points.append({
                        "label": str(point["label"]).strip(),
                        "value": int(value) if value.is_integer() else value,
                    })

        if not reason and fact is not None:
            motion_data["points"] = normalized_points
            motion_data["source_id"] = source_id
            item["motion_data"] = motion_data
            return

        if fact is not None:
            claim = str(fact.get("claim", "")).strip()
            quote = claim if len(claim) <= 320 else claim[:317].rsplit(" ", 1)[0] + "..."
            item["motion_template"] = "evidence_highlight"
            item["motion_data"] = {
                "source_id": source_id,
                "quote": quote,
                "chart_fallback_reason": reason,
            }
        else:
            item["motion_template"] = "title_card"
            item["motion_data"] = {
                "title": str(item.get("act") or "Verified research"),
                "subtitle": str(item.get("narration_en") or dossier.topic),
                "chart_fallback_reason": reason,
            }

    @staticmethod
    def _split_hindi_blocks(blocks: Optional[list[str]], chunk_count: int) -> list[list[str]]:
        values = list(blocks or [])
        if not values or chunk_count <= 1:
            return [values]
        result: list[list[str]] = []
        for index in range(chunk_count):
            start = round(index * len(values) / chunk_count)
            end = round((index + 1) * len(values) / chunk_count)
            result.append(values[start:end])
        return result

    def direct_cinema_scenes(
        self,
        script_en: str,
        script_hi_blocks: Optional[list[str]],
        config: ChannelConfig,
        dossier: ResearchDossier,
        force_custom_cta: bool = False,
    ) -> list[ShotSpec]:
        source_ids = [fact["source_id"] for fact in dossier.verified_facts]
        allowed_engines = [item.value for item in EngineType if item != EngineType.MOTION_3D or source_ids]
        midpoint_shots_per_minute = (
            float(config.shots_per_minute_min) + float(config.shots_per_minute_max)
        ) / 2.0
        duration_target = max(1, int((config.target_duration_minutes * midpoint_shots_per_minute) + 0.999))
        narration_target = max(1, int((len(str(script_en).split()) / 20.0) + 0.999))
        target_shot_count = min(duration_target, narration_target)
        chunk_count = (
            max(2, int((target_shot_count + 13) // 14))
            if target_shot_count > 18 else 1
        )
        narration_chunks = self._split_narration_chunks(script_en, chunk_count)
        chunk_count = len(narration_chunks)
        hindi_chunks = self._split_hindi_blocks(script_hi_blocks, chunk_count)
        quotient, remainder = divmod(target_shot_count, chunk_count)
        per_chunk_targets = [
            quotient + (1 if index < remainder else 0) for index in range(chunk_count)
        ]

        schema_example = {"shots": [{
            "shot_id": "S001",
            "act": "Hook",
            "mood": "hook_intrigue",
            "engine": "parallax_25d",
            "fallback_engine": "stock_semantic",
            "start_sec": 0.0,
            "end_sec": 5.0,
            "narration_en": "A verified record introduces the documentary question.",
            "narration_hi": None,
            "search_queries": [
                "archival bank vault exterior",
                "financial ledger evidence close-up",
                "documentary banking archive interior",
            ],
            "motion_template": "evidence_highlight",
            "motion_data": {"source_id": "SRC_01"},
            "scene_prompt": {
                "subject_and_action": "A records officer studies a sealed ledger under a desk lamp.",
                "environment_and_props": "An archival records room with ledgers, cabinets and restrained period detail.",
                "camera_lens_and_angle": "Low-angle 50mm anamorphic documentary medium frame.",
                "lighting_and_atmosphere": "Motivated tungsten light with controlled shadows and atmospheric separation.",
                "depth_layers": {
                    "foreground": "Softly blurred archival paper edges close to the camera.",
                    "midground": "The records officer and open ledger in sharp focus.",
                    "background": "Tall archive shelves receding into a textured dim room.",
                },
                "color_grade_notes": "Restrained slate, charcoal and warm brass documentary grade.",
                "camera_move": "slow_dolly_in",
                "motion_description": "A subtle physically natural camera push toward the open ledger.",
            },
            "ambience_bed": "subtle_archive_room_tone",
            "sfx_cues": ["whoosh"],
            "j_cut_lead_sec": 0.6,
        }]}
        exact_schema_json = json.dumps(schema_example, ensure_ascii=False, separators=(",", ":"))
        all_shots: list[ShotSpec] = []
        cursor_sec = 0.0
        valid_sfx = {"whoosh", "riser", "impact", "bass_drop", "heartbeat"}

        for chunk_index, narration_chunk in enumerate(narration_chunks):
            global_start_index = len(all_shots) + 1
            desired_shots = max(1, per_chunk_targets[chunk_index])
            chunk_hindi = hindi_chunks[chunk_index] if chunk_index < len(hindi_chunks) else []
            prompt = (
                "Act as an expert documentary AI Scene Director. Convert ONLY the supplied narration chunk "
                'into beat-aligned structured shots. Return ONLY a JSON object with one key "shots" whose value '
                "is a JSON array. Every array item must contain "
                "EVERY key in the exact ShotSpec example below; do not rename keys or omit nullable fields. "
                "scene_prompt MUST be a nested JSON object, never a string.\n"
                f"Exact JSON schema example (all keys are mandatory in every shot): {exact_schema_json}\n"
                f"Allowed EngineType values: {[value.value for value in EngineType]}\n"
                f"Allowed engines for this dossier: {allowed_engines}\n"
                f"Allowed MoodTag values: {[value.value for value in MoodTag]}\n"
                "motion_template must be one of title_card, evidence_highlight, data_chart, timeline_sequence, "
                "map_callout, or null. camera_move must be one of slow_dolly_in, slow_dolly_out, orbit_left, "
                "orbit_right, pan_horizontal, tilt_reveal, static_locked.\n"
                f"Channel engine mix: {config.engine_mix.model_dump_json()}\n"
                f"max_hero_i2v_shots across the ENTIRE merged timeline: {config.max_hero_i2v_shots}; "
                "HERO_I2V only for Hook or Climax.\n"
                "CRITICAL MOOD ARC: At least ONE non-CTA shot in the complete merged timeline MUST have "
                "mood=\\"climax\\". Place this on the narrative peak, ideally the final peak shot immediately "
                "before the Reflection/CTA outro. Never use the CTA or reusable-asset outro as the Climax.\n"
                "PARALLAX_25D and HERO_I2V require the complete nested scene_prompt object with all fields and "
                "three distinct foreground/midground/background layers. STOCK_SEMANTIC requires exactly three "
                "concrete search_queries, each at least three words. MOTION_3D motion_data must contain one of "
                f"these verified source_ids: {source_ids}. A data_chart is allowed only when every plotted "
                "numeric value appears explicitly in the claim for its cited source_id; use two to seven "
                "labelled values from that same claim. Otherwise choose evidence_highlight and quote the "
                "verified claim. Never calculate, infer, or invent chart values.\n"
                "Plan 0.4–0.8 second J-cut leads at act transitions, a named ambience_bed, and valid SFX cues "
                "from whoosh, riser, impact, bass_drop, heartbeat. Preserve the exact narration meaning.\n"
                f"Chunk {chunk_index + 1}/{chunk_count}. Desired shots in this chunk: {desired_shots}. "
                f"Starting global shot index: {global_start_index}. Starting global cursor_sec: {cursor_sec:.3f}. "
                "Return global absolute start_sec/end_sec values continuing from that cursor.\n"
                f"English narration chunk follows.\n{narration_chunk}\n"
                f"Hindi blocks for this chunk follow {json.dumps(chunk_hindi, ensure_ascii=False)}\n"
                f"Truth ledger: {self._research_context(dossier)}\n"
            )
            system_prompt = (
                "You are the APEX cinematic scene director. Output strict JSON only. "
                "All ShotSpec keys are required and scene_prompt is always a nested object."
            )
            repair_error = ""
            chunk_shots: list[ShotSpec] = []
            failed_providers: set[str] = set()
            for repair_attempt in range(3):
                request_prompt = prompt
                if repair_error:
                    request_prompt += (
                        "\nSCHEMA REPAIR RETRY. Correct every listed issue and return the complete "
                        "JSON object with a non-empty \"shots\" array. Previous validation error (verbatim):\n"
                        + repair_error + "\nDo not explain; return JSON only."
                    )
                used_provider = "<unknown>"
                diagnostics = getattr(self.router, "failure_diagnostics", [])
                diagnostics_before = len(diagnostics) if isinstance(diagnostics, list) else 0
                try:
                    preferred = [
                        provider for provider in self.HIGH_OUTPUT_PROVIDER_ORDER
                        if provider not in failed_providers
                    ]
                    raw, used_provider = self.router.generate_text(
                        system_prompt,
                        request_prompt,
                        preferred_providers=preferred,
                        exclude_providers=tuple(sorted(failed_providers)),
                        preserve_raw_json_on_parse_error=True,
                        expect_json=True,
                        temperature=0.15 if repair_attempt else 0.2,
                        max_tokens=6000 if chunk_count > 1 else 4096,
                    )
                    try:
                        parsed = self.router.extract_json_payload(raw)
                    except (ValueError, TypeError, json.JSONDecodeError) as parse_exc:
                        preview = _sanitize_director_preview(raw)
                        print(
                            f"[APEX Director parse-fail] provider={used_provider} "
                            f"model={getattr(self.router, 'last_successful_models', {}).get(used_provider, '<unknown>')} "
                            f"raw_preview={preview}"
                        )
                        failed_providers.add(used_provider)
                        raise ValueError(
                            "Cinema Scene Director must return a non-empty JSON shot array."
                        ) from parse_exc

                    data = _extract_shot_list(parsed)
                    if not data:
                        preview = _sanitize_director_preview(raw)
                        print(
                            f"[APEX Director parse-fail] provider={used_provider} "
                            f"model={getattr(self.router, 'last_successful_models', {}).get(used_provider, '<unknown>')} "
                            f"raw_preview={preview}"
                        )
                        failed_providers.add(used_provider)
                        raise ValueError(
                            "Cinema Scene Director must return a non-empty JSON shot array."
                        )

                    candidate_shots: list[ShotSpec] = []
                    candidate_cursor = cursor_sec
                    previous_act = all_shots[-1].act if all_shots else ""
                    for local_index, original in enumerate(data):
                        global_index = global_start_index + local_index
                        item = self._coerce_raw_shot(original, global_index, candidate_cursor, config)
                        self._normalise_data_chart(item, dossier)
                        current_engine = EngineType(item["engine"])
                        if current_engine == EngineType.MOTION_3D:
                            if not source_ids:
                                item["engine"] = EngineType.PARALLAX_25D.value
                            elif item.get("motion_template") != "title_card":
                                encoded_motion = json.dumps(item["motion_data"], ensure_ascii=False)
                                if not any(source_id in encoded_motion for source_id in source_ids):
                                    item["motion_data"]["source_id"] = source_ids[0]
                        if local_index > 0 or previous_act:
                            if item["act"] != previous_act:
                                item["j_cut_lead_sec"] = min(
                                    0.8, max(0.4, float(item.get("j_cut_lead_sec") or 0.6))
                                )
                        cues = [
                            str(cue).casefold() for cue in item.get("sfx_cues", [])
                            if str(cue).casefold() in valid_sfx
                        ]
                        if not cues:
                            mood = str(item.get("mood", "")).casefold()
                            cues = ["heartbeat"] if mood == MoodTag.CLIMAX.value else (
                                ["riser"] if global_index < target_shot_count else ["whoosh"]
                            )
                        item["sfx_cues"] = cues
                        shot = ShotSpec.model_validate(item)
                        candidate_shots.append(shot)
                        candidate_cursor = shot.end_sec
                        previous_act = shot.act
                    if not candidate_shots:
                        raise ValueError("Cinema Scene Director chunk produced no valid ShotSpec objects.")
                    chunk_shots = candidate_shots
                    cursor_sec = candidate_cursor
                    break
                except (ValidationError, ValueError, TypeError, RuntimeError, json.JSONDecodeError) as exc:
                    if used_provider != "<unknown>":
                        failed_providers.add(used_provider)
                    diagnostic_items = getattr(self.router, "failure_diagnostics", [])
                    if isinstance(diagnostic_items, list):
                        for item in diagnostic_items[diagnostics_before:]:
                            provider_name = item.get("provider") if isinstance(item, dict) else None
                            if provider_name:
                                failed_providers.add(str(provider_name))
                    repair_error = str(exc)
                    if repair_attempt >= 2:
                        raise ValueError(
                            f"Cinema Scene Director failed strict ShotSpec validation after two repair retries: {repair_error}"
                        ) from exc
            all_shots.extend(chunk_shots)

        if not all_shots:
            raise ValueError("Cinema Scene Director returned no valid shots.")

        hero_count = 0
        for shot_index, shot in enumerate(all_shots):
            if shot.engine != EngineType.HERO_I2V:
                continue
            is_hook_or_climax = bool(re.search(r"hook|climax", shot.act, re.I))
            if not is_hook_or_climax or hero_count >= config.max_hero_i2v_shots:
                payload = shot.model_dump()
                payload["engine"] = EngineType.PARALLAX_25D
                if payload.get("scene_prompt") is None:
                    payload["scene_prompt"] = self._coerce_raw_shot(
                        {"narration_en": shot.narration_en}, shot_index + 1,
                        shot.start_sec, config
                    )["scene_prompt"]
                all_shots[shot_index] = ShotSpec.model_validate(payload)
            else:
                hero_count += 1

        final = all_shots[-1]
        if config.reusable_cta.mode != CtaMode.CUSTOM_PER_VIDEO and not force_custom_cta:
            payload = final.model_dump()
            payload.update({
                "act": "CTA", "mood": MoodTag.CTA, "engine": EngineType.REUSABLE_ASSET,
                "reusable_asset_key": "cta_outro", "force_custom_cta": False,
                "scene_prompt": None, "motion_template": None,
            })
            all_shots[-1] = ShotSpec.model_validate(payload)
        else:
            payload = final.model_dump()
            if payload.get("engine") == EngineType.REUSABLE_ASSET.value:
                if not payload.get("scene_prompt"):
                    payload["scene_prompt"] = self._coerce_raw_shot(
                        {"narration_en": payload.get("narration_en", "")},
                        len(all_shots), payload.get("start_sec", 0.0), config
                    )["scene_prompt"]
                payload["engine"] = EngineType.PARALLAX_25D.value
                payload["reusable_asset_key"] = None
            payload["force_custom_cta"] = True
            all_shots[-1] = ShotSpec.model_validate(payload)
        return _ensure_climax_shot(all_shots)
