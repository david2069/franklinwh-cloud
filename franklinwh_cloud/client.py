"""Client for interacting with FranklinWH gateway API.

This module provides classes and functions to authenticate, send commands,
and retrieve statistics from FranklinWH energy gateway devices.
"""

from dataclasses import dataclass
from enum import Enum
import hashlib
import json
import re
from jsonschema import validate, ValidationError
import logging
import time
import zlib
from datetime import datetime, timedelta
import httpx


from .api import DEFAULT_URL_BASE
from .models import Stats, Current, Totals, GridStatus, empty_stats, ResolvedCapabilities
from .exceptions import (
    TokenExpiredException, AccountLockedException, InvalidCredentialsException,
    DeviceTimeoutException, GatewayOfflineException, InvalidOperatingMode,
    InvalidOperatingModeOption, UauthorizedRequest, BadRequestParsingError,
    InvalidTOUScheduleOption, FranklinWHTimeoutError, FranklinWHError,
    InvalidResponseError, FranklinWHConnectionError,
)
# Operating Workand Run mode constants
from franklinwh_cloud.const import RUN_STATUS, OPERATING_MODES, workModeType, TIME_OF_USE, SELF_CONSUMPTION, EMERGENCY_BACKUP
from franklinwh_cloud.const import MODE_MAP, MODE_TIME_OF_USE, MODE_SELF_CONSUMPTION, MODE_EMERGENCY_BACKUP, tou_json_schema

# Power Control Settings and Emergency Backup periods
from franklinwh_cloud.const import PCS_CONTROL, EMERGENCY_BACKUP_PERIODS
# TOU Schedule dispatch codes and wave types (tariffs)
from franklinwh_cloud.const import dispatchCodeType, DISPATCH_CODES, WaveType, WAVE_TYPES, valid_tou_modes
# NOTE: TOU Schedule presets (primarily for testing / examples)
from franklinwh_cloud.const.test_fixtures import (
    gap_schedule, export_to_grid_always, export_to_grid_peak2, 
    export_to_grid_peakonly, charge_from_grid, standby_schedule, 
    power_home_only, charge_from_solar, self_schedule, custom_schedule
)

# Mixin modules — each groups related API methods
from franklinwh_cloud.mixins.stats import StatsMixin
from franklinwh_cloud.mixins.modes import ModesMixin
from franklinwh_cloud.mixins.tou import TouMixin
from franklinwh_cloud.mixins.storm import StormMixin
from franklinwh_cloud.mixins.power import PowerMixin
from franklinwh_cloud.mixins.devices import DevicesMixin
from franklinwh_cloud.mixins.account import AccountMixin
from franklinwh_cloud.mixins.discover import DiscoverMixin
from franklinwh_cloud.mixins.force import ForceMixin
from franklinwh_cloud.mixins.network import NetworkMixin
from franklinwh_cloud.force_state import ForceStateStore, ForceAuditLog

from franklinwh_cloud.log_redaction import (  # noqa: F401  (_SECRET_KEY_RE re-exported)
    _SECRET_KEY_RE, _mask_serial, _redact_headers, _redact_secrets, _redact_url, _scrub_serial,
)

logger = logging.getLogger(__name__)

class AccessoryType(Enum):
    """Represents the type of accessory connected to the FranklinWH gateway.

    Attributes:
        SMART_CIRCUIT_MODULE (int): A Smart Circuit module, see https://www.franklinwh.com/document/download/smart-circuits-module-installation-guide-sku-accy-scv2-us
        GENERATOR_MODULE (int): A Generator module, see https://www.franklinwh.com/document/download/generator-module-installation-guide-sku-accy-genv2-us
    """

    GENERATOR_MODULE = 3
    SMART_CIRCUIT_MODULE = 4


def to_hex(inp):
    """Convert an integer to an 8-character uppercase hexadecimal string.

    Parameters
    ----------
    inp : int
        The integer to convert.

    Returns:
    -------
    str
        The hexadecimal string representation of the input.
    """
    return f"{inp:08X}"


class Mode:
    """Represents an operating mode for the FranklinWH gateway.

    Provides static methods to create specific modes (time of use, emergency backup, self consumption)
    and generates payloads for API requests to set the gateway's operating mode.

    Attributes:
    ----------
    soc : int
        The state of charge value for the mode.
    currendId : int | None
        The current mode identifier.
    workMode : int | None
        The work mode value.

    Methods:
    -------
    time_of_use(soc=20)
        Create a time of use mode instance.
    emergency_backup(soc=100)
        Create an emergency backup mode instance.
    self_consumption(soc=20)
        Create a self consumption mode instance.
    payload(gateway)
        Generate the payload dictionary for API requests.
    """

    @staticmethod
    def time_of_use(soc=20):
        """Create a time of use mode instance.

        Parameters
        ----------
        soc : int, optional
            The state of charge value for the mode, defaults to 20.

        Returns:
        -------
        Mode
            An instance of Mode configured for time of use.
        """
        mode = Mode(soc)
        mode.currendId = 9322
        mode.workMode = 1
        mode.oldIndex = 3
        mode.stormEn = 0
        return mode

    @staticmethod
    def emergency_backup(soc=100):
        """Create an emergency backup mode instance.

        Parameters
        ----------
        soc : int, optional
            The state of charge value for the mode, defaults to 100.

        Returns:
        -------
        Mode
            An instance of Mode configured for emergency backup.
        """
        mode = Mode(soc)
        mode.currendId = 9324
        mode.workMode = 3
        mode.oldIndex = 1
        mode.stormEn = 0
        return mode

    @staticmethod
    def self_consumption(soc=20):
        """Create a self consumption mode instance.

        Parameters
        ----------
        soc : int, optional
            The state of charge value for the mode, defaults to 20.

        Returns:
        -------
        Mode
            An instance of Mode configured for self consumption.
        """
        mode = Mode(soc)
        mode.currendId = 9323
        mode.workMode = 2
        mode.oldIndex = 2
        mode.stormEn = 0
        return mode

    def __init__(self, soc: int) -> None:
        """Initialize a Mode instance with the given state of charge.

        Parameters
        ----------
        soc : int
            The state of charge value for the mode.
        """
        self.soc = soc
        self.currendId = None
        self.workMode = None
        self.stormEn = None
        self.oldIndex = None

    def payload(self, gateway) -> dict:
        """Generate the payload dictionary for API requests to set the gateway's operating mode.

        Parameters
        ----------
        gateway : str
            The gateway identifier.

        Returns:
        -------
        dict
            The payload dictionary for the API request.
        """
        return {
            "currendId": str(self.currendId),
            "gatewayId": gateway,
            "lang": "EN_US",
            "oldIndex": str(self.oldIndex),
            "soc": str(self.soc),
            "stromEn": str(self.stormEn),
            "workMode": str(self.workMode),
        }

# Auth Strategies
from franklinwh_cloud.auth import (
    BaseAuth, PasswordAuth, TokenAuth, TokenFetcher, 
    LOGIN_TYPE_USER, LOGIN_TYPE_INSTALLER
)


async def retry(func, filter, refresh_func):
    """Tries calling func, and if filter fails it calls refresh func then tries again."""
    res = await func()
    if filter(res):
        return res
    await refresh_func()
    return await func()



def _json_shape(value, _depth=0):
    """The structure of a decoded JSON value with every value replaced by its
    type name: dict keys kept, a list shown as its length and the shape of its
    first item. Strings, numbers and booleans never appear."""
    if _depth > 12:
        return "..."
    if isinstance(value, dict):
        # A key can itself be data (a map keyed by serial or id): mask any key
        # with 6+ digits.
        return {("<id>" if sum(c.isdigit() for c in str(k)) >= 6 else str(k)):
                _json_shape(v, _depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        return {"list_len": len(value),
                "item": _json_shape(value[0], _depth + 1) if value else None}
    return type(value).__name__


def _serials_in(url) -> list[str]:
    """Return the gatewayId/sn values in ``url``'s query (to scrub from text)."""
    from urllib.parse import parse_qsl, urlsplit
    q = dict(parse_qsl(urlsplit(str(url)).query))
    return [v for k, v in q.items() if k.lower() in ("gatewayid", "sn")]

class Client(StatsMixin, ModesMixin, TouMixin, StormMixin, PowerMixin, DevicesMixin, AccountMixin, DiscoverMixin, ForceMixin, NetworkMixin):

    """Client for interacting with FranklinWH gateway API."""

    def __init__(
        self, fetcher: BaseAuth, gateway: str, url_base: str = DEFAULT_URL_BASE,
        client_headers: dict | None | bool = True,
        rate_limiter=None,
        tolerate_stale_data: bool = False,
        stale_cache_ttl: float = 300,
        emulate_app_version: str = "APP2.4.1",
        cache: dict | None = None,
        not_grid_tied: bool = False,
        track_python_methods: bool = False,
        force_state_dir: str | None = None,
        heartbeat: bool = True,
        heartbeat_dir: str | None = None,
        mqtt_read_retries: int = 1,
    ) -> None:
        """Initialize the Client with the provided TokenFetcher, gateway ID, and optional URL base.

        Parameters
        ----------
        client_headers : dict | None | bool
            True = send default client identity headers (recommended, good API citizen).
            dict = send custom headers. None/False = send no extra headers (anonymous).
        rate_limiter : RateLimiter | bool | None
            None/False = no proactive throttling (default — 429s still detected reactively).
            True = create default limiter (60/min).
            RateLimiter(...) = custom limits (e.g. daily budget).
        tolerate_stale_data : bool
            If True, return cached responses when the API is unreachable/slow.
            Default False. Inspired by richo/homeassistant-franklinwh.
        stale_cache_ttl : float
            Max age of cached data in seconds. Default 300s (5 minutes).
            Only used when tolerate_stale_data=True.
        cache : dict | None
            Per-method TTL cache configuration. None (default) = no caching.
            Pass ``franklinwh_cloud.cache.DEFAULT_CACHE`` for library-recommended
            TTLs, or a custom ``{method_name: seconds}`` dict to override.
            TTL of 0 for a specific method disables caching for that method.
            Example::

                from franklinwh_cloud.cache import DEFAULT_CACHE
                client = FranklinWHCloud(email, password, cache=DEFAULT_CACHE)

        mqtt_read_retries : int
            How many times a ``sendMqtt`` *read* is sent again after the cloud
            gave no answer (CloudFront 502/503/504, or the 30 s timeout).
            Default 1; 0 switches it off. Writes are never retried: a write
            that got no answer may still have applied. Each retry costs one
            more ``sendMqtt`` call. ``DEF-SENDMQTT-504-NO-RETRY``,
            ``docs/SENDMQTT_READ_RETRY_PLAN.md``.
        """
        from franklinwh_cloud.metrics import ClientMetrics, DISCLAIMER, EdgeTracker, RateLimiter, StaleDataCache, get_default_client_headers

        # Log legal disclaimer once per process
        if not getattr(Client, '_disclaimer_logged', False):
            logging.getLogger("franklinwh_cloud").info(DISCLAIMER)
            Client._disclaimer_logged = True

        self.fetcher = fetcher
        self.gateway = gateway
        self.url_base = url_base
        self._login_follows_url_base()
        self.token = self.fetcher.info.get("token", "") if self.fetcher.info else ""
        # DEF-REFRESH-NO-SINGLE-FLIGHT: one login at a time, and none after the
        # server has refused the credentials (each failed login counts towards
        # an account lockout).
        import asyncio as _asyncio
        self._refresh_lock = _asyncio.Lock()
        self._login_blocked: Exception | None = None
        self.snno = 0
        self.info = self.fetcher.info
        self.metrics = ClientMetrics()

        # Rate limiter — proactive client-side throttling (opt-in)
        if rate_limiter is True:
            self.rate_limiter = RateLimiter()  # default: 60/min
        elif isinstance(rate_limiter, RateLimiter):
            self.rate_limiter = rate_limiter
        else:
            self.rate_limiter = None  # disabled by default

        # Stale data cache — graceful degradation when cloud is slow/down
        if tolerate_stale_data:
            self.stale_cache = StaleDataCache(max_age_s=stale_cache_ttl, enabled=True)
        else:
            self.stale_cache = StaleDataCache(max_age_s=stale_cache_ttl, enabled=False)

        # Edge tracker — CloudFront PoP monitoring (always on, zero overhead)
        self.edge_tracker = EdgeTracker()

        # Force state management
        import os
        from pathlib import Path
        fs_dir = force_state_dir or Path(os.path.expanduser("~/.franklinwh/force_state"))
        self._force_state = ForceStateStore(fs_dir)
        self._force_audit = ForceAuditLog(fs_dir)

        # Cloud-contact heartbeat. Tracks whether GATEWAY round trips are
        # succeeding, which is the only trustworthy uptime signal — the
        # gateway's own awsStatus flags have been observed reading zero while
        # answering through the cloud. FEAT-CLOUD-UPTIME-HEARTBEAT.
        #
        # In-memory always; the file only exists so a restart does not lose
        # the onset of an outage. Nothing is written until an MQTT call is
        # actually made, so constructing a Client touches no disk.
        from franklinwh_cloud.heartbeat import GatewayHeartbeat
        hb_dir = None
        if heartbeat:
            hb_dir = heartbeat_dir or Path(os.path.expanduser("~/.franklinwh/heartbeat"))
        self._heartbeat = GatewayHeartbeat(gateway, hb_dir)
        self.mqtt_read_retries = max(0, int(mqtt_read_retries))

        self._dynamic_modes_cache: dict[int, str] | None = None
        self._canary_baseline_version = "APP2.11.0"
        self._canary_tripped = False
        self._emulate_app_version = emulate_app_version  # outbound softwareversion header value

        # Static site topology — set by the integrator at construction time from DB or config.
        # True = this site has no utility connection (permanent island, e.g. off-grid solar).
        # Default False (grid-tied) covers the vast majority of FranklinWH installations.
        # FHAI reads this from its static_site_data DB table on startup — no API call needed.
        # get_entrance_info() is never called by the library for this purpose.
        self._not_grid_tied: bool = not_grid_tied


        # Method-level TTL cache — opt-in, zero overhead when disabled
        if cache is not None:
            from franklinwh_cloud.cache import MethodCache
            self.method_cache = MethodCache(cache)
            self._apply_method_cache()
        else:
            self.method_cache = None

        # Python-method call tracking — opt-in, must run AFTER _apply_method_cache
        # so the tracker wraps the cache layer (tracker fires on cache hits too)
        if track_python_methods:
            self._apply_method_tracking()

        # Client identity headers — good API citizenship
        default_headers = {}
        if client_headers is True:
            default_headers = get_default_client_headers()
        elif isinstance(client_headers, dict):
            default_headers = client_headers
        # else: no extra headers (anonymous)

        # httpx event hook to capture CloudFront headers from every response
        async def _on_response(response: httpx.Response):
            self.edge_tracker.record_response(response.headers)
            self.edge_tracker._last_request_url = str(response.url)
            self.edge_tracker._last_request_method = response.request.method

        self.session = httpx.AsyncClient(
            http2=True,
            headers=default_headers,
            event_hooks={"response": [_on_response]},
        )

        logger = logging.getLogger("franklinwh_cloud")
        if logger.isEnabledFor(logging.DEBUG):
            # Added to the session above (not a new session) so the edge tracker
            # and client headers stay. Tokens and serials are masked (issue #25).

            log_serials: set[str] = set()   # serials seen in gateway-list responses

            async def debug_request(request: httpx.Request):
                body = request.content
                if body and request.headers.get("Content-Type", "").startswith(
                    "application/json"
                ):
                    body = json.dumps(_redact_secrets(json.loads(body)), ensure_ascii=False)
                elif body:
                    body = _redact_secrets(body.decode("utf-8", "replace"))
                msg = "Request: %s %s %s %s" % (
                    request.method,
                    _redact_url(request.url),
                    _redact_headers(request.headers),
                    body,
                )
                self.logger.debug("%s", _scrub_serial(msg, [getattr(self, "gateway", None), *log_serials]))
                return request

            async def debug_response(response: httpx.Response):
                await response.aread()
                try:
                    raw = response.json()
                    body = _redact_secrets(raw)
                except ValueError:
                    raw = None
                    body = _redact_secrets(response.text)
                # The gateway list holds every serial on the account under "id" (#27).
                if response.url.path.endswith("getHomeGatewayList") and isinstance(raw, dict):
                    entries = raw.get("result") or []
                    log_serials.update(str(e["id"]) for e in entries if isinstance(e, dict) and e.get("id"))
                msg = "Response: %s %s %s %s" % (
                    response.status_code,
                    _redact_url(response.url),
                    _redact_headers(response.headers),
                    body,
                )
                self.logger.debug("%s", _scrub_serial(msg, [getattr(self, "gateway", None), *log_serials]))
                return response

            self.logger = logger
            hooks = self.session.event_hooks
            hooks["request"].append(debug_request)
            hooks["response"].append(debug_response)
            self.session.event_hooks = hooks




    def _rate_limited(self, method, url, resp, body=None) -> dict:
        """Record a rate-limit response and return it in one explicit shape.

        Two forms reach here: HTTP status 429, and a JSON body whose ``code``
        is 429 (FWHAI logged ``"429: Too Many Requests"`` built from the body;
        whether that body came with HTTP 200 or 429 is not captured —
        INFERRED that both occur). Either way the caller gets
        ``{"code": 429, "message": …, "result": None, "retry_after": N}``,
        the call is counted in metrics, and the rate limiter backs off.
        """
        from franklinwh_cloud.metrics import clamp_retry_after, RETRY_AFTER_MAX_S
        raw = resp.headers.get("Retry-After", "30")
        retry_after = clamp_retry_after(raw)
        if str(raw).strip() != str(retry_after) and retry_after in (0, RETRY_AFTER_MAX_S):
            logger.warning(f"Retry-After {str(raw)[:40]!r} out of range; using {retry_after}s")
        self.metrics.record_rate_limit()
        if self.rate_limiter is not None:
            self.rate_limiter.record_429(retry_after)
        if body is None:
            message = "rate limited (HTTP 429)"
        else:
            message = body.get("message") or "rate limited (code 429)"
        logger.warning(
            f"{method} {_redact_url(url)} rate limited (HTTP {resp.status_code}, code 429), "
            f"retry after {retry_after}s"
        )
        return {"code": 429, "message": message, "result": None,
                "retry_after": retry_after}

    async def aclose(self) -> None:
        """Close the HTTP session this client opened.

        ``Client`` owns an ``httpx.AsyncClient`` bound to the event loop that
        first uses it. Close it when you are done — e.g. a poller that runs
        ``asyncio.run()`` per pass and builds a new ``Client`` each time leaks
        one session per pass otherwise. The auth object (and its token) is not
        affected, so it can be reused for the next ``Client``. Safe to call
        more than once.
        """
        if not self.session.is_closed:
            await self.session.aclose()

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.aclose()

    @staticmethod
    def _decode_json(resp, method, url):
        """Decode an API response body, tolerating the two non-JSON cases.

        1. An empty body. Some endpoints (e.g. smart circuit toggles) answer 200
           with nothing at all; that is success. Only a 2xx is: an empty 500 is
           an error (seen in HARs for ``obtainApowersInfo`` and
           ``selectDeviceOverallInfo``), and an empty 401 is returned as
           ``code: 401`` so the token is refreshed (DEF-EMPTY-BODY-ANY-STATUS-IS-SUCCESS).
        2. A body that is not JSON. The cloud sits behind CloudFront, which
           serves HTML error pages for 502/503/504 and WAF blocks. Previously
           this re-raised a bare ``json.JSONDecodeError`` and printed the whole
           body to stdout, so callers could neither catch it meaningfully nor
           see the HTTP status. A single 504 was enough to kill a long poll.

        Raises
        ------
        InvalidResponseError
            If the body is present but is not JSON. Subclasses FranklinWHError,
            so existing ``except FranklinWHError`` guards now cover CDN failures.
            Also raised for an empty body with a non-2xx status (other than
            401), a JSON body that is not an object (DEF-NON-DICT-JSON-ATTRIBUTEERROR),
            and an HTTP >= 400 whose JSON has no ``code`` field — the cloud's
            Spring error body, ``{"status":500,"message":""}`` and similar, seen
            44 times across the HARs (DEF-HTTP-STATUS-IGNORED-JSON-ERROR). A
            JSON body that carries its own ``code`` is returned as before,
            whatever the HTTP status.
        """
        status = resp.status_code
        if not resp.text.strip():
            if 200 <= status < 300:
                return {"code": 200, "message": "success (empty body)",
                        "result": {"dataArea": "{}"}}
            if status == 401:
                return {"code": 401, "message": "HTTP 401 (empty body)"}
            raise InvalidResponseError(
                f"{method} returned HTTP {status} with an empty body from {_redact_url(url)}",
                status_code=status, body="",
            )
        try:
            j = resp.json()
        except Exception as e:
            # The URL can carry gatewayId=<serial>: redact it in both the log
            # and the exception text (DEF-SERIAL-IN-NONJSON-ERROR).
            safe_url = _redact_url(url)
            body = resp.text[:500]
            logger.error(
                f"{method} {safe_url} returned non-JSON (HTTP {resp.status_code}): "
                f"{_scrub_serial(body, _serials_in(url))!r}"
            )
            raise InvalidResponseError(
                f"{method} returned a non-JSON body (HTTP {resp.status_code}) "
                f"from {safe_url}: {e}",
                status_code=resp.status_code,
                body=body,
            ) from e
        if not isinstance(j, dict):
            raise InvalidResponseError(
                f"{method} returned JSON that is not an object ({type(j).__name__}, "
                f"HTTP {status}) from {_redact_url(url)}",
                status_code=status, body=resp.text[:500],
            )
        if status >= 400 and "code" not in j:
            if status == 401:
                return {**j, "code": 401}
            detail = j.get("message") or j.get("error") or ""
            raise InvalidResponseError(
                f"{method} returned HTTP {status} from {_redact_url(url)}"
                + (f": {detail}" if detail else ""),
                status_code=status, body=resp.text[:500],
            )
        return j

    async def _post(self, url, payload, params: dict = None, **kwargs):

        logger.debug(f"_post: url={_redact_url(url)} params={_redact_secrets(params)} "
                     f"payload={_redact_secrets(payload)} kwargs={_redact_secrets(kwargs)}")

        from urllib.parse import urlparse, parse_qs

        def extract_url_params(url):
            """
            Remove and extract all URL parameters into a dictionary.
            
            Args:
                url: The URL string to process
                
            Returns:
                tuple: (base_url, params_dict)
            """
            parsed = urlparse(url)
            
            # Extract parameters into a dictionary
            params = parse_qs(parsed.query)
            
            # parse_qs returns lists for each value, convert to single values
            # Keep as list if multiple values exist for same key
            params_dict = {
                k: v[0] if len(v) == 1 else v 
                for k, v in params.items()
            }
            
            # Reconstruct base URL without query parameters
            base_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
            
            # Handle fragment if present
            if parsed.fragment:
                base_url += f"#{parsed.fragment}"
            
            return base_url, params_dict




        headers = {"loginToken": str(self.token)}
        tag = "gatewayId"
        if params is None:
            params = {}
        else:
            params = params.copy()
            if "equipNo" in params:
                tag = "equipNo"
        if "&" in url:
            url, params = extract_url_params(url)
        gateway_params = {tag: str(self.gateway), "lang": "en_US"}
        suppress_params = kwargs.get("suppress_params") in (True, "Y")
        suppress_gateway = kwargs.get("suppress_gateway") in (True, "Y")
        logger.debug(f"suppress_params={suppress_params} suppress_gateway={suppress_gateway} params={_redact_secrets(params)} gateway_params={_redact_secrets(gateway_params)}")
        if suppress_params is True:
            params = {} if suppress_gateway is False else None
            if suppress_gateway is False:
                params = gateway_params
                logger.debug("suppress both params and gateway")

        if suppress_gateway is False and params is not None:
            params.update(gateway_params)

        logger.debug(f"params={_redact_secrets(params)}")

        sent = {"token": None}

        async def __post():
            sent["token"] = self.token
            headers["loginToken"] = str(self.token)
            try:
                if payload is not None:
                    headers.update({"Content-Type": "application/json", "accept-encoding": "gzip", "lang": "EN_US"})
                    if isinstance(payload, (dict, list)):
                        resp = await self.session.post(url, headers=headers, params=params, json=payload, timeout=30)
                    else:
                        # payload already serialized or primitive
                        resp = await self.session.post(url, headers=headers, params=params, content=str(payload), timeout=30)
                else:
                    headers.update({"Content-Type": "application/json"})
                    resp = await self.session.post(
                        url,
                        params=params,
                        headers=headers,
                        data=payload,
                        timeout=30,
                    )
            except httpx.TimeoutException:
                raise FranklinWHTimeoutError(url, 30)
            except httpx.TransportError as e:
                raise FranklinWHConnectionError(
                    url, e, may_have_reached_server=not isinstance(e, httpx.ConnectError)
                ) from e

            if resp.status_code == 429:
                return self._rate_limited("POST", url, resp)

            json_resp = self._decode_json(resp, "POST", url)
            if isinstance(json_resp, dict) and json_resp.get("code") == 429:
                return self._rate_limited("POST", url, resp, json_resp)
            self._check_canary_trap(url, json_resp, resp.headers)
            return json_resp

        from franklinwh_cloud.metrics import instrumented_retry, extract_endpoint
        final_res = await instrumented_retry(
            self.metrics, extract_endpoint(url), "POST",
            __post, lambda j: j.get("code") not in [401, 10009],
            lambda: self.refresh_token(sent_with=sent["token"]),
        )
        
        if final_res.get("code") in [401, 10009]:
            raise TokenExpiredException(f"Token expired or completely invalid: Code {final_res.get('code')} - {final_res.get('message', 'Unauthorized')}")
            
        return final_res



    async def _get(self, url, params: dict | None = None, **kwargs):

        headers = {"loginToken": str(self.token)}
        tag = "gatewayId"
        if params is None:
            params = {}
        else:
            params = params.copy()
            if "equipNo" in params:
                tag = "equipNo"
        suppress_params = kwargs.get("suppress_params") in (True, "Y")
        suppress_gateway = kwargs.get("suppress_gateway") in (True, "Y")
        logger.debug(f"suppress_params={suppress_params} suppress_gateway={suppress_gateway}")
        
        if suppress_params:
            params = {}
        if not suppress_gateway:
            if params is None: params = {}
            params.update({tag: self.gateway, "lang": "en_US"})

        # A query written into the URL itself ("...?countryId=3") must
        # survive. httpx replaces a URL's query whenever params= is passed,
        # even {} (httpx 0.28), so obtainGeographyList's countryId never
        # reached the server. Merge it back; params set above win on a clash,
        # so every request that already worked is unchanged. Logs keep using
        # ``url`` as given (its serial is masked by _redact_url).
        from urllib.parse import urlsplit, urlunsplit, parse_qsl
        _parts = urlsplit(url)
        send_url = url
        if _parts.query:
            send_url = urlunsplit(_parts._replace(query=""))
            params = {**dict(parse_qsl(_parts.query, keep_blank_values=True)),
                      **(params or {})}

        logger.debug(f"params={_redact_secrets(params)}")

        sent = {"token": None}

        async def __get():
            sent["token"] = self.token
            try:
                resp = await self.session.get(
                    send_url, params=params, headers={"loginToken": str(self.token)},
                    timeout=30,
                )
            except httpx.TimeoutException:
                raise FranklinWHTimeoutError(url, 30)
            except httpx.TransportError as e:
                raise FranklinWHConnectionError(
                    url, e, may_have_reached_server=not isinstance(e, httpx.ConnectError)
                ) from e

            if resp.status_code == 429:
                return self._rate_limited("GET", url, resp)

            json_resp = self._decode_json(resp, "GET", url)
            if isinstance(json_resp, dict) and json_resp.get("code") == 429:
                return self._rate_limited("GET", url, resp, json_resp)
            self._check_canary_trap(url, json_resp, resp.headers)
            return json_resp

        from franklinwh_cloud.metrics import instrumented_retry, extract_endpoint, stale_cache_key
        final_res = await instrumented_retry(
            self.metrics, extract_endpoint(url), "GET",
            __get, lambda j: j.get("code") not in [401, 10009],
            lambda: self.refresh_token(sent_with=sent["token"]),
            rate_limiter=self.rate_limiter,
            stale_cache=self.stale_cache,
            cache_key=stale_cache_key(extract_endpoint(url), send_url, params),
        )
        
        if final_res.get("code") in [401, 10009]:
            raise TokenExpiredException(f"Token expired or completely invalid: Code {final_res.get('code')} - {final_res.get('message', 'Unauthorized')}")
            
        return final_res


    def _login_follows_url_base(self):
        """Log in at this client's url_base when it isn't the default (#39).

        Only a non-default url_base is passed on, so a fetcher built with its
        own url_base is never sent back to the real cloud.
        """
        if self.url_base != DEFAULT_URL_BASE and hasattr(self.fetcher, "url_base"):
            self.fetcher.url_base = self.url_base

    async def refresh_token(self, sent_with: str | None = None):
        """Refresh the authentication token using the TokenFetcher.

        Single-flight: concurrent callers wait on one login. A caller passes
        ``sent_with``, the token its rejected request carried; if the token has
        changed since, another call already logged in and this one returns
        without a second login.

        After the server refuses the credentials (``InvalidCredentialsException``
        or ``AccountLockedException``) no further automatic login is tried: each
        refresh re-raises that error until :meth:`clear_login_block` is called.
        Repeated failed logins can lock the account.
        """
        async with self._refresh_lock:
            if self._login_blocked is not None:
                raise self._login_blocked
            if sent_with is not None and self.token and self.token != sent_with:
                return
            self.metrics.record_token_refresh()
            self._login_follows_url_base()
            try:
                self.token = await self.fetcher.get_token(force_refresh=True)
            except (InvalidCredentialsException, AccountLockedException) as e:
                self._login_blocked = e
                logger.error(
                    "Login refused (%s); automatic logins stopped to avoid locking "
                    "the account. Fix the credentials, then call clear_login_block().",
                    type(e).__name__,
                )
                raise
        # Telemetry: capture the backend echoed software version
        if getattr(self.fetcher, "info", None):
            sv = self.fetcher.info.get("_backend_software_version")
            if sv:
                self.metrics._latest_backend_software_version = sv

    def clear_login_block(self) -> None:
        """Allow automatic logins again after a refused login (see refresh_token)."""
        self._login_blocked = None

    def _apply_method_tracking(self) -> None:
        """Wrap all public async methods with Python-level call counters.

        Must be called AFTER _apply_method_cache() so the tracker sits OUTSIDE
        the cache layer. Call chain:
            tracker → [cache wrapper if active] → original method

        This guarantees cache hits are counted, not just cache misses.
        Only public async methods (no leading underscore) are tracked.
        """
        import inspect
        import functools

        for name in list(dir(type(self))):
            if name.startswith("_"):
                continue
            # Resolve the current binding — may be a cache wrapper (instance attr)
            # or an unbound class method; getattr binds it to self either way.
            fn = getattr(self, name, None)
            if fn is None:
                continue
            if not inspect.iscoroutinefunction(fn):
                continue

            def _make_tracker(method_name: str, bound_fn):
                @functools.wraps(bound_fn)
                async def _tracked(*args, **kwargs):
                    self.metrics.record_python_call(method_name)
                    return await bound_fn(*args, **kwargs)
                return _tracked

            setattr(self, name, _make_tracker(name, fn))

    def _apply_method_cache(self) -> None:
        """Wrap configured methods with TTL caching at init time.

        Applied once per Client instance. Uses instance-level binding so the
        original class methods are never mutated — safe for multiple Client
        instances with different cache configurations in the same process.
        """
        import functools

        for method_name in self.method_cache._config:
            original_fn = getattr(type(self), method_name, None)
            if original_fn is None:
                continue  # method name not found on this client — skip silently

            # Capture loop variables in closure
            def _make_wrapper(name, fn):
                @functools.wraps(fn)
                async def _cached_wrapper(self_inner, *args, **kwargs):
                    args_hash = hash((args, tuple(sorted(kwargs.items()))))
                    cached = self_inner.method_cache.get(name, args_hash)
                    if cached is not None:
                        return cached
                    result = await fn(self_inner, *args, **kwargs)
                    self_inner.method_cache.set(name, args_hash, result)
                    return result
                return _cached_wrapper

            # Bind the wrapper to this instance only (not the class)
            wrapped = _make_wrapper(method_name, original_fn)
            setattr(self, method_name, wrapped.__get__(self, type(self)))

    def invalidate_cache(self, method: str | None = None) -> None:
        """Invalidate the method-level TTL cache.

        Call this after write operations that change data returned by a cached
        method. For example, after ``set_smart_circuit_state()``, call
        ``client.invalidate_cache('get_smart_circuits_info')``.

        Parameters
        ----------
        method : str | None
            Method name to invalidate, or ``None`` to clear the entire cache.
        """
        if self.method_cache:
            self.method_cache.invalidate(method)

    def get_metrics(self) -> dict:
        """Return a snapshot of all API call metrics.

        Returns
        -------
        dict
            Metrics including uptime, call counts, timing, errors,
            retries, and token refresh counts, as well as CloudFront 
            edge tracking and caching telemetry.

            ``session.emulate_app_version`` — the ``softwareversion`` header
            value sent with every request (our outbound identity).

            ``session.latest_backend_software_version`` — the version string
            the server echoed back on last login/refresh. ``None`` until the
            first token refresh. Used by the canary trap for schema drift
            detection.
        """
        payload = self.metrics.snapshot()
        payload["edge"] = self.edge_tracker.snapshot()
        if hasattr(self, "stale_cache"):
            payload["cache"] = self.stale_cache.snapshot()
        if self.method_cache:
            payload["method_cache"] = self.method_cache.snapshot()
        if self.rate_limiter:
            payload["rate_limits"] = self.rate_limiter.snapshot()
        # Surface both sides of the version handshake in a single block
        payload["session"] = {
            "emulate_app_version": self._emulate_app_version,
            "latest_backend_software_version": self.metrics._latest_backend_software_version,
            "canary_tripped": self._canary_tripped,
        }
        return payload

    def next_snno(self):
        """Get the next sequence number for API requests."""
        self.snno += 1
        return self.snno

    def _check_canary_trap(self, url, json_payload, headers):
        """Monitors incoming API boundaries for silently incremented Firmware/App structures."""
        # Check explicit HTTP response headers (rare, but user-requested fallback)
        sv_header = headers.get("softwareversion") or headers.get("x-franklin-softwareversion")
        
        # Check core JSON body nodes (typical placement for FranklinWH gateways)
        sv_body = None
        if isinstance(json_payload, dict):
            # Nested inside 'result' or 'data' or top-level
            target = json_payload.get("result", json_payload.get("data", json_payload))
            if isinstance(target, dict):
                # Restrict to explicit software headers, avoiding hardware model IDs like '102'
                sv_body = target.get("softwareVersion")
        
        detected_version = sv_header or sv_body
        
        # If the API returns a version identifier formally tracking newer than our APP2.11.0 baseline
        if detected_version and isinstance(detected_version, str) and not self._canary_tripped:
            # Strip standard prefixes to parse numerically if possible, or just strict compare
            if detected_version.startswith("APP") and detected_version != self._canary_baseline_version and "APP2.11" not in detected_version:
                self._canary_tripped = True
                logger.warning(f"🚨 API CANARY TRIPPED: Unrecognized Firmware/Software Version detected '{detected_version}' (Baseline: {self._canary_baseline_version})")
                
                # Automatically dump the alien structure to disk for survey mapping
                dump_name = f"franklinwh_cloud_survey_dump_{int(time.time())}.json"
                try:
                    # Shape only (keys and value types), never values: the
                    # payload can hold account names, addresses and serials,
                    # and one dump with name fields was committed before
                    # (DEF-CANARY-DUMPS-RAW-PAYLOAD). Keys are what a schema
                    # survey needs.
                    with open(dump_name, "w", encoding="utf-8") as f:
                        json.dump({"url": _redact_url(url), "version": detected_version,
                                   "shape": _json_shape(json_payload)}, f, indent=2)
                    logger.warning(f"🚨 Alien layout safely preserved to {dump_name} for OpenAPI inspection.")
                except Exception as e:
                    logger.error(f"Failed to dump Canary payload: {e}")

    def _build_payload(self, ty, data):
        blob = json.dumps(data, separators=(",", ":")).encode("utf-8")
        crc = to_hex(zlib.crc32(blob))
        ts = int(time.time())

        temp = json.dumps(
            {
                "lang": "EN_US",
                "cmdType": ty,
                "equipNo": self.gateway,
                "type": 0,
                "timeStamp": ts,
                "snno": self.next_snno(),
                "len": len(blob),
                "crc": crc,
                "dataArea": "DATA",
            }
        )
        # We do it this way because without a canonical way to generate JSON we can't risk reordering breaking the CRC.
        return temp.replace('"DATA"', blob.decode("utf-8"))

    # Class default, so a Client built without __init__ (tests) has it too.
    mqtt_read_retries = 1

    # The gap before a read is sent again. Fixed, not configurable; see
    # docs/SENDMQTT_READ_RETRY_PLAN.md. Tests patch it to 0.
    _MQTT_READ_RETRY_DELAY_S = 3.0
    _NO_ANSWER_STATUS = (502, 503, 504)

    @classmethod
    def _no_answer(cls, exc) -> str | None:
        """Describe ``exc`` if it means "the cloud gave no answer", else None.

        Two forms, indistinguishable by timing (both at ~30 s; see
        docs/troubleshooting/2026-12-03_sendmqtt_504.md): CloudFront's HTML
        error page, and the library's own timeout. An answer that says the
        gateway didn't reply (code 102) or is offline (136) is an answer, and
        isn't matched here.
        """
        if isinstance(exc, FranklinWHTimeoutError):
            return "timeout"
        if isinstance(exc, FranklinWHConnectionError):
            return "network error"
        if isinstance(exc, InvalidResponseError) and exc.status_code in cls._NO_ANSWER_STATUS:
            return f"HTTP {exc.status_code}"
        return None

    def _renumber(self, payload):
        """Give a re-sent payload its own sequence number and timestamp.

        Every other send gets a fresh ``snno``; a retry shouldn't reuse the
        first one's. Only the envelope changes; ``dataArea`` and its CRC are
        untouched.
        """
        if not isinstance(payload, str):
            return payload
        payload = re.sub(r'"snno":\s*\d+', f'"snno": {self.next_snno()}', payload, count=1)
        return re.sub(r'"timeStamp":\s*\d+', f'"timeStamp": {int(time.time())}', payload, count=1)

    async def _mqtt_send(self, payload, *, read_only: bool = False):
        """Send one command to the gateway and return the raw response.

        This is the single chokepoint for gateway round trips, and therefore
        where the cloud-contact heartbeat is recorded. A response here proves
        the gateway is talking to the cloud; a REST call succeeding would only
        prove that *we* reached the cloud. FEAT-CLOUD-UPTIME-HEARTBEAT.

        Parameters
        ----------
        read_only : bool
            True only at call sites that read and change nothing. Such a
            call is sent again, up to ``mqtt_read_retries`` times, when the
            cloud gives no answer (``_no_answer``). Default False: a write,
            or any call site that hasn't opted in, fails at once, because a
            write with no answer may already have applied
            (DEF-SENDMQTT-504-NO-RETRY).
        """
        import asyncio

        url = self.url_base + "hes-gateway/terminal/sendMqtt"
        # Writes (and sites that haven't opted in) never read the setting.
        retries = self.mqtt_read_retries if read_only else 0
        attempt = 0
        while True:
            try:
                res = await self._post(url, payload)
                code = res.get("code")
                if code == 102:
                    raise DeviceTimeoutException(res.get("message"))
                if code == 136:
                    raise GatewayOfflineException(res.get("message"))
                if code != 200:
                    raise FranklinWHError(
                        f"Command failed gracefully with server rejection: "
                        f"{code} - {res.get('message')}",
                        code=code,
                    )
            except Exception as exc:
                self._heartbeat.record_failure()
                why = Client._no_answer(exc)
                if why is None or attempt >= retries:
                    raise
                attempt += 1
                self.metrics.record_mqtt_read_retry()
                # Nothing from the payload is logged: some payloads carry
                # credentials (CodeQL py/clear-text-logging-sensitive-data).
                logger.warning(
                    "sendMqtt read got no answer (%s); sending it again in "
                    "%.0f s (retry %d of %d)",
                    why, Client._MQTT_READ_RETRY_DELAY_S, attempt, retries,
                )
                await asyncio.sleep(Client._MQTT_READ_RETRY_DELAY_S)
                payload = Client._renumber(self, payload)
                continue

            self._heartbeat.record_success()
            return res

    def get_gateway_heartbeat(self) -> dict:
        """When did this gateway last complete a cloud round trip?

        Returns ``{gateway_id, last_success, last_attempt, last_outcome,
        consecutive_failures, offline_for_s, persisted}``.

        Note
        ----
        Reading this after a *successful* call is nearly tautological —
        ``offline_for_s`` will be 0, because you just proved reachability. Its
        value is across invocations: when a call raises
        ``GatewayOfflineException``, ask this how long the outage has been
        running. Persisted state means the answer survives a restart.

        Thresholds are deliberately not implemented here. Home Assistant
        already polls continuously and should own them.
        """
        return self._heartbeat.snapshot()

    async def get_resolved_capabilities(self) -> ResolvedCapabilities:
        """Resolve and freeze system capabilities based on live Cloud API responses.

        Fetches entrance info, device info, accessories info, and VPP eligibility,
        then compiles and returns a ResolvedCapabilities object.
        """
        from .discovery import compile_capabilities

        # Gather responses from the required endpoints
        entrance_data = await self.get_entrance_info()
        device_data = await self.get_device_info()
        accessories_data = await self.get_accessories(0)
        
        # Check VPP eligibility
        try:
            vpp_data = await self.check_vpp_eligibility()
        except Exception:
            vpp_data = None

        return compile_capabilities(entrance_data, device_data, accessories_data, vpp_data)







