"""
TrendSync Video Generation Service
Generates product advertisement videos using Fal API (fal-ai/veo3/fast/image-to-video).
Port 8001.
"""

import os
import time
import base64
import tempfile
import subprocess
import uuid
import logging
import shutil
from typing import Any, Dict, List, Optional

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(__file__), "../../.env"))
except Exception:
    pass

import requests
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

try:
    from google.cloud import storage  # type: ignore
    _GCS_AVAILABLE = True
except Exception:
    storage = None  # type: ignore
    _GCS_AVAILABLE = False

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT", "project-ca52e7fa-d4e3-47fa-9df")
BUCKET_NAME = os.environ.get("GCS_BUCKET", "trendsync-brand-factory-media")
# GCS may live in a different GCP project / SA than Vertex.
GCS_PROJECT = os.environ.get("GCS_PROJECT", PROJECT_ID)
GCS_CREDENTIALS_PATH = os.environ.get("GCS_CREDENTIALS")

FAL_KEY = os.environ.get("FAL_KEY", "")
FAL_VIDEO_MODEL = os.environ.get("FAL_VIDEO_MODEL", "fal-ai/veo3/fast/image-to-video")
FAL_QUEUE_BASE = "https://queue.fal.run"
FAL_SUBMIT_URL = f"{FAL_QUEUE_BASE}/{FAL_VIDEO_MODEL}"

# Polling config
POLL_INTERVAL_SECONDS = 3
MAX_POLL_SECONDS = 5 * 60  # 5 minutes per scene

DEFAULT_NEGATIVE_PROMPT = (
    "logos, watermarks, text overlays, low quality, blurry, "
    "distorted, ugly, deformed, noisy, grainy"
)

GLOBAL_STYLE_PROMPT = (
    "High-quality 3D product visualization with cinematic lighting. "
    "Professional commercial video quality. Clean, polished aesthetic. "
    "Smooth camera movement. Accurate color reproduction. "
    "Product must match the provided reference image EXACTLY across ALL scenes. "
    "Maintain identical product appearance, colors, materials, and proportions."
)

GLOBAL_VOICE_PROMPT = (
    "Use a professional, confident narrator voice. "
    "Tone: sophisticated, modern, aspirational. "
    "Clear articulation, smooth delivery. "
    "Consistent voice across all scenes."
)

# --------------------------------------------------------------------------
# FastAPI
# --------------------------------------------------------------------------

app = FastAPI(title="TrendSync Video Generation Service")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# --------------------------------------------------------------------------
# Models
# --------------------------------------------------------------------------

class AdScene(BaseModel):
    prompt: str
    dialogue: Optional[str] = None
    interaction: Optional[bool] = False


class GenerateAdRequest(BaseModel):
    scenes: List[AdScene]
    duration_seconds: int = 8
    aspect_ratio: str = "16:9"
    generate_audio: bool = True
    style_reference_image_base64: Optional[str] = None


class GenerateAdResponse(BaseModel):
    stitched_video_url: Optional[str] = None
    stitched_video_base64: Optional[str] = None
    scene_video_urls: List[str] = []


# --------------------------------------------------------------------------
# Utilities
# --------------------------------------------------------------------------

def get_public_url(bucket_name: str, blob_name: str) -> str:
    """Return a public HTTPS URL for the blob (bucket must allow public reads)."""
    return f"https://storage.googleapis.com/{bucket_name}/{blob_name}"


def upload_to_gcs(local_path: str, object_name: str) -> str:
    if not _GCS_AVAILABLE:
        raise RuntimeError("google-cloud-storage not installed")
    # Prefer GCS-specific credentials (different SA / project than Vertex).
    creds_path = GCS_CREDENTIALS_PATH or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if creds_path and os.path.exists(creds_path):
        from google.oauth2 import service_account
        credentials = service_account.Credentials.from_service_account_file(creds_path)
        client = storage.Client(project=GCS_PROJECT, credentials=credentials)
    else:
        client = storage.Client(project=GCS_PROJECT)
    bucket = client.bucket(BUCKET_NAME)
    blob = bucket.blob(object_name)
    blob.upload_from_filename(local_path)
    return f"gs://{BUCKET_NAME}/{object_name}"


FFMPEG_PATH = os.environ.get(
    "FFMPEG_PATH",
    shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg",
)


def stitch_videos(video_paths: List[str], output_path: str) -> None:
    """FFmpeg concat-demuxer stitch (assumes uniform codec/container)."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
        concat_file = f.name
        for path in video_paths:
            f.write(f"file '{path}'\n")

    cmd = [
        FFMPEG_PATH, "-y", "-f", "concat", "-safe", "0",
        "-i", concat_file, "-c", "copy", output_path,
    ]
    subprocess.run(cmd, check=True)
    os.remove(concat_file)


def build_prompt(scene_prompt: str, dialogue: Optional[str]) -> str:
    parts = [scene_prompt, f"Global style: {GLOBAL_STYLE_PROMPT}"]
    if dialogue:
        parts.append(f'Spoken voiceover: "{dialogue}"')
        parts.append(f"Voice style: {GLOBAL_VOICE_PROMPT}")
    parts.append(f"Avoid: {DEFAULT_NEGATIVE_PROMPT}")
    return "\n".join(parts)


def _fal_headers() -> Dict[str, str]:
    if not FAL_KEY:
        raise HTTPException(
            status_code=500,
            detail="FAL_KEY environment variable is not set",
        )
    return {
        "Authorization": f"Key {FAL_KEY}",
        "Content-Type": "application/json",
    }


def _is_grok_model(model: str) -> bool:
    """Different Fal models have slightly different request schemas."""
    return "grok-imagine-video" in model.lower()


def _build_data_url(image_base64: str) -> str:
    """Wrap base64 image as a data URL acceptable by Fal."""
    cleaned = image_base64
    if cleaned.startswith("data:"):
        try:
            cleaned = cleaned.split(",", 1)[1]
        except Exception:
            pass
    return f"data:image/jpeg;base64,{cleaned}"


def _fal_build_payload(
    prompt: str,
    image_data_url: str,
    duration_seconds: int,
    aspect_ratio: str,
    generate_audio: bool,
) -> Dict[str, Any]:
    """Per-model payload shape. Grok and Veo3 differ on duration type
    (int vs '8s' string), audio support, and resolution."""
    seconds = max(1, int(duration_seconds))
    if _is_grok_model(FAL_VIDEO_MODEL):
        # xai/grok-imagine-video/image-to-video — int seconds, no audio,
        # explicit resolution. Aspect "auto" or one of the supported enums.
        return {
            "prompt": prompt,
            "image_url": image_data_url,
            "duration": seconds,
            "aspect_ratio": aspect_ratio,
            "resolution": "720p",
        }
    # Default: fal-ai/veo3/* image-to-video — string '8s' duration + audio.
    return {
        "prompt": prompt,
        "image_url": image_data_url,
        "duration": f"{seconds}s",
        "aspect_ratio": aspect_ratio,
        "generate_audio": generate_audio,
    }


def _fal_generate_scene_video(
    scene_index: int,
    total_scenes: int,
    prompt: str,
    image_data_url: Optional[str],
    duration_seconds: int,
    aspect_ratio: str,
    generate_audio: bool,
) -> bytes:
    """Submit a scene to Fal queue, poll until done, return raw mp4 bytes."""

    if not image_data_url:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Scene {scene_index + 1}: {FAL_VIDEO_MODEL} image-to-video requires "
                "style_reference_image_base64 (used as the starting frame)."
            ),
        )

    submit_payload = _fal_build_payload(
        prompt, image_data_url, duration_seconds, aspect_ratio, generate_audio
    )

    print(
        f"[FalVideo] scene {scene_index + 1}/{total_scenes} submitting to {FAL_VIDEO_MODEL} "
        f"(aspect={aspect_ratio}, duration={submit_payload.get('duration')}, audio={submit_payload.get('generate_audio', 'n/a')})"
    )

    submit_resp = requests.post(
        FAL_SUBMIT_URL,
        json=submit_payload,
        headers=_fal_headers(),
        timeout=60,
    )
    if submit_resp.status_code >= 400:
        raise HTTPException(
            status_code=502,
            detail=(
                f"Scene {scene_index + 1}: Fal submit failed "
                f"({submit_resp.status_code}): {submit_resp.text[:500]}"
            ),
        )

    submit_json = submit_resp.json()
    request_id = submit_json.get("request_id")
    status_url = submit_json.get("status_url")
    response_url = submit_json.get("response_url")

    if not status_url or not response_url:
        raise HTTPException(
            status_code=502,
            detail=(
                f"Scene {scene_index + 1}: Fal submit response missing status_url / response_url: "
                f"{submit_json}"
            ),
        )

    print(f"[FalVideo] scene {scene_index + 1}/{total_scenes} queued request_id={request_id}")

    # Poll until COMPLETED
    deadline = time.time() + MAX_POLL_SECONDS
    last_status: Optional[str] = None
    while time.time() < deadline:
        time.sleep(POLL_INTERVAL_SECONDS)
        status_resp = requests.get(status_url, headers=_fal_headers(), timeout=30)
        if status_resp.status_code >= 400:
            raise HTTPException(
                status_code=502,
                detail=(
                    f"Scene {scene_index + 1}: Fal status poll failed "
                    f"({status_resp.status_code}): {status_resp.text[:500]}"
                ),
            )
        status_json = status_resp.json()
        status = (status_json.get("status") or "").upper()
        if status != last_status:
            print(f"[FalVideo] scene {scene_index + 1}/{total_scenes} status={status}")
            last_status = status

        if status == "COMPLETED":
            break
        if status in {"FAILED", "ERROR", "CANCELED", "CANCELLED"}:
            raise HTTPException(
                status_code=502,
                detail=(
                    f"Scene {scene_index + 1}: Fal job ended with status={status}: "
                    f"{str(status_json)[:500]}"
                ),
            )
    else:
        raise HTTPException(
            status_code=504,
            detail=f"Scene {scene_index + 1}: Fal job timed out after {MAX_POLL_SECONDS}s",
        )

    # Fetch final result
    result_resp = requests.get(response_url, headers=_fal_headers(), timeout=60)
    if result_resp.status_code >= 400:
        raise HTTPException(
            status_code=502,
            detail=(
                f"Scene {scene_index + 1}: Fal result fetch failed "
                f"({result_resp.status_code}): {result_resp.text[:500]}"
            ),
        )

    result_json = result_resp.json()
    video_obj = result_json.get("video") or {}
    video_url = video_obj.get("url")
    if not video_url:
        raise HTTPException(
            status_code=502,
            detail=(
                f"Scene {scene_index + 1}: Fal result missing video.url: "
                f"{str(result_json)[:500]}"
            ),
        )

    print(f"[FalVideo] scene {scene_index + 1}/{total_scenes} downloading {video_url}")
    download_resp = requests.get(video_url, timeout=300)
    if download_resp.status_code >= 400:
        raise HTTPException(
            status_code=502,
            detail=(
                f"Scene {scene_index + 1}: Fal video download failed "
                f"({download_resp.status_code})"
            ),
        )

    return download_resp.content


# --------------------------------------------------------------------------
# Generate Ad Endpoint
# --------------------------------------------------------------------------

@app.post("/generate-ad", response_model=GenerateAdResponse)
async def generate_ad(req: GenerateAdRequest) -> Dict[str, Any]:
    """Generate a multi-scene advertisement video using Fal API."""

    logger.info(f"[FalVideo] Generating ad with {len(req.scenes)} scenes")

    if len(req.scenes) <= 0:
        raise HTTPException(status_code=400, detail="At least 1 scene required.")

    ad_id = f"ad_{int(time.time())}_{uuid.uuid4().hex[:8]}"
    local_video_files: List[str] = []

    # Build the data-URL for the reference image once
    image_data_url: Optional[str] = None
    if req.style_reference_image_base64:
        image_data_url = _build_data_url(req.style_reference_image_base64)
        logger.info("[FalVideo] Loaded product reference image as data URL")

    try:
        for idx, scene in enumerate(req.scenes):
            print(f"[FalVideo] scene {idx + 1}/{len(req.scenes)} starting")
            final_prompt = build_prompt(scene.prompt, scene.dialogue)

            video_bytes = _fal_generate_scene_video(
                scene_index=idx,
                total_scenes=len(req.scenes),
                prompt=final_prompt,
                image_data_url=image_data_url,
                duration_seconds=req.duration_seconds,
                aspect_ratio=req.aspect_ratio,
                generate_audio=req.generate_audio,
            )

            local_path = tempfile.mktemp(suffix=f"_scene_{idx}.mp4")
            with open(local_path, "wb") as f:
                f.write(video_bytes)
            local_video_files.append(local_path)
            print(f"[FalVideo] scene {idx + 1}/{len(req.scenes)} saved -> {local_path}")

        # Stitch if multiple scenes, otherwise use the single scene file
        if len(local_video_files) > 1:
            stitched_path = tempfile.mktemp(suffix="_ad.mp4")
            print(f"[FalVideo] stitching {len(local_video_files)} scenes -> {stitched_path}")
            stitch_videos(local_video_files, stitched_path)
        else:
            stitched_path = local_video_files[0]

        # Try GCS upload, fallback to base64
        stitched_url: Optional[str] = None
        stitched_b64: Optional[str] = None
        try:
            stitched_obj = f"ads/{ad_id}/ad.mp4"
            upload_to_gcs(stitched_path, stitched_obj)
            stitched_url = get_public_url(BUCKET_NAME, stitched_obj)
            print(f"[FalVideo] uploaded stitched video to GCS: {stitched_url}")
        except Exception as e:
            logger.warning(f"[FalVideo] GCS upload failed ({e}), returning base64")
            with open(stitched_path, "rb") as f:
                stitched_b64 = base64.b64encode(f.read()).decode("utf-8")

        return {
            "stitched_video_url": stitched_url,
            "stitched_video_base64": stitched_b64,
            "scene_video_urls": [],
        }

    finally:
        # Cleanup temp files
        for p in local_video_files:
            try:
                if os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass
        if len(local_video_files) > 1:
            try:
                # stitched_path is only distinct when there are multiple scenes
                if "stitched_path" in locals() and os.path.exists(stitched_path):  # type: ignore[name-defined]
                    os.remove(stitched_path)  # type: ignore[name-defined]
            except Exception:
                pass


@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "service": "video-gen-service",
        "model": FAL_VIDEO_MODEL,
        "provider": "fal",
    }
