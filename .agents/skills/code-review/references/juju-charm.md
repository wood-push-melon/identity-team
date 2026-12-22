# Juju Charm Review Checklist

Domain-specific review checklist for Canonical Charmed Operators built with the
`ops` framework targeting Juju >= 3.6 (Kubernetes and machine charms).

## Table of Contents

- [1. Holistic Reconciliation & Event Safety](#1-holistic-reconciliation--event-safety)
- [2. Source/Sink Decoupling & Adapters](#2-sourcesink-decoupling--adapters)
- [3. Pebble, Containers & Juju Runtime Safety](#3-pebble-containers--juju-runtime-safety)
- [4. Secrets & Relation Databags](#4-secrets--relation-databags)
- [5. Vendored Charm Libraries (`lib/charms/`)](#5-vendored-charm-libraries-libcharms)
- [6. Metadata & Companion Terraform Alignment](#6-metadata--companion-terraform-alignment)
- [7. Unit & Integration Testing (`ops.testing` & `jubilant`)](#7-unit--integration-testing-opstesting--jubilant)

---

## 1. Holistic Reconciliation & Event Safety

- **Single reconcile path**: Event handlers should converge state through a
  unified idempotent reconciliation flow (gate prerequisites -> collect inputs
  -> render/deliver configuration -> restart/reload workload -> set unit status)
  rather than mutating partial state inside isolated `relation-changed` or
  `config-changed` hooks.
- **Careful use of `event.defer()`**: Flag indiscriminate `event.defer()`. Only
  defer when an external transient condition cannot be re-driven by a natural
  follow-up event (for example, `pebble-ready`, `relation-changed`, or
  `secret-changed`), and never defer `stop` or `remove` hooks.
- **Deterministic status priority**: Ensure `BlockedStatus` (actionable user
  remediation), `WaitingStatus` (transient dependency wait), `MaintenanceStatus`
  (in-progress work), and `ActiveStatus` follow a deterministic precedence and
  never expose stack traces or raw secret values in status messages.

## 2. Source/Sink Decoupling & Adapters

- **Thin entrypoint (`src/charm.py`)**: Business logic, config validation, and
  workload rendering belong in cohesive domain/service modules rather than a
  monolithic `CharmBase` subclass.
- **Adapter encapsulation**: Third-party and vendored relation endpoints should
  be wrapped behind typed domain adapters/models (`@dataclass(frozen=True, slots=True)`
  or Pydantic models) so workload code does not read raw `relation.data` strings
  directly.
- **Consistent lifecycle**: Stateless databag readers work well as classmethod
  loaders; adapters that register `ops.Object` event observers must be
  instantiated unconditionally in `__init__` (never conditionally inside a hook).

## 3. Pebble, Containers & Juju Runtime Safety

- **`container.can_connect()` guard**: Flag any `container.push`, `pull`,
  `list_files`, `exec`, `add_layer`, `replan`, or `restart` call that can run
  before verifying `container.can_connect()` (or catching `ops.pebble.ConnectionError`
  where appropriate).
- **Idempotent Pebble layers & file pushes**: Replanning (`container.replan()`)
  is preferred over unconditional `container.restart()` so workloads only
  restart when layer definitions or config hashes actually change.
- **File permissions**: Config files containing credentials, keys, or TLS
  material pushed via `container.push` must set restrictive permissions (such as
  `permissions=0o600` or `0o640`) and explicit user/group ownership.
- **Command execution (`container.exec`)**: Always pass argument lists (never
  shell-interpolated strings), set bounded `timeout`, and handle
  `ops.pebble.ExecError` explicitly without logging sensitive stdout/stderr.

## 4. Secrets & Relation Databags

- **Juju Secrets (>= 3.6)**: Passwords, API tokens, private keys, and OAuth/OIDC
  client secrets must use Juju Secrets (`model.get_secret`, `app.add_secret`,
  secret URIs in databags) rather than plaintext relation databag keys or plain
  string config options (`type: secret` in `charmcraft.yaml`).
- **Leader-gating**: Writing to application databags (`relation.data[self.app]`)
  or creating/rotating application-scoped Juju secrets must be guarded by
  `if self.unit.is_leader():` — non-leader units writing app databags raise
  `ops.RelationDataAccessError` at runtime.
- **Peer relation readiness**: Guard peer relation lookups against `None` when
  the peer relation has not yet been established during early startup hooks.

## 5. Vendored Charm Libraries (`lib/charms/`)

- **Read-only vendored files (`🔴 BLOCKING`)**: Files under `lib/charms/**` are
  managed upstream via `charmcraft fetch-lib`. Flag any manual code edit under
  `lib/charms/**` as `🔴 BLOCKING` unless the PR is a verbatim upstream
  `charmcraft fetch-lib` update (`LIBAPI`/`LIBPATCH` bump with intact checksum
  or metadata).

## 6. Metadata & Companion Terraform Alignment

- **`charmcraft.yaml` contract**: Verify changed config options, actions,
  containers, resources, `provides`, `requires`, and `peers` in
  `charmcraft.yaml` match constants and types in `src/`.
- **Charm <-> Terraform sync**: If the repository includes a `terraform/` module
  (for example `terraform/main.tf`, `variables.tf`, `outputs.tf`), verify that:
  - Renamed or added integration endpoints in `charmcraft.yaml` (`provides` /
    `requires`) are reflected in `terraform/outputs.tf`.
  - Required charm resources or deployment inputs added in `charmcraft.yaml`
    have matching support in `terraform/variables.tf` and `terraform/main.tf`.

## 7. Unit & Integration Testing (`ops.testing` & `jubilant`)

- **State-transition unit tests (`ops.testing`)**: Prefer `ops.testing.Context`
  and `ops.testing.State` over deprecated `ops.testing.Harness` in new test
  suites (unless the repository exclusively uses `Harness` and has not migrated).
- **Critical unit scenarios**: New charm logic should cover:
  - `leader=True` vs `leader=False` (especially app databags and secrets).
  - `can_connect=False` (workload container not yet ready).
  - Missing/invalid relation data or missing required config (`BlockedStatus` /
    `WaitingStatus`).
- **Integration tests (`jubilant` / `pytest-operator`)**: Check that integration
  tests wait on concrete application/unit status conditions rather than fixed
  `time.sleep(...)` calls, and avoid leaking credentials in assertion failure
  messages.
