"""Generate a LinkedIn hero image via the Bing image generation API.

Flow:
  1. Read the post title/keywords from ``post.json``.
  2. Call the Bing image generation API with the built prompt.
  3. On HTTP 400 (content policy rejection), rewrite the prompt with
     Gemini 3.5 Flash Lite, track failed prompts in memory, and retry
     up to 5 times.
  4. On success, download the first image URL and save to ``image/image.png``.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from urllib.parse import urlencode
from pathlib import Path
from typing import Optional

from google import genai
from google.genai import types

from common import config
from common.browser import read_json, write_json


BING_API_URL = "https://bing-works.onrender.com/generate"
MAX_RETRIES = 5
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


def build_prompt(post_title: str, post_keywords: list) -> str:
    keywords = ", ".join(post_keywords) if post_keywords else ""
    return (
        f"Create image for a LinkedIn post with title: '{post_title}'. "
        f"Image must be in ratio 1:1. This will be a hero image for this LinkedIn post. "
        f"Image must be engaging. The core idea must revolve around these keywords: {keywords}. "
        "Output only the final image directly."
    )


def call_bing_api(prompt: str, api_key: str) -> tuple:
    """Call the Bing image generation API. Returns (status_code, body_text)."""
    params = {"prompt": prompt, "aspect": "square", "x_api_key": api_key}
    url = BING_API_URL + "?" + urlencode(params)
    req = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")
    except urllib.error.URLError as e:
        return 0, f"URL error: {e}"


def rewrite_prompt_with_gemini(
    original_prompt: str,
    failed_prompts: list,
    api_key: str,
) -> Optional[str]:
    """Ask Gemini 3.5 Flash Lite to rewrite a policy-rejected prompt.

    The failed prompts array is fed back as reference so Gemini knows
    which prompts already failed and why.
    """
    client = genai.Client(api_key=api_key)

    failed_list = "\n".join(f"- {p}" for p in failed_prompts) if failed_prompts else "(none yet)"

    prompt = (
        "You are a prompt rewriting assistant for the Bing image generation API. "
        "The user's original image prompt was rejected by Bing's content policy. "
        "Rewrite it so it is Bing policy compliant while keeping the same visual intent. "
        "Return ONLY the rewritten prompt text, nothing else, no markdown, no quotes.\n\n"
        f"Original prompt: {original_prompt}\n\n"
        f"Previously failed prompts (do NOT reuse these, they triggered policy violations):\n{failed_list}\n\n"
        "Rewrite the prompt to be safe and policy compliant for Bing image generation:"
    )

    try:
        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.0),
        )
        text = (getattr(response, "text", "") or "").strip()
        return text or None
    except Exception as exc:
        print(f"[WARNING] Gemini prompt rewrite failed: {exc}", flush=True)
        return None


def download_image(image_url: str, dest: Path) -> bool:
    try:
        with urllib.request.urlopen(image_url, timeout=180) as resp:
            data = resp.read()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        print(f"[OK] Image saved to {dest}", flush=True)
        return True
    except Exception as exc:
        print(f"[ERROR] Image download failed: {exc}", flush=True)
        return False


def update_image_status_in_json(topic_text: str) -> None:
    """Mark a topic as image-generated."""
    print(f"[STEP] Updating image status in {config.TOPICS_FILE.name}...", flush=True)
    if not config.TOPICS_FILE.exists():
        return
    topics = read_json(config.TOPICS_FILE, default=[]) or []
    for item in topics:
        if item.get("topic") == topic_text:
            item["image_generated"] = True
            break
    write_json(config.TOPICS_FILE, topics)
    print(
        f"[OK] Image status updated (image_generated=True) in {config.TOPICS_FILE.name}",
        flush=True,
    )


def can_run_image_script() -> tuple:
    """Return ``(should_run, topic)`` based on the last processed topic."""
    print(f"[STEP] Checking status in {config.TOPICS_FILE.name}...", flush=True)
    if not config.TOPICS_FILE.exists():
        print(f"[INFO] '{config.TOPICS_FILE.name}' not found. Execution stopped.", flush=True)
        return False, None
    try:
        topics = read_json(config.TOPICS_FILE, default=[]) or []
    except Exception as exc:
        print(f"[ERROR] Could not read the topics file: {exc}.", flush=True)
        return False, None
    if not topics or not isinstance(topics, list):
        print("[INFO] Topics list is empty.", flush=True)
        return False, None
    last_processed_item = None
    for item in topics:
        if isinstance(item, dict) and "content_generated" in item:
            last_processed_item = item
    if last_processed_item is None:
        print("[INFO] No processed entry found.", flush=True)
        return False, None
    content_generated = last_processed_item.get("content_generated") is True
    image_generated = last_processed_item.get("image_generated") is True
    if content_generated and not image_generated:
        print(
            f"[OK] Last post '{last_processed_item.get('topic')}' passed validation. "
            f"Running image generation.",
            flush=True,
        )
        return True, last_processed_item.get("topic")
    print(
        f"[INFO] Script halted! Condition not met: "
        f"content_generated={content_generated}, image_generated={image_generated}.",
        flush=True,
    )
    return False, None


def run() -> None:
    print("[START] Script started", flush=True)

    load_env()
    api_key = os.getenv("API_KEY")
    gemini_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        print("API_KEY not found in .env", flush=True)
        sys.exit(1)
    if not gemini_key:
        print("GEMINI_API_KEY not found in .env", flush=True)
        sys.exit(1)

    can_run, topic = can_run_image_script()
    if not can_run:
        print("[INFO] Pre-conditions not met. Exiting gracefully...", flush=True)
        sys.exit(0)

    print(f"[STEP] Loading {config.POST_FILE.name}...", flush=True)
    if not config.POST_FILE.exists():
        print(f"[ERROR] '{config.POST_FILE.name}' not found.", flush=True)
        sys.exit(1)

    post_data = read_json(config.POST_FILE, default={}) or {}
    post_title = post_data.get("title", topic)
    post_keywords = post_data.get("keywords", []) or []
    print(f"[OK] Post title: {post_title}", flush=True)

    prompt = build_prompt(post_title, post_keywords)
    print(f"[STEP] Initial prompt: '{prompt}'", flush=True)

    failed_prompts: list = []
    image_url = None

    for attempt in range(1, MAX_RETRIES + 1):
        print(f"[STEP] Calling Bing image API... attempt {attempt}/{MAX_RETRIES}", flush=True)
        status, body = call_bing_api(prompt, api_key)
        print(f"[API] Status: {status}", flush=True)

        if status == 200:
            try:
                payload = json.loads(body)
                images = payload.get("images", [])
                if images:
                    image_url = images[0].get("url")
            except (ValueError, KeyError, TypeError) as exc:
                print(f"[WARNING] Could not parse API response: {exc}", flush=True)
            if image_url:
                break
            print("[WARNING] API returned 200 but no image URL found.", flush=True)

        if status == 400 and "content policy" in body.lower():
            print("[INFO] Prompt rejected for content policy. Rewriting with Gemini...", flush=True)
            failed_prompts.append(prompt)
            rewritten = rewrite_prompt_with_gemini(prompt, failed_prompts, gemini_key)
            if rewritten:
                print(f"[INFO] Rewritten prompt: '{rewritten}'", flush=True)
                prompt = rewritten
            else:
                print("[WARNING] Gemini could not rewrite the prompt.", flush=True)
        else:
            print(f"[WARNING] Unexpected API response: {status} {body[:200]}", flush=True)
            break

    if not image_url:
        print("[ERROR] Failed to generate a policy-compliant image after retries.", flush=True)
        sys.exit(1)

    dest = config.IMAGE_FILE
    if not download_image(image_url, dest):
        sys.exit(1)

    update_image_status_in_json(topic)
    print("[DONE] Image generation completed.", flush=True)


if __name__ == "__main__":
    run()
