import json
from pathlib import Path

from mettr import _contract as contract

# The repository's copy of the app's resources/sdk-contract.json.
SHARED = json.loads((Path(__file__).parent.parent / "sdk-contract.json").read_text())


def test_the_package_sends_by_the_shared_contract() -> None:
    assert SHARED["endpoint"] == contract.DEFAULT_ENDPOINT
    assert SHARED["paths"] == contract.PATHS
    assert SHARED["limits"] == {
        "batch": contract.BATCH,
        "import_batch": contract.IMPORT_BATCH,
        "subscriptions_batch": contract.SUBSCRIPTIONS_BATCH,
        "props": contract.MAX_PROPS,
        "prop_length": contract.MAX_PROP_LENGTH,
    }
    assert SHARED["subscription"] == {
        "statuses": list(contract.SUBSCRIPTION_STATUSES),
        "intervals": list(contract.SUBSCRIPTION_INTERVALS),
    }
    assert SHARED["proxy"] == {
        "path": contract.PROXY_PATH,
        "max_bytes": contract.PROXY_MAX_BYTES,
        "max_events": contract.PROXY_MAX_EVENTS,
        "types": list(contract.PROXY_TYPES),
        "fields": list(contract.PROXY_FIELDS),
        "script_cache_seconds": contract.SCRIPT_CACHE_SECONDS,
        "script_retry_seconds": contract.SCRIPT_RETRY_SECONDS,
    }
    assert SHARED["timeout_seconds"] == contract.TIMEOUT_SECONDS
    assert SHARED["response_time_sample"] == contract.RESPONSE_TIME_SAMPLE
    assert SHARED["crawler_pattern"] == contract.CRAWLER_PATTERN.pattern
    assert list(contract.CLOUDFLARE) == SHARED["cloudflare"]
    assert SHARED["mcp"]["methods"] == contract.MCP_METHODS
    assert SHARED["mcp"]["props"] == list(contract.MCP_PROPS)
    assert SHARED["mcp"]["outcomes"] == list(contract.MCP_OUTCOMES)
    assert SHARED["mcp"]["error_length"] == contract.MCP_ERROR_LENGTH
    assert SHARED["mcp"]["meta"] == {
        "client_info": contract.MCP_META_CLIENT_INFO,
        "protocol_version": contract.MCP_META_PROTOCOL_VERSION,
    }
    assert SHARED["mcp"]["session_header"] == contract.MCP_SESSION_HEADER


def test_the_user_agent_names_the_packages_version() -> None:
    import re

    from mettr import VERSION

    # tomllib is 3.11's; the package runs on 3.10.
    pyproject = (Path(__file__).parent.parent / "pyproject.toml").read_text()

    assert re.search(r'^version = "([^"]+)"$', pyproject, re.MULTILINE)[1] == VERSION  # type: ignore[index]
