"""Pin a tool-free local request to one owner-selected generation endpoint."""
import os

import httpx

from .clients import GatewayFailure


async def select(gateway, *, vision=False, legacy_project=False, strict_proxy=False):
    """Refresh endpoint evidence before each request. Never search for a fallback."""
    project = getattr(gateway, "project", None)
    quick = project == "gateway"
    if legacy_project and not quick and project != "strata":
        raise GatewayFailure("local_model_required")
    alias = os.getenv("MIAO_QUICK_MODEL", "").strip() if quick else "qwen4"
    if not alias:
        raise GatewayFailure("local_model_required")
    try:
        catalog = await gateway.info("models")
    except httpx.HTTPError as exc:
        raise GatewayFailure("not_connected") from exc
    spec = catalog.get(alias) if isinstance(catalog, dict) else None
    if not isinstance(spec, dict):
        raise GatewayFailure("local_model_required")
    if quick:
        valid = (spec.get("local_endpoint") is True and spec.get("via_proxy") is False
                 and spec.get("operation") == "generation")
    else:
        # Older Strata-only library and scene catalogs did not publish endpoint flags.
        valid = (spec.get("local_strata") is True and spec.get("local_endpoint", legacy_project) is True
                 and spec.get("via_proxy", None if strict_proxy else False) is False)
    if not valid or (vision and "image" not in spec.get("input_modalities", [])):
        raise GatewayFailure("local_model_required")
    return alias, spec


async def preflight(gateway, alias, request_id, messages):
    quote = await gateway.measure(request_id, "model:" + alias, messages, [], local_only=True)
    if quote["model"] != alias or quote["input_tokens"] + quote["max_output_tokens"] > quote["window_tokens"]:
        raise GatewayFailure("context_limit")
