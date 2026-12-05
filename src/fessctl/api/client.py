import json
import os
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional

import httpx

from fessctl.config.settings import Settings
from fessctl.utils import encode_to_urlsafe_base64


class Action(Enum):
    CREATE = "create"
    EDIT = "edit"
    DELETE = "delete"
    LIST = "list"
    GET = "get"
    START = "start"
    STOP = "stop"
    UPLOAD = "upload"


# Name of the multipart form field that carries the file, per dictionary type.
DICT_UPLOAD_FIELDS = {
    "synonym": "synonymFile",
    "mapping": "charMappingFile",
    "kuromoji": "kuromojiFile",
    "stopwords": "stopwordsFile",
    "protwords": "protwordsFile",
    "stemmeroverride": "stemmerOverrideFile",
}


# Seconds to allow for uploading or downloading a dictionary file.
FILE_TRANSFER_TIMEOUT = 60.0

# Seconds to allow for starting a reindex or a reload; Fess creates the new index or flushes the
# dictionaries before it answers, and waits up to a minute for the search engine.
MAINTENANCE_TIMEOUT = 120.0


class FessAPIClientError(Exception):
    """
    Exception raised when an HTTP request to Fess fails or the response cannot be parsed as JSON.
    Contains the HTTP status code and the raw response content.
    """

    def __init__(self, status_code: int, content: str):
        self.status_code = status_code
        self.content = content
        super().__init__(f"HTTP {status_code} Error: {content}")


class FessAPIClient:
    def __init__(self, settings: Settings, timeout: float = 5.0):
        self.base_url = settings.fess_endpoint
        self.admin_api_headers = {
            "Authorization": f"Bearer {settings.access_token}",
            "Content-Type": "application/json",
        }
        self.search_api_headers = {
            "Content-Type": "application/json",
        }
        self.timeout = timeout
        self._major_version, self._minor_version = self._parse_version(
            settings.fess_version)

    def _parse_version(self, version: str) -> tuple[int, int]:
        try:
            major_str, minor_str, *_ = version.split(".")
            return int(major_str), int(minor_str)
        except Exception as e:
            raise ValueError(f"Invalid version format: '{version}'") from e

    @property
    def is_api_v2(self) -> bool:
        """
        Whether the target Fess server exposes the unified ``/api/v2`` surface.

        Fess 15.7 removed the legacy ``/api/v1`` (and ``/api/chat``) endpoints and
        replaced them with ``/api/v2``. The admin API (``/api/admin/*``) is unchanged.
        """
        return (self._major_version, self._minor_version) >= (15, 7)

    def send_request(
        self,
        action: Action,
        url: str,
        json_data: dict | None = None,
        params: dict | None = None,
        is_admin: bool = True,
        files: dict | None = None,
        min_timeout: float = 0,
    ) -> dict:
        timeout = max(self.timeout, min_timeout)
        headers = self.admin_api_headers if is_admin else self.search_api_headers
        try:
            if action == Action.CREATE:
                if self._major_version <= 14:
                    response = httpx.put(
                        url, headers=headers, json=json_data, params=params, timeout=timeout
                    )
                else:
                    response = httpx.post(
                        url, headers=headers, json=json_data, params=params, timeout=timeout
                    )
            elif action == Action.EDIT:
                if self._major_version <= 14:
                    response = httpx.post(
                        url, headers=headers, json=json_data, params=params, timeout=timeout
                    )
                else:
                    response = httpx.put(
                        url, headers=headers, json=json_data, params=params, timeout=timeout
                    )
            elif action == Action.DELETE:
                if json_data is None:
                    response = httpx.delete(
                        url, headers=headers, params=params, timeout=timeout
                    )
                else:
                    # httpx.delete cannot carry a body; some endpoints (plugin, delete-by-query) bind it.
                    response = httpx.request(
                        "DELETE", url, headers=headers, params=params, json=json_data, timeout=timeout
                    )
            elif action == Action.LIST:
                # Fess admin list endpoints bind size, page and filters from the
                # JSON request body and ignore the query string, so send both.
                response = httpx.request(
                    "GET", url, headers=headers, params=params, json=params, timeout=timeout
                )
            elif action == Action.GET:
                response = httpx.get(
                    url, headers=headers, params=params, timeout=timeout
                )
            elif action == Action.UPLOAD:
                # httpx sets the multipart Content-Type (with its boundary) itself.
                upload_headers = {
                    k: v for k, v in headers.items() if k != "Content-Type"}
                response = httpx.post(
                    url, headers=upload_headers, files=files, params=params,
                    timeout=max(timeout, FILE_TRANSFER_TIMEOUT)
                )
            elif action == Action.START or action == Action.STOP:
                if self._major_version <= 14:
                    response = httpx.post(
                        url, headers=headers, json=json_data, params=params, timeout=timeout
                    )
                else:
                    response = httpx.put(
                        url, headers=headers, json=json_data, params=params, timeout=timeout
                    )
            else:
                raise ValueError("Invalid action specified")
        except httpx.RequestError as e:
            raise FessAPIClientError(
                status_code=-1,
                content=f"Network error: {str(e)}"
            ) from e

        return self._parse_json(response)

    def _parse_json(self, response) -> dict:
        # Parse JSON response - Fess API returns JSON even for errors
        try:
            return response.json()
        except json.decoder.JSONDecodeError as e:
            # If JSON parsing fails, raise an exception with HTTP status info
            raise FessAPIClientError(
                status_code=response.status_code,
                content=f"Invalid JSON response (HTTP {response.status_code}): {response.text}"
            ) from e

    def _download(self, url: str, dest: Path) -> dict:
        """
        Streams a file download to ``dest``.

        Fess answers a failed download with a JSON error body, which is returned like any other
        response; a successful download returns ``{"response": {"status": 0, "path": ..., "size": ...}}``.
        The file is written next to ``dest`` first, so a failed transfer leaves no partial file.
        """
        part = dest.with_name(dest.name + ".part")
        headers = {"Authorization": self.admin_api_headers["Authorization"]}
        try:
            with httpx.stream(
                "GET", url, headers=headers, timeout=httpx.Timeout(self.timeout, read=60.0)
            ) as response:
                # A backup may itself be application/x-ndjson, so match the JSON error type exactly.
                if response.status_code != 200 or response.headers.get("content-type", "").startswith("application/json"):
                    response.read()
                    try:
                        return response.json()
                    except json.decoder.JSONDecodeError as e:
                        raise FessAPIClientError(
                            status_code=response.status_code,
                            content=f"Invalid JSON response (HTTP {response.status_code}): {response.text}"
                        ) from e
                size = 0
                with part.open("wb") as f:
                    for chunk in response.iter_bytes():
                        f.write(chunk)
                        size += len(chunk)
            part.replace(dest)
        except httpx.HTTPError as e:
            raise FessAPIClientError(
                status_code=-1,
                content=f"Network error: {str(e)}"
            ) from e
        finally:
            part.unlink(missing_ok=True)
        return {"response": {"status": 0, "path": str(dest), "size": size}}

    def ping(self) -> dict:
        """
        Sends a GET request to the health endpoint of the API to check the service status.

        Fess 15.7+ serves the health check at ``/api/v2/health`` (the legacy
        ``/api/v1/health`` was removed); earlier versions use ``/api/v1/health``.

        Returns:
            dict: The response from the health endpoint, typically containing service health information.
        """
        if self.is_api_v2:
            url = f"{self.base_url}/api/v2/health"
        else:
            url = f"{self.base_url}/api/v1/health"
        return self.send_request(Action.GET, url, is_admin=False)

    # Dictionary APIs

    def get_dicts(self) -> dict:
        """
        Retrieves the dictionary files (type, id, path and timestamp).
        """
        url = f"{self.base_url}/api/admin/dict"
        return self.send_request(Action.GET, url)

    def list_dict_items(self, dict_type: str, dict_id: str, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a page of the entries of a dictionary file.
        """
        url = f"{self.base_url}/api/admin/dict/{dict_type}/settings/{dict_id}"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    def get_dict_item(self, dict_type: str, dict_id: str, item_id: int) -> dict:
        """
        Retrieves an entry of a dictionary file by ID.
        """
        url = f"{self.base_url}/api/admin/dict/{dict_type}/setting/{dict_id}/{item_id}"
        return self.send_request(Action.GET, url)

    def create_dict_item(self, dict_type: str, dict_id: str, config: dict) -> dict:
        """
        Creates an entry in a dictionary file.
        """
        url = f"{self.base_url}/api/admin/dict/{dict_type}/setting/{dict_id}"
        return self.send_request(Action.CREATE, url, json_data=config)

    def update_dict_item(self, dict_type: str, dict_id: str, config: dict) -> dict:
        """
        Replaces an entry of a dictionary file (config carries the entry's ID).
        """
        url = f"{self.base_url}/api/admin/dict/{dict_type}/setting/{dict_id}"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_dict_item(self, dict_type: str, dict_id: str, item_id: int) -> dict:
        """
        Deletes an entry of a dictionary file by ID.
        """
        url = f"{self.base_url}/api/admin/dict/{dict_type}/setting/{dict_id}/{item_id}"
        return self.send_request(Action.DELETE, url)

    def _upload_file(self, url: str, field: str, file_path: str, what: str) -> dict:
        """
        Uploads a local file as the multipart field ``field``.

        Fess 15.6 to 15.8 only route the upload as PUT and cannot read a multipart
        PUT, so no upload is possible there (fixed in 15.9, which accepts POST).
        """
        if (15, 6) <= (self._major_version, self._minor_version) < (15, 9):
            return {"response": {
                "status": 1,
                "message": f"{what} upload is not supported by Fess 15.6 to 15.8 "
                           "(the server cannot read a multipart PUT); it needs Fess 15.9 or 14.x.",
            }}
        with open(file_path, "rb") as f:
            files = {field: (os.path.basename(file_path), f.read(), "application/octet-stream")}
        return self.send_request(Action.UPLOAD, url, files=files)

    def _download_bytes(self, url: str) -> bytes:
        """
        Downloads a file. Raises FessAPIClientError when Fess does not
        return the file (it answers with a JSON error instead).
        """
        try:
            response = httpx.get(
                url, headers=self.admin_api_headers,
                timeout=max(self.timeout, FILE_TRANSFER_TIMEOUT))
        except httpx.RequestError as e:
            raise FessAPIClientError(
                status_code=-1, content=f"Network error: {str(e)}") from e
        if response.status_code != 200 or response.headers.get("content-type", "").startswith("application/json"):
            try:
                message = response.json().get("response", {}).get("message", "")
            except ValueError:
                message = response.text
            raise FessAPIClientError(status_code=response.status_code, content=message)
        return response.content

    def upload_dict(self, dict_type: str, dict_id: str, file_path: str) -> dict:
        """
        Replaces a dictionary file with the content of a local file.
        """
        url = f"{self.base_url}/api/admin/dict/{dict_type}/upload/{dict_id}"
        return self._upload_file(url, DICT_UPLOAD_FIELDS[dict_type], file_path, "Dictionary")

    def download_dict(self, dict_type: str, dict_id: str) -> bytes:
        """
        Downloads a dictionary file.
        """
        return self._download_bytes(f"{self.base_url}/api/admin/dict/{dict_type}/download/{dict_id}")

    # Role APIs

    def create_role(
        self, name: str, attributes: Optional[Dict[str, str]] = None
    ) -> dict:
        """
        Creates a new role with the specified name and optional attributes.

        Args:
            name (str): The name of the role to be created.
            attributes (Optional[Dict[str, str]]): A dictionary of additional attributes
                to associate with the role. Defaults to None.

        Returns:
            dict: The response from the server after attempting to create the role.
        """
        url = f"{self.base_url}/api/admin/role/setting"
        data = {
            "crud_mode": 1,  # 1 indicates 'create'
            "name": name,
        }
        if attributes:
            data["attributes"] = attributes
        return self.send_request(Action.CREATE, url, json_data=data)

    def update_role(self, config: dict) -> dict:
        """
        Updates an existing role with the provided configuration.

        Args:
            config (dict): A dictionary containing the role configuration to update.

        Returns:
            dict: The response from the server after attempting to update the role.
        """
        url = f"{self.base_url}/api/admin/role/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_role(self, role_id: str) -> dict:
        """
        Deletes a role by its ID.

        Args:
            role_id (str): The ID of the role to delete.

        Returns:
            dict: The response from the server after attempting to delete the role.
        """
        url = f"{self.base_url}/api/admin/role/setting/{role_id}"
        return self.send_request(Action.DELETE, url)

    def get_role(self, role_id: str) -> dict:
        """
        Retrieves the details of a role by its ID.

        Args:
            role_id (str): The ID of the role to retrieve.

        Returns:
            dict: The response from the server containing role details.
        """
        url = f"{self.base_url}/api/admin/role/setting/{role_id}"
        return self.send_request(Action.GET, url)

    def list_roles(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieve a paginated list of roles from the server.

        Args:
            page (int, optional): The page number to retrieve. Defaults to 1.
            size (int, optional): The number of roles per page. Defaults to 100.

        Returns:
            dict: A dictionary containing the response data with the list of roles.

        Raises:
            httpx.HTTPStatusError: If the HTTP request returns an error status code.
        """
        url = f"{self.base_url}/api/admin/role/settings"
        params = {
            "page": page,
            "size": size,
        }
        return self.send_request(Action.LIST, url, params=params)

    # Group APIs

    def create_group(
        self, name: str, attributes: Optional[Dict[str, str]] = None
    ) -> dict:
        """
        Creates a new group with the specified name and optional attributes.

        Args:
            name (str): The name of the group to be created.
            attributes (Optional[Dict[str, str]]): A dictionary of additional attributes
                to associate with the group. Defaults to None.

        Returns:
            dict: The response from the server after attempting to create the group.
        """
        url = f"{self.base_url}/api/admin/group/setting"
        data = {
            "crud_mode": 1,  # 1 indicates 'create'
            "name": name,
        }
        if attributes:
            data["attributes"] = attributes
        return self.send_request(Action.CREATE, url, json_data=data)

    def update_group(self, config: dict) -> dict:
        """
        Updates an existing group with the provided configuration.
        Args:
            config (dict): A dictionary containing the group configuration to update.
        Returns:
            dict: The response from the server after attempting to update the group.
        """
        url = f"{self.base_url}/api/admin/group/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_group(self, group_id: str) -> dict:
        """
        Deletes a group by its ID.

        Args:
            group_id (str): The ID of the group to delete.

        Returns:
            dict: The response from the server after attempting to delete the group.
        """
        url = f"{self.base_url}/api/admin/group/setting/{group_id}"
        return self.send_request(Action.DELETE, url)

    def get_group(self, group_id: str) -> dict:
        """
        Retrieves the details of a group by its ID.

        Args:
            group_id (str): The ID of the group to retrieve.

        Returns:
            dict: The response from the server containing group details.
        """
        url = f"{self.base_url}/api/admin/group/setting/{group_id}"
        return self.send_request(Action.GET, url)

    def list_groups(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieve a paginated list of groups from the server.

        Args:
            page (int, optional): The page number to retrieve. Defaults to 1.
            size (int, optional): The number of groups per page. Defaults to 100.

        Returns:
            dict: A dictionary containing the response data with the list of groups.

        Raises:
            httpx.HTTPStatusError: If the HTTP request returns an error status code.
        """
        url = f"{self.base_url}/api/admin/group/settings"
        params = {
            "page": page,
            "size": size,
        }
        return self.send_request(Action.LIST, url, params=params)

    # User APIs

    def create_user(
        self,
        name: str,
        password: Optional[str] = None,
        confirm_password: Optional[str] = None,
        attributes: Optional[Dict[str, str]] = None,
        roles: Optional[List[str]] = None,
        groups: Optional[List[str]] = None,
    ) -> dict:
        """
        Creates a new user in the system with the specified details.

        Args:
            name (str): The name of the user to be created.
            password (Optional[str], optional): The password for the user. Defaults to None.
            confirm_password (Optional[str], optional): Confirmation of the password. Defaults to None.
            attributes (Optional[Dict[str, str]], optional): Additional attributes for the user as key-value pairs. Defaults to None.
            roles (Optional[List[str]], optional): A list of roles to assign to the user. Defaults to None.
            groups (Optional[List[str]], optional): A list of groups to assign the user to. Defaults to None.

        Returns:
            dict: The response from the server after attempting to create the user.
        """
        url = f"{self.base_url}/api/admin/user/setting"
        data = {
            "crud_mode": 1,
            "name": name,
        }
        if password:
            data["password"] = password
        if confirm_password:
            data["confirm_password"] = confirm_password
        if attributes:
            data["attributes"] = attributes
        if roles:
            data["roles"] = roles
        if groups:
            data["groups"] = groups
        return self.send_request(Action.CREATE, url, json_data=data)

    def update_user(self, config: dict) -> dict:
        """
        Updates an existing user with the provided configuration.

        Args:
            config (dict): A dictionary containing the user configuration to update.

        Returns:
            dict: The response from the server after attempting to update the user.
        """
        url = f"{self.base_url}/api/admin/user/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_user(self, user_id: str) -> dict:
        """
        Deletes a user by their ID.

        Args:
            user_id (str): The ID of the user to delete.

        Returns:
            dict: The response from the server after attempting to delete the user.
        """
        url = f"{self.base_url}/api/admin/user/setting/{user_id}"
        return self.send_request(Action.DELETE, url)

    def get_user(self, user_id: str) -> dict:
        """
        Retrieves the details of a user by their ID.

        Args:
            user_id (str): The ID of the user to retrieve.

        Returns:
            dict: The response from the server containing user details.
        """
        url = f"{self.base_url}/api/admin/user/setting/{user_id}"
        return self.send_request(Action.GET, url)

    def list_users(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a paginated list of users from the server.

        Args:
            page (int, optional): The page number to retrieve. Defaults to 1.
            size (int, optional): The number of users per page. Defaults to 100.

        Returns:
            dict: A dictionary containing the response data from the server.
        """
        url = f"{self.base_url}/api/admin/user/settings"
        params = {
            "page": page,
            "size": size,
        }
        return self.send_request(Action.LIST, url, params=params)

    # WebConfig APIs

    def create_webconfig(self, config: dict) -> dict:
        """
        Creates a new WebConfig.
        """
        url = f"{self.base_url}/api/admin/webconfig/setting"
        return self.send_request(Action.CREATE, url, json_data=config)

    def update_webconfig(self, config: dict) -> dict:
        """
        Updates an existing WebConfig.
        """
        url = f"{self.base_url}/api/admin/webconfig/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_webconfig(self, config_id: str) -> dict:
        """
        Deletes a WebConfig by ID.
        """
        url = f"{self.base_url}/api/admin/webconfig/setting/{config_id}"
        return self.send_request(Action.DELETE, url)

    def get_webconfig(self, config_id: str) -> dict:
        """
        Retrieves a WebConfig by ID.
        """
        url = f"{self.base_url}/api/admin/webconfig/setting/{config_id}"
        return self.send_request(Action.GET, url)

    def list_webconfigs(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of WebConfigs.
        """
        url = f"{self.base_url}/api/admin/webconfig/settings"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    # FileConfig APIs

    def create_fileconfig(self, config: dict) -> dict:
        """
        Creates a new FileConfig.
        """
        url = f"{self.base_url}/api/admin/fileconfig/setting"
        return self.send_request(Action.CREATE, url, json_data=config)

    def update_fileconfig(self, config: dict) -> dict:
        """
        Updates an existing FileConfig.
        """
        url = f"{self.base_url}/api/admin/fileconfig/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_fileconfig(self, config_id: str) -> dict:
        """
        Deletes a FileConfig by ID.
        """
        url = f"{self.base_url}/api/admin/fileconfig/setting/{config_id}"
        return self.send_request(Action.DELETE, url)

    def get_fileconfig(self, config_id: str) -> dict:
        """
        Retrieves a FileConfig by ID.
        """
        url = f"{self.base_url}/api/admin/fileconfig/setting/{config_id}"
        return self.send_request(Action.GET, url)

    def list_fileconfigs(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of FileConfigs.
        """
        url = f"{self.base_url}/api/admin/fileconfig/settings"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    # DataConfig APIs

    def create_dataconfig(self, config: dict) -> dict:
        """
        Creates a new DataConfig.
        """
        url = f"{self.base_url}/api/admin/dataconfig/setting"
        return self.send_request(Action.CREATE, url, json_data=config)

    def update_dataconfig(self, config: dict) -> dict:
        """
        Updates an existing DataConfig.
        """
        url = f"{self.base_url}/api/admin/dataconfig/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_dataconfig(self, config_id: str) -> dict:
        """
        Deletes a DataConfig by ID.
        """
        url = f"{self.base_url}/api/admin/dataconfig/setting/{config_id}"
        return self.send_request(Action.DELETE, url)

    def get_dataconfig(self, config_id: str) -> dict:
        """
        Retrieves a DataConfig by ID.
        """
        url = f"{self.base_url}/api/admin/dataconfig/setting/{config_id}"
        return self.send_request(Action.GET, url)

    def list_dataconfigs(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of DataConfigs.
        """
        url = f"{self.base_url}/api/admin/dataconfig/settings"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    # Scheduler APIs

    def create_scheduler(self, config: dict) -> dict:
        """
        Creates a new Scheduler.
        """
        url = f"{self.base_url}/api/admin/scheduler/setting"
        return self.send_request(Action.CREATE, url, json_data=config)

    def update_scheduler(self, config: dict) -> dict:
        """
        Updates an existing Scheduler.
        """
        url = f"{self.base_url}/api/admin/scheduler/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_scheduler(self, scheduler_id: str) -> dict:
        """
        Deletes a Scheduler by ID.
        """
        url = f"{self.base_url}/api/admin/scheduler/setting/{scheduler_id}"
        return self.send_request(Action.DELETE, url)

    def get_scheduler(self, scheduler_id: str) -> dict:
        """
        Retrieves a Scheduler by ID.
        """
        url = f"{self.base_url}/api/admin/scheduler/setting/{scheduler_id}"
        return self.send_request(Action.GET, url)

    def list_schedulers(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of Schedulers.
        """
        url = f"{self.base_url}/api/admin/scheduler/settings"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    def start_scheduler(self, scheduler_id: str) -> dict:
        """
        Starts a Scheduler by ID.
        """
        url = f"{self.base_url}/api/admin/scheduler/{scheduler_id}/start"
        return self.send_request(Action.START, url)

    def stop_scheduler(self, scheduler_id: str) -> dict:
        """
        Stops a Scheduler by ID.
        """
        url = f"{self.base_url}/api/admin/scheduler/{scheduler_id}/stop"
        return self.send_request(Action.STOP, url)

    # JobLog APIs

    def delete_joblog(self, joblog_id: str) -> dict:
        """
        Deletes a JobLog by ID.
        """
        url = f"{self.base_url}/api/admin/joblog/log/{joblog_id}"
        return self.send_request(Action.DELETE, url)

    def get_joblog(self, joblog_id: str) -> dict:
        """
        Retrieves a JobLog by ID.
        """
        url = f"{self.base_url}/api/admin/joblog/log/{joblog_id}"
        return self.send_request(Action.GET, url)

    def list_joblogs(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of JobLogs.
        """
        url = f"{self.base_url}/api/admin/joblog/logs"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    # AccessToken APIs

    def create_accesstoken(self, config: dict) -> dict:
        """
        Creates a new AccessToken.
        """
        url = f"{self.base_url}/api/admin/accesstoken/setting"
        return self.send_request(Action.CREATE, url, json_data=config)

    def update_accesstoken(self, config: dict) -> dict:
        """
        Updates an existing AccessToken.
        """
        url = f"{self.base_url}/api/admin/accesstoken/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_accesstoken(self, config_id: str) -> dict:
        """
        Deletes a AccessToken by ID.
        """
        url = f"{self.base_url}/api/admin/accesstoken/setting/{config_id}"
        return self.send_request(Action.DELETE, url)

    def get_accesstoken(self, config_id: str) -> dict:
        """
        Retrieves a AccessToken by ID.
        """
        url = f"{self.base_url}/api/admin/accesstoken/setting/{config_id}"
        return self.send_request(Action.GET, url)

    def list_accesstokens(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of AccessTokens.
        """
        url = f"{self.base_url}/api/admin/accesstoken/settings"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    # CrawlingInfo APIs

    def get_crawlinginfo_progress(self) -> dict:
        """
        Retrieves the progress of the running crawls (Fess 15.10 and later).
        """
        url = f"{self.base_url}/api/admin/crawlinginfo/progress"
        return self.send_request(Action.GET, url)

    def delete_all_crawlinginfos(self) -> dict:
        """
        Deletes every CrawlingInfo session except the running ones.
        """
        url = f"{self.base_url}/api/admin/crawlinginfo/all"
        return self.send_request(Action.DELETE, url)

    def delete_crawlinginfo(self, crawlinginfo_id: str) -> dict:
        """
        Deletes a CrawlingInfo by ID.
        """
        url = f"{self.base_url}/api/admin/crawlinginfo/log/{crawlinginfo_id}"
        return self.send_request(Action.DELETE, url)

    def get_crawlinginfo(self, crawlinginfo_id: str) -> dict:
        """
        Retrieves a CrawlingInfo by ID.
        """
        url = f"{self.base_url}/api/admin/crawlinginfo/log/{crawlinginfo_id}"
        return self.send_request(Action.GET, url)

    def list_crawlinginfos(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of CrawlingInfos.
        """
        url = f"{self.base_url}/api/admin/crawlinginfo/logs"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    # FailureUrl APIs

    def delete_failureurl(self, failureurl_id: str) -> dict:
        """
        Deletes a FailureUrl by ID.
        """
        url = f"{self.base_url}/api/admin/failureurl/log/{failureurl_id}"
        return self.send_request(Action.DELETE, url)

    def delete_all_failureurls(self) -> dict:
        """
        Deletes all FailureUrls.
        """
        url = f"{self.base_url}/api/admin/failureurl/all"
        return self.send_request(Action.DELETE, url)

    def get_failureurl(self, failureurl_id: str) -> dict:
        """
        Retrieves a FailureUrl by ID.
        """
        url = f"{self.base_url}/api/admin/failureurl/log/{failureurl_id}"
        return self.send_request(Action.GET, url)

    def list_failureurls(self, page: int = 1, size: int = 100, filters: Optional[Dict[str, object]] = None) -> dict:
        """
        Retrieves a list of FailureUrls, optionally narrowed by url, error_name,
        error_count_min and error_count_max.
        """
        url = f"{self.base_url}/api/admin/failureurl/logs"
        params = {"page": page, "size": size, **(filters or {})}
        return self.send_request(Action.LIST, url, params=params)

    # Theme APIs

    def get_available_themes(self) -> dict:
        """
        Retrieves the themes that can be installed (Fess 15.9+).
        """
        url = f"{self.base_url}/api/admin/theme/available"
        return self.send_request(Action.GET, url)

    def install_theme(self, name: str, version: str) -> dict:
        """
        Installs a theme by name and version (Fess 15.9+).
        """
        url = f"{self.base_url}/api/admin/theme"
        return self.send_request(Action.CREATE, url, json_data={"name": name, "version": version})

    # Searchlist (document) APIs

    def search_documents(
        self,
        query: Optional[str] = None,
        start: Optional[int] = None,
        size: Optional[int] = None,
        sort: Optional[str] = None,
        lang: Optional[List[str]] = None,
        offset: Optional[int] = None,
    ) -> dict:
        """
        Searches the indexed documents. start is the 0-based offset of the first hit;
        the server caps size at paging.search.page.max.size (100 by default).
        offset is the "offset" the previous response reported: with rank fusion the
        pages after the first are exact only when it is sent back (0 when not fused).
        """
        url = f"{self.base_url}/api/admin/searchlist/docs"
        params = {
            key: value
            for key, value in (
                ("q", query),
                ("start", start),
                ("size", size),
                ("sort", sort),
                ("lang", lang),
                ("offset", offset),
            )
            if value is not None
        }
        return self.send_request(Action.LIST, url, params=params)

    def get_document(self, doc_id: str) -> dict:
        """
        Retrieves an indexed document by its doc_id.
        """
        url = f"{self.base_url}/api/admin/searchlist/doc/{doc_id}"
        return self.send_request(Action.GET, url)

    def create_document(self, doc: dict) -> dict:
        """
        Indexes a new document. The server requires url, title, role and boost.
        """
        url = f"{self.base_url}/api/admin/searchlist/doc"
        return self.send_request(Action.CREATE, url, json_data={"doc": doc})

    def update_document(self, doc: dict) -> dict:
        """
        Updates an indexed document identified by doc["doc_id"]. The fields in doc are
        merged over the stored document, but the server validates doc on its own, so
        url, title, role and boost must be present.
        """
        url = f"{self.base_url}/api/admin/searchlist/doc"
        return self.send_request(Action.EDIT, url, json_data={"doc": doc})

    def delete_document(self, doc_id: str) -> dict:
        """
        Deletes an indexed document by its doc_id.
        """
        url = f"{self.base_url}/api/admin/searchlist/doc/{doc_id}"
        return self.send_request(Action.DELETE, url)

    def delete_documents_by_query(self, query: str) -> dict:
        """
        Deletes every indexed document matching the query.
        """
        url = f"{self.base_url}/api/admin/searchlist/query"
        return self.send_request(Action.DELETE, url, json_data={"q": query})

    # Documents APIs

    def bulk_index_documents(self, documents: List[dict]) -> dict:
        """
        Indexes several documents in one request (POST on Fess 14, PUT on 15).
        """
        url = f"{self.base_url}/api/admin/documents/bulk"
        return self.send_request(Action.EDIT, url, json_data={"documents": documents})
    # General APIs

    def get_general(self) -> dict:
        """
        Retrieves the General system settings.
        """
        url = f"{self.base_url}/api/admin/general"
        return self.send_request(Action.GET, url)

    def update_general(self, setting: dict) -> dict:
        """
        Updates the General system settings. The server merges the request with the stored
        settings: a key that is left out (or null) keeps its stored value.
        """
        url = f"{self.base_url}/api/admin/general"
        return self.send_request(Action.EDIT, url, json_data=setting)

    # Plugin APIs

    def get_installed_plugins(self) -> dict:
        """
        Retrieves the installed plugins.
        """
        url = f"{self.base_url}/api/admin/plugin/installed"
        return self.send_request(Action.GET, url)

    def get_available_plugins(self) -> dict:
        """
        Retrieves the plugins that can be installed.
        """
        url = f"{self.base_url}/api/admin/plugin/available"
        return self.send_request(Action.GET, url)

    def install_plugin(self, name: str, version: str) -> dict:
        """
        Installs a plugin by name and version.
        """
        url = f"{self.base_url}/api/admin/plugin"
        return self.send_request(Action.CREATE, url, json_data={"name": name, "version": version})

    def uninstall_plugin(self, name: str, version: str) -> dict:
        """
        Uninstalls a plugin by name and version (the request carries a JSON body).
        """
        url = f"{self.base_url}/api/admin/plugin"
        return self.send_request(Action.DELETE, url, json_data={"name": name, "version": version})

    # Storage APIs
    # The storage endpoints identify an object by the URL-safe Base64 of its path ("dir/file").

    def get_storage_items(self, path: str = "") -> dict:
        """
        Lists the objects and directories under a path (the bucket root when empty).
        """
        url = f"{self.base_url}/api/admin/storage/list"
        if path:
            url = f"{url}/{encode_to_urlsafe_base64(path)}"
        return self.send_request(Action.GET, url)

    def download_storage_file(self, path: str) -> httpx.Response:
        """
        Downloads an object. Returns the raw response: the body is the object on success and a
        JSON error otherwise, so the caller decides by Content-Type.
        """
        url = f"{self.base_url}/api/admin/storage/download/{encode_to_urlsafe_base64(path)}/"
        try:
            return httpx.get(url, headers=self.admin_api_headers, timeout=self.timeout)
        except httpx.RequestError as e:
            raise FessAPIClientError(
                status_code=-1,
                content=f"Network error: {str(e)}"
            ) from e

    def delete_storage_file(self, path: str) -> dict:
        """
        Deletes an object.
        """
        url = f"{self.base_url}/api/admin/storage/delete/{encode_to_urlsafe_base64(path)}/"
        return self.send_request(Action.DELETE, url)

    def upload_storage_file(self, file_path: Path, directory: str = "") -> dict:
        """
        Uploads a local file as multipart/form-data into a directory of the storage.

        Fess 15.6 to 15.8 declare the endpoint as PUT only and do not parse a multipart PUT
        (the server answers "file is required."), so no request is sent there.
        """
        if (15, 6) <= (self._major_version, self._minor_version) <= (15, 8):
            return {"response": {
                "status": 1,
                "message": "Fess 15.6 to 15.8 cannot receive uploads through the admin API (fixed in 15.9).",
            }}
        url = f"{self.base_url}/api/admin/storage/upload/"
        # no Content-Type: httpx sets the multipart boundary
        headers = {"Authorization": self.admin_api_headers["Authorization"]}
        try:
            with file_path.open("rb") as f:
                response = httpx.post(
                    url, headers=headers, data={"path": directory.strip("/")},
                    files={"file": (file_path.name, f)}, timeout=self.timeout
                )
        except httpx.RequestError as e:
            raise FessAPIClientError(
                status_code=-1,
                content=f"Network error: {str(e)}"
            ) from e
        return self._parse_json(response)

    # SystemInfo / Stats APIs

    def get_systeminfo(self) -> dict:
        """
        Retrieves the system information (bug report, environment, Fess and system properties).
        """
        url = f"{self.base_url}/api/admin/systeminfo"
        return self.send_request(Action.GET, url)

    def get_stats(self) -> dict:
        """
        Retrieves the server statistics (JVM, OS, process, engine and filesystem).
        """
        url = f"{self.base_url}/api/admin/stats"
        return self.send_request(Action.GET, url)

    # Log APIs

    def get_log_files(self) -> dict:
        """
        Retrieves the log files in the log directory of the Fess server.
        """
        url = f"{self.base_url}/api/admin/log/files"
        return self.send_request(Action.GET, url)

    def download_log_file(self, log_id: str, dest: Path) -> dict:
        """
        Downloads a log file to ``dest``. ``log_id`` is the ``id`` returned by get_log_files.
        """
        url = f"{self.base_url}/api/admin/log/file/{log_id}"
        return self._download(url, dest)

    # Backup APIs

    def get_backup_files(self) -> dict:
        """
        Retrieves the files that can be downloaded as a backup.
        """
        url = f"{self.base_url}/api/admin/backup/files"
        return self.send_request(Action.GET, url)

    def download_backup_file(self, backup_id: str, dest: Path) -> dict:
        """
        Downloads a backup file to ``dest``. ``backup_id`` is the ``id`` returned by get_backup_files.
        """
        # An id such as "fess_config.bulk" ends in an extension, and Fess answers such a path
        # with a bare "404 Not Found." instead of running the action; the trailing slash avoids it.
        url = f"{self.base_url}/api/admin/backup/file/{backup_id}/"
        return self._download(url, dest)

    # Maintenance APIs (Fess 15.10 or later)

    def get_maintenance_status(self) -> dict:
        """
        Retrieves which maintenance operations are running.
        """
        url = f"{self.base_url}/api/admin/maintenance"
        return self.send_request(Action.GET, url)

    def reindex_documents(self, body: dict) -> dict:
        """
        Starts to copy the documents into a new index.
        """
        url = f"{self.base_url}/api/admin/maintenance/reindex"
        return self.send_request(Action.EDIT, url, json_data=body, min_timeout=MAINTENANCE_TIMEOUT)

    def reload_document_index(self) -> dict:
        """
        Starts to close and reopen the document index.
        """
        url = f"{self.base_url}/api/admin/maintenance/reload"
        return self.send_request(Action.EDIT, url, min_timeout=MAINTENANCE_TIMEOUT)

    def delete_crawler_index(self) -> dict:
        """
        Starts to delete the crawler indices.
        """
        url = f"{self.base_url}/api/admin/maintenance/crawler"
        return self.send_request(Action.DELETE, url)

    def rebuild_config_indices(self, body: dict) -> dict:
        """
        Starts to rebuild the selected configuration indices.
        """
        url = f"{self.base_url}/api/admin/maintenance/rebuild"
        return self.send_request(Action.EDIT, url, json_data=body)

    def download_diagnostic(self, dest: Path) -> dict:
        """
        Downloads the diagnostic zip file to ``dest``.
        """
        url = f"{self.base_url}/api/admin/maintenance/diagnostic"
        return self._download(url, dest)

    # Suggest APIs

    def get_suggest_info(self) -> dict:
        """
        Retrieves the number of words in the suggest index.
        """
        url = f"{self.base_url}/api/admin/suggest"
        return self.send_request(Action.GET, url)

    def delete_all_suggest_words(self) -> dict:
        """
        Deletes every word from the suggest index.
        """
        url = f"{self.base_url}/api/admin/suggest/all"
        return self.send_request(Action.DELETE, url)

    def delete_document_suggest_words(self) -> dict:
        """
        Deletes the words that come from documents from the suggest index.
        """
        url = f"{self.base_url}/api/admin/suggest/document"
        return self.send_request(Action.DELETE, url)

    def delete_query_suggest_words(self) -> dict:
        """
        Deletes the words that come from search queries from the suggest index.
        """
        url = f"{self.base_url}/api/admin/suggest/query"
        return self.send_request(Action.DELETE, url)

    # WebAuth APIs

    def create_webauth(self, config: dict) -> dict:
        """
        Creates a new WebAuth.
        """
        url = f"{self.base_url}/api/admin/webauth/setting"
        return self.send_request(Action.CREATE, url, json_data=config)

    def update_webauth(self, config: dict) -> dict:
        """
        Updates an existing WebAuth.
        """
        url = f"{self.base_url}/api/admin/webauth/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_webauth(self, config_id: str) -> dict:
        """
        Deletes a WebAuth by ID.
        """
        url = f"{self.base_url}/api/admin/webauth/setting/{config_id}"
        return self.send_request(Action.DELETE, url)

    def get_webauth(self, config_id: str) -> dict:
        """
        Retrieves a WebAuth by ID.
        """
        url = f"{self.base_url}/api/admin/webauth/setting/{config_id}"
        return self.send_request(Action.GET, url)

    def list_webauths(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of WebAuths.
        """
        url = f"{self.base_url}/api/admin/webauth/settings"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    # FileAuth APIs

    def create_fileauth(self, config: dict) -> dict:
        """
        Creates a new FileAuth.
        """
        url = f"{self.base_url}/api/admin/fileauth/setting"
        return self.send_request(Action.CREATE, url, json_data=config)

    def update_fileauth(self, config: dict) -> dict:
        """
        Updates an existing FileAuth.
        """
        url = f"{self.base_url}/api/admin/fileauth/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_fileauth(self, config_id: str) -> dict:
        """
        Deletes a FileAuth by ID.
        """
        url = f"{self.base_url}/api/admin/fileauth/setting/{config_id}"
        return self.send_request(Action.DELETE, url)

    def get_fileauth(self, config_id: str) -> dict:
        """
        Retrieves a FileAuth by ID.
        """
        url = f"{self.base_url}/api/admin/fileauth/setting/{config_id}"
        return self.send_request(Action.GET, url)

    def list_fileauths(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of FileAuths.
        """
        url = f"{self.base_url}/api/admin/fileauth/settings"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    # BadWord APIs

    def create_badword(self, config: dict) -> dict:
        """
        Creates a new BadWord.
        """
        url = f"{self.base_url}/api/admin/badword/setting"
        return self.send_request(Action.CREATE, url, json_data=config)

    def update_badword(self, config: dict) -> dict:
        """
        Updates an existing BadWord.
        """
        url = f"{self.base_url}/api/admin/badword/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_badword(self, config_id: str) -> dict:
        """
        Deletes a BadWord by ID.
        """
        url = f"{self.base_url}/api/admin/badword/setting/{config_id}"
        return self.send_request(Action.DELETE, url)

    def get_badword(self, config_id: str) -> dict:
        """
        Retrieves a BadWord by ID.
        """
        url = f"{self.base_url}/api/admin/badword/setting/{config_id}"
        return self.send_request(Action.GET, url)

    def list_badwords(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of BadWords.
        """
        url = f"{self.base_url}/api/admin/badword/settings"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    def upload_badword(self, file_path: str) -> dict:
        """
        Imports BadWords from a local CSV file; Fess imports it in the background.
        """
        url = f"{self.base_url}/api/admin/badword/upload"
        return self._upload_file(url, "badWordFile", file_path, "BadWord CSV")

    def download_badword(self) -> bytes:
        """
        Downloads the BadWords as CSV.
        """
        return self._download_bytes(f"{self.base_url}/api/admin/badword/download")

    # BoostDoc APIs

    def create_boostdoc(self, config: dict) -> dict:
        """
        Creates a new BoostDoc.
        """
        url = f"{self.base_url}/api/admin/boostdoc/setting"
        return self.send_request(Action.CREATE, url, json_data=config)

    def update_boostdoc(self, config: dict) -> dict:
        """
        Updates an existing BoostDoc.
        """
        url = f"{self.base_url}/api/admin/boostdoc/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_boostdoc(self, config_id: str) -> dict:
        """
        Deletes a BoostDoc by ID.
        """
        url = f"{self.base_url}/api/admin/boostdoc/setting/{config_id}"
        return self.send_request(Action.DELETE, url)

    def get_boostdoc(self, config_id: str) -> dict:
        """
        Retrieves a BoostDoc by ID.
        """
        url = f"{self.base_url}/api/admin/boostdoc/setting/{config_id}"
        return self.send_request(Action.GET, url)

    def list_boostdocs(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of BoostDocs.
        """
        url = f"{self.base_url}/api/admin/boostdoc/settings"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    # DuplicateHost APIs

    def create_duplicatehost(self, config: dict) -> dict:
        """
        Creates a new DuplicateHost.
        """
        url = f"{self.base_url}/api/admin/duplicatehost/setting"
        return self.send_request(Action.CREATE, url, json_data=config)

    def update_duplicatehost(self, config: dict) -> dict:
        """
        Updates an existing DuplicateHost.
        """
        url = f"{self.base_url}/api/admin/duplicatehost/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_duplicatehost(self, config_id: str) -> dict:
        """
        Deletes a DuplicateHost by ID.
        """
        url = f"{self.base_url}/api/admin/duplicatehost/setting/{config_id}"
        return self.send_request(Action.DELETE, url)

    def get_duplicatehost(self, config_id: str) -> dict:
        """
        Retrieves a DuplicateHost by ID.
        """
        url = f"{self.base_url}/api/admin/duplicatehost/setting/{config_id}"
        return self.send_request(Action.GET, url)

    def list_duplicatehosts(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of DuplicateHosts.
        """
        url = f"{self.base_url}/api/admin/duplicatehost/settings"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    # ElevateWord APIs

    def create_elevateword(self, config: dict) -> dict:
        """
        Creates a new ElevateWord.
        """
        url = f"{self.base_url}/api/admin/elevateword/setting"
        return self.send_request(Action.CREATE, url, json_data=config)

    def update_elevateword(self, config: dict) -> dict:
        """
        Updates an existing ElevateWord.
        """
        url = f"{self.base_url}/api/admin/elevateword/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_elevateword(self, config_id: str) -> dict:
        """
        Deletes a ElevateWord by ID.
        """
        url = f"{self.base_url}/api/admin/elevateword/setting/{config_id}"
        return self.send_request(Action.DELETE, url)

    def get_elevateword(self, config_id: str) -> dict:
        """
        Retrieves a ElevateWord by ID.
        """
        url = f"{self.base_url}/api/admin/elevateword/setting/{config_id}"
        return self.send_request(Action.GET, url)

    def list_elevatewords(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of ElevateWords.
        """
        url = f"{self.base_url}/api/admin/elevateword/settings"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    def upload_elevateword(self, file_path: str) -> dict:
        """
        Imports ElevateWords from a local CSV file; Fess imports it in the background.
        """
        url = f"{self.base_url}/api/admin/elevateword/upload"
        return self._upload_file(url, "elevateWordFile", file_path, "ElevateWord CSV")

    def download_elevateword(self) -> bytes:
        """
        Downloads the ElevateWords as CSV.
        """
        return self._download_bytes(f"{self.base_url}/api/admin/elevateword/download")

    # KeyMatch APIs

    def create_keymatch(self, config: dict) -> dict:
        """
        Creates a new KeyMatch.
        """
        url = f"{self.base_url}/api/admin/keymatch/setting"
        return self.send_request(Action.CREATE, url, json_data=config)

    def update_keymatch(self, config: dict) -> dict:
        """
        Updates an existing KeyMatch.
        """
        url = f"{self.base_url}/api/admin/keymatch/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_keymatch(self, config_id: str) -> dict:
        """
        Deletes a KeyMatch by ID.
        """
        url = f"{self.base_url}/api/admin/keymatch/setting/{config_id}"
        return self.send_request(Action.DELETE, url)

    def get_keymatch(self, config_id: str) -> dict:
        """
        Retrieves a KeyMatch by ID.
        """
        url = f"{self.base_url}/api/admin/keymatch/setting/{config_id}"
        return self.send_request(Action.GET, url)

    def list_keymatchs(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of KeyMatchs.
        """
        url = f"{self.base_url}/api/admin/keymatch/settings"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    # LabelType APIs

    def create_labeltype(self, config: dict) -> dict:
        """
        Creates a new LabelType.
        """
        url = f"{self.base_url}/api/admin/labeltype/setting"
        return self.send_request(Action.CREATE, url, json_data=config)

    def update_labeltype(self, config: dict) -> dict:
        """
        Updates an existing LabelType.
        """
        url = f"{self.base_url}/api/admin/labeltype/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_labeltype(self, config_id: str) -> dict:
        """
        Deletes a LabelType by ID.
        """
        url = f"{self.base_url}/api/admin/labeltype/setting/{config_id}"
        return self.send_request(Action.DELETE, url)

    def get_labeltype(self, config_id: str) -> dict:
        """
        Retrieves a LabelType by ID.
        """
        url = f"{self.base_url}/api/admin/labeltype/setting/{config_id}"
        return self.send_request(Action.GET, url)

    def list_labeltypes(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of LabelTypes.
        """
        url = f"{self.base_url}/api/admin/labeltype/settings"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    # TagType APIs

    def create_tagtype(self, config: dict) -> dict:
        """
        Creates a new TagType.
        """
        url = f"{self.base_url}/api/admin/tagtype/setting"
        return self.send_request(Action.CREATE, url, json_data=config)

    def update_tagtype(self, config: dict) -> dict:
        """
        Updates an existing TagType.
        """
        url = f"{self.base_url}/api/admin/tagtype/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_tagtype(self, config_id: str) -> dict:
        """
        Deletes a TagType by ID.
        """
        url = f"{self.base_url}/api/admin/tagtype/setting/{config_id}"
        return self.send_request(Action.DELETE, url)

    def get_tagtype(self, config_id: str) -> dict:
        """
        Retrieves a TagType by ID.
        """
        url = f"{self.base_url}/api/admin/tagtype/setting/{config_id}"
        return self.send_request(Action.GET, url)

    def list_tagtypes(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of TagTypes.
        """
        url = f"{self.base_url}/api/admin/tagtype/settings"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    # PathMap APIs

    def create_pathmap(self, config: dict) -> dict:
        """
        Creates a new PathMap.
        """
        url = f"{self.base_url}/api/admin/pathmap/setting"
        return self.send_request(Action.CREATE, url, json_data=config)

    def update_pathmap(self, config: dict) -> dict:
        """
        Updates an existing PathMap.
        """
        url = f"{self.base_url}/api/admin/pathmap/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_pathmap(self, config_id: str) -> dict:
        """
        Deletes a PathMap by ID.
        """
        url = f"{self.base_url}/api/admin/pathmap/setting/{config_id}"
        return self.send_request(Action.DELETE, url)

    def get_pathmap(self, config_id: str) -> dict:
        """
        Retrieves a PathMap by ID.
        """
        url = f"{self.base_url}/api/admin/pathmap/setting/{config_id}"
        return self.send_request(Action.GET, url)

    def list_pathmaps(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of PathMaps.
        """
        url = f"{self.base_url}/api/admin/pathmap/settings"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    # RelatedContent APIs

    def create_relatedcontent(self, config: dict) -> dict:
        """
        Creates a new RelatedContent.
        """
        url = f"{self.base_url}/api/admin/relatedcontent/setting"
        return self.send_request(Action.CREATE, url, json_data=config)

    def update_relatedcontent(self, config: dict) -> dict:
        """
        Updates an existing RelatedContent.
        """
        url = f"{self.base_url}/api/admin/relatedcontent/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_relatedcontent(self, config_id: str) -> dict:
        """
        Deletes a RelatedContent by ID.
        """
        url = f"{self.base_url}/api/admin/relatedcontent/setting/{config_id}"
        return self.send_request(Action.DELETE, url)

    def get_relatedcontent(self, config_id: str) -> dict:
        """
        Retrieves a RelatedContent by ID.
        """
        url = f"{self.base_url}/api/admin/relatedcontent/setting/{config_id}"
        return self.send_request(Action.GET, url)

    def list_relatedcontents(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of RelatedContents.
        """
        url = f"{self.base_url}/api/admin/relatedcontent/settings"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    # RelatedQuery APIs

    def create_relatedquery(self, config: dict) -> dict:
        """
        Creates a new RelatedQuery.
        """
        url = f"{self.base_url}/api/admin/relatedquery/setting"
        return self.send_request(Action.CREATE, url, json_data=config)

    def update_relatedquery(self, config: dict) -> dict:
        """
        Updates an existing RelatedQuery.
        """
        url = f"{self.base_url}/api/admin/relatedquery/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_relatedquery(self, config_id: str) -> dict:
        """
        Deletes a RelatedQuery by ID.
        """
        url = f"{self.base_url}/api/admin/relatedquery/setting/{config_id}"
        return self.send_request(Action.DELETE, url)

    def get_relatedquery(self, config_id: str) -> dict:
        """
        Retrieves a RelatedQuery by ID.
        """
        url = f"{self.base_url}/api/admin/relatedquery/setting/{config_id}"
        return self.send_request(Action.GET, url)

    def list_relatedqueries(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of RelatedQueries.
        """
        url = f"{self.base_url}/api/admin/relatedquery/settings"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)

    # ReqHeader APIs

    def create_reqheader(self, config: dict) -> dict:
        """
        Creates a new ReqHeader.
        """
        url = f"{self.base_url}/api/admin/reqheader/setting"
        return self.send_request(Action.CREATE, url, json_data=config)

    def update_reqheader(self, config: dict) -> dict:
        """
        Updates an existing ReqHeader.
        """
        url = f"{self.base_url}/api/admin/reqheader/setting"
        return self.send_request(Action.EDIT, url, json_data=config)

    def delete_reqheader(self, config_id: str) -> dict:
        """
        Deletes a ReqHeader by ID.
        """
        url = f"{self.base_url}/api/admin/reqheader/setting/{config_id}"
        return self.send_request(Action.DELETE, url)

    def get_reqheader(self, config_id: str) -> dict:
        """
        Retrieves a ReqHeader by ID.
        """
        url = f"{self.base_url}/api/admin/reqheader/setting/{config_id}"
        return self.send_request(Action.GET, url)

    def list_reqheaders(self, page: int = 1, size: int = 100) -> dict:
        """
        Retrieves a list of ReqHeaders.
        """
        url = f"{self.base_url}/api/admin/reqheader/settings"
        params = {"page": page, "size": size}
        return self.send_request(Action.LIST, url, params=params)
