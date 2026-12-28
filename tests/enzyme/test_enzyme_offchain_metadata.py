"""Test Enzyme app-profile collection without inferred fallback copy."""

import pytest
from eth_typing import HexAddress

from eth_defi.enzyme import offchain_metadata
from eth_defi.enzyme.offchain_metadata import (
    ENZYME_APP_GRAPHQL_URL,
    EnzymeVaultMetadata,
    create_enzyme_vault_link,
    fetch_enzyme_app_vault_metadata_batch,
    load_enzyme_blue_vault_metadata,
    load_enzyme_vault_metadata_cache,
    parse_enzyme_app_vault_metadata,
    write_enzyme_vault_metadata_cache,
)
from eth_defi.vault.base import VaultSpec

VAULT_ADDRESS = "0x000000000000000000000000000000000000bEEF"
BLUE_SPEC = VaultSpec(1, VAULT_ADDRESS)
BLUE_METADATA_KEY = (BLUE_SPEC.chain_id, HexAddress(BLUE_SPEC.vault_address.lower()))


def test_load_enzyme_blue_metadata_reads_cached_profile_fields(monkeypatch) -> None:
    """Read the exact successful app-profile response from the cache."""

    monkeypatch.setattr(
        offchain_metadata,
        "_cached_enzyme_vault_metadata",
        {BLUE_METADATA_KEY: EnzymeVaultMetadata(short_description="Official tagline", description="Official strategy narrative.")},
    )

    assert load_enzyme_blue_vault_metadata(*BLUE_METADATA_KEY) == EnzymeVaultMetadata(
        short_description="Official tagline",
        description="Official strategy narrative.",
    )


@pytest.mark.parametrize(
    ("chain_id", "network"),
    [(1, "ethereum"), (42161, "arbitrum")],
)
def test_enzyme_vault_link_uses_address_and_network(chain_id: int, network: str) -> None:
    """Create one canonical direct URL format for Blue and Onyx adapters."""

    assert create_enzyme_vault_link(chain_id, VAULT_ADDRESS) == f"https://app.enzyme.finance/vault/0x000000000000000000000000000000000000bEEF?network={network}"


def test_enzyme_vault_link_rejects_unsupported_network() -> None:
    """Fail explicitly instead of publishing a malformed unknown-chain URL."""

    with pytest.raises(ValueError, match="Unsupported Enzyme chain"):
        create_enzyme_vault_link(999_999, VAULT_ADDRESS)


def test_parse_enzyme_app_vault_metadata_preserves_contact_fields() -> None:
    """Keep app manager fields distinct from the vault strategy copy."""

    metadata = parse_enzyme_app_vault_metadata(
        {
            "data": {
                "vaultProfile": {
                    "tagline": "  Delta-neutral ETH strategy  ",
                    "description": "  Trades ETH spot and derivatives.  ",
                    "managerDescription": "A manager biography, not vault product copy.",
                    "contactInfo": "  Contact the team through Discord.  ",
                    "email": "  team@example.com  ",
                    "telegram": " @delta_team ",
                    "twitter": "@delta_finance",
                    "websiteUrl": "https://delta.example.com",
                },
            },
        }
    )

    assert metadata.short_description == "Delta-neutral ETH strategy"
    assert metadata.description == "Trades ETH spot and derivatives."
    assert metadata.manager_description == "A manager biography, not vault product copy."
    assert metadata.contact_info == "Contact the team through Discord."
    assert metadata.contact_email == "team@example.com"
    assert metadata.telegram == "delta_team"
    assert metadata.twitter == "delta_finance"
    assert metadata.website_url == "https://delta.example.com"
    assert metadata.manager_name == "delta_finance"


def test_fetch_enzyme_app_vault_metadata_batch_uses_graphql_aliases() -> None:
    """Collect multiple page-equivalent profile reads in one HTTP request."""

    requests = []

    class Response:
        """Minimal successful multi-profile app response."""

        def raise_for_status(self) -> None:
            """Act as a successful HTTP response."""

        def json(self) -> dict[str, object]:  # noqa: PLR6301 - Matches the requests response interface.
            """Return two independent app profile values."""

            return {"data": {"profile0": {"twitter": "first_manager"}, "profile1": {"websiteUrl": "https://second.example"}}}

    class Session:
        """Record the request made by the batch collector."""

        def post(self, *args, **kwargs) -> Response:  # noqa: PLR6301 - Matches the requests session interface.
            """Capture request details and return fixture response."""

            requests.append((args, kwargs))
            return Response()

    second_address = "0x000000000000000000000000000000000000c0Fe"
    metadata = fetch_enzyme_app_vault_metadata_batch(
        Session(),
        shares_addresses=[VAULT_ADDRESS, second_address],
        timeout=20,
    )

    assert metadata == {
        HexAddress(VAULT_ADDRESS.lower()): EnzymeVaultMetadata(twitter="first_manager", manager_name="first_manager"),
        HexAddress(second_address.lower()): EnzymeVaultMetadata(website_url="https://second.example", manager_name="second.example"),
    }
    args, kwargs = requests[0]
    assert args == (ENZYME_APP_GRAPHQL_URL,)
    assert kwargs["json"]["operationName"] == "VaultProfiles"
    assert kwargs["json"]["variables"] == {
        "vaultAddress0": "0x000000000000000000000000000000000000bEEF",
        "vaultAddress1": "0x000000000000000000000000000000000000c0Fe",
    }
    assert "profile0: vaultProfile(vaultAddress: $vaultAddress0)" in kwargs["json"]["query"]
    assert "profile1: vaultProfile(vaultAddress: $vaultAddress1)" in kwargs["json"]["query"]


@pytest.mark.parametrize(
    ("profile", "expected_manager_name"),
    [
        ({"telegram": "alpha_telegram", "websiteUrl": "https://alpha.example"}, "alpha_telegram"),
        ({"email": "alpha-team@example.com", "websiteUrl": "https://alpha.example"}, "alpha-team"),
        ({"email": "info@example.com", "websiteUrl": "https://alpha.example"}, "alpha.example"),
        ({"websiteUrl": "https://alpha.example/path"}, "alpha.example"),
        ({"twitter": "https://x.com/alpha_manager", "websiteUrl": "https://wrong.example"}, "alpha_manager"),
        ({"websiteUrl": "https://discord.gg/manager-community"}, None),
    ],
)
def test_parse_enzyme_app_vault_metadata_derives_manager_identifier(profile: dict[str, str], expected_manager_name: str | None) -> None:
    """Prefer a public identifier and fall back to the configured website domain."""

    metadata = parse_enzyme_app_vault_metadata({"data": {"vaultProfile": profile}})

    assert metadata.manager_name == expected_manager_name


def test_fetch_enzyme_app_vault_metadata_batch_rejects_graphql_errors() -> None:
    """Stop a migration batch before an app error can clear cached metadata."""

    class Response:
        """Minimal failed GraphQL response."""

        def raise_for_status(self) -> None:
            """Act as a successful HTTP transport response."""

        def json(self) -> dict[str, object]:  # noqa: PLR6301 - Matches the requests response interface.
            """Return one GraphQL execution error."""

            return {"errors": [{"message": "too many aliases"}]}

    class Session:
        """Return the failed GraphQL response."""

        def post(self, *_args, **_kwargs) -> Response:  # noqa: PLR6301 - Matches the requests session interface.
            """Return the test response."""

            return Response()

    with pytest.raises(ValueError, match="too many aliases"):
        fetch_enzyme_app_vault_metadata_batch(Session(), shares_addresses=[VAULT_ADDRESS], timeout=20)


def test_fetch_enzyme_app_vault_metadata_batch_rejects_missing_aliases() -> None:
    """Treat an incomplete GraphQL reply as a failed batch, not empty metadata."""

    class Response:
        """Minimal incomplete GraphQL response."""

        def raise_for_status(self) -> None:
            """Act as a successful HTTP transport response."""

        def json(self) -> dict[str, object]:  # noqa: PLR6301 - Matches the requests response interface.
            """Return no alias values and no execution errors."""

            return {"data": {}}

    class Session:
        """Return the incomplete GraphQL response."""

        def post(self, *_args, **_kwargs) -> Response:  # noqa: PLR6301 - Matches the requests session interface.
            """Return the test response."""

            return Response()

    with pytest.raises(ValueError, match="omitted aliases: profile0"):
        fetch_enzyme_app_vault_metadata_batch(Session(), shares_addresses=[VAULT_ADDRESS], timeout=20)


def test_fetch_enzyme_app_vault_metadata_batch_rejects_more_than_five_aliases() -> None:
    """Reject a request the Enzyme app would refuse before opening a connection."""

    with pytest.raises(ValueError, match="must not exceed 5"):
        fetch_enzyme_app_vault_metadata_batch(
            None,  # type: ignore[arg-type]  # Query-size validation happens before the session is used.
            shares_addresses=[VAULT_ADDRESS] * 6,
            timeout=20,
        )


def test_enzyme_metadata_cache_round_trip_retains_empty_api_reply(tmp_path) -> None:
    """Keep a valid empty reply distinct from an absent or broken cache entry."""

    cache_path = tmp_path / "enzyme-vault-metadata.json"
    metadata = {
        (1, VAULT_ADDRESS.lower()): EnzymeVaultMetadata(short_description="Income", description="Income strategy"),
        (137, "0x000000000000000000000000000000000000c0fe"): EnzymeVaultMetadata(),
    }

    write_enzyme_vault_metadata_cache(metadata, cache_path)
    loaded = load_enzyme_vault_metadata_cache(cache_path)

    assert loaded == metadata


def test_enzyme_metadata_cache_keeps_version_one_descriptions_until_refresh(tmp_path) -> None:
    """Keep existing descriptions readable while the contact migration catches up."""

    cache_path = tmp_path / "enzyme-vault-metadata.json"
    cache_path.write_text('{"version": 1, "vaults": [{"chain_id": 1, "address": "0x000000000000000000000000000000000000bEEF", "short_description": "Existing tagline", "description": "Existing description", "manager_name": null}]}')

    assert load_enzyme_vault_metadata_cache(cache_path) == {BLUE_METADATA_KEY: EnzymeVaultMetadata(short_description="Existing tagline", description="Existing description")}
    assert load_enzyme_vault_metadata_cache(cache_path, minimum_version=2) == {}


def test_enzyme_metadata_cache_recalculates_stale_community_manager_name(tmp_path) -> None:
    """Do not retain a cached Discord hostname as a manager identity."""

    cache_path = tmp_path / "enzyme-vault-metadata.json"
    cache_path.write_text('{"version": 2, "vaults": [{"chain_id": 1, "address": "0x000000000000000000000000000000000000bEEF", "website_url": "https://discord.gg/manager-community", "manager_name": "discord.gg"}]}')

    assert load_enzyme_vault_metadata_cache(cache_path) == {BLUE_METADATA_KEY: EnzymeVaultMetadata(website_url="https://discord.gg/manager-community")}


def test_parse_enzyme_app_vault_metadata_discards_invalid_social_urls() -> None:
    """Do not publish an unrelated link as a manager social identifier."""

    metadata = parse_enzyme_app_vault_metadata(
        {
            "data": {
                "vaultProfile": {
                    "twitter": "https://linkedin.com/in/manager",
                    "telegram": "https://t.me/manager",
                    "websiteUrl": "www.manager.example/path",
                },
            },
        }
    )

    assert metadata.twitter is None
    assert metadata.telegram == "manager"
    assert metadata.website_url == "https://www.manager.example/path"
    assert metadata.manager_name == "manager"


def test_parse_enzyme_app_vault_metadata_discards_x_internal_routes() -> None:
    """Do not mistake an X login route for a public manager handle."""

    metadata = parse_enzyme_app_vault_metadata({"data": {"vaultProfile": {"twitter": "https://x.com/i/flow/login", "websiteUrl": "https://manager.example"}}})

    assert metadata.twitter is None
    assert metadata.manager_name == "manager.example"
