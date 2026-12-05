# FranklinWH Cloud Client

[![PyPI](https://img.shields.io/pypi/v/franklinwh-cloud?label=pypi)](https://pypi.org/project/franklinwh-cloud/)
[![downloads](https://img.shields.io/pypi/dm/franklinwh-cloud)](https://pypi.org/project/franklinwh-cloud/)
[![tests](https://img.shields.io/github/actions/workflow/status/david2069/franklinwh-cloud/test.yml?branch=main&label=tests)](https://github.com/david2069/franklinwh-cloud/actions/workflows/test.yml)
[![docs](https://img.shields.io/github/actions/workflow/status/david2069/franklinwh-cloud/docs.yml?branch=main&label=docs)](https://github.com/david2069/franklinwh-cloud/actions/workflows/docs.yml)
[![pii-check](https://img.shields.io/github/actions/workflow/status/david2069/franklinwh-cloud/pii-check.yml?branch=main&label=pii-check)](https://github.com/david2069/franklinwh-cloud/actions/workflows/pii-check.yml)
[![publish](https://img.shields.io/github/actions/workflow/status/david2069/franklinwh-cloud/publish.yml?branch=main&label=publish)](https://github.com/david2069/franklinwh-cloud/actions/workflows/publish.yml)
[![python](https://img.shields.io/badge/python-3.10%2B-blue?logo=python&logoColor=white)](https://github.com/david2069/franklinwh-cloud/blob/main/pyproject.toml)
[![license](https://img.shields.io/badge/license-MIT-green)](https://github.com/david2069/franklinwh-cloud/blob/main/LICENSE)
[![commit activity](https://img.shields.io/github/commit-activity/y/david2069/franklinwh-cloud)](https://github.com/david2069/franklinwh-cloud/commits/main)

A Python client library for interacting with FranklinWH energy storage systems via the cloud API.

> 📦 **Package**: `franklinwh-cloud` — `pip install franklinwh-cloud` | **import**: `from franklinwh_cloud import Client`

> 📊 **Derived from [richo/franklinwh-python](https://github.com/richo/franklinwh-python)**: its `get_stats()` and `Stats` data model are modelled on richo's originals and significantly expanded, with an independent implementation. See [FORK_ANALYSIS.md](FORK_ANALYSIS.md) for a detailed comparison of additions (60+ API methods, 45+ sensor fields, TOU scheduling, power control, and more).

> 🔒 **API Citizenship**: See [API_CLIENT_GUIDE.md](API_CLIENT_GUIDE.md) for rate limiting strategies, client identity headers, and how to prepare for authentication changes.

> ⚖️ **Unofficial software** — not affiliated with or endorsed by FranklinWH. Read the [Disclaimer](#️-disclaimer) and [LICENSE](LICENSE) before use.

## ⚖️ Disclaimer

> **UNOFFICIAL SOFTWARE — NOT AFFILIATED WITH OR ENDORSED BY FRANKLINWH.**
>
> This library talks to FranklinWH's undocumented **cloud** API — technically the **same private
> API the official FranklinWH mobile app** and the FleetView installer portal use, intended for
> those apps and not for third-party use. It may change, break, or become unavailable without
> notice. It is provided **AS-IS**, without warranty of any kind, express or implied — use
> entirely at your own risk. The authors accept no liability for service interruptions, data
> loss, equipment damage, or any other consequences of using this software.
>
> **Do NOT contact FranklinWH support** about this library. Raise issues, defects, or feature
> requests on GitHub instead: <https://github.com/david2069/franklinwh-cloud/issues>
>
> **MIT License** with Additional Terms. The disclaimer is also logged once at startup by the
> library for the audit trail.

### Compliance & anti-circumvention

> You agree to keep your gateway and battery settings, controls, and operation compliant with the
> configuration set through the official FranklinWH Mobile App and the installer/support FleetView portal.
>
> FranklinWH-managed settings may exist to, among other things: protect the **safety and longevity** of the
> battery and gateway; apply **automatic software updates** and restrict your ability to view or change
> battery, grid-import, or grid-export controls; enforce your **local grid profile** and any import/export
> limits or prohibitions; and enforce restrictions tied to **contractual incentives, subsidies, or VPP/grid
> programmes**.
>
> If you use this software to bypass or override any such control, restriction, or compliance measure —
> deliberately or inadvertently — you do so **entirely at your own risk**. This is neither condoned nor
> encouraged by the authors or any other party.
>
> This software is provided for **informational and educational purposes**, **AS-IS**, with no warranty of
> fitness for any purpose. Any use — personal or commercial — is permitted under the MIT Licence and is
> entirely at your own risk.
>
> As the MIT Licence requires, the copyright notice and this notice (including the Additional Terms) should
> be included in copies or substantial portions of the software — in forks, derivatives, and AI-assisted
> works alike, so the unofficial-app and compliance context travels with the code. See [`LICENSE`](LICENSE).

## ✨ Features

- **Authentication**: Automatic token management and refresh, homeowner + installer account types
- **Real-time Data**: Battery status, solar production, grid usage, home loads
- **Mode Control**: Switch between operating modes (Time-of-Use, Self-Consumption, Emergency Backup, and Smart Energy Dispatch on enrolled gateways), and set each mode's reserve SoC. `get_available_modes()` lists what a gateway actually offers
- **TOU Schedules**: Manage Time-of-Use scheduling with multi-season, weekday/weekend support
- **Energy History**: Day, week, month, year, year-to-date and lifetime kWh, plus 5-minute power, exported as a table, JSON or CSV, with a field dictionary describing every column ([guide](docs/cli-energy.md))
- **Device Info**: Gateway details, network status, device inventory, BMS cell-level data
- **Performance Monitoring**: API call metrics, response timing (min/avg/max), error rates, and CloudFront edge tracking
- **CloudFront Edge Tracking**: Automatic PoP location monitoring, failover detection, cache hit rates, and distribution ID tracking
- **Client Identity**: Honest identification headers for responsible API citizenship
- **Rate Limiting**: Opt-in client-side throttling with per-minute/hour/daily budgets
- **Stale Data Cache**: Per-endpoint TTL caching for graceful degradation when the cloud is slow or unavailable
- **Modular Architecture**: Domain-specific mixins (stats, modes, TOU, storm, power, devices, account)
- **CLI Tool**: Subcommand-based CLI with `fetch` for arbitrary endpoint access, debug tracing, JSON output

## 🔧 Technical Highlights

| Capability | Implementation |
|------------|----------------|
| **HTTP/2** | All API calls use `httpx` with `http2=True` — multiplexed requests, header compression, persistent connections |
| **CloudFront Monitoring** | Tracks PoP edge location, cache hit rate, distribution IDs, and failover transitions in real-time |
| **Configurable Base URL** | `Client(fetcher, gw, url_base=...)` — ready for FranklinWH DNS migration (`energy.` → `api.`) |
| **Dual Account Types** | `LOGIN_TYPE_USER` (0) and `LOGIN_TYPE_INSTALLER` (1) constants for homeowner and installer login |
| **Stale-While-Revalidate** | Per-endpoint TTL cache returns last-known-good data during API outages |
| **Modbus Mode Constants** | Bidirectional `CLOUD_TO_MODBUS_MODE` / `MODBUS_TO_CLOUD_MODE` mapping for Modbus TCP integration |
| **70+ API Endpoints** | Comprehensive coverage across TOU scheduling, power control, BMS, storm, smart circuits, compliance |

## 📦 Installation

### From a wheel (for downstream projects like FEM)

```bash
python -m build                                   # in a checkout of the release tag
pip install dist/franklinwh_cloud-<version>-py3-none-any.whl
```

### From source (editable, for development)

```bash
git clone https://github.com/david2069/franklinwh-cloud.git
cd franklinwh-cloud
python3 -m venv venv
source venv/bin/activate
pip install -e .
```

### With test dependencies

```bash
pip install -e ".[test]"
```

### From GitHub (direct)

```bash
# Latest (tracks main branch)
pip install git+https://github.com/david2069/franklinwh-cloud.git@main

# Pinned release (recommended for production / Docker)
pip install git+https://github.com/david2069/franklinwh-cloud.git@v0.4.10
```

## 🏷️ Versions & Releases

- Releases are listed on the [GitHub Releases page](https://github.com/david2069/franklinwh-cloud/releases); [CHANGELOG.md](CHANGELOG.md) has every version's changes.
- **Pin a tag** (`@vX.Y.Z`) in anything you deploy. `@main` moves.
- `main` holds released code. Work happens on `feat/*` branches and reaches users only through a tagged release.
- Versioning is [SemVer](https://semver.org) (pre-1.0): patch releases are fixes only, minor releases add features.
- Release process: [`.agents/policies/release_policy.md`](.agents/policies/release_policy.md).

## ⚙️ Configuration

Create `franklinwh.ini` with your credentials:

```ini
[energy.franklinwh.com]
email = your.email@example.com
password = your_password

[gateways.enabled]
serialno = YOUR_GATEWAY_SERIAL
```

**Security Note**: The `.ini` file is in `.gitignore` to protect your credentials.

Alternatively, set environment variables:
```bash
export FRANKLIN_USERNAME="your.email@example.com"
export FRANKLIN_PASSWORD="your_password"
export FRANKLIN_GATEWAY="YOUR_GATEWAY_SERIAL"
```

## 🚀 Quick Start

### Authentication Methods

The `franklinwh-cloud` library supports two distinct initialization architectures.

#### 1. Preferred Method (Legacy Facade)
The easiest way to jump in and begin querying your battery. This wrapper handles standard username/password authentication, naturally locates your gateway serial, and binds the connection for you. Recommended for all standard scripts and basic automations.

```python
import asyncio
from franklinwh_cloud import FranklinWHCloud

async def main():
    client = FranklinWHCloud("user@email.com", "my_password")
    await client.login()
    await client.select_gateway()

    stats = await client.get_stats()
    print(f"Battery: {stats.current.battery_soc}%")
    print(f"Solar: {stats.current.solar_production} kW")
    print(f"Mode: {stats.current.work_mode_desc}")

asyncio.run(main())
```

#### 2. Advanced / Future-Proof Method (Decoupled Client)
The Decoupled Client architecture separates the Authentication Engine from the Core API Dispatcher. 

> **Future-Proofing**: This method should be utilized when the existing legacy authentication method is no longer supported by FranklinWH Cloud API, and new token-based mechanisms (such as API Tokens, OAuth2, or JWT) become mandatory.

*This method is also recommended for long-running services (like Home Assistant) that need to securely persist JWT tokens across reboots without storing plaintext passwords on disk.*

```python
import asyncio
from franklinwh_cloud.client import Client
from franklinwh_cloud.auth import TokenAuth

async def main():
    # Inject a pre-authenticated OAuth/JWT token directly
    fetcher = TokenAuth("jwt_token_string") 
    client = Client(fetcher, "10060006A02F241XXXX")

    stats = await client.get_stats()
    print(f"Battery: {stats.current.battery_soc}%")

asyncio.run(main())
```

### CLI Tool

```bash
# System overview — power, SOC, batteries, weather, grid, metrics
franklinwh-cli status

# Device discovery — 3 verbosity tiers
franklinwh-cli discover          # High-level: site, aGate, flags, state
franklinwh-cli discover -v       # Verbose: + firmware, warranty, relays, accessories
franklinwh-cli discover -vv      # Pedantic: + full firmware, NEM, PTO date
franklinwh-cli discover --json   # Full JSON export

# Operating mode
franklinwh-cli mode
franklinwh-cli mode --set tou --soc 20
franklinwh-cli mode --set sed            # Smart Energy Dispatch (enrolled gateways)
franklinwh-cli mode --soc 15 --for sed   # change one mode's reserve without switching

# TOU schedule inspection
franklinwh-cli tou --dispatch

# Energy history — table, JSON or CSV (see docs/cli-energy.md)
franklinwh-cli energy --period month --date 2026-09-01 --format csv -o sep.csv
franklinwh-cli energy --period ytd
franklinwh-cli energy --period day --interval 5min --format csv
franklinwh-cli energy --describe        # what every column means (no login)

# Direct API passthrough (33 methods available)
franklinwh-cli raw help
franklinwh-cli raw get_power_info
franklinwh-cli raw get_bms_info AP_SERIAL_NUMBER

# API metrics
franklinwh-cli metrics

# Real-time battery monitor (auto-refresh dashboard)
franklinwh-cli monitor              # full dashboard, 30s refresh, Ctrl+C to exit
franklinwh-cli monitor -i 10        # refresh every 10 seconds
franklinwh-cli monitor -d 5         # run for 5 minutes then stop
franklinwh-cli monitor --compact    # single-line mode (no screen clearing)
franklinwh-cli monitor --json       # JSON stream per interval
```

**Output modes:**
```bash
franklinwh-cli status --json    # JSON output
franklinwh-cli status --no-color  # disable ANSI colours
```

**Exit codes:** `0` success · `1` error, including a timed-out read · `5`
**outcome unknown**: a command that changes the aGate got no answer within 30 s,
and the change may already have been applied. Check with the read the message
names (e.g. `mode --json`) before re-running it. `network` also uses `2`
preflight refused, `3` verify timeout and `4` gateway offline.

**Debug & tracing:**
```bash
franklinwh-cli status -v          # API call summaries
franklinwh-cli status -vv         # + request/response headers
franklinwh-cli status -vvv        # + full raw JSON payloads
franklinwh-cli tou --trace tou    # only TOU mixin debug (46 log points!)
franklinwh-cli status --trace all # everything
franklinwh-cli status --api-trace # per-call timing
franklinwh-cli status -vv --log-file debug.log
```

DEBUG logs from `franklinwh_cloud` mask the login token (`***`) and gateway serials (last 4).
The HTTP libraries underneath log on their own: `httpx` at INFO writes request URLs (with
`gatewayId=`), and `httpcore`/`hpack` at DEBUG write the `loginToken` header. Keep those at
WARNING when you turn on DEBUG for the root logger:

```python
for name in ("httpx", "httpcore", "hpack"):
    logging.getLogger(name).setLevel(logging.WARNING)
```

## 🏗️ Architecture

```mermaid
graph TB
    CLI["franklinwh-cli"] --> Client
    FEM["FEM / HA Addon"] --> Client
    Scripts["Python Scripts"] --> Client

    subgraph "franklinwh_cloud"
        Client["Client<br/>(composes all mixins)"]
        Client --> API["api.py<br/>HTTP transport, auth"]
        API --> RL["RateLimiter"]
        API --> ET["EdgeTracker<br/>CloudFront PoP"]
        API --> SC["StaleDataCache"]
        
        Client --> Discover["mixins/discover.py"]
        Client --> Stats["mixins/stats.py"]
        Client --> Modes["mixins/modes.py"]
        Client --> TOU["mixins/tou.py"]
        Client --> Power["mixins/power.py"]
        Client --> Devices["mixins/devices.py"]
        Client --> Storm["mixins/storm.py"]
        Client --> Account["mixins/account.py"]
    end

    API --> CF["CloudFront CDN"]
    CF --> FW["FranklinWH Cloud"]
    FW -->|"FranklinWH Official Client<br/>(sendMqtt format)"| aGate[aGate]

    MB["franklinwh_modbus"] -->|"Modbus TCP<br/>(SunSpec/Raw)"| Net["Network<br/>(LAN / WiFi / Remote)"]
    Net -->|port 502| aGate

    aGate --> aPower[aPower Batteries]
    aGate --> PV[Solar PV]
    aGate --> SmC[Smart Circuits]

    style CLI fill:#22c55e,color:#fff
    style Client fill:#3b82f6,color:#fff
    style ET fill:#eab308,color:#000
    style FW fill:#7c3aed,color:#fff
    style MB fill:#d97706,color:#fff
    style Net fill:#6b7280,color:#fff
    style aGate fill:#059669,color:#fff
```

> **Terminology Disambiguation: `sendMqtt` vs True MQTT**  
> Throughout this project, you will see references to `sendMqtt` payload wrappers. Please note that the FranklinWH Cloud API executes these commands exclusively over **standard HTTPS REST endpoints** (e.g., `POST /hes-gateway/manage/sendMqtt`). This library **does not** establish a true, continuous MQTT TCP/WebSocket local connection to the aGate broker. The term `sendMqtt` is merely FranklinWH's internal naming convention for the HTTP-encapsulated JSON wrapper they use to tunnel polling requests from the Cloud down to the physical hardware.

```
franklinwh_cloud/
├── client.py            # Client class (inherits all mixins)
├── models.py            # Stats, Current, Totals, GridStatus dataclasses
├── api.py               # HTTP transport, auth, session management
├── exceptions.py        # Custom exception hierarchy
├── metrics.py           # ClientMetrics — API call instrumentation
├── discovery.py         # DeviceSnapshot dataclass
├── const/               # Operating modes, TOU, device constants
│   ├── modes.py, tou.py, devices.py, device_catalog.json
├── mixins/              # Domain-specific API method groups (8 modules)
│   ├── discover.py      # client.discover() — 3-tier device survey
│   ├── stats.py         # get_stats, get_runtime_data, get_power_by_day
│   ├── modes.py         # get_mode, set_mode, get_mode_info
│   ├── tou.py           # TOU schedule CRUD + dispatch details
│   ├── storm.py         # weather, storm hedge settings
│   ├── power.py         # grid status, PCS settings, power control
│   ├── devices.py       # device info, BMS, composite info
│   └── account.py       # site info, notifications, alarms, warranty
├── cli.py               # CLI entry point
├── cli_output.py        # Terminal rendering + colour utilities
└── cli_commands/        # CLI subcommand modules
    ├── status.py        # Power flow, SOC, mode, weather, grid
    ├── discover.py      # Device discovery — 3 tiers, system readiness
    ├── monitor.py       # Real-time dashboard (full/compact/JSON)
    ├── metrics.py       # API probe + CloudFront edge data
    ├── bms.py           # Battery Management System inspection
    ├── diag.py          # System diagnostics report
    ├── tou.py           # TOU schedule with dispatch details
    ├── mode.py          # Operating mode get/set
    └── raw.py           # Direct API method calls
```

## 📖 Documentation

| Document | Description |
|----------|-------------|
| [API_CLIENT_GUIDE.md](API_CLIENT_GUIDE.md) | Rate limiting, CloudFront edge tracking, metrics, monitor usage |
| [docs/CLI_COMMAND_REFERENCE.md](docs/CLI_COMMAND_REFERENCE.md) | Every CLI command and option on one page, with examples |
| [docs/TEST_QUICK_REFERENCE.md](docs/TEST_QUICK_REFERENCE.md) | Running the checks safely: offline, live, results, docs build |
| [docs/cli-energy.md](docs/cli-energy.md) | `energy` command: kWh/kW history as CSV/JSON, and the field dictionary for every energy array |
| [franklinwh_openapi.json](docs/franklinwh_openapi.json) | Unofficial Swagger v3 schema mapped from 123+ raw HTTP `.har` intercepts |
| [FORK_ANALYSIS.md](FORK_ANALYSIS.md) | Detailed comparison with upstream `richo/franklinwh-python` |
| [HISTORY.md](HISTORY.md) | Project timeline |
| [UPSTREAM_STRATEGY.md](UPSTREAM_STRATEGY.md) | Contributing back to upstream — the trust ladder |
| [CHANGELOG.md](CHANGELOG.md) | Version history and release notes |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Development setup, code standards, PR process |
| [ISSUES.md](ISSUES.md) | How to report bugs and request features |

## 🧪 Testing

```bash
# Unit tests only — offline, no credentials, safe to run any time
pytest -m "not live" -q

# Live API tests (requires franklinwh.ini or env vars)
pytest -m live -v

# Record results for traceability (AP-11)
./tests/run_and_record.sh CLI-refactor
cat tests/results/test_history.log
```

> ⚠️ **Live tests act on your real system.** `-m live` authenticates against the real
> cloud, and `tests/test_live_mode.py` issues real `set_mode()` writes that change your
> aGate's operating mode. Plain `pytest` with no `-m` filter **includes** them. Never
> run live tests unattended. See [`.agents/policies/live_test_protocol.md`](.agents/policies/live_test_protocol.md).

## 📚 API Reference

### Client Methods

| Domain | Key Methods |
|--------|-------------|
| **Discovery** | `discover(tier=1)` → `DeviceSnapshot` — site, aGate, batteries, flags, accessories, warranty |
| **Stats** | `get_stats()`, `get_runtime_data()`, `get_power_by_day(date)`, `get_power_details(type, date)` |
| **Modes** | `get_mode()`, `set_mode(mode, soc)`, `get_mode_info()`, `update_soc(soc, workMode)`, `get_available_modes()`, `get_smart_energy_dispatch_status()` |
| **Smart Energy Dispatch** | `get_ai_dispatch_summary()`, `get_ai_dispatch_explanation(date)` |
| **TOU** | `get_tou_info(type)`, `set_tou(schedule)`, `get_gateway_tou_list()`, `get_tou_dispatch_detail()` |
| **Tariff** | `get_utility_companies()`, `get_tariff_list()`, `get_tariff_detail()`, `apply_tariff_template()` |
| **Storm** | `get_weather()`, `get_storm_settings()`, `get_storm_list()` |
| **Power** | `get_grid_status()`, `get_power_control_settings()`, `get_power_info()` |
| **Devices** | `get_device_info()`, `get_bms_info(serial)`, `get_device_composite_info()` |
| **Account** | `siteinfo()`, `get_warranty_info()`, `get_alarm_codes_list()`, `get_notification_settings()` |
| **Metrics** | `get_metrics()` → `{total_api_calls, avg_response_time_s, calls_by_method, errors, ...}` |

### Data Structures

```python
stats.current.battery_soc          # Battery State of Charge (%)
stats.current.solar_production     # Solar production (kW)
stats.current.grid_use             # Grid usage (kW, negative = export)
stats.current.home_load            # Home consumption (kW)
stats.current.work_mode_desc       # Operating mode name
stats.current.grid_status          # GridStatus enum (NORMAL/DOWN/OFF)
stats.totals.solar                 # Daily solar production (kWh)
stats.totals.grid_import           # Daily grid import (kWh)
stats.totals.home_use              # Daily home consumption (kWh)
```

## 🗺️ Roadmap

### Installer Account Support (CLI-only, read-only)

The FranklinWH Cloud API supports **installer accounts** — these are privileged accounts used by solar installers to manage fleets of customer aGate gateways. The login endpoint (`appUserOrInstallerLogin`) supports both account types via a `type` parameter: `0` = app user, `1` = installer.

**Already implemented:**
- `LOGIN_TYPE_USER = 0` and `LOGIN_TYPE_INSTALLER = 1` constants
- `login_type` parameter on `TokenFetcher`, `login()`, and `_login()`
- Configurable `url_base` on `Client` for future DNS changes

**Planned scope:**
- CLI `--installer` flag to authenticate as an installer
- `discover` command to list all customer gateways in the installer's fleet
- `status` command with `--gateway SN` to view any customer's system
- **Read-only only** — no write operations (mode changes, TOU updates) via installer CLI
- Per-gateway selection required (no fleet-wide operations)

**Usage:**
```python
from franklinwh_cloud.client import TokenFetcher, LOGIN_TYPE_INSTALLER

# Installer login
fetcher = TokenFetcher("installer@company.com", "password", login_type=LOGIN_TYPE_INSTALLER)
client = Client(fetcher, "CUSTOMER_GATEWAY_SN")
info = await client.siteinfo()  # returns installerId, userTypes, roles, etc.
```

> ⚠️ Installer accounts can access and modify multiple customer sites. This library intentionally **limits installer support to read-only CLI operations** as a matter of responsible API citizenship. Developers who fork this library assume their own responsibility for write operations.

## 🤝 Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, code standards,
API citizenship requirements, and pull request process.

See [ISSUES.md](ISSUES.md) for how to report bugs and request features.

## 🔒 Telemetry & Privacy

This library collects **no telemetry** and sends no usage data. Usage is gauged from GitHub
traffic and Home Assistant's own opt-in analytics instead. See
[docs/TELEMETRY.md](docs/TELEMETRY.md).

## 📝 License

MIT, plus **Additional Terms** — unofficial and not affiliated with or endorsed by
FranklinWH, with a compliance and anti-circumvention clause. See [`LICENSE`](LICENSE) for the
authoritative text and [Disclaimer](#️-disclaimer) for the readable version.

This project is derived from [richo/franklinwh-python](https://github.com/richo/franklinwh-python).
Its `get_stats()` and the `Stats` / `Current` / `Totals` data model, including field names such
as `solar_production`, `battery_use`, `grid_use`, `home_load` and `battery_soc`, are modelled on
richo's originals and significantly expanded: from 13 fields to about 140. The implementation
is independent and reuses none of its code. Because the data model is derived from his design, richo's MIT
copyright notice is retained in [`LICENSE`](LICENSE). The cloud endpoints, paths and API field names
belong to FranklinWH's API, not to either project.
The same Additional
Terms are used by the companion projects
[franklinwh-direct-connect-api](https://github.com/david2069/franklinwh-direct-connect-api) and
[franklinwh-direct-connect-bridge](https://github.com/david2069/franklinwh-direct-connect-bridge).

## 🙏 Acknowledgments

- **[FranklinWH](https://www.franklinwh.com)** - For innovative energy storage systems
- **[richo](https://github.com/richo/franklinwh-python)** - Prior work this project is derived from
- This project was developed with AI assistance (Claude, Gemini)
