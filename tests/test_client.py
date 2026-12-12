# coding: utf-8
"""Test OnedataFileRESTClient methods."""

import json
import os
import random
import time
import warnings
from contextlib import contextmanager
from typing import get_args
from urllib.parse import parse_qs, urlparse

import pytest
import requests
from packaging.version import Version  # type: ignore

from onedatafilerestclient import OnedataFileRESTClient, OnedataRESTError
from onedatafilerestclient.errors import (
    NoAvailableProviderForSpaceError,
    ReadonlyTokenError,
    SpaceNotFoundError,
)
from onedatafilerestclient.file_attributes import (
    _SNAKE_CASE_BASIC_FILE_ATTR_KEYS,
    BasicFileAttrKey,
)

from . import (
    PROVIDER_KRK_DOMAIN,
    PROVIDER_PAR_DOMAIN,
    SPACE_KRK_PAR_NAME,
    SPACE_NO_SUPPORT_NAME,
    SPACE_PAR_NAME,
    ZONE_DOMAIN,
)
from .utils import random_bytes, random_int, random_path, random_str


@pytest.fixture(name="client_verifying_ssl")
def fixture_client_verifying_ssl(onezone_ip, onezone_admin_token):
    """Create OnedataFileRESTClient instance."""
    return OnedataFileRESTClient(onezone_ip, onezone_admin_token, verify_ssl=True)


@pytest.fixture(name="client")
def fixture_client(onezone_ip, onezone_admin_token):
    """Create OnedataFileRESTClient instance."""
    return OnedataFileRESTClient(onezone_ip, onezone_admin_token, verify_ssl=False)


@pytest.fixture(name="client_ro")
def fixture_client_ro(onezone_ip, onezone_readonly_token):
    """Create readonly OnedataFileRESTClient instance."""
    return OnedataFileRESTClient(onezone_ip, onezone_readonly_token, verify_ssl=False)


@pytest.fixture(name="client_krakow")
def fixture_client_krakow(onezone_ip, onezone_admin_token):
    """Create OnedataFileRESTClient instance bound to 'krakow' provider."""
    return OnedataFileRESTClient(
        onezone_ip, onezone_admin_token, [PROVIDER_KRK_DOMAIN], verify_ssl=False
    )


@pytest.fixture(name="client_ro_krakow")
def fixture_client_ro_krakow(onezone_ip, onezone_readonly_token):
    """Create readonly OnedataFileRESTClient instance bound to 'krakow'."""
    return OnedataFileRESTClient(
        onezone_ip, onezone_readonly_token, [PROVIDER_KRK_DOMAIN], verify_ssl=False
    )


@pytest.fixture(name="client_paris")
def fixture_client_paris(onezone_ip, onezone_admin_token):
    """Create OnedataFileRESTClient instance bound to 'krakow' provider."""
    return OnedataFileRESTClient(
        onezone_ip, onezone_admin_token, [PROVIDER_PAR_DOMAIN], verify_ssl=False
    )


def test_ssl_verification(client_verifying_ssl: OnedataFileRESTClient):
    """Test 'OnedataFileRESTClient' respects 'verify_ssl' flag."""
    with pytest.raises(requests.exceptions.SSLError):
        assert client_verifying_ssl.list_spaces()


def test_list_spaces(client: OnedataFileRESTClient):
    """Test 'list_spaces' method.

    Test listing user spaces and proper handling of duplicate space names
    (the space with no support is duplicated, see the test_env_config.yaml)
    """
    token_scope = client.get_token_scope()
    space_registry = token_scope["dataAccessScope"]["spaces"]

    exp_space_list = []
    for space_id, space_details in space_registry.items():
        space_specifier = space_details["name"]
        if space_specifier == SPACE_NO_SUPPORT_NAME:
            space_specifier = _pack_space_fqn(space_specifier, space_id)

        exp_space_list.append(space_specifier)

    exp_space_list.sort()

    assert exp_space_list == sorted(client.list_spaces())


def test_get_space_id(onezone_ip, onezone_admin_token):
    """Test 'get_space_id' method."""
    client = OnedataFileRESTClient(
        onezone_ip, onezone_admin_token, [PROVIDER_KRK_DOMAIN], verify_ssl=False
    )
    client._oz_client._space_id_cache_size_limit = 2  # pylint: disable=W0212

    space_par_id = client.get_space_id(SPACE_PAR_NAME)

    # space_fqn resolution should not be cached
    space_par_fqn = _pack_space_fqn(SPACE_PAR_NAME, space_par_id)
    assert client.get_space_id(space_par_fqn) == space_par_id

    space_par_new_name = random_str()
    _rename_space(onezone_admin_token, space_par_id, space_par_new_name)

    try:
        # changes should not be reflected automatically since token is cached
        time.sleep(1)
        assert space_par_id == client.get_space_id(SPACE_PAR_NAME)
        with pytest.raises(SpaceNotFoundError):
            client.get_space_id(space_par_new_name)

        # but after cache expires the changes should be reflected
        time.sleep(3)
        with pytest.raises(SpaceNotFoundError):
            client.get_space_id(SPACE_PAR_NAME)

        assert space_par_id == client.get_space_id(space_par_new_name)

        # using fqn returns id from fqn so no resolution is made and old name
        # still works
        assert client.get_space_id(space_par_fqn) == space_par_id
    finally:
        _rename_space(onezone_admin_token, space_par_id, SPACE_PAR_NAME)
        time.sleep(3)


def test_space_alternative_fqn(onezone_ip, onezone_admin_token):
    """Test 'get_space_id' method."""
    alt_space_fqn_separators = ["__at__", "-.-", "<>"]
    client = OnedataFileRESTClient(
        onezone_ip,
        onezone_admin_token,
        [PROVIDER_KRK_DOMAIN],
        alt_space_fqn_separators=alt_space_fqn_separators,
        verify_ssl=False,
    )

    space_krk_par_id = client.get_space_id(SPACE_KRK_PAR_NAME)
    space_krk_par_file_id = client.get_file_id(SPACE_KRK_PAR_NAME)

    for separator in alt_space_fqn_separators:
        space_krk_par_fqn = f"{SPACE_KRK_PAR_NAME}{separator}{space_krk_par_id}"
        assert client.get_space_id(space_krk_par_fqn) == space_krk_par_id
        assert client.get_file_id(space_krk_par_fqn) == space_krk_par_file_id

    invalid_space_fqn = f"{SPACE_KRK_PAR_NAME}#{space_krk_par_id}"
    with pytest.raises(SpaceNotFoundError):
        client.get_space_id(invalid_space_fqn)


def test_provider_selector(
    onezone_ip, onezone_admin_token, client_krakow, client_paris
):
    """Test provider fallback on connection error."""
    providers = [PROVIDER_KRK_DOMAIN, PROVIDER_PAR_DOMAIN]
    random.shuffle(providers)
    first_choice_provider, second_choice_provider = providers

    client = OnedataFileRESTClient(
        onezone_ip,
        onezone_admin_token,
        [_random_provider_specifier(first_choice_provider)],
        verify_ssl=False,
    )

    # pylint: disable=W0212
    client._provider_selector._graylist_time_limit_ns = 1 * 10**9

    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)
    file_id = _create_and_sync_file_in_space(
        space_specifier, client_krakow, client_paris
    )

    def assert_selected_provider(provider_domain):
        client.get_attributes(space_specifier, file_id=file_id)
        assert _get_selected_provider(client, space_specifier).domain == provider_domain

        random_mode = random.choice(["777", "775", "773", "771", "770"])
        client.set_attributes(
            space_specifier, {"posixPermissions": random_mode}, file_id=file_id
        )
        assert _get_selected_provider(client, space_specifier).domain == provider_domain

    # provider 'first_choice_provider' is chosen with accordance to
    # preferred providers
    assert_selected_provider(first_choice_provider)

    # with connection error raised 'first_choice_provider' should be
    # blacklisted for a while and next in line provider
    # - second_choice_provider - should be selected
    with _mock_http_client([first_choice_provider]):
        assert_selected_provider(second_choice_provider)

    assert_selected_provider(second_choice_provider)

    # with connection error raised by 'second_choice_provider' client will
    # try once again with the blacklisted provider (first_choice_provider),
    # as it is the only one remaining on the list
    with _mock_http_client([second_choice_provider]):
        assert_selected_provider(first_choice_provider)

    # only if all active and blacklisted providers are unavailable, the error
    # should be raised
    with _mock_http_client([first_choice_provider, second_choice_provider]):
        with pytest.raises(NoAvailableProviderForSpaceError) as exc_info:
            client.get_attributes(space_specifier, file_id=file_id)

        assert exc_info.value.args == (_ensure_fqn(space_specifier, client),)

    # at this point 'first_choice_provider' should be blacklisted, but because
    # there are no other providers available, it should be returned as fallback
    # pylint: disable=W0212
    provider_selector = client._provider_selector
    first_provider_id = _get_provider_id(first_choice_provider)
    space_id = client.get_space_id(space_specifier)
    assert provider_selector.is_graylisted(first_provider_id, space_id)

    # but on the next try, again the blacklisted provider should be selected
    # (since blacklist time has not yet expired and it is the fallback)
    assert_selected_provider(first_choice_provider)

    # after blacklist time ends 'first_choice_provider' should be
    # again selected as the primary provider (not just fallback)
    # we verify this by ensuring it is selected even if we don't force fallback
    time.sleep(2)
    assert not provider_selector.is_graylisted(first_provider_id, space_id)
    assert_selected_provider(first_choice_provider)


def test_provider_selector_with_readonly_provider(
    onezone_ip, onezone_admin_token, client_krakow, client_paris
):
    """Test readonly provider fallback on connection error."""
    providers = [PROVIDER_KRK_DOMAIN, PROVIDER_PAR_DOMAIN]
    random.shuffle(providers)
    first_choice_provider, second_choice_provider = providers
    first_choice_provider_id = _get_provider_id(first_choice_provider)

    client = OnedataFileRESTClient(
        onezone_ip,
        onezone_admin_token,
        [_random_provider_specifier(first_choice_provider)],
        verify_ssl=False,
    )

    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)
    space_id = client.get_space_id(space_specifier)
    file_id = _create_and_sync_file_in_space(
        space_specifier, client_krakow, client_paris
    )

    # pylint: disable=W0212
    client._provider_selector._graylist_time_limit_ns = 1 * 10**9  # 1 second

    # mock token scope so that 'first_choice_provider' has readonly support
    _patch_provider_readonly_support(client, space_id, first_choice_provider_id)

    def get_selected_provider_domain(except_readonly):
        return _get_selected_provider(
            client, space_specifier, except_readonly=except_readonly
        ).domain

    def assert_selected_provider(read_provider_domain, write_provider_domain=None):
        client.get_attributes(space_specifier, file_id=file_id)
        assert get_selected_provider_domain(False) == read_provider_domain

        if write_provider_domain is None:
            write_provider_domain = read_provider_domain
        random_mode = random.choice(["777", "775", "773", "771", "770"])
        client.set_attributes(
            space_specifier, {"posixPermissions": random_mode}, file_id=file_id
        )
        assert get_selected_provider_domain(True) == write_provider_domain

    # provider 'first_choice_provider' is chosen with accordance to
    # preferred providers but only for read (readonly support)
    assert_selected_provider(first_choice_provider, second_choice_provider)

    # with connection error raised 'first_choice_provider' should be
    # blacklisted for a while and next in line provider
    # - second_choice_provider - should be selected
    with _mock_http_client([first_choice_provider]):
        assert_selected_provider(second_choice_provider)

    assert_selected_provider(second_choice_provider)

    # with connection error raised by 'second_choice_provider' client will
    # try once again with the blacklisted provider (first_choice_provider)
    # for read, but write should fail because first_choice_provider is readonly
    with _mock_http_client([second_choice_provider]):
        client.get_attributes(space_specifier, file_id=file_id)
        assert get_selected_provider_domain(False) == first_choice_provider

        with pytest.raises(NoAvailableProviderForSpaceError) as exc_info:
            client.set_attributes(
                space_specifier, {"posixPermissions": "777"}, file_id=file_id
            )

        assert exc_info.value.args == (_ensure_fqn(space_specifier, client),)

    # even without mock, providers should still be blacklisted but because
    # there are no other providers available, the blacklisted ones
    # should be returned as fallback
    assert_selected_provider(first_choice_provider, second_choice_provider)

    # check that 'first_choice_provider' is indeed blacklisted
    # pylint: disable=W0212
    assert client._provider_selector.is_graylisted(first_choice_provider_id, space_id)

    # with connection error raised by 'second_choice_provider' there should
    # be no available providers for write (first is readonly fallback),
    # but read should still work using fallback
    with _mock_http_client([second_choice_provider]):
        with pytest.raises(NoAvailableProviderForSpaceError) as exc_info:
            client.set_attributes(
                space_specifier, {"posixPermissions": "777"}, file_id=file_id
            )

        assert exc_info.value.args == (_ensure_fqn(space_specifier, client),)

    client.get_attributes(space_specifier, file_id=file_id)
    assert get_selected_provider_domain(False) == first_choice_provider

    # after blacklist time ends 'first_choice_provider' should be
    # again selected as the primary provider for read and write
    time.sleep(2)
    assert not client._provider_selector.is_graylisted(
        first_choice_provider_id, space_id
    )
    assert_selected_provider(first_choice_provider, second_choice_provider)


def test_provider_selector_with_offline_provider(onezone_ip, onezone_admin_token):
    """Test offline provider should be omitted."""
    providers = [PROVIDER_KRK_DOMAIN, PROVIDER_PAR_DOMAIN]
    random.shuffle(providers)
    first_choice_provider, second_choice_provider = providers
    first_choice_provider_id = _get_provider_id(first_choice_provider)

    client = OnedataFileRESTClient(
        onezone_ip,
        onezone_admin_token,
        [_random_provider_specifier(first_choice_provider)],
        verify_ssl=False,
    )
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)

    _patch_provider_offline(client, first_choice_provider_id)

    client.get_attributes(space_specifier)
    assert (
        _get_selected_provider(client, space_specifier).domain == second_choice_provider
    )


def test_provider_selector_with_dummy_provider(onezone_ip, onezone_admin_token):
    """Test dummy provider should be omitted."""
    client_1 = OnedataFileRESTClient(
        onezone_ip,
        onezone_admin_token,
        ["dummy.org", _random_provider_specifier(PROVIDER_KRK_DOMAIN)],
        verify_ssl=False,
    )
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client_1)

    client_1.get_attributes(space_specifier)
    assert (
        _get_selected_provider(client_1, space_specifier).domain == PROVIDER_KRK_DOMAIN
    )

    client_2 = OnedataFileRESTClient(
        onezone_ip,
        onezone_admin_token,
        ["dummyId", _random_provider_specifier(PROVIDER_PAR_DOMAIN)],
        verify_ssl=False,
    )
    client_2.get_attributes(space_specifier)
    assert (
        _get_selected_provider(client_2, space_specifier).domain == PROVIDER_PAR_DOMAIN
    )


def test_provider_selector_blacklist_isolation(onezone_ip, onezone_admin_token):
    """Test that blacklisting a provider in one space does not affect other spaces."""
    provider_krk = PROVIDER_KRK_DOMAIN
    provider_par = PROVIDER_PAR_DOMAIN
    provider_par_id = _get_provider_id(provider_par)

    client = OnedataFileRESTClient(
        onezone_ip,
        onezone_admin_token,
        [provider_par],
        verify_ssl=False,
    )
    # pylint: disable=W0212
    client._provider_selector._graylist_time_limit_ns = 10 * 10**9

    space_krk_par_id = client.get_space_id(SPACE_KRK_PAR_NAME)
    space_par_id = client.get_space_id(SPACE_PAR_NAME)

    # Verify Paris is selected for Space Krk-Par
    assert _get_selected_provider(client, SPACE_KRK_PAR_NAME).domain == provider_par

    # Cause connection error on Space Krk-Par (Paris)
    with _mock_http_client([provider_par]):
        client.get_attributes(SPACE_KRK_PAR_NAME)

    # Verify Paris is blacklisted for Space Krk-Par
    assert client._provider_selector.is_graylisted(provider_par_id, space_krk_par_id)
    assert _get_selected_provider(client, SPACE_KRK_PAR_NAME).domain == provider_krk

    # Verify we can still use Paris for Space Par
    assert not client._provider_selector.is_graylisted(provider_par_id, space_par_id)
    assert _get_selected_provider(client, SPACE_PAR_NAME).domain == provider_par


def test_provider_selector_with_disabled_graylisting(
    onezone_ip, onezone_admin_token, client_krakow, client_paris
):
    """Test provider selector with disabled graylisting."""
    providers = [PROVIDER_KRK_DOMAIN, PROVIDER_PAR_DOMAIN]
    random.shuffle(providers)
    first_choice_provider = providers[0]

    client = OnedataFileRESTClient(
        onezone_ip,
        onezone_admin_token,
        [_random_provider_specifier(first_choice_provider)],
        verify_ssl=False,
        disable_graylisting=True,
    )

    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)
    file_id = _create_and_sync_file_in_space(
        space_specifier, client_krakow, client_paris
    )

    def assert_selected_provider(provider_domain):
        client.get_attributes(space_specifier, file_id=file_id)
        assert _get_selected_provider(client, space_specifier).domain == provider_domain

        random_mode = random.choice(["777", "775", "773", "771", "770"])
        client.set_attributes(
            space_specifier, {"posixPermissions": random_mode}, file_id=file_id
        )
        assert _get_selected_provider(client, space_specifier).domain == provider_domain

    # provider 'first_choice_provider' is chosen with accordance to
    # preferred providers
    assert_selected_provider(first_choice_provider)

    # with connection error raised and graylisting disabled,
    # first_choice_provider should not be graylisted
    with _mock_http_client([first_choice_provider]):
        # Make sure that when graylisting is disabled, connection and timeout exceptions
        # are not masked
        with pytest.raises(requests.exceptions.ConnectionError):
            client.get_attributes(space_specifier, file_id=file_id)

    # Verify that no providers are graylisted when graylisting is disabled
    # pylint: disable=W0212
    provider_selector = client._provider_selector
    first_provider_id = _get_provider_id(first_choice_provider)
    space_id = client.get_space_id(space_specifier)

    # Provider should not be graylisted even after connection error
    assert not provider_selector.is_graylisted(first_provider_id, space_id)

    # After the connection error, first_choice_provider should still be selected
    # (no graylisting occurred)
    assert_selected_provider(first_choice_provider)


def test_get_file_id(client: OnedataFileRESTClient):
    """Test 'get_file_id' method."""
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)

    file_path = random_path()
    file_id = client.create_file(space_specifier, file_path, create_parents=True)

    assert file_id == client.get_file_id(space_specifier, file_path=file_path)


def test_get_attributes_for_space_dir(client: OnedataFileRESTClient):
    """Test 'get_attributes' method for space directory."""
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)
    space_attrs = client.get_attributes(space_specifier)

    assert SPACE_KRK_PAR_NAME == space_attrs["name"]


def test_get_attributes_for_file(client: OnedataFileRESTClient):
    """Test 'get_attributes' method for regular file."""
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)

    file_path = random_path()
    file_name = file_path.rsplit("/", maxsplit=1)[-1]
    file_id = client.create_file(space_specifier, file_path, create_parents=True)
    file_selector = _random_file_selector(file_id, file_path)

    file_attrs = client.get_attributes(space_specifier, **file_selector)

    assert file_name == file_attrs["name"]
    assert file_id == file_attrs["fileId"]


def test_get_selected_attributes(client: OnedataFileRESTClient):
    """Test 'get_attributes' method with random attributes."""
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)

    all_basic_attr_keys = get_args(BasicFileAttrKey)

    # Set min version to lower that testing providers to test snake case API
    with _mock_required_file_attrs_versions(
        provider_supporting_came_case_api_min_version=Version("20.1.1")
    ):

        requested_attr_keys = random.sample(all_basic_attr_keys, 5)
        space_attrs = client.get_attributes(
            space_specifier, attributes=requested_attr_keys
        )
        assert sorted(requested_attr_keys) == sorted(space_attrs.keys())

    rand_attr_key = random.choice(all_basic_attr_keys)
    with _mock_required_file_attrs_versions(
        min_provider_version_supporting_basic_attr_key={
            rand_attr_key: Version("300.1.1")
        }
    ):
        requested_attr_keys = list(
            {
                *random.sample(list(_SNAKE_CASE_BASIC_FILE_ATTR_KEYS.keys()), 5),
                rand_attr_key,
            }
        )

        with pytest.raises(OnedataRESTError) as exc_info:
            client.get_attributes(space_specifier, attributes=requested_attr_keys)

        selected_provider = _get_selected_provider(client, space_specifier)
        error = exc_info.value
        assert error.http_code == 400
        assert error.category == "posix"
        assert error.details == (
            f"The provider chosen for this space ({selected_provider.domain}) is in version "
            f"({selected_provider.version}) that does not support the '{rand_attr_key}' "
            "attribute (requires Oneprovider version >= 300.1.1)"
        )
        assert error.description == "einval"

        requested_attr_keys.remove(rand_attr_key)
        space_attrs = client.get_attributes(
            space_specifier, attributes=requested_attr_keys
        )
        exp_attrs = sorted(requested_attr_keys)
        assert exp_attrs == sorted(space_attrs.keys())


@pytest.mark.parametrize(
    "attributes",
    [
        {"posixPermissions": "553"},
        {"mode": "553"},
        {"posixPermissions": "553", "mode": "777"},
    ],
)
@pytest.mark.parametrize(
    "posix_permissions_input_min_version, exp_key",
    [
        (Version("21.2.1"), "posixPermissions"),
        # a minimum far ahead of any real provider: the test's provider is older
        # than it, so the client sends mode
        (Version("300.1.1"), "mode"),
    ],
)
def test_set_attributes(
    client: OnedataFileRESTClient,
    attributes,
    posix_permissions_input_min_version,
    exp_key,
):
    """Test 'set_attributes' method."""
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)

    file_path = random_path()
    file_id = client.create_file(
        space_specifier, file_path, mode=0o775, create_parents=True
    )
    file_selector = _random_file_selector(file_id, file_path)

    file_attrs = client.get_attributes(space_specifier, **file_selector)
    assert file_attrs["posixPermissions"] == "775"

    with _mock_min_provider_version_supporting_posix_permissions_input(
        posix_permissions_input_min_version
    ):
        with _capture_http_requests() as sent_requests:
            with warnings.catch_warnings(record=True) as caught_warnings:
                warnings.simplefilter("always")
                client.set_attributes(space_specifier, attributes, **file_selector)

    # posixPermissions wins over mode, and goes under the key the provider takes
    assert [
        data
        for method, url, data in sent_requests
        if method == "PUT" and f"/data/{file_id}" in url
    ] == [{exp_key: "553"}]

    deprecation_warnings = [
        w for w in caught_warnings if issubclass(w.category, DeprecationWarning)
    ]
    if "mode" in attributes:
        # the warning points at the caller, past the client's decorators
        assert [w.filename for w in deprecation_warnings] == [__file__]
    else:
        assert not deprecation_warnings

    file_attrs = client.get_attributes(space_specifier, **file_selector)
    assert file_attrs["posixPermissions"] == "553"


@pytest.mark.parametrize("mode, exp_posix_permissions", [(0, "000"), (0o750, "750")])
def test_create_file_with_mode(
    client: OnedataFileRESTClient, mode, exp_posix_permissions
):
    """Test 'create_file' method with permissions, `0` included."""
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)

    file_path = random_path()
    with _capture_http_requests() as sent_requests:
        file_id = client.create_file(
            space_specifier, file_path, mode=mode, create_parents=True
        )

    [create_url] = [url for method, url, _ in sent_requests if method == "PUT"]
    query = parse_qs(urlparse(create_url).query)
    assert query["posixPermissions"] == [f"{mode:o}"]
    assert "mode" not in query

    file_attrs = client.get_attributes(space_specifier, file_id=file_id)
    assert file_attrs["posixPermissions"] == exp_posix_permissions


def test_list_children(client: OnedataFileRESTClient):
    """Test 'list_children' method."""
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)

    file_count = random_int(20, 50)
    dir_path = random_path()

    exp_children = []
    for _ in range(file_count):
        file_name = random_str(random_int(lower_bound=10))
        file_path = os.path.join(dir_path, file_name)
        client.create_file(space_specifier, file_path, create_parents=True)

        exp_children.append(
            {
                "name": file_name,
                "type": "REG",
            }
        )

    token = None
    limit = random_int(4, 10)
    dir_id = client.get_file_id(space_specifier, file_path=dir_path)
    dir_selector = _random_file_selector(dir_id, dir_path)

    children = []
    while True:
        result = client.list_children(
            space_specifier, limit=limit, continuation_token=token, **dir_selector
        )
        children.extend(result["children"])
        if result["isLast"]:
            break

        token = result["nextPageToken"]

    def sort_files(files):
        return sorted(files, key=lambda d: d["name"])

    assert sort_files(children) == sort_files(exp_children)


def test_get_file_content(client_krakow: OnedataFileRESTClient):
    """Test 'get_file_content' method."""
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client_krakow)

    file_path = random_path()
    file_id = client_krakow.create_file(space_specifier, file_path, create_parents=True)
    file_selector = _random_file_selector(file_id, file_path)

    file_size = 1024
    exp_file_content = random_bytes(file_size)
    client_krakow.put_file_content(
        space_specifier, data=exp_file_content, **file_selector
    )

    assert exp_file_content == client_krakow.get_file_content(
        space_specifier, **file_selector
    )

    assert exp_file_content[100:300] == client_krakow.get_file_content(
        space_specifier, offset=100, size=200, **file_selector
    )


def test_get_file_content_with_readonly_token_on_the_same_provider(
    client_krakow: OnedataFileRESTClient, client_ro_krakow: OnedataFileRESTClient
):
    """Test 'get_file_content' method using readonly token."""
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client_krakow)

    file_path = random_path()
    file_id = client_krakow.create_file(space_specifier, file_path, create_parents=True)
    file_selector = _random_file_selector(file_id, file_path)

    file_content = random_bytes(1024)
    client_krakow.put_file_content(space_specifier, data=file_content, **file_selector)

    assert (
        client_ro_krakow.get_file_content(space_specifier, **file_selector)
        == file_content
    )


def test_enoent_space(client: OnedataFileRESTClient):
    """Test 'get_file_content' on non-existing space."""
    with pytest.raises(SpaceNotFoundError) as exc_info:
        client.get_file_content("NO_SUCH_SPACE", file_path=random_path())

    assert exc_info.value.args == ("NO_SUCH_SPACE",)


def test_enoent_file(client: OnedataFileRESTClient):
    """Test 'get_file_content' on non-existing file."""
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)
    file_path = random_path()

    with pytest.raises(OnedataRESTError) as exc_info:
        client.get_file_content(space_specifier, file_path=file_path)

    e = exc_info.value
    assert e.http_code == 404
    assert e.category == "posix"
    assert e.description == 'The operation failed with the POSIX error "enoent".'
    assert e.details == {"errno": "enoent"}


def test_eacces_file(onezone_ip, onezone_space_member_token):
    """Test 'get_file_content' on non-existing file."""
    client = OnedataFileRESTClient(
        onezone_ip, onezone_space_member_token, verify_ssl=False
    )

    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)

    file_path = random_path()
    file_id = client.create_file(space_specifier, file_path, create_parents=True)
    file_selector = _random_file_selector(file_id, file_path)

    client.set_attributes(space_specifier, {"posixPermissions": "000"}, **file_selector)

    print(_get_selected_provider(client, space_specifier).domain)
    with pytest.raises(OnedataRESTError) as exc_info:
        file_content = random_bytes(1024)
        client.put_file_content(space_specifier, data=file_content, **file_selector)
        print(_get_selected_provider(client, space_specifier).domain)

    e = exc_info.value
    assert e.http_code == 403
    assert e.category == "posix"
    assert e.description == 'The operation failed with the POSIX error "eacces".'
    assert e.details == {"errno": "eacces"}


def test_iter_file_content(client_krakow: OnedataFileRESTClient):
    """Test 'iter_file_content' method."""
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client_krakow)

    file_path = random_path()
    file_id = client_krakow.create_file(space_specifier, file_path, create_parents=True)
    file_selector = _random_file_selector(file_id, file_path)

    file_content = random_bytes(1024)
    client_krakow.put_file_content(space_specifier, data=file_content, **file_selector)

    chunk_size = random_int(4, 100)
    stream = client_krakow.iter_file_content(
        space_specifier, chunk_size=chunk_size, **file_selector
    )

    buff = b""
    for chunk in stream:
        assert len(chunk) <= chunk_size
        buff += chunk

    assert buff == file_content


def test_put_file_content(client: OnedataFileRESTClient):
    """Test 'put_file_content' method."""
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)

    file_path = random_path()
    file_id = client.create_file(space_specifier, file_path, create_parents=True)
    file_selector = _random_file_selector(file_id, file_path)

    file_size = 100
    rand_bytes = random_bytes(file_size)
    client.put_file_content(
        space_specifier, data=rand_bytes, offset=100, **file_selector
    )
    exp_file_content = 100 * b"\0" + rand_bytes

    assert exp_file_content == client.get_file_content(space_specifier, **file_selector)


def test_create_file(client: OnedataFileRESTClient):
    """Test 'create_file' method."""
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)

    file_path = random_path()
    file_id = client.create_file(
        space_specifier, file_path, file_type="REG", create_parents=True
    )
    file_selector = _random_file_selector(file_id, file_path)

    file_content = random_bytes(1024)
    client.put_file_content(space_specifier, data=file_content, **file_selector)

    content = client.get_file_content(space_specifier, **file_selector)

    assert content == file_content


def test_remove(client: OnedataFileRESTClient):
    """Test 'remove' method."""
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)

    dir_path = random_path()
    file_path = os.path.join(dir_path, random_str())
    file_id = client.create_file(space_specifier, file_path, create_parents=True)
    file_selector = _random_file_selector(file_id, file_path)

    res = client.list_children(space_specifier, file_path=dir_path)
    assert len(res["children"]) == 1

    client.remove(space_specifier, **file_selector)

    res = client.list_children(space_specifier, file_path=dir_path)
    assert len(res["children"]) == 0


def test_remove_with_readonly_token(
    client_krakow: OnedataFileRESTClient, client_ro_krakow: OnedataFileRESTClient
):
    """Test 'remove' method using readonly token."""
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client_krakow)

    dir_path = random_path()
    file_path = os.path.join(dir_path, random_str())
    file_id = client_krakow.create_file(space_specifier, file_path, create_parents=True)
    file_selector = _random_file_selector(file_id, file_path)

    file_content = random_bytes(1024)
    client_krakow.put_file_content(space_specifier, data=file_content, **file_selector)

    with pytest.raises(ReadonlyTokenError):
        client_ro_krakow.remove(space_specifier, **file_selector)


def test_move(client: OnedataFileRESTClient):
    """Test 'move' method."""
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)

    dir_path = random_path()
    file_path = os.path.join(dir_path, random_str())
    client.create_file(space_specifier, file_path, create_parents=True)

    target_test_dir = random_path()
    client.create_file(
        space_specifier, target_test_dir, file_type="DIR", create_parents=True
    )

    target_file_path = os.path.join(target_test_dir, random_str())

    res = client.list_children(space_specifier, file_path=dir_path)
    assert len(res["children"]) == 1

    client.move(space_specifier, file_path, space_specifier, target_file_path)

    res = client.list_children(space_specifier, file_path=dir_path)
    assert len(res["children"]) == 0

    res = client.list_children(space_specifier, file_path=target_test_dir)
    assert len(res["children"]) == 1


def test_move_between_spaces(client: OnedataFileRESTClient):
    """Test 'move' method throws when moving between spaces."""
    src_space_specifier = _get_space_fqn(SPACE_KRK_PAR_NAME, client)
    dst_space_specifier = _get_space_fqn(SPACE_PAR_NAME, client)

    dir_path = random_path()
    file_path = os.path.join(dir_path, random_str())
    client.create_file(src_space_specifier, file_path, create_parents=True)

    target_test_dir = random_path()
    client.create_file(
        src_space_specifier, target_test_dir, file_type="DIR", create_parents=True
    )

    target_file_path = os.path.join(target_test_dir, random_str())

    res = client.list_children(src_space_specifier, file_path=dir_path)
    assert len(res["children"]) == 1

    with pytest.raises(AttributeError) as exc_info:
        client.move(
            src_space_specifier, file_path, dst_space_specifier, target_file_path
        )

    assert "Moving files between different spaces is not supported" in str(
        exc_info.value
    )


def _random_space_specifier(space_name, client):
    space_fqn = _get_space_fqn(space_name, client)
    return random.choice([space_name, space_fqn])


def _get_space_fqn(space_name, client):
    return _pack_space_fqn(space_name, client.get_space_id(space_name))


def _pack_space_fqn(space_name, space_id):
    return f"{space_name}@{space_id}"


def _ensure_fqn(space_name_or_fqn, client):
    if "@" in space_name_or_fqn:
        return space_name_or_fqn

    return _get_space_fqn(space_name_or_fqn, client)


def _random_file_selector(file_id, file_path):
    if random.choice([True, False]):
        return {"file_id": file_id}

    return {"file_path": file_path}


def _random_provider_specifier(domain):
    # return domain if random.choice([True, False]) else _get_provider_id(domain)
    return _get_provider_id(domain)


def _get_selected_provider(client, space_specifier, *, except_readonly=False):
    # pylint: disable=W0212
    oz_client = client._oz_client
    provider = next(
        client._provider_selector.iter_available_space_providers(
            space_specifier, oz_rest_client=oz_client, except_readonly=except_readonly
        )
    )
    return provider


def _create_and_sync_file_in_space(space_specifier, client_krakow, client_paris):
    file_id = client_krakow.create_file(
        space_specifier, random_str(), create_parents=True
    )
    for _ in range(10):
        result = client_paris.list_children(space_specifier, attributes=["fileId"])
        if {"fileId": file_id} in result["children"]:
            break
        time.sleep(1)
    else:
        assert False, "Failed to create and sync file between providers"

    return file_id


def _rename_space(token, space_id, new_name):
    result = requests.patch(
        f"https://{ZONE_DOMAIN}/api/v3/onezone/spaces/{space_id}",
        headers={"X-Auth-Token": token, "Content-type": "application/json"},
        data=json.dumps({"name": new_name}),
        verify=False,
    )
    if not result.ok:
        raise OnedataRESTError.from_response(result)


def _get_provider_id(host: str) -> str:
    result = requests.get(
        f"https://{host}/api/v3/oneprovider/configuration",
        verify=False,
    )
    return result.json()["providerId"]


def _patch_provider_readonly_support(client, space_id, provider_id):
    # pylint: disable=W0212
    client._oz_client._token_scope_cache_time_limit_ns = 30 * 10**9  # 30 seconds
    access_token_scope = client.get_token_scope()
    space_details = access_token_scope["dataAccessScope"]["spaces"][space_id]
    space_details["supports"][provider_id]["readonly"] = True
    client._oz_client._token_scope_cache = access_token_scope


def _patch_provider_offline(client, provider_id):
    # pylint: disable=W0212
    client._oz_client._token_scope_cache_time_limit_ns = 30 * 10**9  # 30 seconds
    access_token_scope = client.get_token_scope()
    access_token_scope["dataAccessScope"]["providers"][provider_id]["online"] = False
    client._oz_client._token_scope_cache = access_token_scope


@contextmanager
def _mock_http_client(raise_connection_error_for_provider_domains):
    # pylint: disable=C0415
    from onedatafilerestclient.http_client import HttpClient

    # pylint: disable=W0212
    original_send_request_method = HttpClient._send_request

    def mock_send_request(self, method, url, *args, **kwargs):
        for domain in raise_connection_error_for_provider_domains:
            if domain in url:
                raise requests.exceptions.ConnectionError()

        return original_send_request_method(self, method, url, *args, **kwargs)

    try:
        # pylint: disable=W0212
        HttpClient._send_request = mock_send_request
        yield
    finally:
        # pylint: disable=W0212
        HttpClient._send_request = original_send_request_method


@contextmanager
def _capture_http_requests():
    # pylint: disable=C0415
    from onedatafilerestclient.http_client import HttpClient

    # pylint: disable=W0212
    original_send_request_method = HttpClient._send_request
    sent_requests = []

    def capturing_send_request(self, method, url, *args, **kwargs):
        data = args[0] if args else kwargs.get("data")
        sent_requests.append((method, url, data))
        return original_send_request_method(self, method, url, *args, **kwargs)

    try:
        # pylint: disable=W0212
        HttpClient._send_request = capturing_send_request
        yield sent_requests
    finally:
        # pylint: disable=W0212
        HttpClient._send_request = original_send_request_method


@contextmanager
def _mock_min_provider_version_supporting_posix_permissions_input(mock_version):
    # pylint: disable=C0415
    import onedatafilerestclient.file_attributes as fa

    # pylint: disable=W0212
    original_version = fa._PROVIDER_SUPPORTING_POSIX_PERMISSIONS_INPUT_MIN_VERSION
    try:
        # pylint: disable=W0212
        fa._PROVIDER_SUPPORTING_POSIX_PERMISSIONS_INPUT_MIN_VERSION = mock_version
        yield
    finally:
        # pylint: disable=W0212
        fa._PROVIDER_SUPPORTING_POSIX_PERMISSIONS_INPUT_MIN_VERSION = original_version


@contextmanager
def _mock_min_provider_version_supporting_new_file_attrs(mock_version):
    # pylint: disable=C0415
    import onedatafilerestclient.file_attributes as fa

    # pylint: disable=W0212
    original_version = fa._PROVIDER_SUPPORTING_CAMEL_CASE_API_KEYS_MIN_VERSION
    try:
        # pylint: disable=W0212
        fa._PROVIDER_SUPPORTING_CAMEL_CASE_API_KEYS_MIN_VERSION = mock_version
        yield
    finally:
        # pylint: disable=W0212
        fa._PROVIDER_SUPPORTING_CAMEL_CASE_API_KEYS_MIN_VERSION = original_version


@contextmanager
def _mock_required_file_attrs_versions(
    *,
    provider_supporting_came_case_api_min_version=None,
    min_provider_version_supporting_basic_attr_key=None,
):
    # pylint: disable=C0415
    import onedatafilerestclient.file_attributes as fa

    # pylint: disable=W0212
    original_camel_version = fa._PROVIDER_SUPPORTING_CAMEL_CASE_API_KEYS_MIN_VERSION
    original_attrs_versions = fa._MIN_PROVIDER_VERSION_SUPPORTING_BASIC_ATTR_KEY

    mock_camel_version = (
        provider_supporting_came_case_api_min_version or original_camel_version
    )
    if min_provider_version_supporting_basic_attr_key:
        mock_attrs_versions = {
            **original_attrs_versions,
            **min_provider_version_supporting_basic_attr_key,
        }
    else:
        mock_attrs_versions = original_attrs_versions

    try:
        # pylint: disable=W0212
        fa._PROVIDER_SUPPORTING_CAMEL_CASE_API_KEYS_MIN_VERSION = mock_camel_version
        fa._MIN_PROVIDER_VERSION_SUPPORTING_BASIC_ATTR_KEY = mock_attrs_versions
        yield
    finally:
        # pylint: disable=W0212
        fa._PROVIDER_SUPPORTING_CAMEL_CASE_API_KEYS_MIN_VERSION = original_camel_version
        fa._MIN_PROVIDER_VERSION_SUPPORTING_BASIC_ATTR_KEY = original_attrs_versions


def test_set_get_extended_attributes(client: OnedataFileRESTClient):
    """Test 'set_extended_attribute' and 'get_extended_attribute' methods."""
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)

    file_path = random_path()
    file_id = client.create_file(space_specifier, file_path, create_parents=True)
    file_selector = _random_file_selector(file_id, file_path)

    # Set extended attributes
    xattrs = {"license": "CC-0", "author": "John Doe", "version": "1.0"}
    client.set_extended_attribute(space_specifier, xattrs, **file_selector)

    # Get and verify extended attributes
    retrieved_xattrs = client.get_extended_attribute(space_specifier, **file_selector)
    assert retrieved_xattrs == xattrs


def test_set_get_json_metadata(client: OnedataFileRESTClient):
    """Test 'set_json_metadata' and 'get_json_metadata' methods."""
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)

    file_path = random_path()
    file_id = client.create_file(space_specifier, file_path, create_parents=True)
    file_selector = _random_file_selector(file_id, file_path)

    # Set JSON metadata
    metadata = {
        "experiment": {
            "id": "exp_001",
            "parameters": ["param1", "param2", "param3"],
            "results": {"accuracy": 0.95, "precision": 0.87},
        },
        "tags": ["machine-learning", "test-data"],
    }
    client.set_json_metadata(space_specifier, metadata, **file_selector)

    # Get and verify JSON metadata
    retrieved_metadata = client.get_json_metadata(space_specifier, **file_selector)
    assert retrieved_metadata == metadata


def test_set_get_rdf_metadata(client: OnedataFileRESTClient):
    """Test 'set_rdf_metadata' and 'get_rdf_metadata' methods."""
    space_specifier = _random_space_specifier(SPACE_KRK_PAR_NAME, client)

    file_path = random_path()
    file_id = client.create_file(space_specifier, file_path, create_parents=True)
    file_selector = _random_file_selector(file_id, file_path)

    # Set RDF metadata
    rdf_data = """<?xml version="1.0" encoding="UTF-8"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns:dc="http://purl.org/dc/elements/1.1/">
  <rdf:Description rdf:about="">
    <dc:title>Test Document</dc:title>
    <dc:creator>Test Author</dc:creator>
    <dc:subject>Test Subject</dc:subject>
    <dc:description>This is a test RDF document</dc:description>
  </rdf:Description>
</rdf:RDF>"""

    client.set_rdf_metadata(space_specifier, rdf_data, **file_selector)

    # Get and verify RDF metadata
    retrieved_rdf = client.get_rdf_metadata(space_specifier, **file_selector)

    # Normalize whitespace for comparison since RDF formatting might vary
    def normalize_xml(xml_str):
        return " ".join(xml_str.split())

    assert normalize_xml(retrieved_rdf) == normalize_xml(rdf_data)
