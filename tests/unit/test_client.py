"""
Unit tests for fessctl.api.client module.
"""
import inspect
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch, MagicMock

import httpx
import pytest

from fessctl.api.client import FessAPIClient, FessAPIClientError, Action
from fessctl.config.settings import Settings


@pytest.fixture
def mock_settings():
    """Create a mock Settings object."""
    settings = Mock(spec=Settings)
    settings.fess_endpoint = "http://localhost:8080"
    settings.access_token = "test-token"
    settings.fess_version = "15.6.1"
    return settings


@pytest.fixture
def mock_settings_v14():
    """Create a mock Settings object for Fess 14.x."""
    settings = Mock(spec=Settings)
    settings.fess_endpoint = "http://localhost:8080"
    settings.access_token = "test-token"
    settings.fess_version = "14.19.2"
    return settings


@pytest.fixture
def mock_settings_v157():
    """Create a mock Settings object for Fess 15.7+ (unified /api/v2)."""
    settings = Mock(spec=Settings)
    settings.fess_endpoint = "http://localhost:8080"
    settings.access_token = "test-token"
    settings.fess_version = "15.7.0"
    return settings


@pytest.fixture
def client(mock_settings):
    """Create a FessAPIClient instance with mocked settings."""
    return FessAPIClient(mock_settings)


@pytest.fixture
def client_v14(mock_settings_v14):
    """Create a FessAPIClient instance for Fess 14.x."""
    return FessAPIClient(mock_settings_v14)


@pytest.fixture
def client_v157(mock_settings_v157):
    """Create a FessAPIClient instance for Fess 15.7+."""
    return FessAPIClient(mock_settings_v157)


class TestFessAPIClientInit:
    """Tests for FessAPIClient initialization."""

    def test_init_with_valid_settings(self, mock_settings):
        """Test client initialization with valid settings."""
        client = FessAPIClient(mock_settings)

        assert client.base_url == "http://localhost:8080"
        assert client.timeout == 5.0
        assert client._major_version == 15
        assert client._minor_version == 6

    def test_init_with_custom_timeout(self, mock_settings):
        """Test client initialization with custom timeout."""
        client = FessAPIClient(mock_settings, timeout=10.0)

        assert client.timeout == 10.0

    def test_init_sets_admin_headers(self, mock_settings):
        """Test that admin headers are properly set."""
        client = FessAPIClient(mock_settings)

        assert client.admin_api_headers["Authorization"] == "Bearer test-token"
        assert client.admin_api_headers["Content-Type"] == "application/json"

    def test_init_sets_search_headers(self, mock_settings):
        """Test that search headers are properly set (no auth)."""
        client = FessAPIClient(mock_settings)

        assert "Authorization" not in client.search_api_headers
        assert client.search_api_headers["Content-Type"] == "application/json"


class TestParseVersion:
    """Tests for the _parse_version method."""

    def test_parse_version_standard_format(self, mock_settings):
        """Test parsing standard version format."""
        mock_settings.fess_version = "15.4.0"
        client = FessAPIClient(mock_settings)

        assert client._major_version == 15
        assert client._minor_version == 4

    def test_parse_version_v14(self, mock_settings):
        """Test parsing version 14.x."""
        mock_settings.fess_version = "14.19.2"
        client = FessAPIClient(mock_settings)

        assert client._major_version == 14
        assert client._minor_version == 19

    def test_parse_version_with_snapshot(self, mock_settings):
        """Test parsing version with SNAPSHOT suffix."""
        mock_settings.fess_version = "16.0.0-SNAPSHOT"
        client = FessAPIClient(mock_settings)

        assert client._major_version == 16
        assert client._minor_version == 0

    def test_parse_version_invalid_format_raises(self, mock_settings):
        """Test that invalid version format raises ValueError."""
        mock_settings.fess_version = "invalid"

        with pytest.raises(ValueError) as exc_info:
            FessAPIClient(mock_settings)

        assert "Invalid version format" in str(exc_info.value)

    def test_parse_version_empty_string_raises(self, mock_settings):
        """Test that empty version string raises ValueError."""
        mock_settings.fess_version = ""

        with pytest.raises(ValueError):
            FessAPIClient(mock_settings)

    def test_parse_version_non_numeric_raises(self, mock_settings):
        """Test that non-numeric version raises ValueError."""
        mock_settings.fess_version = "abc.def.ghi"

        with pytest.raises(ValueError):
            FessAPIClient(mock_settings)


class TestSendRequestHttpMethods:
    """Tests for HTTP method selection based on action and version."""

    @patch("httpx.post")
    def test_create_fess15_uses_post(self, mock_post, client):
        """Test that CREATE action uses POST for Fess 15.x."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0}}
        mock_post.return_value = mock_response

        client.send_request(Action.CREATE, "http://test/api", json_data={"test": "data"})

        mock_post.assert_called_once()

    @patch("httpx.put")
    def test_create_fess14_uses_put(self, mock_put, client_v14):
        """Test that CREATE action uses PUT for Fess 14.x."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0}}
        mock_put.return_value = mock_response

        client_v14.send_request(Action.CREATE, "http://test/api", json_data={"test": "data"})

        mock_put.assert_called_once()

    @patch("httpx.put")
    def test_edit_fess15_uses_put(self, mock_put, client):
        """Test that EDIT action uses PUT for Fess 15.x."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0}}
        mock_put.return_value = mock_response

        client.send_request(Action.EDIT, "http://test/api", json_data={"test": "data"})

        mock_put.assert_called_once()

    @patch("httpx.post")
    def test_edit_fess14_uses_post(self, mock_post, client_v14):
        """Test that EDIT action uses POST for Fess 14.x."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0}}
        mock_post.return_value = mock_response

        client_v14.send_request(Action.EDIT, "http://test/api", json_data={"test": "data"})

        mock_post.assert_called_once()

    @patch("httpx.delete")
    def test_delete_uses_delete(self, mock_delete, client):
        """Test that DELETE action uses DELETE method."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0}}
        mock_delete.return_value = mock_response

        client.send_request(Action.DELETE, "http://test/api")

        mock_delete.assert_called_once()

    @patch("httpx.request")
    def test_list_uses_get(self, mock_request, client):
        """Test that LIST action uses GET method."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0}}
        mock_request.return_value = mock_response

        client.send_request(Action.LIST, "http://test/api")

        mock_request.assert_called_once()
        assert mock_request.call_args[0][0] == "GET"

    @patch("httpx.get")
    def test_get_uses_get(self, mock_get, client):
        """Test that GET action uses GET method."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0}}
        mock_get.return_value = mock_response

        client.send_request(Action.GET, "http://test/api")

        mock_get.assert_called_once()

    @patch("httpx.put")
    def test_start_fess15_uses_put(self, mock_put, client):
        """Test that START action uses PUT for Fess 15.x."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0}}
        mock_put.return_value = mock_response

        client.send_request(Action.START, "http://test/api")

        mock_put.assert_called_once()

    @patch("httpx.post")
    def test_start_fess14_uses_post(self, mock_post, client_v14):
        """Test that START action uses POST for Fess 14.x."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0}}
        mock_post.return_value = mock_response

        client_v14.send_request(Action.START, "http://test/api")

        mock_post.assert_called_once()

    @patch("httpx.put")
    def test_stop_fess15_uses_put(self, mock_put, client):
        """Test that STOP action uses PUT for Fess 15.x."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0}}
        mock_put.return_value = mock_response

        client.send_request(Action.STOP, "http://test/api")

        mock_put.assert_called_once()

    @patch("httpx.post")
    def test_stop_fess14_uses_post(self, mock_post, client_v14):
        """Test that STOP action uses POST for Fess 14.x."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0}}
        mock_post.return_value = mock_response

        client_v14.send_request(Action.STOP, "http://test/api")

        mock_post.assert_called_once()


LIST_METHODS = sorted(
    name for name in dir(FessAPIClient) if name.startswith("list_"))


@pytest.fixture
def http():
    """Patch httpx.get and httpx.request, both returning a successful response."""
    response = Mock()
    response.json.return_value = {"response": {"status": 0}}
    with patch("httpx.get", return_value=response) as mock_get, \
            patch("httpx.request", return_value=response) as mock_request:
        yield SimpleNamespace(get=mock_get, request=mock_request)


class TestListPaging:
    """Fess admin list endpoints bind size, page and filters from the JSON request body."""

    def test_list_sends_params_in_json_body_and_query_string(self, client, http):
        params = {"page": 2, "size": 1}

        client.send_request(Action.LIST, "http://test/api", params=params)

        http.get.assert_not_called()
        http.request.assert_called_once()
        assert http.request.call_args[0] == ("GET", "http://test/api")
        call_kwargs = http.request.call_args[1]
        assert call_kwargs["json"] == {"page": 2, "size": 1}
        assert call_kwargs["params"] == {"page": 2, "size": 1}

    def test_list_without_params_sends_no_body(self, client, http):
        client.send_request(Action.LIST, "http://test/api")

        call_kwargs = http.request.call_args[1]
        assert call_kwargs["json"] is None
        assert call_kwargs["params"] is None

    def test_get_carries_no_body(self, client, http):
        client.send_request(Action.GET, "http://test/api/role/abc")

        http.request.assert_not_called()
        http.get.assert_called_once()
        assert "json" not in http.get.call_args[1]

    @pytest.mark.parametrize("method", LIST_METHODS)
    def test_every_list_method_puts_paging_in_body(self, client, http, method):
        list_method = getattr(client, method)
        # Some list methods also take a resource selector (e.g. a dictionary ID).
        required = [p for p in inspect.signature(list_method).parameters.values()
                    if p.default is p.empty]
        list_method(*["x"] * len(required), page=2, size=1)

        http.get.assert_not_called()
        call_kwargs = http.request.call_args[1]
        assert call_kwargs["json"] == {"page": 2, "size": 1}
        assert call_kwargs["params"] == {"page": 2, "size": 1}


class TestSendRequestErrorHandling:
    """Tests for error handling in send_request."""

    @patch("httpx.get")
    def test_network_error_raises_client_error(self, mock_get, client):
        """Test that network errors raise FessAPIClientError."""
        mock_get.side_effect = httpx.RequestError("Connection refused")

        with pytest.raises(FessAPIClientError) as exc_info:
            client.send_request(Action.GET, "http://test/api")

        assert exc_info.value.status_code == -1
        assert "Network error" in exc_info.value.content

    @patch("httpx.get")
    def test_timeout_error_raises_client_error(self, mock_get, client):
        """Test that timeout errors raise FessAPIClientError."""
        mock_get.side_effect = httpx.TimeoutException("Request timed out")

        with pytest.raises(FessAPIClientError) as exc_info:
            client.send_request(Action.GET, "http://test/api")

        assert exc_info.value.status_code == -1

    @patch("httpx.get")
    def test_invalid_json_response_raises_client_error(self, mock_get, client):
        """Test that invalid JSON response raises FessAPIClientError."""
        mock_response = Mock()
        mock_response.json.side_effect = json.decoder.JSONDecodeError("Invalid", "", 0)
        mock_response.status_code = 200
        mock_response.text = "Not JSON"
        mock_get.return_value = mock_response

        with pytest.raises(FessAPIClientError) as exc_info:
            client.send_request(Action.GET, "http://test/api")

        assert "Invalid JSON response" in exc_info.value.content

    @patch("httpx.get")
    def test_returns_json_response(self, mock_get, client):
        """Test that valid JSON response is returned."""
        expected_data = {"response": {"status": 0, "data": "test"}}
        mock_response = Mock()
        mock_response.json.return_value = expected_data
        mock_get.return_value = mock_response

        result = client.send_request(Action.GET, "http://test/api")

        assert result == expected_data

    @patch("httpx.get")
    def test_non_200_json_body_is_returned_without_raising(self, mock_get, client):
        """A non-2xx response with a JSON body (e.g. v2 red-cluster 503) is parsed, not raised."""
        envelope = {
            "response": {
                "status": 9,
                "error": {
                    "code": "service_unavailable",
                    "message": "search engine cluster is red",
                    "details": {"engine": {"status": "red", "ping_status": 2}},
                },
            }
        }
        mock_response = Mock()
        mock_response.status_code = 503
        mock_response.json.return_value = envelope
        mock_get.return_value = mock_response

        result = client.send_request(Action.GET, "http://test/api")

        assert result == envelope


class TestSendRequestHeaders:
    """Tests for header handling in send_request."""

    @patch("httpx.get")
    def test_admin_request_uses_admin_headers(self, mock_get, client):
        """Test that admin requests use admin headers."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0}}
        mock_get.return_value = mock_response

        client.send_request(Action.GET, "http://test/api", is_admin=True)

        call_kwargs = mock_get.call_args[1]
        assert call_kwargs["headers"]["Authorization"] == "Bearer test-token"

    @patch("httpx.get")
    def test_non_admin_request_uses_search_headers(self, mock_get, client):
        """Test that non-admin requests use search headers (no auth)."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0}}
        mock_get.return_value = mock_response

        client.send_request(Action.GET, "http://test/api", is_admin=False)

        call_kwargs = mock_get.call_args[1]
        assert "Authorization" not in call_kwargs["headers"]


class TestFessAPIClientError:
    """Tests for FessAPIClientError exception."""

    def test_error_message_format(self):
        """Test error message formatting."""
        error = FessAPIClientError(status_code=404, content="Not found")

        assert "HTTP 404 Error" in str(error)
        assert "Not found" in str(error)

    def test_error_attributes(self):
        """Test error attributes are accessible."""
        error = FessAPIClientError(status_code=500, content="Server error")

        assert error.status_code == 500
        assert error.content == "Server error"


class TestPingMethod:
    """Tests for the ping method."""

    @patch("httpx.get")
    def test_ping_calls_health_endpoint(self, mock_get, client):
        """Test that ping calls the correct health endpoint."""
        mock_response = Mock()
        mock_response.json.return_value = {"data": {"status": "green"}}
        mock_get.return_value = mock_response

        client.ping()

        mock_get.assert_called_once()
        call_url = mock_get.call_args[0][0]
        assert "/api/v1/health" in call_url

    @patch("httpx.get")
    def test_ping_uses_search_headers(self, mock_get, client):
        """Test that ping uses search headers (no auth)."""
        mock_response = Mock()
        mock_response.json.return_value = {"data": {"status": "green"}}
        mock_get.return_value = mock_response

        client.ping()

        call_kwargs = mock_get.call_args[1]
        assert "Authorization" not in call_kwargs["headers"]

    @patch("httpx.get")
    def test_ping_v157_calls_v2_health_endpoint(self, mock_get, client_v157):
        """Test that ping targets /api/v2/health on Fess 15.7+."""
        mock_response = Mock()
        mock_response.json.return_value = {
            "response": {"status": 0, "engine": {"status": "green", "ping_status": 0}}
        }
        mock_get.return_value = mock_response

        client_v157.ping()

        mock_get.assert_called_once()
        call_url = mock_get.call_args[0][0]
        assert "/api/v2/health" in call_url
        assert "/api/v1/health" not in call_url

    @patch("httpx.get")
    def test_ping_v157_uses_search_headers(self, mock_get, client_v157):
        """Test that v2 ping uses search headers (no auth)."""
        mock_response = Mock()
        mock_response.json.return_value = {
            "response": {"status": 0, "engine": {"status": "green", "ping_status": 0}}
        }
        mock_get.return_value = mock_response

        client_v157.ping()

        call_kwargs = mock_get.call_args[1]
        assert "Authorization" not in call_kwargs["headers"]


class TestIsApiV2:
    """Tests for the is_api_v2 version gate (Fess 15.7+ uses /api/v2)."""

    @pytest.mark.parametrize(
        "version,expected",
        [
            ("14.19.2", False),
            ("15.0.0", False),
            ("15.6.1", False),
            ("15.7.0", True),
            ("15.7.3", True),
            ("15.8.0", True),
            ("15.9.0", True),
            ("15.10.0", True),
            ("16.0.0", True),
            ("16.0.0-SNAPSHOT", True),
        ],
    )
    def test_is_api_v2(self, version, expected):
        """Only Fess 15.7 and newer expose the unified /api/v2 surface."""
        settings = Mock(spec=Settings)
        settings.fess_endpoint = "http://localhost:8080"
        settings.access_token = "test-token"
        settings.fess_version = version

        assert FessAPIClient(settings).is_api_v2 is expected

    def test_default_settings_use_api_v2(self, monkeypatch):
        """The default FESS_VERSION targets the unified /api/v2 surface (Fess 15.7+)."""
        monkeypatch.delenv("FESS_VERSION", raising=False)
        monkeypatch.delenv("FESS_ENDPOINT", raising=False)
        monkeypatch.delenv("FESS_ACCESS_TOKEN", raising=False)

        assert FessAPIClient(Settings()).is_api_v2 is True


class TestRoleAPIs:
    """Tests for Role API methods."""

    @patch("httpx.post")
    def test_create_role_with_name(self, mock_post, client):
        """Test creating a role with just a name."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0, "id": "role-123"}}
        mock_post.return_value = mock_response

        result = client.create_role("admin")

        mock_post.assert_called_once()
        call_kwargs = mock_post.call_args[1]
        assert call_kwargs["json"]["name"] == "admin"
        assert call_kwargs["json"]["crud_mode"] == 1

    @patch("httpx.post")
    def test_create_role_with_attributes(self, mock_post, client):
        """Test creating a role with attributes."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0, "id": "role-123"}}
        mock_post.return_value = mock_response

        client.create_role("admin", attributes={"key": "value"})

        call_kwargs = mock_post.call_args[1]
        assert call_kwargs["json"]["attributes"] == {"key": "value"}

    @patch("httpx.delete")
    def test_delete_role(self, mock_delete, client):
        """Test deleting a role."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0}}
        mock_delete.return_value = mock_response

        client.delete_role("role-123")

        call_url = mock_delete.call_args[0][0]
        assert "role-123" in call_url

    @patch("httpx.get")
    def test_get_role(self, mock_get, client):
        """Test getting a role by ID."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0, "setting": {"id": "role-123"}}}
        mock_get.return_value = mock_response

        client.get_role("role-123")

        call_url = mock_get.call_args[0][0]
        assert "role-123" in call_url

    @patch("httpx.request")
    def test_list_roles_with_pagination(self, mock_request, client):
        """Test listing roles with pagination."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0, "settings": []}}
        mock_request.return_value = mock_response

        client.list_roles(page=2, size=50)

        call_kwargs = mock_request.call_args[1]
        assert call_kwargs["params"]["page"] == 2
        assert call_kwargs["params"]["size"] == 50


class TestSchedulerAPIs:
    """Tests for Scheduler API methods."""

    @patch("httpx.put")
    def test_start_scheduler(self, mock_put, client):
        """Test starting a scheduler."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0, "jobLogId": "abc123def456"}}
        mock_put.return_value = mock_response

        client.start_scheduler("scheduler-123")

        call_url = mock_put.call_args[0][0]
        assert "scheduler-123" in call_url
        assert "/start" in call_url

    @patch("httpx.put")
    def test_stop_scheduler(self, mock_put, client):
        """Test stopping a scheduler."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": {"status": 0}}
        mock_put.return_value = mock_response

        client.stop_scheduler("scheduler-123")

        call_url = mock_put.call_args[0][0]
        assert "scheduler-123" in call_url
        assert "/stop" in call_url


def _ok_response(**extra):
    response = Mock()
    response.json.return_value = {"response": {"status": 0}}
    response.status_code = 200
    response.headers = {}
    for key, value in extra.items():
        setattr(response, key, value)
    return response


class TestDeleteWithBody:
    """The plugin endpoint binds the name and version of a DELETE from a JSON body."""

    @patch("httpx.request")
    @patch("httpx.delete")
    def test_delete_with_json_data_sends_the_body(self, mock_delete, mock_request, client):
        mock_request.return_value = _ok_response()

        client.send_request(Action.DELETE, "http://test/api", json_data={"name": "x"})

        mock_delete.assert_not_called()
        assert mock_request.call_args[0] == ("DELETE", "http://test/api")
        assert mock_request.call_args[1]["json"] == {"name": "x"}

    @patch("httpx.request")
    @patch("httpx.delete")
    def test_delete_without_json_data_is_unchanged(self, mock_delete, mock_request, client):
        mock_delete.return_value = _ok_response()

        client.send_request(Action.DELETE, "http://test/api")

        mock_request.assert_not_called()
        mock_delete.assert_called_once()


class TestGeneralAPIs:
    @patch("httpx.get")
    def test_get_general(self, mock_get, client):
        mock_get.return_value = _ok_response()

        client.get_general()

        assert mock_get.call_args[0][0] == "http://localhost:8080/api/admin/general"

    @patch("httpx.put")
    def test_update_general_uses_put(self, mock_put, client):
        mock_put.return_value = _ok_response()

        client.update_general({"app_value": "x"})

        assert mock_put.call_args[0][0] == "http://localhost:8080/api/admin/general"
        assert mock_put.call_args[1]["json"] == {"app_value": "x"}

    @patch("httpx.post")
    def test_update_general_uses_post_on_fess14(self, mock_post, client_v14):
        mock_post.return_value = _ok_response()

        client_v14.update_general({"app_value": "x"})

        assert mock_post.call_args[0][0] == "http://localhost:8080/api/admin/general"


class TestPluginAPIs:
    @patch("httpx.get")
    def test_installed_and_available_urls(self, mock_get, client):
        mock_get.return_value = _ok_response()

        client.get_installed_plugins()
        client.get_available_plugins()

        assert [c[0][0] for c in mock_get.call_args_list] == [
            "http://localhost:8080/api/admin/plugin/installed",
            "http://localhost:8080/api/admin/plugin/available",
        ]

    @patch("httpx.post")
    def test_install_plugin(self, mock_post, client):
        mock_post.return_value = _ok_response()

        client.install_plugin("fess-ds-csv", "15.9.0")

        assert mock_post.call_args[0][0] == "http://localhost:8080/api/admin/plugin"
        assert mock_post.call_args[1]["json"] == {"name": "fess-ds-csv", "version": "15.9.0"}

    @patch("httpx.put")
    def test_install_plugin_uses_put_on_fess14(self, mock_put, client_v14):
        mock_put.return_value = _ok_response()

        client_v14.install_plugin("fess-ds-csv", "14.19.2")

        mock_put.assert_called_once()

    @patch("httpx.request")
    def test_uninstall_plugin_sends_delete_with_body(self, mock_request, client):
        mock_request.return_value = _ok_response()

        client.uninstall_plugin("fess-ds-csv", "15.9.0")

        assert mock_request.call_args[0] == ("DELETE", "http://localhost:8080/api/admin/plugin")
        assert mock_request.call_args[1]["json"] == {"name": "fess-ds-csv", "version": "15.9.0"}


class TestStorageAPIs:
    """Storage objects are addressed by the URL-safe Base64 of their path."""

    @patch("httpx.get")
    def test_list_root_has_no_id(self, mock_get, client):
        mock_get.return_value = _ok_response()

        client.get_storage_items()

        assert mock_get.call_args[0][0] == "http://localhost:8080/api/admin/storage/list"

    @patch("httpx.get")
    def test_list_encodes_the_path(self, mock_get, client):
        mock_get.return_value = _ok_response()

        client.get_storage_items("docs/sub")

        assert mock_get.call_args[0][0] == "http://localhost:8080/api/admin/storage/list/ZG9jcy9zdWI="

    @patch("httpx.get")
    def test_path_with_characters_unsafe_in_urls_uses_the_urlsafe_alphabet(self, mock_get, client):
        mock_get.return_value = _ok_response()

        client.get_storage_items("a?b>c")  # standard Base64 is "YT9iPmM=", with no '+' or '/'
        client.get_storage_items("???>>>")  # standard Base64 "Pz8/Pj4+" has both

        assert mock_get.call_args_list[1][0][0].endswith("/Pz8_Pj4-")

    @patch("httpx.get")
    def test_download_returns_the_raw_response(self, mock_get, client):
        mock_get.return_value = _ok_response()

        response = client.download_storage_file("docs/a.txt")

        assert response is mock_get.return_value
        assert mock_get.call_args[0][0] == "http://localhost:8080/api/admin/storage/download/ZG9jcy9hLnR4dA==/"

    @patch("httpx.get")
    def test_download_network_error(self, mock_get, client):
        mock_get.side_effect = httpx.RequestError("Connection refused")

        with pytest.raises(FessAPIClientError) as exc_info:
            client.download_storage_file("a.txt")

        assert exc_info.value.status_code == -1

    @patch("httpx.delete")
    def test_delete_storage_file(self, mock_delete, client):
        mock_delete.return_value = _ok_response()

        client.delete_storage_file("docs/a.txt")

        assert mock_delete.call_args[0][0] == "http://localhost:8080/api/admin/storage/delete/ZG9jcy9hLnR4dA==/"

    @pytest.mark.parametrize("version", ["14.19.2", "15.9.0"])
    @patch("httpx.post")
    def test_upload_posts_multipart(self, mock_post, version, mock_settings, tmp_path):
        mock_settings.fess_version = version
        mock_post.return_value = _ok_response()
        source = tmp_path / "report.pdf"
        source.write_bytes(b"pdf")

        result = FessAPIClient(mock_settings).upload_storage_file(source, "docs")

        assert result == {"response": {"status": 0}}
        assert mock_post.call_args[0][0] == "http://localhost:8080/api/admin/storage/upload/"
        kwargs = mock_post.call_args[1]
        assert kwargs["data"] == {"path": "docs"}
        assert kwargs["files"]["file"][0] == "report.pdf"
        # the multipart Content-Type (with its boundary) must be left to httpx
        assert kwargs["headers"] == {"Authorization": "Bearer test-token"}

    @pytest.mark.parametrize("directory,expected", [("/a/b/c/", "a/b/c"), ("/x", "x"), ("", "")])
    @patch("httpx.post")
    def test_upload_strips_slashes_around_the_directory(self, mock_post, directory, expected, mock_settings, tmp_path):
        """Fess 15.9 joins the directory and the name with a slash without normalising, so
        a leading or trailing slash would store an object that cannot be read back."""
        mock_settings.fess_version = "15.9.0"
        mock_post.return_value = _ok_response()
        source = tmp_path / "report.pdf"
        source.write_bytes(b"pdf")

        FessAPIClient(mock_settings).upload_storage_file(source, directory)

        assert mock_post.call_args[1]["data"] == {"path": expected}

    @pytest.mark.parametrize("version", ["15.6.1", "15.7.0", "15.8.0"])
    @patch("httpx.request")
    @patch("httpx.post")
    @patch("httpx.put")
    def test_upload_is_refused_where_fess_cannot_receive_it(self, mock_put, mock_post, mock_request, version, mock_settings, tmp_path):
        mock_settings.fess_version = version
        source = tmp_path / "report.pdf"
        source.write_bytes(b"pdf")

        result = FessAPIClient(mock_settings).upload_storage_file(source, "docs")

        assert result["response"]["status"] == 1
        assert "15.9" in result["response"]["message"]
        mock_put.assert_not_called()
        mock_post.assert_not_called()
        mock_request.assert_not_called()
