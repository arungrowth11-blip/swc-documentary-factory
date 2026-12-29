from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx
from pydantic import BaseModel, Field, field_validator

from apex.core.editorial_linter import lint_script
from apex.core.schema import CtaMode, EngineType, MoodTag, ShotSpec, ChannelConfig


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

    def direct_cinema_scenes(self, script_en: str, script_hi_blocks: Optional[list[str]], config: ChannelConfig,
                             dossier: ResearchDossier, force_custom_cta: bool = False) -> list[ShotSpec]:
        source_ids = [fact["source_id"] for fact in dossier.verified_facts]
        allowed_engines = [item.value for item in EngineType if item != EngineType.MOTION_3D or source_ids]
        prompt = (
            "Act as an expert documentary AI Scene Director. Convert narration into beat-aligned structured shots. "
            "Return ONLY a JSON array whose objects conform to the ShotSpec schema.\n"
            f"Allowed engines: {allowed_engines}\n"
            f"Channel engine mix: {config.engine_mix.model_dump_json()}\n"
            f"max_hero_i2v_shots: {config.max_hero_i2v_shots}; HERO_I2V only for Hook or Climax.\n"
            "PARALLAX_25D and HERO_I2V require complete scene_prompt with subject/action, environment/props, lens/angle, "
            "lighting/atmosphere, three distinct foreground/midground/background layers, color grade, and camera move.\n"
            f"MOTION_3D motion_template must be one of {sorted(self.MOTION_TEMPLATES)} and motion_data must reference one of these verified source_ids: {source_ids}.\n"
            "STOCK_SEMANTIC requires exactly three concrete visual search_queries (not abstract topics). "
            "Plan 0.4–0.8 second J-cut leads at act transitions, a named ambience_bed, and real SFX cues selected from "
            "whoosh, riser, impact, bass_drop, heartbeat. Include a Climax beat and final CTA.\n"
            f"English narration follows\n{script_en}\nHindi blocks: {json.dumps(script_hi_blocks or [], ensure_ascii=False)}\n"
            f"Truth ledger: {self._research_context(dossier)}\n"
        )
        raw, _provider = self.router.generate_text(
            "You are the APEX cinematic scene director. Output only valid JSON conforming to the requested schema.",
            prompt, expect_json=False, temperature=0.2, max_tokens=7000)
        data = self.router.extract_json_payload(raw)
        if isinstance(data, dict):
            data = data.get("shots")
        if not isinstance(data, list) or not data:
            raise ValueError("Cinema Scene Director must return a non-empty JSON shot array.")

        shots: list[ShotSpec] = []
        hero_count = 0
        for index, original in enumerate(data, start=1):
            if not isinstance(original, dict):
                raise ValueError(f"Shot {index} must be a JSON object.")
            item = dict(original)
            item.setdefault("shot_id", f"S{index:03d}")
            engine = EngineType(item["engine"])
            act = str(item.get("act", ""))
            if engine == EngineType.HERO_I2V:
                if not re.search(r"hook|climax", act, re.I) or hero_count >= config.max_hero_i2v_shots:
                    item["engine"] = EngineType.PARALLAX_25D.value
                else:
                    hero_count += 1
            if item.get("engine") == EngineType.PARALLAX_25D.value and not item.get("scene_prompt"):
                raise ValueError(f"Shot {item['shot_id']}: hero downgrade requires a complete CinemaScenePrompt.")
            current_engine = EngineType(item["engine"])
            if current_engine == EngineType.STOCK_SEMANTIC:
                queries = item.get("search_queries") or []
                if len(queries) != 3 or any(len(str(query).split()) < 3 for query in queries):
                    raise ValueError(f"Shot {item['shot_id']}: STOCK_SEMANTIC must supply exactly 3 concrete search queries.")
            if current_engine == EngineType.MOTION_3D:
                template = item.get("motion_template")
                if template not in self.MOTION_TEMPLATES:
                    raise ValueError(f"Shot {item['shot_id']}: unsupported MOTION_3D template {template!r}.")
                encoded_motion = json.dumps(item.get("motion_data", {}), ensure_ascii=False)
                if not any(source_id in encoded_motion for source_id in source_ids):
                    raise ValueError(f"Shot {item['shot_id']}: MOTION_3D motion_data must reference a verified dossier source_id.")
            if index > 1 and str(data[index - 2].get("act", "")) != act:
                item["j_cut_lead_sec"] = min(0.8, max(0.4, float(item.get("j_cut_lead_sec") or 0.6)))
            if not str(item.get("ambience_bed") or "").strip():
                item["ambience_bed"] = "subtle_room_tone"
            valid_sfx = {"whoosh", "riser", "impact", "bass_drop", "heartbeat"}
            cues = [str(cue).casefold() for cue in (item.get("sfx_cues") or []) if str(cue).casefold() in valid_sfx]
            if not cues:
                mood = str(item.get("mood", "")).lower()
                cues = ["heartbeat"] if "climax" in mood else (["riser"] if index > 1 and index < len(data) else ["whoosh"])
            item["sfx_cues"] = cues
            shots.append(ShotSpec.model_validate(item))

        if not shots:
            raise ValueError("Cinema Scene Director returned no valid shots.")
        final = shots[-1]
        if config.reusable_cta.mode != CtaMode.CUSTOM_PER_VIDEO and not force_custom_cta:
            payload = final.model_dump()
            payload.update({"act": "CTA", "mood": MoodTag.CTA, "engine": EngineType.REUSABLE_ASSET,
                "reusable_asset_key": "cta_outro", "force_custom_cta": False,
                "scene_prompt": None, "motion_template": None})
            shots[-1] = ShotSpec.model_validate(payload)
        else:
            payload = final.model_dump()
            if payload.get("engine") == EngineType.REUSABLE_ASSET.value:
                if not payload.get("scene_prompt"):
                    raise ValueError("Custom-per-video CTA was selected, but the Director did not provide a custom scene_prompt.")
                payload["engine"] = EngineType.PARALLAX_25D.value
                payload["reusable_asset_key"] = None
            payload["force_custom_cta"] = True
            shots[-1] = ShotSpec.model_validate(payload)
        return shots
