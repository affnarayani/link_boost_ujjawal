"""Generate a LinkedIn post body with Gemini 3.5 Flash Lite and store it in ``post.json``."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from google import genai
from google.genai import types

from common import config
from common.browser import read_json, write_json


GEMINI_MODEL = "gemini-3.5-flash-lite"


def load_env(path: str = ".env") -> None:
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip())


def can_run_script() -> bool:
    """Return True when the previous topic in the list has been fully processed."""
    print(f"[STEP] Checking the last post status in {config.TOPICS_FILE.name}...", flush=True)
    if not config.TOPICS_FILE.exists():
        print(f"[WARNING] '{config.TOPICS_FILE.name}' not found. Proceeding by default...", flush=True)
        return True
    try:
        topics = json.loads(config.TOPICS_FILE.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"[WARNING] Could not read the topics file ({exc}). Proceeding...", flush=True)
        return True
    if not topics or not isinstance(topics, list):
        print("[OK] Topics list is empty. Proceeding...", flush=True)
        return True
    last_processed_item = None
    for item in topics:
        if isinstance(item, dict) and "content_generated" in item:
            last_processed_item = item
    if last_processed_item is None:
        print("[OK] First post detected (no previous history found). Proceeding...", flush=True)
        return True
    content_generated = last_processed_item.get("content_generated") is True
    image_generated = last_processed_item.get("image_generated") is True
    posted = last_processed_item.get("posted") is True
    if content_generated and image_generated and posted:
        print(
            f"[OK] Last post '{last_processed_item.get('topic')}' has all three keys True. "
            f"Continuing.",
            flush=True,
        )
        return True
    print(
        f"[INFO] Script halted! Last post '{last_processed_item.get('topic')}' is incomplete: "
        f"content_generated={content_generated}, image_generated={image_generated}, posted={posted}.",
        flush=True,
    )
    return False


def get_next_topic_from_json() -> str:
    """Return the first topic that has not been processed yet."""
    print(f"[STEP] Reading {config.TOPICS_FILE.name}...", flush=True)
    if not config.TOPICS_FILE.exists():
        raise FileNotFoundError(f"'{config.TOPICS_FILE.name}' not found.")
    topics = read_json(config.TOPICS_FILE, default=[]) or []
    if not topics:
        raise ValueError(f"'{config.TOPICS_FILE.name}' is empty.")
    for item in topics:
        if isinstance(item, dict) and "content_generated" not in item:
            selected = item["topic"]
            print(f"[OK] Selected next topic: '{selected}'", flush=True)
            return selected
    raise ValueError(f"No new unprocessed topic found in '{config.TOPICS_FILE.name}'.")


def update_topic_status_in_json(topic_text: str) -> None:
    """Mark a topic as content-generated."""
    print(f"[STEP] Updating topic status in {config.TOPICS_FILE.name}...", flush=True)
    if not config.TOPICS_FILE.exists():
        return
    topics = read_json(config.TOPICS_FILE, default=[]) or []
    for item in topics:
        if item.get("topic") == topic_text:
            item["content_generated"] = True
            item["image_generated"] = False
            item["posted"] = False
            break
    write_json(config.TOPICS_FILE, topics)
    print(
        f"[OK] Topic status updated (content_generated=True) in {config.TOPICS_FILE.name}",
        flush=True,
    )


BUILD_PROMPT = (
    "IMPORTANT: Your entire response must be wrapped inside a single ```json code block. "
    "STRICTLY: Do not output any text, explanation, markdown, commentary, or notes before or after the JSON code block.\n\n"
    "You are an elite LinkedIn ghostwriter who specializes in creating high-performing educational posts that generate engagement, saves, shares, and comments.\n\n"
    "Write a LinkedIn post on the topic: '{topic}'.\n\n"
    "PRIMARY OBJECTIVE:\n"
    "Create a post that teaches one valuable concept while keeping readers engaged until the end.\n"
    "The post should feel naturally written by a knowledgeable professional, not by an AI, textbook, lawyer, journalist, or academic writer.\n\n"
    "TARGET AUDIENCE:\n"
    "Professionals, founders, students, working adults, and general readers with little or no prior knowledge of the topic.\n\n"
    "LINKEDIN WRITING RULES:\n"
    "- Target length: 150-220 words.\n"
    "- Use short paragraphs.\n"
    "- Optimize for mobile reading.\n"
    "- Use natural line breaks frequently.\n"
    "- Write in a conversational yet authoritative tone.\n"
    "- Avoid jargon whenever possible.\n"
    "- If technical terms are necessary, explain them simply.\n"
    "- Avoid sounding like an article, textbook, legal document, or lecture.\n"
    "- Avoid generic filler.\n"
    "- Avoid repeating the same point.\n"
    "- Avoid phrases such as:\n"
    "  'It is important to understand'\n"
    "  'Understanding this helps'\n"
    "  'In conclusion'\n"
    "  'Let's discuss'\n"
    "  'Here's why'\n\n"
    "CONTENT REQUIREMENTS:\n"
    "- Start with a strong curiosity-driven hook.\n"
    "- The first 2 lines must make readers want to continue.\n"
    "- Introduce a common misconception, surprising fact, or misunderstood aspect of the topic.\n"
    "- Explain the concept in a simple and practical way.\n"
    "- Include at least one insight that makes readers think:\n"
    "  'I didn't know that.'\n"
    "- Focus on clarity over completeness.\n"
    "- Readers should learn one useful thing in under 30 seconds.\n\n"
    "POST STRUCTURE:\n"
    "1. Hook\n"
    "2. Misconception or surprising insight\n"
    "3. Clear explanation\n"
    "4. Practical takeaway\n"
    "5. Comment-driving question directly related to the topic\n\n"
    "OUTPUT FORMAT:\n"
    "Return ONLY this JSON structure:\n\n"
    "{{\n"
    '  "title": "{topic}",\n'
    '  "p1": "Hook and curiosity-driven opening...",\n'
    '  "p2": "Misconception or surprising insight...",\n'
    '  "p3": "Explanation and practical takeaway...",\n'
    '  "conclusion": "Topic-related question designed to encourage comments...",\n'
    '  "keywords": ["hashtag1", "hashtag2", "hashtag3", "hashtag4", "hashtag5"]\n'
    "}}\n\n"
    "STRICT RULES:\n"
    "- 'title' must exactly match '{topic}'.\n"
    "- 'keywords' must contain exactly 5 relevant hashtags without the '#' symbol.\n"
    "- Do not use markdown headings.\n"
    "- Do not use numbered lists.\n"
    "- Do not use bullet points.\n"
    "- Do not include emojis unless they genuinely improve readability.\n"
    "- Ensure the conclusion question is directly related to the main insight of the post.\n"
    "- Return valid JSON only inside a single code block.\n"
)


def generate_content_with_gemini(topic: str, api_key: str) -> Optional[dict]:
    """Call Gemini 3.5 Flash Lite to generate the LinkedIn post JSON."""
    client = genai.Client(api_key=api_key)
    prompt = BUILD_PROMPT.format(topic=topic)
    try:
        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.0),
        )
    except Exception as exc:
        print(f"[ERROR] Gemini content generation failed: {exc}", flush=True)
        return None

    text = getattr(response, "text", "") or ""
    return _parse_gemini_json(text)


def _parse_gemini_json(text: str) -> Optional[dict]:
    if not text:
        return None
    json_content = text.strip()
    if json_content.startswith("```json"):
        json_content = json_content.split("```json", 1)[1]
    if json_content.endswith("```"):
        json_content = json_content.rsplit("```", 1)[0]
    try:
        return json.loads(json_content.strip())
    except json.JSONDecodeError as exc:
        print(f"[ERROR] Failed to parse Gemini JSON: {exc}", flush=True)
        return None


def run() -> None:
    print("[START] Script started", flush=True)

    load_env()
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("GEMINI_API_KEY not found in .env", flush=True)
        sys.exit(1)

    if not can_run_script():
        print("[INFO] Conditions not met. Exiting gracefully...", flush=True)
        sys.exit(0)

    write_json(config.POST_FILE, {})
    print(f"[OK] '{config.POST_FILE.name}' cleared/initialized after condition validation.", flush=True)

    try:
        topic = get_next_topic_from_json()
    except Exception as exc:
        print(f"[ERROR] Could not read the configuration files: {exc}", flush=True)
        sys.exit(1)

    parsed_json = generate_content_with_gemini(topic, api_key)
    if not parsed_json:
        print("[ERROR] No data fetched from Gemini. Exiting...", flush=True)
        sys.exit(1)

    try:
        parsed_json["title"] = topic
        print(f"[STEP] Saving to {config.POST_FILE.name}...", flush=True)
        write_json(config.POST_FILE, parsed_json)
        print(f"[OK] LinkedIn post saved to {config.POST_FILE.name}", flush=True)
        update_topic_status_in_json(topic)
    except Exception as exc:
        print(f"[ERROR] Failed to save content: {exc}. Exiting...", flush=True)
        sys.exit(1)

    print("[DONE] Content generation completed.", flush=True)


if __name__ == "__main__":
    run()
