"""
Model + Product Composite

Uses Gemini 2.5 Flash Image to dress a fashion-model image (`model_image`)
in the garment from a product image (`product_image`).

Public API:
    composite_model_with_product(model_image_b64, product_image_b64) -> str

Returns a base64-encoded PNG of the composited image.
"""

import os
import base64
import time

from google import genai
from google.genai import types


# gemini-2.5-flash-image returns FinishReason.NO_IMAGE for multi-image composite
# requests regardless of prompt phrasing — empirically only the Pro Image model
# handles "dress this person in this garment" reliably.
GEMINI_COMPOSITE_MODEL = os.environ.get(
    "GEMINI_COMPOSITE_MODEL", "gemini-3-pro-image-preview"
)
PROJECT_ID = os.environ.get(
    "GOOGLE_CLOUD_PROJECT", "project-ca52e7fa-d4e3-47fa-9df"
)
# Gemini 2.5 image is available on `global` per the Vertex docs.
LOCATION = os.environ.get("GEMINI_COMPOSITE_LOCATION", "global")


COMPOSITE_PROMPT = (
    "Image 1 is a fashion model in neutral pose. Image 2 is a garment. "
    "Dress the model in the garment from image 2. Keep her face, hair, "
    "skin tone, body proportions, and pose unchanged. Plain seamless "
    "white studio background. Photorealistic editorial fashion photo, "
    "no logos, no text."
)


def _get_client() -> genai.Client:
    return genai.Client(vertexai=True, project=PROJECT_ID, location=LOCATION)


def composite_model_with_product(
    model_image_b64: str,
    product_image_b64: str,
) -> str:
    """Place the garment from product_image onto the model in model_image
    using Gemini multi-image edit. Returns base64 PNG of the composite.
    """
    client = _get_client()

    model_bytes = base64.b64decode(model_image_b64)
    product_bytes = base64.b64decode(product_image_b64)

    # Order matters: image 1 = model, image 2 = garment (matches prompt).
    parts = [
        types.Part.from_bytes(data=model_bytes, mime_type="image/png"),
        types.Part.from_bytes(data=product_bytes, mime_type="image/png"),
        types.Part.from_text(text=COMPOSITE_PROMPT)
        if hasattr(types.Part, "from_text")
        else types.Part(text=COMPOSITE_PROMPT),
    ]

    backoffs = [5, 10, 15]
    last_err = None
    response = None
    for attempt in range(3):
        try:
            response = client.models.generate_content(
                model=GEMINI_COMPOSITE_MODEL,
                contents=parts,
                config=types.GenerateContentConfig(
                    response_modalities=["image"],
                    # Force a portrait 9:16 output so the downstream video
                    # (also 9:16 on Grok) doesn't have to stretch a square
                    # composite into widescreen.
                    image_config=types.ImageConfig(aspect_ratio="9:16"),
                    temperature=0.5,
                ),
            )
            break
        except Exception as e:
            last_err = e
            msg = str(e)
            if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                wait = backoffs[attempt] if attempt < len(backoffs) else 15
                print(
                    f"[ModelComposite] Rate limited (attempt {attempt + 1}/3), "
                    f"sleeping {wait}s..."
                )
                time.sleep(wait)
                continue
            raise

    if response is None:
        raise RuntimeError(
            f"Gemini composite failed after retries: {last_err}"
        )

    # Locate the inline image part in the response.
    composite_bytes = None
    try:
        candidates = getattr(response, "candidates", None) or []
        for cand in candidates:
            content = getattr(cand, "content", None)
            if not content:
                continue
            for part in getattr(content, "parts", []) or []:
                inline = getattr(part, "inline_data", None)
                if inline and getattr(inline, "data", None):
                    mime = getattr(inline, "mime_type", "") or ""
                    if mime.startswith("image/"):
                        composite_bytes = inline.data
                        break
            if composite_bytes:
                break
    except Exception:
        composite_bytes = None

    # Some SDK versions expose a top-level `parts` shortcut.
    if composite_bytes is None:
        for part in getattr(response, "parts", []) or []:
            inline = getattr(part, "inline_data", None)
            if inline and getattr(inline, "data", None):
                mime = getattr(inline, "mime_type", "") or ""
                if mime.startswith("image/"):
                    composite_bytes = inline.data
                    break

    if composite_bytes is None:
        raise ValueError("Gemini did not return a composited image")

    return base64.b64encode(composite_bytes).decode("utf-8")
