"""Loads config.json (brands + defaults). Single source of truth for config.

Falls back to hardcoded defaults if config.json is missing or unreadable, so the
tool never hard-fails on a config problem.
"""
import copy
import json
import math
import os
import sys

_PACKAGED_CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
_WORKSPACE_CONFIG_PATH = os.path.join(os.environ.get("CONTENT_WIZ_WORKSPACE") or os.getcwd(), "config.json")
_CONFIG_PATH = (os.environ.get("CONTENT_WIZ_CONFIG") or
                (_WORKSPACE_CONFIG_PATH if os.path.isfile(_WORKSPACE_CONFIG_PATH) else _PACKAGED_CONFIG_PATH))

_FALLBACK = {
    "defaults": {
        "audience": "professionals in your target market",
        "wordcount": 1000,
        "llm_provider": "anthropic",
        "llm_model": "claude-sonnet-5",
        "llm_max_tokens": 4096,
        "llm_models": {
            "anthropic": "claude-sonnet-5",
            "gemini": "gemini-2.5-pro",
            "openai": "gpt-5",
        },
    },
    "brands": {},
}


def _validate(data):
    """Validate consumed fields before they can break prompt or provider code."""
    def require(condition, field, expected):
        if not condition:
            raise ValueError(f"{field}: expected {expected}")

    require(isinstance(data, dict), "config", "an object")
    defaults = data.get("defaults", {})
    brands = data.get("brands", {})
    require(isinstance(defaults, dict), "defaults", "an object")
    require(isinstance(brands, dict), "brands", "an object")
    for key in ("audience", "llm_provider", "llm_model"):
        if key in defaults:
            require(isinstance(defaults[key], str) and bool(defaults[key].strip()),
                    f"defaults.{key}", "a nonempty string")
    if "llm_provider" in defaults:
        require(defaults["llm_provider"] in ("anthropic", "gemini", "openai", "local"),
                "defaults.llm_provider", "anthropic, gemini, openai, or local")
    for key in ("wordcount", "llm_max_tokens", "llm_max_retries"):
        if key in defaults:
            minimum = 0 if key == "llm_max_retries" else 1
            require(type(defaults[key]) is int and defaults[key] >= minimum,
                    f"defaults.{key}", f"an integer >= {minimum}")
    models = defaults.get("llm_models", {})
    require(isinstance(models, dict), "defaults.llm_models", "an object")
    for key, value in models.items():
        require(isinstance(value, str) and bool(value.strip()), f"defaults.llm_models.{key}", "a model name")
    prices = defaults.get("llm_pricing", {})
    require(isinstance(prices, dict), "defaults.llm_pricing", "an object")
    for provider, table in prices.items():
        require(isinstance(table, dict), f"defaults.llm_pricing.{provider}", "an object")
        for model, rates in table.items():
            field = f"defaults.llm_pricing.{provider}.{model}"
            require(isinstance(rates, dict), field, "an object with input/output rates")
            for kind in ("input", "output"):
                value = rates.get(kind)
                require(type(value) in (int, float) and math.isfinite(value) and value >= 0,
                        f"{field}.{kind}", "a finite nonnegative number")
    for domain, brand in brands.items():
        field = f"brands.{domain}"
        require(bool(domain.strip()), "brands", "nonempty domain keys")
        require(isinstance(brand, dict), field, "an object")
        for key in ("name", "description", "audience", "hashtag", "market"):
            if key in brand:
                require(isinstance(brand[key], str), f"{field}.{key}", "a string")
        require((brand.get("market", "").strip().lower() or "b2b") in ("b2b", "b2c", "creator"),
                f"{field}.market", "b2b, b2c, or creator")
        author = brand.get("author", {})
        require(isinstance(author, dict), f"{field}.author", "an object")
        for key in ("name", "title"):
            if key in author:
                require(isinstance(author[key], str), f"{field}.author.{key}", "a string")
        facts = brand.get("approved_facts", [])
        require(isinstance(facts, list) and all(isinstance(fact, str) and fact.strip() for fact in facts),
                f"{field}.approved_facts", "a list of nonempty strings")
        overrides = brand.get("platform_audience_overrides", {})
        require(isinstance(overrides, dict), f"{field}.platform_audience_overrides", "an object")
        for platform, audience in overrides.items():
            require(isinstance(audience, str) and bool(audience.strip()),
                    f"{field}.platform_audience_overrides.{platform}", "a nonempty string")


def load():
    try:
        with open(_CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        _validate(data)
    except (OSError, ValueError) as exc:
        print(f"Warning: invalid or unavailable config '{_CONFIG_PATH}': {exc}. Using fallback defaults.",
              file=sys.stderr)
        return copy.deepcopy(_FALLBACK)
    # Merge missing default keys from fallback so callers can rely on all keys.
    # Deep-copy the fallback so callers mutating merged["brands"] (or defaults)
    # never leak into the module-level _FALLBACK dict.
    merged = copy.deepcopy(_FALLBACK)
    for k, v in data.items():
        if k == "defaults":
            merged["defaults"].update(v)
        else:
            merged[k] = v
    return merged


CONFIG = load()
DEFAULTS = CONFIG["defaults"]
BRANDS = CONFIG["brands"]


def _hostname(url):
    """Extract a lowercased hostname from `url`, tolerating scheme-less input.

    `brightpath.example`, `www.brightpath.example`, `https://brightpath.example/x?y=1`, and
    `mailto:foo@brightpath.example` all normalize to `brightpath.example` (www stripped).
    """
    from urllib.parse import urlparse

    if not url:
        return ""
    s = url.strip()
    if "://" not in s and not s.startswith("//"):
        s = "//" + s  # let urlparse treat it as netloc, not path
    host = (urlparse(s).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def brand_for_url(url):
    """Return the brand dict for a URL by matching its hostname against the
    registered brand keys in `config.json`, or None.

    A brand key `brightpath.example` matches hostnames `brightpath.example` and
    `blog.brightpath.example`, but NOT `brightpath.example.attacker.com` or
    `notbrightpath.example` — the previous naive `in` check accepted both, which
    let a lookalike URL borrow a real brand's audience and voice.
    """
    if not url:
        return None
    host = _hostname(url)
    if not host:
        return None
    for domain, brand in BRANDS.items():
        d = domain.strip().lower().lstrip(".")
        if not d:
            continue
        if host == d or host.endswith("." + d):
            return brand
    return None


def market_for_brand(brand):
    """Return the brand's market register ("b2b", "b2c", or "creator").

    Defaults to "b2b" for a missing/empty/whitespace-only field or a falsy
    brand, so every pre-existing brand entry keeps its original voice
    unchanged. Whitespace is stripped so " b2c " resolves to "b2c" instead of
    silently falling back to the b2b voice.
    """
    if not brand:
        return "b2b"
    market = (brand.get("market") or "").strip().lower()
    return market or "b2b"


def audience_for_platform(brand, platform_key=None):
    """Return the effective audience for a brand, honoring an optional
    per-platform override.

    Precedence: `brand["platform_audience_overrides"][platform_key]` (if
    both `platform_key` and a matching override exist) > `brand["audience"]`
    > None (if `brand` is falsy). Backward compatible: a brand entry with no
    `platform_audience_overrides` key behaves exactly as before.

    `platform_key` should be the resolved template key or CLI alias (e.g.
    "livejournal", "devto") - match it against whatever keys you add under
    a brand's `platform_audience_overrides` map in config.json.

    Wired into generate.py's `resolve_audience()`, which passes the
    lowercased `--platform` string (single-run) or CSV `platform` value
    (bulk mode) through as `platform_key`.
    """
    if not brand:
        return None
    overrides = brand.get("platform_audience_overrides") or {}
    if platform_key and platform_key in overrides:
        return overrides[platform_key]
    return brand.get("audience")
