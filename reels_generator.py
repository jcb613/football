#!/usr/bin/env python3
"""
Instagram Reels auto-generator using fal.ai Veo3.

Usage:
    # Generate video and post as Reel:
    python reels_generator.py --image influencer.jpg --prompt "walking through a city at sunset" --caption "vibes ✨"

    # Generate video only (skip Instagram posting):
    python reels_generator.py --image influencer.jpg --prompt "dancing in slow motion" --dry-run

    # Text-to-video (no source image):
    python reels_generator.py --prompt "an AI influencer dancing at a rooftop party" --dry-run

Required environment variables (set in .env):
    FAL_KEY                  - fal.ai API key
    INSTAGRAM_ACCESS_TOKEN   - Meta Graph API long-lived access token
    INSTAGRAM_ACCOUNT_ID     - Instagram Business/Creator account ID
"""

import argparse
import os
import sys
import time

import requests
from dotenv import load_dotenv
import fal_client

load_dotenv()

FAL_KEY = os.getenv("FAL_KEY")
INSTAGRAM_ACCESS_TOKEN = os.getenv("INSTAGRAM_ACCESS_TOKEN")
INSTAGRAM_ACCOUNT_ID = os.getenv("INSTAGRAM_ACCOUNT_ID")

DEFAULT_MODEL = "fal-ai/veo3"
GRAPH_API_VERSION = "v21.0"
GRAPH_BASE = f"https://graph.facebook.com/{GRAPH_API_VERSION}"


# ---------------------------------------------------------------------------
# Video generation
# ---------------------------------------------------------------------------

def upload_image(image_path: str) -> str:
    """Upload a local image to fal.ai CDN and return its public URL."""
    print(f"[fal] Uploading image: {image_path}")
    mime = "image/jpeg"
    if image_path.lower().endswith(".png"):
        mime = "image/png"
    elif image_path.lower().endswith(".webp"):
        mime = "image/webp"

    with open(image_path, "rb") as f:
        url = fal_client.upload(f, content_type=mime)

    print(f"[fal] Image uploaded: {url}")
    return url


def generate_video(prompt: str, model: str, image_path: str | None = None) -> str:
    """
    Generate a video via fal.ai. Returns the public video URL.

    Veo3 accepts:
      - prompt            : text description of the video
      - image_url         : optional reference/starting image
    """
    arguments: dict = {"prompt": prompt}

    if image_path:
        image_url = upload_image(image_path)
        arguments["image_url"] = image_url

    print(f"[fal] Generating video with {model} ...")

    def _on_update(update):
        if hasattr(update, "logs"):
            for log in update.logs:
                print(f"  {log['message']}")
        elif hasattr(update, "status"):
            print(f"  status: {update.status}")

    result = fal_client.subscribe(
        model,
        arguments=arguments,
        with_logs=True,
        on_queue_update=_on_update,
    )

    # fal.ai returns {"video": {"url": "..."}} for video models
    try:
        video_url = result["video"]["url"]
    except (KeyError, TypeError):
        # Some models return {"videos": [{"url": "..."}]}
        try:
            video_url = result["videos"][0]["url"]
        except (KeyError, TypeError, IndexError):
            raise RuntimeError(f"Unexpected fal.ai response structure: {result}")

    print(f"[fal] Video ready: {video_url}")
    return video_url


# ---------------------------------------------------------------------------
# Instagram posting
# ---------------------------------------------------------------------------

def _check_container_status(container_id: str) -> str:
    """Return the status_code of an Instagram media container."""
    resp = requests.get(
        f"{GRAPH_BASE}/{container_id}",
        params={
            "fields": "status_code,status",
            "access_token": INSTAGRAM_ACCESS_TOKEN,
        },
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    return data.get("status_code", "UNKNOWN")


def post_reel(video_url: str, caption: str) -> str:
    """
    Post a video as an Instagram Reel via the Graph API.

    Steps:
      1. Create a media container (async upload)
      2. Poll until FINISHED
      3. Publish the container
    """
    account_url = f"{GRAPH_BASE}/{INSTAGRAM_ACCOUNT_ID}"

    # Step 1 — create container
    print("[instagram] Creating media container ...")
    resp = requests.post(
        f"{account_url}/media",
        params={
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption,
            "access_token": INSTAGRAM_ACCESS_TOKEN,
        },
        timeout=60,
    )
    resp.raise_for_status()
    container_id = resp.json()["id"]
    print(f"[instagram] Container ID: {container_id}")

    # Step 2 — wait for processing (up to ~4 minutes)
    print("[instagram] Waiting for video to process ", end="", flush=True)
    for _ in range(48):
        time.sleep(5)
        status = _check_container_status(container_id)
        print(".", end="", flush=True)
        if status == "FINISHED":
            break
        if status in ("ERROR", "EXPIRED"):
            print()
            raise RuntimeError(f"Instagram container processing failed with status: {status}")
    else:
        print()
        raise TimeoutError("Instagram container processing timed out after 4 minutes")

    print(f" {status}")

    # Step 3 — publish
    print("[instagram] Publishing reel ...")
    pub_resp = requests.post(
        f"{account_url}/media_publish",
        params={
            "creation_id": container_id,
            "access_token": INSTAGRAM_ACCESS_TOKEN,
        },
        timeout=60,
    )
    pub_resp.raise_for_status()
    post_id = pub_resp.json()["id"]
    print(f"[instagram] Reel published! Post ID: {post_id}")
    return post_id


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args():
    parser = argparse.ArgumentParser(
        description="Generate Instagram Reels from your AI influencer using fal.ai Veo3",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--image", "-i",
        help="Path to source image of your AI influencer (optional for text-to-video)",
    )
    parser.add_argument(
        "--prompt", "-p",
        required=True,
        help="Motion/scene description for video generation",
    )
    parser.add_argument(
        "--caption", "-c",
        default="",
        help="Instagram caption (hashtags, text, emojis) for the reel",
    )
    parser.add_argument(
        "--model", "-m",
        default=DEFAULT_MODEL,
        help=f"fal.ai model ID (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate video but do NOT post to Instagram",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    # Validate credentials
    missing = []
    if not FAL_KEY:
        missing.append("FAL_KEY")
    if not args.dry_run:
        if not INSTAGRAM_ACCESS_TOKEN:
            missing.append("INSTAGRAM_ACCESS_TOKEN")
        if not INSTAGRAM_ACCOUNT_ID:
            missing.append("INSTAGRAM_ACCOUNT_ID")
    if missing:
        sys.exit(f"Error: missing environment variables: {', '.join(missing)}\nSee .env.example")

    os.environ["FAL_KEY"] = FAL_KEY  # ensure fal_client picks it up

    # Validate image path if provided
    if args.image and not os.path.isfile(args.image):
        sys.exit(f"Error: image file not found: {args.image}")

    print("=" * 60)
    print("Instagram Reels Generator")
    print("=" * 60)
    print(f"  Model  : {args.model}")
    print(f"  Image  : {args.image or '(text-to-video)'}")
    print(f"  Prompt : {args.prompt}")
    if not args.dry_run:
        print(f"  Account: {INSTAGRAM_ACCOUNT_ID}")
    print("=" * 60)

    # Generate video
    video_url = generate_video(
        prompt=args.prompt,
        model=args.model,
        image_path=args.image,
    )

    if args.dry_run:
        print("\n[dry-run] Skipping Instagram posting.")
        print(f"\nVideo URL:\n  {video_url}")
        return

    # Post to Instagram
    post_id = post_reel(video_url, args.caption)
    print(f"\nDone! Your Reel is live. Post ID: {post_id}")


if __name__ == "__main__":
    main()
